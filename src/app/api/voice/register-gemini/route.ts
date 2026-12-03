import { NextResponse } from "next/server";
import { GoogleGenAI } from "@google/genai";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";

export const maxDuration = 60;

function inferAudioMimeType(url: string, headerType: string | null, bytes: Buffer): string {
  // Check WAV RIFF magic header
  if (bytes.length >= 12 && bytes.subarray(0, 4).toString("ascii") === "RIFF" && bytes.subarray(8, 12).toString("ascii") === "WAVE") {
    return "audio/wav";
  }
  const cleanHeader = (headerType || "").split(";")[0].trim().toLowerCase();
  if (cleanHeader.startsWith("audio/")) {
    return cleanHeader === "audio/x-wav" ? "audio/wav" : cleanHeader;
  }
  const lowerUrl = url.toLowerCase();
  if (lowerUrl.endsWith(".mp3")) return "audio/mpeg";
  if (lowerUrl.endsWith(".ogg")) return "audio/ogg";
  if (lowerUrl.endsWith(".flac")) return "audio/flac";
  return "audio/wav";
}

async function fetchAudioAsBase64(url: string, label: string) {
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`Failed to fetch ${label} audio from URL (HTTP ${res.status})`);
  }
  const arrayBuf = await res.arrayBuffer();
  const buf = Buffer.from(arrayBuf);
  if (buf.length < 512) {
    throw new Error(`${label} audio file appears empty or corrupted (${buf.length} bytes)`);
  }
  const mimeType = inferAudioMimeType(url, res.headers.get("content-type"), buf);
  return {
    mimeType,
    data: buf.toString("base64"),
  };
}

export async function POST(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey) {
    return NextResponse.json(
      { error: "GEMINI_API_KEY environment variable is not configured" },
      { status: 400 }
    );
  }

  try {
    const supabase = getServerSupabase();
    const { data: settings, error: settingsErr } = await supabase
      .from("agent_settings")
      .select("*")
      .eq("id", 1)
      .single();

    if (settingsErr || !settings) {
      return NextResponse.json(
        { error: "Failed to load agent settings" },
        { status: 500 }
      );
    }

    let body: {
      source_audio_url?: string;
      consent_audio_url?: string;
      display_name?: string;
      model?: string;
    } = {};
    try {
      body = await request.json();
    } catch {
      // Optional body
    }

    const sourceUrl = (body.source_audio_url || settings.voice_sample_url || "").trim();
    const consentUrl = (body.consent_audio_url || settings.consent_sample_url || "").trim();
    const ttsModel =
      body.model || settings.gemini_tts_model || "gemini-3.8-flash-tts";
    const displayName = (body.display_name || "Marathi Studio Voice").trim();

    if (!sourceUrl) {
      return NextResponse.json(
        {
          error:
            "Reference voice sample URL is missing. Upload a clean 10–30s WAV recording first.",
        },
        { status: 400 }
      );
    }

    if (!consentUrl) {
      return NextResponse.json(
        {
          error:
            "Consent voice recording is missing. Record and upload yourself reading the mandatory consent phrase in the same mic & room.",
        },
        { status: 400 }
      );
    }

    const [sourceAudio, consentAudio] = await Promise.all([
      fetchAudioAsBase64(sourceUrl, "reference"),
      fetchAudioAsBase64(consentUrl, "consent"),
    ]);

    const ai = new GoogleGenAI({
      apiKey,
      httpOptions: { apiVersion: "v1beta" },
    });

    const replicatedVoice = await ai.voices.create({
      store: true,
      voice: {
        model: ttsModel,
        type: "replicated",
        display_name: displayName,
        replicated: {
          source_audio: {
            mime_type: sourceAudio.mimeType,
            data: sourceAudio.data,
          },
          consent_audio: {
            mime_type: consentAudio.mimeType,
            data: consentAudio.data,
          },
        },
      },
    });

    const voiceId = replicatedVoice?.id;
    if (!voiceId) {
      return NextResponse.json(
        {
          error: "Gemini Voices API succeeded but did not return a voice ID.",
          raw: replicatedVoice,
        },
        { status: 502 }
      );
    }

    const { error: updateErr } = await supabase
      .from("agent_settings")
      .update({
        gemini_voice_id: voiceId,
        gemini_tts_model: ttsModel,
        voice_clone_mode: "gemini_voice_replication",
        voice_sample_url: sourceUrl,
        consent_sample_url: consentUrl,
        updated_at: new Date().toISOString(),
      })
      .eq("id", 1);

    if (updateErr) {
      return NextResponse.json(
        {
          error: `Voice registered on Gemini (${voiceId}), but failed saving to Supabase: ${updateErr.message}`,
          voice_id: voiceId,
        },
        { status: 500 }
      );
    }

    return NextResponse.json({
      message: "Replicated voice registered with Gemini successfully!",
      voice_id: voiceId,
      voice: replicatedVoice,
    });
  } catch (err: unknown) {
    console.error("Gemini voice registration error:", err);
    const errMsg =
      err instanceof Error
        ? err.message
        : typeof err === "object" && err !== null
        ? JSON.stringify(err)
        : "Failed to register replicated voice with Gemini";
    return NextResponse.json(
      {
        error: `Gemini Voice Replication failed: ${errMsg}`,
      },
      { status: 400 }
    );
  }
}
