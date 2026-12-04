import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { fetchBookCover, researchBookContent } from "@/lib/bookResearch";
import { generateScript } from "@/lib/scriptGenerator";
import { triggerVideoWorker } from "@/lib/github";
import { checkSystemReadiness } from "@/lib/readiness";
import { isTransientGeminiError } from "@/lib/gemini";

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
    console.error(`[cron:pipeline_logs:${stage}] insert warning:`, error.message);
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

export async function GET(request: Request) {
  const auth = request.headers.get("authorization");
  if (auth !== `Bearer ${process.env.CRON_SECRET}`) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const supabase = getServerSupabase();
  let lockedBookId: string | null = null;
  let currentStage: ValidLogStage = "research";

  try {
    const { data: settings } = await supabase
      .from("agent_settings")
      .select("*")
      .eq("id", 1)
      .single();

    if (!settings?.is_daily_automation_enabled) {
      return NextResponse.json({ message: "Daily automation is disabled in settings" });
    }

    const readiness = checkSystemReadiness(settings);
    if (!readiness.isReady) {
      return NextResponse.json(
        {
          error: "Daily cron stopped: system readiness check failed",
          missing: readiness.missing,
        },
        { status: 400 }
      );
    }

    // Check for active processing jobs (updated within last 2 hours)
    const twoHoursAgo = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    const { data: activeJobs } = await supabase
      .from("books_queue")
      .select("id")
      .in("status", [
        "researching",
        "scripted",
        "voicing",
        "rendering",
        "uploading",
      ])
      .gte("updated_at", twoHoursAgo);

    if (activeJobs && activeJobs.length > 0) {
      return NextResponse.json({
        message: "Active processing job in progress, skipping daily trigger",
        active_jobs: activeJobs.length,
      });
    }

    // Select book:
    // 1) Check if any book failed within the last 24h due to transient 503/429/timeout and retry_count < 3
    // 2) Otherwise pick the oldest pending book
    const twentyFourHoursAgo = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString();
    const { data: recentFailedBooks } = await supabase
      .from("books_queue")
      .select("*")
      .eq("status", "failed")
      .lt("retry_count", 3)
      .gte("updated_at", twentyFourHoursAgo)
      .order("updated_at", { ascending: true });

    const transientRetryCandidate = (recentFailedBooks || []).find((b) =>
      b.error_message && isTransientGeminiError(b.error_message)
    );

    let book = transientRetryCandidate || null;
    const isAutoRetry = Boolean(book);

    if (!book) {
      const { data: pendingBook } = await supabase
        .from("books_queue")
        .select("*")
        .eq("status", "pending")
        .order("created_at", { ascending: true })
        .limit(1)
        .single();

      book = pendingBook || null;
    }

    if (!book) {
      return NextResponse.json({ message: "No pending books or retryable transient failures in queue" });
    }

    lockedBookId = book.id;
    const nextRetryCount = isAutoRetry ? (book.retry_count || 0) + 1 : book.retry_count || 0;

    // Lock book to researching (increment retry_count if auto-retrying transient failure)
    await supabase
      .from("books_queue")
      .update({
        status: "researching",
        error_message: null,
        retry_count: nextRetryCount,
        updated_at: new Date().toISOString(),
      })
      .eq("id", book.id);

    if (isAutoRetry) {
      await logPipeline(
        supabase,
        book.id,
        "cron",
        "warning",
        `Auto-retrying transient failure (attempt ${nextRetryCount}/3) for "${book.book_title}". Previous error: ${book.error_message}`
      );
    }

    await logPipeline(
      supabase,
      book.id,
      "research",
      "started",
      `Daily cron triggered for: "${book.book_title}"`
    );

    // Stage 1: Fetch book cover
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
          coverUrl ? `Cover ready: ${coverUrl}` : "Cover generated"
        );
      }
    } catch (coverErr) {
      await logPipeline(
        supabase,
        book.id,
        "research",
        "warning",
        `Cover fetch notice: ${coverErr instanceof Error ? coverErr.message : String(coverErr)}`
      );
    }

    // Stage 2: Content research (capped at 12,000 chars)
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

    // Stage 3: Script generation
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

    // Stage 4: Dispatch GitHub Actions worker
    currentStage = "cron";
    const dispatchResult = await triggerVideoWorker(book.id);
    if (!dispatchResult.success) {
      const errorMsg = `GitHub Actions dispatch failed (HTTP ${dispatchResult.statusCode || "unknown"}): ${
        dispatchResult.error || "Dispatch failed"
      }`;
      await markBookFailed(supabase, book.id, "cron", errorMsg);

      return NextResponse.json(
        { error: errorMsg, actionsUrl: dispatchResult.actionsUrl },
        { status: 502 }
      );
    }

    await supabase
      .from("books_queue")
      .update({
        status: "voicing",
        updated_at: new Date().toISOString(),
      })
      .eq("id", book.id);

    await logPipeline(
      supabase,
      book.id,
      "cron",
      "completed",
      `Worker dispatched: ${dispatchResult.actionsUrl}`
    );

    return NextResponse.json({
      message: "Daily pipeline triggered successfully",
      book_id: book.id,
      book_title: book.book_title,
      actionsUrl: dispatchResult.actionsUrl,
    });
  } catch (err) {
    console.error("Cron daily error:", err);
    const errorMsg = err instanceof Error ? err.message : "Internal server error";
    if (lockedBookId) {
      try {
        await markBookFailed(supabase, lockedBookId, currentStage, `Cron aborted: ${errorMsg}`);
      } catch (failErr) {
        console.error("Failed to record cron failure:", failErr);
      }
    }
    return NextResponse.json({ error: errorMsg }, { status: 500 });
  }
}
