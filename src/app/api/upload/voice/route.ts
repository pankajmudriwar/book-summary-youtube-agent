import { NextResponse } from "next/server";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";

export async function POST(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  try {
    const formData = await request.formData();
    const file = formData.get("file") as File | null;
    const rawField = formData.get("field") as string | null;
    const targetField =
      rawField === "consent_sample_url" ? "consent_sample_url" : "voice_sample_url";

    if (!file) {
      return NextResponse.json(
        { error: "No audio file provided" },
        { status: 400 }
      );
    }

    const supabase = getServerSupabase();

    const ext = file.name.split(".").pop() || "wav";
    const prefix = targetField === "consent_sample_url" ? "consent" : "reference";
    const fileName = `voice-samples/${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.${ext}`;

    const buffer = Buffer.from(await file.arrayBuffer());

    const { error: uploadError } = await supabase.storage
      .from("agent-media")
      .upload(fileName, buffer, {
        contentType: file.type || "audio/wav",
        upsert: true,
      });

    if (uploadError) {
      const isRls = uploadError.message?.toLowerCase().includes("row-level security");
      const errorMessage = isRls
        ? `Upload failed: row-level security policy violation. To resolve: 1) Add SUPABASE_SERVICE_ROLE_KEY to Vercel Environment Variables, or 2) Run the storage RLS policy in Supabase SQL Editor.`
        : `Upload failed: ${uploadError.message}`;
      console.error("Voice sample upload error:", uploadError);
      return NextResponse.json(
        { error: errorMessage },
        { status: 500 }
      );
    }

    const { data: urlData } = supabase.storage
      .from("agent-media")
      .getPublicUrl(fileName);

    const publicUrl = urlData.publicUrl;

    const { error: dbError } = await supabase
      .from("agent_settings")
      .update({
        [targetField]: publicUrl,
        updated_at: new Date().toISOString(),
      })
      .eq("id", 1);

    if (dbError) {
      const migrationHint = dbError.message?.includes(targetField)
        ? ` (Please run migration 002_gemini_voice_and_segments.sql in Supabase SQL Editor first)`
        : "";
      return NextResponse.json(
        { error: `Settings update failed: ${dbError.message}${migrationHint}` },
        { status: 500 }
      );
    }

    return NextResponse.json({
      message:
        targetField === "consent_sample_url"
          ? "Consent voice recording uploaded"
          : "Reference voice sample uploaded",
      field: targetField,
      url: publicUrl,
    });
  } catch (err) {
    console.error("Voice upload error:", err);
    return NextResponse.json(
      { error: "Internal server error" },
      { status: 500 }
    );
  }
}
