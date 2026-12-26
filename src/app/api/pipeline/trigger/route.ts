import { legacyScene, saveLesson } from "@/lib/storyboard";
import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";
import { researchLesson } from "@/lib/financeResearch";
import { generateScript } from "@/lib/scriptGenerator";
import { triggerVideoWorker } from "@/lib/github";
import { checkSystemReadiness } from "@/lib/readiness";
import {
  startPipelineWatchdog,
  recoverStalePreDispatchJobs,
  PIPELINE_GEMINI_BUDGET_MS,
} from "@/lib/pipelineRecovery";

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
  const { data: updated, error: updateError } = await supabase
    .from("books_queue")
    .update({
      status: "failed",
      error_message: errorMsg.slice(0, 2000),
      updated_at: new Date().toISOString(),
    })
    .eq("id", bookId)
    .select("id");
  if (updateError) {
    console.error("[books_queue] failed to mark " + bookId + " as failed:", updateError.message);
  } else if (!updated || updated.length === 0) {
    console.error("[books_queue] marking " + bookId + " as failed updated 0 rows");
  }

  await logPipeline(supabase, bookId, stage, "error", errorMsg);
}

export async function POST(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const supabase = getServerSupabase();
  let lockedBookId: string | null = null;
  let currentStage: ValidLogStage = "research";
  let watchdog: ReturnType<typeof setTimeout> | undefined;
  const geminiDeadlineAt = Date.now() + PIPELINE_GEMINI_BUDGET_MS;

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

    // Recover jobs left in researching/scripted by a killed function so they can be retried.
    await recoverStalePreDispatchJobs(supabase);

    // 2. Parse optional { bookId, book_id, force }
    let targetBookId: string | undefined;
    let force = false;
    let idea: { topic: string; format: string } | undefined;
    try {
      const text = await request.text();
      const body = text.trim() ? JSON.parse(text) : {};
      if (!body || typeof body !== "object" || Array.isArray(body)) throw new Error();
      targetBookId = body.bookId || body.book_id;
      force = Boolean(body.force);
      if ("topic" in body) {
        if (typeof body.topic !== "string" || !body.topic.trim() || body.topic.length > 180 ||
            !["9:16", "16:9"].includes(body.format)) {
          return NextResponse.json({ error: "Invalid topic or format" }, { status: 400 });
        }
        idea = { topic: body.topic.trim(), format: body.format };
      }
    } catch {
      return NextResponse.json({ error: "Invalid pipeline request" }, { status: 400 });
    }

    let book;

    if (idea) {
      const { data, error } = await supabase.from("books_queue")
        .insert({ book_title: idea.topic, status: "researching" })
        .select().single();
      if (error) throw new Error(error.message);
      book = data;
      lockedBookId = data.id;
      watchdog = startPipelineWatchdog(supabase, data.id, "research");
    } else if (targetBookId) {
      const { data, error } = await supabase
        .from("books_queue")
        .select("*")
        .eq("id", targetBookId)
        .single();

      if (error || !data) {
        return NextResponse.json({ error: "Topic not found" }, { status: 404 });
      }

      const runnableWithoutForce = ["pending", "failed"].includes(data.status);
      if (!runnableWithoutForce && !force) {
        return NextResponse.json(
          {
            error: `Topic "${data.book_title}" is currently in '${data.status}' status. Reset it first or pass force: true.`,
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
        .maybeSingle();

      if (error) throw new Error(error.message);
      if (!data) {
        return NextResponse.json(
          { error: "Choose a suggested topic or enter a finance question to start a video." },
          { status: 404 }
        );
      }
      book = data;
    }

    const hasSegments = "narration_segments" in book;
    const firstScene = hasSegments || idea ? book.narration_segments?.[0] : await legacyScene(supabase, book.id);
    const format = idea?.format || firstScene?.video_format || settings?.video_format || "16:9";

    // A new lesson is claimed by its insert. Only existing jobs need a conditional update.
    if (!idea) {
      const { data: claimed, error: claimError } = await supabase
        .from("books_queue")
        .update({
          status: "researching",
          error_message: null,
          updated_at: new Date().toISOString(),
        })
        .eq("id", book.id).eq("status", book.status).select("id").maybeSingle();
      if (claimError) throw new Error(claimError.message);
      if (!claimed) return NextResponse.json({ error: "Already claimed" }, { status: 409 });
      lockedBookId = book.id;
      watchdog = startPipelineWatchdog(supabase, book.id, "research");
    }

    await logPipeline(
      supabase,
      book.id,
      "research",
      "started",
      `Pipeline triggered for: "${book.book_title}"${force ? " (forced run)" : ""}`
    );

    currentStage = "research";
    let researchContent: string;
    try {
      const rawLength = book.source_text?.trim().length || 0;
      researchContent = await researchLesson(
        book.book_title,
        book.source_text || undefined,
        {
          timeoutMs: 30_000,
          maxRetriesPerModel: 1,
          deadlineAt: geminiDeadlineAt,
          onModelAttempt: async (model, idx, retry) => {
            if (retry === 0) {
              await logPipeline(
                supabase,
                book.id,
                "research",
                "started",
                idx === 0
                  ? `Planning finance lesson (model: ${model})`
                  : `Planning finance lesson via fallback (model: ${model})`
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
        format,
        researchContent,
        {
          timeoutMs: 30_000,
          maxRetriesPerModel: 1,
          deadlineAt: geminiDeadlineAt,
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

      await saveLesson(supabase, book.id, format, scriptResult, hasSegments);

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
  } finally {
    if (watchdog) clearTimeout(watchdog);
  }
}
