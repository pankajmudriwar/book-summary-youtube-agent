-- ============================================================
-- Migration 002: Gemini 3.8 Flash TTS + Voice Replication
--                & Emotional Narration Segments
-- ============================================================

-- 1. Add structured emotional narration segments to books_queue
ALTER TABLE books_queue
  ADD COLUMN IF NOT EXISTS narration_segments jsonb NULL;

-- 2. Upgrade agent_settings for Gemini 3.8 Voice Replication
ALTER TABLE agent_settings
  DROP CONSTRAINT IF EXISTS agent_settings_voice_clone_mode_check;

ALTER TABLE agent_settings
  ALTER COLUMN voice_clone_mode SET DEFAULT 'gemini_voice_replication';

ALTER TABLE agent_settings
  ADD CONSTRAINT agent_settings_voice_clone_mode_check
  CHECK (voice_clone_mode IN ('gemini_voice_replication', 'external_api', 'github_action_local'));

ALTER TABLE agent_settings
  ADD COLUMN IF NOT EXISTS gemini_voice_id text NULL,
  ADD COLUMN IF NOT EXISTS consent_sample_url text NULL,
  ADD COLUMN IF NOT EXISTS gemini_tts_model text NOT NULL DEFAULT 'gemini-3.8-flash-tts';

-- 3. Default existing settings row to Gemini 3.8 Voice Replication
UPDATE agent_settings
SET voice_clone_mode = 'gemini_voice_replication',
    gemini_tts_model = COALESCE(gemini_tts_model, 'gemini-3.8-flash-tts')
WHERE id = 1;
