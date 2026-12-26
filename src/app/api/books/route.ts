import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";
import { recoverStalePreDispatchJobs } from "@/lib/pipelineRecovery";

export async function GET(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { searchParams } = new URL(request.url);
  const status = searchParams.get("status");
  const supabase = getServerSupabase();

  // Un-stick jobs left in researching/scripted by a killed function (no progress for 10+ minutes).
  await recoverStalePreDispatchJobs(supabase);

  let query = supabase
    .from("books_queue")
    .select("*")
    .order("created_at", { ascending: false });

  if (status) {
    query = query.eq("status", status);
  }

  const { data, error } = await query;

  if (error) {
    return NextResponse.json({ error: error.message }, { status: 500 });
  }

  const legacy = new Map();
  if (data.length && !("narration_segments" in data[0])) {
    const { data: logs, error: logError } = await supabase.from("pipeline_logs")
      .select("book_id,first_scene:metadata->scenes->0")
      .eq("status", "storyboard").order("created_at", { ascending: false });
    if (logError) return NextResponse.json({ error: logError.message }, { status: 500 });
    for (const log of logs) {
      if (!legacy.has(log.book_id)) legacy.set(log.book_id, log.first_scene);
    }
  }
  return NextResponse.json(data.map(row => {
    const scene = row.narration_segments?.[0] ?? legacy.get(row.id);
    return { ...row, video_format: scene?.video_format, next_topics: scene?.next_topics ?? [] };
  }));
}

export async function POST(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  try {
    const body = await request.json();
    const { book_title, author, cover_image_url, source_text } = body;

    if (!book_title || typeof book_title !== "string" || !book_title.trim()) {
      return NextResponse.json(
        { error: "book_title is required" },
        { status: 400 }
      );
    }

    const supabase = getServerSupabase();
    const { data, error } = await supabase
      .from("books_queue")
      .insert({
        book_title: book_title.trim(),
        author: author?.trim() || null,
        cover_image_url: cover_image_url || null,
        source_text: source_text || null,
        status: "pending",
      })
      .select()
      .single();

    if (error) {
      return NextResponse.json({ error: error.message }, { status: 500 });
    }

    return NextResponse.json(data, { status: 201 });
  } catch {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }
}
