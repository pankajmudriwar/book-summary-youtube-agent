import type { SupabaseClient } from "@supabase/supabase-js";
import type { GeneratedScript } from "./types";

// The original schema has pipeline_logs.metadata but no narration_segments.
export async function saveLesson(db: SupabaseClient, id: string, format: string,
  script: GeneratedScript, hasSegments: boolean) {
  const scenes = script.narration_segments.map((segment, index) =>
    index === 0 ? { ...segment, video_format: format, next_topics: script.next_topics } : segment
  );
  if (!hasSegments) {
    const { error } = await db.from("pipeline_logs").insert({
      book_id: id, stage: "script", level: "info", status: "storyboard",
      message: "Saved finance storyboard", metadata: { scenes },
    });
    if (error) throw new Error(error.message);
  }
  const { error } = await db.from("books_queue").update({
    status: "scripted",
    script_marathi: script.script_marathi,
    youtube_title: script.youtube_title,
    youtube_description: script.youtube_description,
    youtube_tags: script.youtube_tags,
    updated_at: new Date().toISOString(),
    ...(hasSegments ? { narration_segments: scenes } : {}),
  }).eq("id", id).select("id").single();
  if (error) throw new Error(error.message);
}

export async function legacyScene(db: SupabaseClient, id: string) {
  const { data, error } = await db.from("pipeline_logs").select("metadata")
    .eq("book_id", id).eq("status", "storyboard").order("created_at", { ascending: false })
    .limit(1).maybeSingle();
  if (error) throw new Error(error.message);
  return data?.metadata?.scenes?.[0];
}
