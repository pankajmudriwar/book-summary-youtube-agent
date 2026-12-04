import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";
import { fetchBookCover, researchBookContent } from "@/lib/bookResearch";
import { generateScript } from "@/lib/scriptGenerator";
import { triggerVideoWorker } from "@/lib/github";
import { checkSystemReadiness } from "@/lib/readiness";

export const maxDuration = 300;

type ValidLogStage = "cron" | "research" | "script" | "voice" | "captions" | "render" | "upload";

async function logPipeline(
  supabase: ReturnType<typeof getServerSupabase>,
  bookId: string,
  stage: ValidLogStage,
  status: string,
  message: string
) {
  const level = ["error", "warning"].includes(status) ? status : "info";
  const { error } = await supabase.from("pipeline_logs").insert({
    book_id: bookId,
    stage,
    level,
    status,
    message,
  });
  if (error) {
    console.error(`[pipeline_logs:${stage}] insert warning:`, error.message);
  }
}

async function markBookFailed(
  supabase: ReturnType<typeof getServerSupabase>,
  bookId: string,
  stage: ValidLogStage,
  errorMsg: string
) {
  await supabase
    .from("books_queue")
    .update({
      status: "failed",
      error_message: errorMsg.slice(0, 2000),
      updated_at: new Date().toISOString(),
    })
    .eq("id", bookId);

  await logPipeline(supabase, bookId, stage, "error", errorMsg);
}

export async function POST(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const supabase = getServerSupabase();
  let lockedBookId: string | null = null;
  let currentStage: ValidLogStage = "research";

  try {
    // 1. Fetch settings & run pre-flight checks
    const { data: settings } = await supabase
      .from("agent_settings")
      .select("*")
      .eq("id", 1)
      .single();

    const readiness = checkSystemReadiness(settings);
    if (!readiness.isReady) {
      return NextResponse.json(
        {
          error: "Pre-flight readiness checks failed",
          missing: readiness.missing,
        },
        { status: 400 }
      );
    }

    // 2. Parse optional { bookId, book_id, force }
    let targetBookId: string | undefined;
    let force = false;
    try {
      const body = await request.json();
      targetBookId = body.bookId || body.book_id;
      force = Boolean(body.force);
    } catch {
      // Empty body is fine — will pick oldest pending
    }

    let book;

    if (targetBookId) {
      const { data, error } = await supabase
        .from("books_queue")
        .select("*")
        .eq("id", targetBookId)
        .single();

      if (error || !data) {
        return NextResponse.json({ error: "Book not found" }, { status: 404 });
      }

      const runnableWithoutForce = ["pending", "failed"].includes(data.status);
      if (!runnableWithoutForce && !force) {
        return NextResponse.json(
          {
            error: `Book "${data.book_title}" is currently in '${data.status}' status. Reset it first or pass force: true.`,
          },
          { status: 409 }
        );
      }

      book = data;
    } else {
      const { data, error } = await supabase
        .from("books_queue")
        .select("*")
        .eq("status", "pending")
        .order("created_at", { ascending: true })
        .limit(1)
        .single();

      if (error || !data) {
        return NextResponse.json(
          { error: "No pending books in queue" },
          { status: 404 }
        );
      }
      book = data;
    }

    lockedBookId = book.id;

    // 3. Lock book to researching
    await supabase
      .from("books_queue")
      .update({
        status: "researching",
        error_message: null,
        updated_at: new Date().toISOString(),
      })
      .eq("id", book.id);

    await logPipeline(
      supabase,
      book.id,
      "research",
      "started",
      `Pipeline triggered for: "${book.book_title}"${force ? " (forced run)" : ""}`
    );

    // 4. Stage 1: Fetch book cover if missing
    try {
      if (!book.cover_image_url) {
        const coverUrl = await fetchBookCover(book.book_title, book.author || undefined);
        if (coverUrl) {
          await supabase
            .from("books_queue")
            .update({ cover_image_url: coverUrl, updated_at: new Date().toISOString() })
            .eq("id", book.id);
        }
        await logPipeline(
          supabase,
          book.id,
          "research",
          "completed",
          coverUrl ? `Cover ready: ${coverUrl}` : "Typographic cover generated"
        );
      }
    } catch (coverErr) {
      await logPipeline(
        supabase,
        book.id,
        "research",
        "warning",
        `Cover fetch non-fatal notice: ${coverErr instanceof Error ? coverErr.message : String(coverErr)}`
      );
    }

    // 5. Stage 2: Content research (capped at 12,000 chars)
    currentStage = "research";
    let researchContent: string;
    try {
      const rawLength = book.source_text?.trim().length || 0;
      researchContent = await researchBookContent(
        book.book_title,
        book.author || undefined,
        book.source_text || undefined,
        {
          onModelAttempt: async (model, idx, retry) => {
            if (retry === 0) {
              await logPipeline(
                supabase,
                book.id,
                "research",
                "started",
                idx === 0
                  ? `Researching book content (model: ${model})`
                  : `Researching book content via fallback (model: ${model})`
              );
            }
          },
          onWarning: async (warnMsg) => {
            await logPipeline(supabase, book.id, "research", "warning", warnMsg);
          },
        }
      );
      const condensedNote =
        rawLength > researchContent.length
          ? ` (condensed from ${rawLength} raw chars)`
          : "";
      await logPipeline(
        supabase,
        book.id,
        "research",
        "completed",
        `Research completed (${researchContent.length} chars analyzed${condensedNote})`
      );
    } catch (researchErr) {
      const errorMsg = `Research stage failed: ${
        researchErr instanceof Error ? researchErr.message : String(researchErr)
      }`;
      await markBookFailed(supabase, book.id, "research", errorMsg);
      return NextResponse.json({ error: errorMsg }, { status: 500 });
    }

    // 6. Stage 3: Script generation (45s per-model timeout + explicit start/end logs)
    currentStage = "script";
    try {
      const scriptResult = await generateScript(
        book.book_title,
        book.author || "Unknown",
        researchContent,
        {
          onModelAttempt: async (model, idx, retry) => {
            if (retry === 0) {
              await logPipeline(
                supabase,
                book.id,
                "script",
                "started",
                idx === 0
                  ? `Starting Marathi script generation (model: ${model})`
                  : `Switching Marathi script generation to fallback (model: ${model})`
              );
            }
          },
          onWarning: async (warnMsg) => {
            await logPipeline(supabase, book.id, "script", "warning", warnMsg);
          },
        }
      );

      const baseUpdate = {
        status: "scripted" as const,
        script_marathi: scriptResult.script_marathi,
        youtube_title: scriptResult.youtube_title,
        youtube_description: scriptResult.youtube_description,
        youtube_tags: scriptResult.youtube_tags,
        updated_at: new Date().toISOString(),
      };

      const { error: scriptUpdateErr } = await supabase
        .from("books_queue")
        .update({
          ...baseUpdate,
          narration_segments: scriptResult.narration_segments,
        })
        .eq("id", book.id);

      if (scriptUpdateErr && scriptUpdateErr.message?.includes("narration_segments")) {
        await supabase.from("books_queue").update(baseUpdate).eq("id", book.id);
      } else if (scriptUpdateErr) {
        throw new Error(scriptUpdateErr.message);
      }

      await logPipeline(
        supabase,
        book.id,
        "script",
        "completed",
        `Script generated (${scriptResult.narration_segments.length} segments, ${scriptResult.script_marathi.length} chars) via ${scriptResult.modelUsed}: "${scriptResult.youtube_title}"`
      );
    } catch (scriptErr) {
      const errorMsg = `Script generation failed: ${
        scriptErr instanceof Error ? scriptErr.message : String(scriptErr)
      }`;
      await markBookFailed(supabase, book.id, "script", errorMsg);
      return NextResponse.json({ error: errorMsg }, { status: 500 });
    }

    // 7. Stage 4: Dispatch GitHub Actions worker
    currentStage = "cron";
    const dispatchResult = await triggerVideoWorker(book.id);
    if (!dispatchResult.success) {
      const errorMsg = `GitHub Actions dispatch failed (HTTP ${dispatchResult.statusCode || "unknown"}): ${
        dispatchResult.error || "Workflow dispatch rejected"
      }`;
      await markBookFailed(supabase, book.id, "cron", errorMsg);

      return NextResponse.json(
        {
          error: errorMsg,
          actionsUrl: dispatchResult.actionsUrl,
        },
        { status: 502 }
      );
    }

    const { data: updatedBook } = await supabase
      .from("books_queue")
      .update({
        status: "voicing",
        updated_at: new Date().toISOString(),
      })
      .eq("id", book.id)
      .select()
      .single();

    await logPipeline(
      supabase,
      book.id,
      "cron",
      "completed",
      `Worker dispatched successfully. Track in GitHub Actions: ${dispatchResult.actionsUrl}`
    );

    return NextResponse.json({
      message: `Pipeline triggered successfully for "${book.book_title}"`,
      book_id: book.id,
      book_title: book.book_title,
      book: updatedBook || book,
      actionsUrl: dispatchResult.actionsUrl,
    });
  } catch (err) {
    console.error("Pipeline trigger error:", err);
    const errorMsg = err instanceof Error ? err.message : "Internal server error";
    if (lockedBookId) {
      try {
        await markBookFailed(supabase, lockedBookId, currentStage, `Pipeline aborted: ${errorMsg}`);
      } catch (failErr) {
        console.error("Failed to record failure state:", failErr);
      }
    }
    return NextResponse.json({ error: errorMsg }, { status: 500 });
  }
}
