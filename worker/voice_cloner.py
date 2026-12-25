"""
Stage 4: Expressive Narration & Voice Replication Engine
Primary: Gemini 3.8 Flash TTS (gemini-3.8-flash-tts) with Voice Replication (v1beta Interactions API)
Fallbacks: External API -> Local XTTS-v2 -> Studio Edge-TTS (mr-IN-ManoharNeural)
Concatenates narrative batches with natural breath pauses + micro-fades, normalizes to -14 LUFS,
and uploads to Supabase Storage.
"""

import os
import io
import re
import sys
import time
import json
import base64
import asyncio
import tempfile
import subprocess
import requests
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pydub import AudioSegment
import edge_tts

from utils import (
    parse_args, get_book, get_settings, update_book,
    log_pipeline, upload_to_storage, download_file, fail_book,
)

EDGE_PAUSE_MS = 300         # Pause between short Edge-TTS chunks
GEMINI_BATCH_PAUSE_MS = 450 # Natural breath pause between Gemini TTS narrative batches
CROSSFADE_EDGE_MS = 25      # Subtle fade-in/out to prevent clicks at batch boundaries
TARGET_LUFS = -14           # YouTube loudness standard
MAX_EDGE_CHUNK_CHARS = 200
GEMINI_BATCH_TARGET_CHARS = 1500
GEMINI_BATCH_HARD_MAX_CHARS = 1800
DEFAULT_MARATHI_VOICE = "mr-IN-ManoharNeural"
DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"


def clean_spoken_text(text: str) -> str:
    """Remove stray vocal tags, bracketed directions, or markdown from spoken Marathi text."""
    text = re.sub(r'\*{1,3}', '', text or '')
    text = re.sub(r'#{1,6}\s?', '', text)
    text = re.sub(r'\[(?:pause|music|intro|outro|sigh|laugh|beat|warmly|softly)\]', '', text, flags=re.IGNORECASE)
    text = re.sub(r'<[^>\n]{1,40}>', '', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def build_narrative_blocks_from_script(script: str) -> list[dict]:
    """
    When narration_segments is absent (e.g. older books or manually edited scripts),
    group script_marathi into 3-5 logical multi-paragraph narrative blocks (not tiny sentences)
    so Gemini TTS preserves human cadence and natural breathing.
    """
    cleaned = clean_spoken_text(script)
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n+', cleaned) if p.strip()]

    if not paragraphs:
        paragraphs = [cleaned] if cleaned else []

    # Merge paragraphs into ~1,200-1,600 char blocks (aiming for 3-5 blocks)
    blocks: list[str] = []
    current = ""
    for para in paragraphs:
        if current and len(current) + len(para) + 2 > 1400:
            blocks.append(current.strip())
            current = para
        else:
            current = f"{current}\n\n{para}".strip() if current else para
    if current:
        blocks.append(current.strip())

    # If still only 1 huge block with no blank lines, split gently at sentence boundaries ~1200 chars
    if len(blocks) == 1 and len(blocks[0]) > 1800:
        sentences = [s.strip() for s in re.split(r'(?<=[।\.!\?])\s+', blocks[0]) if s.strip()]
        blocks = []
        cur = ""
        for sent in sentences:
            if cur and len(cur) + len(sent) + 1 > 1300:
                blocks.append(cur.strip())
                cur = sent
            else:
                cur = f"{cur} {sent}".strip() if cur else sent
        if cur:
            blocks.append(cur.strip())

    result = []
    total = len(blocks)
    for idx, block_text in enumerate(blocks):
        if idx == 0:
            section = "hook"
            style = "Warm, curious, conversational Marathi storyteller; slightly leaning in to grab attention with natural pitch variation"
        elif idx == total - 1 and total > 1:
            section = "closing"
            style = "Heartfelt, inspiring, measured slower pace with emotional weight and sincere warmth"
        else:
            section = f"story_part_{idx}"
            style = "Engaging, expressive storytelling pace; warm conversational tone with slight emphasis on key words and natural pauses between ideas"
        result.append({
            "section": section,
            "style": style,
            "text_marathi": block_text,
        })
    return result


def normalize_segments(raw_segments: list | None, script: str) -> list[dict]:
    """Validate and clean narration_segments or fall back to paragraph narrative blocks."""
    if raw_segments and isinstance(raw_segments, list):
        cleaned = []
        for idx, seg in enumerate(raw_segments):
            if not isinstance(seg, dict):
                continue
            text = clean_spoken_text(str(seg.get("text_marathi", "")))
            if not text:
                continue
            style = str(seg.get("style", "")).strip() or (
                "Warm, expressive, natural Marathi storyteller speaking to a close friend"
            )
            section = str(seg.get("section", f"part_{idx+1}")).strip()
            cleaned.append({
                "section": section,
                "style": style,
                "text_marathi": text,
            })
        if cleaned:
            return cleaned

    return build_narrative_blocks_from_script(script)


def group_segments_into_batches(segments: list[dict]) -> list[list[dict]]:
    """
    Group emotional narration segments into coherent batches of ~1,200-1,800 chars
    per Gemini Interactions API call so each video needs only 2-4 seamless calls.
    """
    expanded: list[dict] = []
    for seg in segments:
        txt = seg["text_marathi"]
        if len(txt) <= GEMINI_BATCH_HARD_MAX_CHARS:
            expanded.append(seg)
        else:
            # Sub-split unusually long single segment cleanly at sentence boundary
            sentences = [s.strip() for s in re.split(r'(?<=[।\.!\?])\s+', txt) if s.strip()]
            cur = ""
            part_i = 1
            for sent in sentences:
                if cur and len(cur) + len(sent) + 1 > GEMINI_BATCH_TARGET_CHARS:
                    expanded.append({
                        "section": f"{seg['section']}_{part_i}",
                        "style": seg["style"],
                        "text_marathi": cur.strip(),
                    })
                    part_i += 1
                    cur = sent
                else:
                    cur = f"{cur} {sent}".strip() if cur else sent
            if cur:
                expanded.append({
                    "section": f"{seg['section']}_{part_i}",
                    "style": seg["style"],
                    "text_marathi": cur.strip(),
                })

    batches: list[list[dict]] = []
    current_batch: list[dict] = []
    current_chars = 0

    for seg in expanded:
        seg_len = len(seg["text_marathi"])
        if current_batch and (current_chars + seg_len > GEMINI_BATCH_HARD_MAX_CHARS or current_chars >= GEMINI_BATCH_TARGET_CHARS):
            batches.append(current_batch)
            current_batch = [seg]
            current_chars = seg_len
        else:
            current_batch.append(seg)
            current_chars += seg_len

    if current_batch:
        batches.append(current_batch)

    return batches


def extract_audio_bytes_from_interaction(interaction) -> bytes:
    """
    Extract raw audio bytes from Gemini interaction.output_audio,
    with fallback inspection of steps[].content[].data.
    """
    raw_data = None

    output_audio = getattr(interaction, "output_audio", None)
    if output_audio is not None:
        raw_data = getattr(output_audio, "data", None)
    elif isinstance(interaction, dict) and isinstance(interaction.get("output_audio"), dict):
        raw_data = interaction["output_audio"].get("data")

    # Fallback: scan steps[].content[]
    if raw_data is None:
        steps = getattr(interaction, "steps", None)
        if steps is None and isinstance(interaction, dict):
            steps = interaction.get("steps")
        if steps:
            for step in reversed(steps):
                content_list = getattr(step, "content", None)
                if content_list is None and isinstance(step, dict):
                    content_list = step.get("content")
                if not content_list:
                    continue
                for item in reversed(content_list):
                    item_type = getattr(item, "type", None) or (item.get("type") if isinstance(item, dict) else None)
                    if item_type == "audio":
                        raw_data = getattr(item, "data", None) or (item.get("data") if isinstance(item, dict) else None)
                        if raw_data is not None:
                            break
                if raw_data is not None:
                    break

    if raw_data is None:
        raise ValueError("Gemini interaction returned no audio output")

    if isinstance(raw_data, bytes):
        if raw_data[:4] == b"RIFF":
            return raw_data
        # Check if SDK returned base64 bytes
        try:
            decoded = base64.b64decode(raw_data, validate=True)
            if decoded[:4] == b"RIFF" or len(decoded) > 100:
                return decoded
        except Exception:
            pass
        return raw_data

    if isinstance(raw_data, str):
        return base64.b64decode(raw_data)

    raise ValueError(f"Unsupported audio payload type: {type(raw_data)}")


def synthesize_gemini_tts_batches(
    book_id: str,
    segments: list[dict],
    gemini_voice_id: str,
    gemini_tts_model: str,
) -> AudioSegment:
    """
    Synthesize narrative segment batches using Gemini 3.8 Flash TTS (v1beta Interactions API)
    with per-segment speech_metadata acting direction and smooth stitching.
    """
    from google import genai

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set in environment")

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    batches = group_segments_into_batches(segments)

    log_pipeline(
        book_id, "voice",
        f"Synthesizing {len(segments)} expressive segments in {len(batches)} Gemini TTS batch(es) "
        f"using {gemini_tts_model} ({gemini_voice_id})"
    )

    batch_audio_segments: list[AudioSegment] = []

    for b_idx, batch_segments in enumerate(batches):
        section_names = ", ".join(s["section"] for s in batch_segments)
        char_count = sum(len(s["text_marathi"]) for s in batch_segments)
        log_pipeline(
            book_id, "voice",
            f"Gemini TTS batch {b_idx + 1}/{len(batches)} [{section_names}] ({char_count} chars)"
        )

        last_err = None
        wav_bytes = None
        for attempt in range(1, 4):
            try:
                interaction = client.interactions.create(
                    model=gemini_tts_model,
                    input=[{
                        "type": "user_input",
                        "content": [
                            {
                                "type": "text",
                                "text": seg["text_marathi"],
                                "annotations": [{
                                    "type": "speech_metadata",
                                    "style": seg["style"],
                                }],
                            }
                            for seg in batch_segments
                        ],
                    }],
                    response_format={"type": "audio"},
                    generation_config={
                        "speech_config": [
                            {"voice": gemini_voice_id},
                        ]
                    },
                )
                wav_bytes = extract_audio_bytes_from_interaction(interaction)
                break
            except Exception as e:
                last_err = e
                msg_low = str(e).lower()
                non_transient = any(tok in msg_low for tok in ("404", "not found", "401", "403", "invalid", "permission", "api key"))
                if non_transient:
                    print(f"⚠ Gemini TTS batch {b_idx+1} non-retryable error ({e}); failing over immediately.")
                    break
                if attempt < 3:
                    wait_s = attempt * 4
                    print(f"⚠ Gemini TTS batch {b_idx+1} attempt {attempt} failed ({e}); retrying in {wait_s}s...")
                    time.sleep(wait_s)

        if wav_bytes is None:
            raise RuntimeError(f"Gemini TTS batch {b_idx + 1} failed: {last_err}")

        # Decode WAV (or fallback 24kHz PCM) cleanly and apply 25ms micro-fades
        if wav_bytes[:4] == b"RIFF":
            seg_audio = AudioSegment.from_file(io.BytesIO(wav_bytes), format="wav")
        else:
            try:
                seg_audio = AudioSegment.from_file(io.BytesIO(wav_bytes))
            except Exception:
                seg_audio = AudioSegment(
                    data=wav_bytes,
                    sample_width=2,
                    frame_rate=24000,
                    channels=1,
                )

        if len(seg_audio) > CROSSFADE_EDGE_MS * 3:
            seg_audio = seg_audio.fade_in(CROSSFADE_EDGE_MS).fade_out(CROSSFADE_EDGE_MS)

        batch_audio_segments.append(seg_audio)

    if not batch_audio_segments:
        raise RuntimeError("No audio returned from Gemini TTS")

    breath_pause = AudioSegment.silent(duration=GEMINI_BATCH_PAUSE_MS)
    combined = batch_audio_segments[0]
    for seg_audio in batch_audio_segments[1:]:
        combined += breath_pause + seg_audio

    return combined


# ─── Fallback Engines ────────────────────────────────────────────────────────

def split_script_to_chunks(script: str) -> list[str]:
    """Split Marathi script into sentence chunks for Edge-TTS fallback, max ~200 chars each."""
    sentences = re.split(r'[।\.!\?]\s*|\n\n+', clean_spoken_text(script))
    sentences = [s.strip() for s in sentences if s.strip()]

    chunks = []
    current = ""
    for sentence in sentences:
        if len(current) + len(sentence) + 1 > MAX_EDGE_CHUNK_CHARS and current:
            chunks.append(current.strip())
            current = sentence
        else:
            current = f"{current} {sentence}".strip() if current else sentence

    if current:
        chunks.append(current.strip())

    return chunks


async def _synthesize_edge_tts_async(text: str, voice: str = DEFAULT_MARATHI_VOICE) -> bytes:
    """Synthesize text using edge-tts asynchronously."""
    communicate = edge_tts.Communicate(text, voice)
    audio_stream = io.BytesIO()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio_stream.write(chunk["data"])
    audio_stream.seek(0)
    return audio_stream.read()


def synthesize_edge_tts(text: str, voice: str = DEFAULT_MARATHI_VOICE) -> bytes:
    """Synchronous wrapper for edge-tts synthesis."""
    return asyncio.run(_synthesize_edge_tts_async(text, voice))


def synthesize_edge_tts_full(book_id: str, script: str) -> AudioSegment:
    """Synthesize full script via Edge-TTS fallback."""
    chunks = split_script_to_chunks(script)
    log_pipeline(book_id, "voice", f"Edge-TTS fallback: splitting script into {len(chunks)} chunks")

    audio_segments = []
    pause = AudioSegment.silent(duration=EDGE_PAUSE_MS)
    for i, chunk in enumerate(chunks):
        if i % 5 == 0 or i == len(chunks) - 1:
            log_pipeline(book_id, "voice", f"Edge-TTS chunk {i + 1}/{len(chunks)}")
        mp3_bytes = None
        last_chunk_err = None
        for attempt in range(1, 4):
            try:
                mp3_bytes = synthesize_edge_tts(chunk, DEFAULT_MARATHI_VOICE)
                if mp3_bytes and len(mp3_bytes) > 100:
                    break
                raise ValueError("Edge-TTS returned empty audio chunk")
            except Exception as chunk_err:
                last_chunk_err = chunk_err
                if attempt < 3:
                    wait_s = attempt * 2
                    print(f"⚠ Edge-TTS chunk {i + 1}/{len(chunks)} attempt {attempt} failed ({chunk_err}); retrying in {wait_s}s...", flush=True)
                    time.sleep(wait_s)
        if not mp3_bytes:
            raise RuntimeError(f"Edge-TTS chunk {i + 1}/{len(chunks)} failed after 3 attempts: {last_chunk_err}")
        seg = AudioSegment.from_file(io.BytesIO(mp3_bytes))
        audio_segments.append(seg)
        if i < len(chunks) - 1:
            audio_segments.append(pause)

    if not audio_segments:
        raise ValueError("No audio segments generated by Edge-TTS fallback")

    combined = audio_segments[0]
    for seg in audio_segments[1:]:
        combined += seg
    return combined


def synthesize_external_api(text: str, language: str, speaker_wav_url: str,
                            chunk_index: int, api_url: str, api_key: str | None) -> bytes:
    """Call external voice cloning API."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "text": text,
        "language": language,
        "speaker_wav_url": speaker_wav_url,
        "chunk_index": chunk_index,
    }

    resp = requests.post(api_url, json=payload, headers=headers, timeout=120)
    resp.raise_for_status()
    return resp.content


def normalize_loudness(input_path: str, output_path: str, target_lufs: float = -14):
    """Normalize audio loudness using FFmpeg loudnorm filter (two-pass) at 44.1kHz."""
    result = subprocess.run([
        "ffmpeg", "-y", "-i", input_path, "-af",
        f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json",
        "-f", "null", "-"
    ], capture_output=True, text=True)

    stderr = result.stderr
    try:
        json_start = stderr.rfind('{')
        json_end = stderr.rfind('}') + 1
        measured = json.loads(stderr[json_start:json_end])
    except (json.JSONDecodeError, ValueError):
        subprocess.run([
            "ffmpeg", "-y", "-i", input_path, "-af",
            f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11",
            "-ar", "44100",
            output_path
        ], check=True, capture_output=True)
        return

    af = (
        f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:"
        f"measured_I={measured.get('input_i', -24)}:"
        f"measured_TP={measured.get('input_tp', -1)}:"
        f"measured_LRA={measured.get('input_lra', 7)}:"
        f"measured_thresh={measured.get('input_thresh', -34)}:"
        f"offset={measured.get('target_offset', 0)}:"
        f"linear=true:print_format=summary"
    )
    subprocess.run([
        "ffmpeg", "-y", "-i", input_path, "-af", af, "-ar", "44100", output_path
    ], check=True, capture_output=True)


def main():
    args = parse_args()
    book_id = args.book_id

    try:
        book = get_book(book_id)
        settings = get_settings()

        update_book(book_id, {"status": "voicing"})
        log_pipeline(book_id, "voice", "Starting expressive voice generation stage")

        script = book.get("script_marathi")
        raw_segments = book.get("narration_segments")
        if not script and not raw_segments:
            raise ValueError("No Marathi script or narration_segments found for this book")

        segments = normalize_segments(raw_segments, script or "")
        if not script:
            script = "\n\n".join(s["text_marathi"] for s in segments)

        clone_mode = settings.get("voice_clone_mode") or "gemini_voice_replication"
        gemini_voice_id = (settings.get("gemini_voice_id") or "").strip()
        gemini_tts_model = (settings.get("gemini_tts_model") or DEFAULT_GEMINI_TTS_MODEL).strip()
        voice_sample_url = settings.get("voice_sample_url")

        temp_dir = Path(tempfile.gettempdir())
        combined: AudioSegment | None = None
        engine_used = ""

        # ── Engine 1: Gemini 3.8 Flash TTS with Voice Replication (Primary) ──
        if clone_mode == "gemini_voice_replication":
            if not gemini_voice_id:
                log_pipeline(
                    book_id, "voice",
                    "gemini_voice_id is not configured in Studio Settings — falling back to Edge-TTS (mr-IN-ManoharNeural)",
                    level="warning"
                )
            elif not os.environ.get("GEMINI_API_KEY"):
                log_pipeline(
                    book_id, "voice",
                    "GEMINI_API_KEY missing in worker environment — falling back to Edge-TTS (mr-IN-ManoharNeural)",
                    level="warning"
                )
            else:
                try:
                    combined = synthesize_gemini_tts_batches(
                        book_id=book_id,
                        segments=segments,
                        gemini_voice_id=gemini_voice_id,
                        gemini_tts_model=gemini_tts_model,
                    )
                    engine_used = f"Gemini TTS ({gemini_tts_model}, voice={gemini_voice_id})"
                except Exception as gem_err:
                    log_pipeline(
                        book_id, "voice",
                        f"Gemini 3.8 TTS failed after retries ({gem_err}) — falling back to Edge-TTS ({DEFAULT_MARATHI_VOICE})",
                        level="warning"
                    )

        # ── Engine 2: External Voice Clone API ──
        elif clone_mode == "external_api":
            api_url = settings.get("voice_clone_api_url")
            api_key = settings.get("voice_clone_api_key")
            if api_url and voice_sample_url:
                try:
                    chunks = split_script_to_chunks(script)
                    segs = []
                    pause = AudioSegment.silent(duration=EDGE_PAUSE_MS)
                    for i, chunk in enumerate(chunks):
                        wav_bytes = synthesize_external_api(chunk, "mr", voice_sample_url, i, api_url, api_key)
                        segs.append(AudioSegment.from_file(io.BytesIO(wav_bytes)))
                        if i < len(chunks) - 1:
                            segs.append(pause)
                    combined = segs[0]
                    for s in segs[1:]:
                        combined += s
                    engine_used = f"External Voice Server ({api_url})"
                except Exception as ext_err:
                    log_pipeline(
                        book_id, "voice",
                        f"External voice server failed ({ext_err}) — falling back to Edge-TTS ({DEFAULT_MARATHI_VOICE})",
                        level="warning"
                    )
            else:
                log_pipeline(
                    book_id, "voice",
                    "External API URL or voice sample missing — falling back to Edge-TTS (mr-IN-ManoharNeural)",
                    level="warning"
                )

        # ── Engine 3 / Guaranteed Fallback: Edge-TTS ──
        if combined is None:
            if clone_mode == "github_action_local":
                log_pipeline(
                    book_id, "voice",
                    f"Using Studio Neural Runner fallback engine: Edge-TTS ({DEFAULT_MARATHI_VOICE})",
                    level="warning"
                )
            combined = synthesize_edge_tts_full(book_id, script)
            engine_used = f"Edge-TTS Fallback ({DEFAULT_MARATHI_VOICE})"

        raw_path = str(temp_dir / f"narration_raw_{book_id}.wav")
        combined.export(raw_path, format="wav")
        duration_s = len(combined) / 1000.0
        log_pipeline(book_id, "voice", f"Audio combined via {engine_used}: {duration_s:.1f}s duration")

        normalized_path = str(temp_dir / f"narration_{book_id}.wav")
        normalize_loudness(raw_path, normalized_path, TARGET_LUFS)
        log_pipeline(book_id, "voice", f"Audio loudness normalized to {TARGET_LUFS} LUFS (44.1kHz)")

        audio_url = upload_to_storage(
            "agent-media", f"audio/{book_id}.wav",
            normalized_path, "audio/wav"
        )
        update_book(book_id, {"audio_url": audio_url})
        log_pipeline(book_id, "voice", f"Voice generation complete ({engine_used}): {audio_url}")

    except Exception as e:
        fail_book(book_id, "voice", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
