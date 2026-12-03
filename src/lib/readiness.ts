import type { AgentSettings, SystemReadiness } from "./types";

export type ReadinessCheckResult = SystemReadiness;

export function checkSystemReadiness(settings: AgentSettings | null): ReadinessCheckResult {
  const missing: string[] = [];

  const gemini = Boolean(process.env.GEMINI_API_KEY && process.env.GEMINI_API_KEY.trim());
  if (!gemini) {
    missing.push("GEMINI_API_KEY environment variable is not configured");
  }

  const github = Boolean(
    (process.env.GITHUB_TOKEN && process.env.GITHUB_TOKEN.trim()) ||
    (process.env.GH_TOKEN && process.env.GH_TOKEN.trim())
  );
  if (!github) {
    missing.push("GITHUB_TOKEN environment variable is not configured");
  }

  const geminiVoiceConfigured = Boolean(
    settings?.gemini_voice_id && settings.gemini_voice_id.trim()
  );
  const voiceSampleUploaded = Boolean(
    settings?.voice_sample_url && settings.voice_sample_url.trim()
  );
  const voiceSample = Boolean(
    geminiVoiceConfigured ||
    voiceSampleUploaded ||
    settings?.voice_clone_mode === "github_action_local"
  );

  let voiceApi = true;
  if (settings?.voice_clone_mode === "external_api") {
    voiceApi = Boolean(settings.voice_clone_api_url && settings.voice_clone_api_url.trim());
  }

  const youtube = Boolean(settings?.youtube_refresh_token && settings.youtube_refresh_token.trim());
  if (!youtube) {
    missing.push("YouTube channel is not connected in Settings (Click 'Connect YouTube Channel' in Settings)");
  }

  const cronEnabled = Boolean(settings?.is_daily_automation_enabled);

  return {
    isReady: missing.length === 0,
    missing,
    missingRequirements: missing,
    details: {
      gemini,
      github,
      voiceSample,
      geminiVoice: geminiVoiceConfigured,
      voiceApi,
      youtube,
      cronEnabled,
    },
    checks: {
      geminiKey: gemini,
      githubConfig: github,
      voiceSample,
      geminiVoiceConfigured,
      youtubeConnected: youtube,
      externalVoiceApi: voiceApi,
      cronEnabled,
    },
  };
}
