import type { getServerSupabase } from "@/lib/supabase";

type ServerSupabase = ReturnType<typeof getServerSupabase>;

/**
 * The pipeline route may run for at most maxDuration (300s). The watchdog fires
 * before that so a job is marked failed instead of being left in
 * 'researching'/'scripted' when the function is killed.
 */
export const PIPELINE_WATCHDOG_MS = 270_000;

/** Shared budget for the Gemini research + script stages, leaving time for dispatch. */
export const PIPELINE_GEMINI_BUDGET_MS = 230_000;

/** A 'researching'/'scripted' job untouched for this long can no longer be running. */
export const STALE_PRE_DISPATCH_MS = 10 * 60_000;

export const WATCHDOG_ERROR_MESSAGE =
  "Pipeline timed out after 270 seconds during research/script (server time limit). Reset and retry.";

export const STALE_ERROR_MESSAGE =
  "Stalled: no progress for 10+ minutes (server timeout). Reset and retry.";

/**
 * Start a timer that marks the claimed job failed if it is still in
 * 'researching' or 'scripted' after PIPELINE_WATCHDOG_MS. Clear it in finally.
 */
export function startPipelineWatchdog(
  supabase: ServerSupabase,
  bookId: string,
  stage: "research" | "script" | "cron"
): ReturnType<typeof setTimeout> {
  return setTimeout(() => {
    void (async () => {
      try {
        const { data, error } = await supabase
          .from("books_queue")
          .update({
            status: "failed",
            error_message: WATCHDOG_ERROR_MESSAGE,
            updated_at: new Date().toISOString(),
          })
          .eq("id", bookId)
          .in("status", ["researching", "scripted"])
          .select("id");
        if (error) {
          console.error("[watchdog] failed to mark " + bookId + " failed:", error.message);
          return;
        }
        if (data && data.length > 0) {
          const { error: logError } = await supabase.from("pipeline_logs").insert({
            book_id: bookId,
            stage,
            level: "error",
            status: "error",
            message: WATCHDOG_ERROR_MESSAGE,
          });
          if (logError) {
            console.error("[watchdog] pipeline_logs insert warning:", logError.message);
          }
        }
      } catch (err) {
        console.error("[watchdog] unexpected error:", err);
      }
    })();
  }, PIPELINE_WATCHDOG_MS);
}

/**
 * Mark jobs stuck in 'researching'/'scripted' (pre-dispatch stages that run
 * inside a <=300s function) with no update for 10+ minutes as failed.
 * Returns the number of recovered jobs.
 */
export async function recoverStalePreDispatchJobs(supabase: ServerSupabase): Promise<number> {
  const staleBefore = new Date(Date.now() - STALE_PRE_DISPATCH_MS).toISOString();
  const { data, error } = await supabase
    .from("books_queue")
    .update({
      status: "failed",
      error_message: STALE_ERROR_MESSAGE,
      updated_at: new Date().toISOString(),
    })
    .in("status", ["researching", "scripted"])
    .lt("updated_at", staleBefore)
    .select("id");

  if (error) {
    console.error("[stale-recovery] failed to recover stalled jobs:", error.message);
    return 0;
  }

  const recovered = data ?? [];
  if (recovered.length > 0) {
    const { error: logError } = await supabase.from("pipeline_logs").insert(
      recovered.map((row) => ({
        book_id: row.id,
        stage: "research",
        level: "error",
        status: "error",
        message: STALE_ERROR_MESSAGE,
      }))
    );
    if (logError) {
      console.error("[stale-recovery] pipeline_logs insert warning:", logError.message);
    }
  }
  return recovered.length;
}
