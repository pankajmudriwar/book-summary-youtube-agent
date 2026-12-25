import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";

export async function GET(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { searchParams } = new URL(request.url);
  const status = searchParams.get("status");
  const supabase = getServerSupabase();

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
  const needsLegacy = data.filter(row => !Array.isArray(row.narration_segments) || row.narration_segments.length === 0);
  if (needsLegacy.length > 0) {
    const { data: logs, error: logError } = await supabase.from("pipeline_logs")
      .select("book_id,first_scene:metadata->scenes->0")
      .in("book_id", needsLegacy.map(r => r.id))
      .eq("status", "storyboard").order("created_at", { ascending: false });
    if (logError) return NextResponse.json({ error: logError.message }, { status: 500 });
    for (const log of logs || []) {
      if (!legacy.has(log.book_id)) legacy.set(log.book_id, log.first_scene);
    }
  }
  return NextResponse.json(data.map(row => {
    const scene = (Array.isArray(row.narration_segments) && row.narration_segments[0]) || legacy.get(row.id);
    return {
      ...row,
      video_format: row.video_format ?? scene?.video_format,
      next_topics: scene?.next_topics ?? [],
    };
  }));
}

export async function POST(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  try {
    const body = await request.json();
    const { book_title, author, cover_image_url, source_text, video_format } = body;

    if (!book_title || typeof book_title !== "string" || !book_title.trim()) {
      return NextResponse.json(
        { error: "book_title is required" },
        { status: 400 }
      );
    }

    if (video_format !== undefined && video_format !== null && !["9:16", "16:9"].includes(video_format)) {
      return NextResponse.json(
        { error: "video_format must be '9:16' or '16:9'" },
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

    if (video_format === "9:16" || video_format === "16:9") {
      await supabase.from("pipeline_logs").insert({
        book_id: data.id,
        stage: "script",
        level: "info",
        status: "storyboard",
        message: `Queued with explicit format ${video_format}`,
        metadata: { scenes: [{ video_format, next_topics: [] }] },
      });
      return NextResponse.json({ ...data, video_format }, { status: 201 });
    }

    return NextResponse.json(data, { status: 201 });
  } catch {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }
}
