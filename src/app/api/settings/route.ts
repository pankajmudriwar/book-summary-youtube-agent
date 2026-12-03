import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";
import { checkSystemReadiness } from "@/lib/readiness";

const ALLOWED_SETTINGS_FIELDS = [
  "is_daily_automation_enabled",
  "voice_sample_url",
  "consent_sample_url",
  "voice_clone_mode",
  "gemini_voice_id",
  "gemini_tts_model",
  "voice_clone_api_url",
  "voice_clone_api_key",
  "video_format",
  "youtube_privacy_status",
  "youtube_channel_name",
  "youtube_refresh_token",
] as const;

export async function GET(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const supabase = getServerSupabase();
  const { data, error } = await supabase
    .from("agent_settings")
    .select("*")
    .eq("id", 1)
    .single();

  if (error) {
    return NextResponse.json({ error: error.message }, { status: 500 });
  }

  const readiness = checkSystemReadiness(data);
  return NextResponse.json({ ...data, readiness });
}

export async function PATCH(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  try {
    const body = await request.json();

    const updatePayload: Record<string, unknown> = {
      updated_at: new Date().toISOString(),
    };
    for (const key of ALLOWED_SETTINGS_FIELDS) {
      if (key in body) {
        updatePayload[key] = body[key];
      }
    }

    const supabase = getServerSupabase();
    const { data, error } = await supabase
      .from("agent_settings")
      .update(updatePayload)
      .eq("id", 1)
      .select()
      .single();

    if (error) {
      const needsMigration =
        error.message?.includes("gemini_voice_id") ||
        error.message?.includes("consent_sample_url") ||
        error.message?.includes("gemini_tts_model") ||
        error.message?.includes("voice_clone_mode_check");
      return NextResponse.json(
        {
          error: needsMigration
            ? `${error.message} — Please execute supabase/migrations/002_gemini_voice_and_segments.sql in Supabase SQL Editor.`
            : error.message,
        },
        { status: 500 }
      );
    }

    const readiness = checkSystemReadiness(data);
    return NextResponse.json({ ...data, readiness });
  } catch {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }
}
