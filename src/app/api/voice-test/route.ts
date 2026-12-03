import { NextResponse } from "next/server";
import { GoogleGenAI } from "@google/genai";
import { getServerSupabase } from "@/lib/supabase";
import { verifyAdmin } from "@/lib/auth";

export const maxDuration = 60;

const DEFAULT_MARATHI_TEST_TEXT =
  "खरं सांगायचं तर... आपले विचारच आपलं संपूर्ण आयुष्य घडवतात! आता नीट विचार करा, आज तुम्ही तुमच्या मनाच्या बागेत कोणतं बीज पेरत आहात?";

const DEFAULT_EXPRESSIVE_STYLE =
  "Warm, curious, conversational Marathi storyteller talking directly to a close friend, with natural pacing pauses and sincere emotional warmth";

function extractAudioBase64FromInteraction(interaction: unknown): string | null {
  if (!interaction || typeof interaction !== "object") return null;
  const obj = interaction as Record<string, unknown>;

  const outputAudio = obj.output_audio as Record<string, unknown> | undefined;
  if (outputAudio && typeof outputAudio.data === "string" && outputAudio.data.length > 0) {
    return outputAudio.data;
  }

  // Fallback: inspect steps[].content[]
  if (Array.isArray(obj.steps)) {
    for (let i = obj.steps.length - 1; i >= 0; i--) {
      const step = obj.steps[i] as Record<string, unknown> | undefined;
      if (step && Array.isArray(step.content)) {
        for (let j = step.content.length - 1; j >= 0; j--) {
          const item = step.content[j] as Record<string, unknown> | undefined;
          if (item && item.type === "audio" && typeof item.data === "string") {
            return item.data;
          }
        }
      }
    }
  }

  return null;
}

export async function POST(request: Request) {
  if (!verifyAdmin(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const supabase = getServerSupabase();

  try {
    const { data: settings, error: settingsErr } = await supabase
      .from("agent_settings")
      .select("*")
      .eq("id", 1)
      .single();

    if (settingsErr || !settings) {
      return NextResponse.json(
        { error: "Failed to load settings" },
        { status: 500 }
      );
    }

    let reqBody: {
      text?: string;
      style?: string;
      voice_id?: string;
      model?: string;
    } = {};
    try {
      reqBody = await request.json();
    } catch {
      // Empty body allowed
    }

    const testText = (reqBody.text || DEFAULT_MARATHI_TEST_TEXT).trim();
    const testStyle = (reqBody.style || DEFAULT_EXPRESSIVE_STYLE).trim();
    const mode = settings.voice_clone_mode || "gemini_voice_replication";

    // Primary: Gemini 3.8 Flash TTS with Voice Replication
    if (
      mode === "gemini_voice_replication" ||
      (reqBody.voice_id && reqBody.voice_id.trim())
    ) {
      const apiKey = process.env.GEMINI_API_KEY;
      if (!apiKey) {
        return NextResponse.json(
          { error: "GEMINI_API_KEY environment variable is not configured" },
          { status: 400 }
        );
      }

      const voiceId = (reqBody.voice_id || settings.gemini_voice_id || "").trim();
      if (!voiceId) {
        return NextResponse.json(
          {
            error:
              "Gemini Voice ID (voice_...) is not configured yet. Paste a Voice ID from Google AI Studio or register your voice first.",
          },
          { status: 400 }
        );
      }

      const ttsModel =
        reqBody.model || settings.gemini_tts_model || "gemini-3.8-flash-tts";

      const ai = new GoogleGenAI({
        apiKey,
        httpOptions: { apiVersion: "v1beta" },
      });

      const interaction = await ai.interactions.create({
        model: ttsModel,
        input: [
          {
            type: "user_input",
            content: [
              {
                type: "text",
                text: testText,
                annotations: [
                  {
                    type: "speech_metadata",
                    style: testStyle,
                  },
                ],
              },
            ],
          },
        ],
        response_format: { type: "audio" },
        generation_config: {
          speech_config: [{ voice: voiceId }],
        },
      });

      const b64Audio = extractAudioBase64FromInteraction(interaction);
      if (!b64Audio) {
        return NextResponse.json(
          { error: "Gemini TTS returned no audio output" },
          { status: 502 }
        );
      }

      const audioBuffer = Buffer.from(b64Audio, "base64");
      return new NextResponse(audioBuffer, {
        status: 200,
        headers: {
          "Content-Type": "audio/wav",
          "Content-Disposition": 'inline; filename="gemini-voice-test.wav"',
        },
      });
    }

    // Legacy External API test
    const voiceEndpoint = settings.voice_clone_api_url;
    if (!voiceEndpoint) {
      return NextResponse.json(
        {
          error:
            mode === "github_action_local"
              ? "GitHub Action fallback mode uses Edge-TTS on the worker runner. Switch to Gemini 3.8 Voice Replication or External Server API to audition in the browser."
              : "External Voice cloning endpoint URL is not configured in settings",
        },
        { status: 400 }
      );
    }

    const voiceResponse = await fetch(voiceEndpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: testText,
        voice_sample_url: settings.voice_sample_url,
      }),
    });

    if (!voiceResponse.ok) {
      const errText = await voiceResponse.text();
      return NextResponse.json(
        {
          error: "Voice cloning API error",
          status: voiceResponse.status,
          details: errText,
        },
        { status: 502 }
      );
    }

    const audioBuffer = await voiceResponse.arrayBuffer();
    const contentType =
      voiceResponse.headers.get("content-type") || "audio/mpeg";

    return new NextResponse(audioBuffer, {
      status: 200,
      headers: {
        "Content-Type": contentType,
        "Content-Disposition": 'inline; filename="voice-test.mp3"',
      },
    });
  } catch (err) {
    console.error("Voice test error:", err);
    return NextResponse.json(
      { error: err instanceof Error ? err.message : "Internal server error" },
      { status: 500 }
    );
  }
}
