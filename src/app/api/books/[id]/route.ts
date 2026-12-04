import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";

type RouteContext = { params: Promise<{ id: string }> };

const EDITABLE_BOOK_FIELDS = [
  "book_title",
  "author",
  "cover_image_url",
  "source_text",
  "script_marathi",
  "youtube_title",
  "youtube_description",
  "youtube_tags",
] as const;

function extractAgentMediaPath(url: string | null | undefined): string | null {
  if (!url || typeof url !== "string") return null;
  const marker = "/storage/v1/object/public/agent-media/";
  const idx = url.indexOf(marker);
  if (idx === -1) return null;
  return decodeURIComponent(url.slice(idx + marker.length).split("?")[0]);
}

export async function GET(request: Request, context: RouteContext) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { id } = await context.params;
  const supabase = getServerSupabase();

  const { data, error } = await supabase
    .from("books_queue")
    .select("*")
    .eq("id", id)
    .single();

  if (error || !data) {
    return NextResponse.json({ error: "Book not found" }, { status: 404 });
  }

  return NextResponse.json(data);
}

export async function PATCH(request: Request, context: RouteContext) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { id } = await context.params;

  try {
    const body = await request.json();

    const updatePayload: Record<string, unknown> = {
      updated_at: new Date().toISOString(),
    };

    for (const field of EDITABLE_BOOK_FIELDS) {
      if (field in body) {
        if (field === "book_title") {
          if (typeof body.book_title !== "string" || !body.book_title.trim()) {
            return NextResponse.json(
              { error: "book_title cannot be empty" },
              { status: 400 }
            );
          }
          updatePayload.book_title = body.book_title.trim();
        } else if (field === "author" || field === "cover_image_url" || field === "source_text") {
          const val = body[field];
          updatePayload[field] = typeof val === "string" ? val.trim() || null : val ?? null;
        } else {
          updatePayload[field] = body[field];
        }
      }
    }

    const supabase = getServerSupabase();
    const { data, error } = await supabase
      .from("books_queue")
      .update(updatePayload)
      .eq("id", id)
      .select()
      .single();

    if (error) {
      return NextResponse.json({ error: error.message }, { status: 500 });
    }

    if (!data) {
      return NextResponse.json({ error: "Book not found" }, { status: 404 });
    }

    return NextResponse.json(data);
  } catch {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }
}

export async function DELETE(request: Request, context: RouteContext) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { id } = await context.params;
  const supabase = getServerSupabase();

  // Fetch book first so we can clean up associated storage media cleanly
  const { data: book, error: fetchError } = await supabase
    .from("books_queue")
    .select("id, cover_image_url, audio_url, subtitle_url, video_url")
    .eq("id", id)
    .single();

  if (fetchError || !book) {
    return NextResponse.json({ error: "Book not found" }, { status: 404 });
  }

  // Best-effort Supabase Storage cleanup (never blocks DB deletion)
  try {
    const pathsToRemove = new Set<string>([
      `audio/${id}.wav`,
      `subtitles/${id}.ass`,
      `videos/${id}.mp4`,
    ]);

    for (const url of [
      book.cover_image_url,
      book.audio_url,
      book.subtitle_url,
      book.video_url,
    ]) {
      const extracted = extractAgentMediaPath(url);
      if (extracted) {
        pathsToRemove.add(extracted);
      }
    }

    await supabase.storage
      .from("agent-media")
      .remove(Array.from(pathsToRemove));
  } catch (storageErr) {
    console.warn(`[DELETE /api/books/${id}] Storage cleanup notice:`, storageErr);
  }

  // Explicitly remove pipeline logs before deleting book row (alongside ON DELETE CASCADE)
  const { error: logsDelErr } = await supabase
    .from("pipeline_logs")
    .delete()
    .eq("book_id", id);
  if (logsDelErr) {
    console.warn(`[DELETE /api/books/${id}] pipeline_logs delete notice:`, logsDelErr.message);
  }

  const { error } = await supabase
    .from("books_queue")
    .delete()
    .eq("id", id);

  if (error) {
    return NextResponse.json({ error: error.message }, { status: 500 });
  }

  return NextResponse.json({ message: "Book deleted", id });
}
