"""
Stage 4: Voice Cloning & Narration Engine
Downloads reference voice (if configured) or defaults to high-fidelity Edge-TTS Marathi,
splits script into chunks, synthesizes each chunk, concatenates with natural pauses,
normalizes loudness, and uploads to Supabase.
"""

import os
import io
import sys
import json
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

PAUSE_MS = 300  # Natural pause between chunks
TARGET_LUFS = -14  # YouTube loudness standard
MAX_CHUNK_CHARS = 200
DEFAULT_MARATHI_VOICE = "mr-IN-ManoharNeural"  # High quality Azure neural Marathi male voice


def split_script_to_chunks(script: str) -> list[str]:
    """Split Marathi script into sentence chunks, max ~200 chars each."""
    import re
    sentences = re.split(r'[।\.!\?]\s*|\n\n+', script)
    sentences = [s.strip() for s in sentences if s.strip()]

    chunks = []
    current = ""
    for sentence in sentences:
        if len(current) + len(sentence) + 1 > MAX_CHUNK_CHARS and current:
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


def synthesize_local(text: str, language: str, ref_audio_path: str,
                     chunk_index: int) -> bytes:
    """Run local Coqui XTTS-v2 synthesis (fallback to espeak)."""
    try:
        from TTS.api import TTS
        tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2")
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as out:
            tts.tts_to_file(
                text=text,
                language=language,
                speaker_wav=ref_audio_path,
                file_path=out.name,
            )
            with open(out.name, "rb") as f:
                return f.read()
    except Exception:
        print("⚠ Local XTTS not available, using Edge-TTS")
        return synthesize_edge_tts(text)


def normalize_loudness(input_path: str, output_path: str, target_lufs: float = -14):
    """Normalize audio loudness using FFmpeg loudnorm filter (two-pass)."""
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
        log_pipeline(book_id, "voice", "Starting voice generation stage")

        script = book.get("script_marathi")
        if not script:
            raise ValueError("No Marathi script found for this book")

        voice_sample_url = settings.get("voice_sample_url")
        clone_mode = settings.get("voice_clone_mode", "edge_tts")

        temp_dir = Path(tempfile.gettempdir())
        ref_audio_path = str(temp_dir / f"ref_voice_{book_id}.wav")

        use_edge_tts = False
        if not voice_sample_url:
            log_pipeline(
                book_id, "voice",
                f"No custom voice sample uploaded — generating studio Marathi narration using Edge-TTS ({DEFAULT_MARATHI_VOICE})"
            )
            use_edge_tts = True
        elif clone_mode == "external_api" and not settings.get("voice_clone_api_url"):
            log_pipeline(
                book_id, "voice",
                f"External voice clone API URL not set — falling back to Edge-TTS ({DEFAULT_MARATHI_VOICE})",
                level="warning"
            )
            use_edge_tts = True
        elif clone_mode == "github_action_local":
            try:
                download_file(voice_sample_url, ref_audio_path)
                log_pipeline(book_id, "voice", "Downloaded reference voice sample")
            except Exception as e:
                log_pipeline(book_id, "voice", f"Failed downloading voice sample ({e}) — falling back to Edge-TTS", level="warning")
                use_edge_tts = True

        chunks = split_script_to_chunks(script)
        log_pipeline(book_id, "voice", f"Script split into {len(chunks)} chunks for synthesis")

        audio_segments = []
        pause = AudioSegment.silent(duration=PAUSE_MS)

        for i, chunk in enumerate(chunks):
            log_pipeline(book_id, "voice", f"Synthesizing chunk {i+1}/{len(chunks)}: {chunk[:45]}...")

            audio_bytes = None
            if not use_edge_tts and voice_sample_url:
                try:
                    if clone_mode == "external_api":
                        api_url = settings.get("voice_clone_api_url")
                        api_key = settings.get("voice_clone_api_key")
                        audio_bytes = synthesize_external_api(
                            chunk, "mr", voice_sample_url, i, api_url, api_key
                        )
                    else:
                        audio_bytes = synthesize_local(chunk, "mr", ref_audio_path, i)
                except Exception as e:
                    log_pipeline(book_id, "voice", f"Custom clone failed for chunk {i+1} ({e}) — using Edge-TTS", level="warning")
                    audio_bytes = synthesize_edge_tts(chunk, DEFAULT_MARATHI_VOICE)
            else:
                audio_bytes = synthesize_edge_tts(chunk, DEFAULT_MARATHI_VOICE)

            segment = AudioSegment.from_file(io.BytesIO(audio_bytes))
            audio_segments.append(segment)
            if i < len(chunks) - 1:
                audio_segments.append(pause)

        if not audio_segments:
            raise ValueError("No audio segments were synthesized")

        combined = audio_segments[0]
        for seg in audio_segments[1:]:
            combined += seg

        raw_path = str(temp_dir / f"narration_raw_{book_id}.wav")
        combined.export(raw_path, format="wav")
        duration_s = len(combined) / 1000.0
        log_pipeline(book_id, "voice", f"Combined audio exported: {duration_s:.1f}s total duration")

        normalized_path = str(temp_dir / f"narration_{book_id}.wav")
        normalize_loudness(raw_path, normalized_path, TARGET_LUFS)
        log_pipeline(book_id, "voice", f"Audio loudness normalized to {TARGET_LUFS} LUFS")

        audio_url = upload_to_storage(
            "agent-media", f"audio/{book_id}.wav",
            normalized_path, "audio/wav"
        )
        update_book(book_id, {"audio_url": audio_url})
        log_pipeline(book_id, "voice", f"Voice generation complete: {audio_url}")

    except Exception as e:
        fail_book(book_id, "voice", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
