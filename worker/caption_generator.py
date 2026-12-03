"""
Stage 5: Live Marathi Caption Synchronization
Generates precise phrase timestamps synchronized with narration audio,
then produces an ASS subtitle file for burned-in Marathi captions.
"""

import os
import re
import sys
import json
import platform
import tempfile
import subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from utils import (
    parse_args, get_book, get_settings, update_book,
    log_pipeline, upload_to_storage, download_file, fail_book,
)

WORDS_PER_PHRASE = 5  # Group 3-6 words per caption line


def clean_caption_script(script: str) -> str:
    """
    Strip stray angle-bracket vocal tags (e.g. <breath>, <pause>) or stage directions
    while preserving natural Devanagari punctuation cleanly for caption alignment.
    """
    cleaned = re.sub(r'<[^>\n]{1,40}>', '', script or '')
    cleaned = re.sub(r'\[(?:pause|music|intro|outro|sigh|laugh|beat|warmly|softly)\]', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\*{1,3}|#{1,6}\s?', '', cleaned)
    cleaned = re.sub(r'[ \t]{2,}', ' ', cleaned)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned.strip()


def get_audio_duration(audio_path: str) -> float:
    """Get audio duration in seconds using ffprobe."""
    result = subprocess.run([
        "ffprobe", "-v", "quiet", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ], capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def generate_timestamps_with_gemini(audio_path: str, script: str) -> list[dict] | None:
    """
    Use Gemini Multimodal Audio API to generate word-level timestamps.
    Tries active models (e.g. gemini-3.5-flash-lite, gemini-2.5-flash-lite).
    """
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("⚠ GEMINI_API_KEY not set, skipping Gemini timestamping")
        return None

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)

        with open(audio_path, "rb") as f:
            audio_bytes = f.read()

        prompt = f"""You are given a Marathi narration audio and its exact script text.
Your task: produce precise timestamps for every 3-5 word phrase from the script,
synchronized with the audio.

Script text:
{script}

Output a JSON array where each element has:
- "text": the exact Devanagari phrase (3-5 words)
- "start": start time in seconds (float, 2 decimal places)
- "end": end time in seconds (float, 2 decimal places)

Rules:
- Use EXACTLY the Devanagari text from the script — no transliteration
- Cover the entire script from start to finish
- Phrases should be natural reading units (don't split mid-word)
- Timestamps must be monotonically increasing and cover the full audio duration

Output ONLY the JSON array, nothing else."""

        candidate_models = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-3.8-flash"]
        for model_name in candidate_models:
            try:
                print(f"Trying Gemini model for caption timestamps: {model_name}")
                response = client.models.generate_content(
                    model=model_name,
                    contents=[
                        types.Part.from_bytes(data=audio_bytes, mime_type="audio/wav"),
                        prompt,
                    ],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                    ),
                )

                result_text = response.text or ""
                result_text = result_text.strip()
                if result_text.startswith("```"):
                    result_text = re.sub(r'^```\w*\n?', '', result_text)
                    result_text = re.sub(r'\n?```$', '', result_text)

                phrases = json.loads(result_text)
                if isinstance(phrases, list) and len(phrases) > 0:
                    print(f"✓ Gemini produced {len(phrases)} timestamps via {model_name}")
                    return phrases
            except Exception as e:
                print(f"⚠ Model {model_name} failed: {e}")
                continue

        return None

    except Exception as e:
        print(f"⚠ Gemini timestamp generation failed: {e}", file=sys.stderr)
        return None


def generate_timestamps_whisper(audio_path: str, script: str) -> list[dict] | None:
    """Use faster-whisper with forced alignment for precise timestamps."""
    try:
        from faster_whisper import WhisperModel

        print("Running faster-whisper alignment...")
        model = WhisperModel("base", device="cpu", compute_type="int8")
        segments, info = model.transcribe(
            audio_path,
            language="mr",
            word_timestamps=True,
            initial_prompt=script[:500],
        )

        all_words = []
        for segment in segments:
            if segment.words:
                for word in segment.words:
                    all_words.append({
                        "text": word.word.strip(),
                        "start": round(word.start, 2),
                        "end": round(word.end, 2),
                    })

        if not all_words:
            return None

        phrases = []
        i = 0
        while i < len(all_words):
            group = all_words[i:i + WORDS_PER_PHRASE]
            phrases.append({
                "text": " ".join(w["text"] for w in group),
                "start": group[0]["start"],
                "end": group[-1]["end"],
            })
            i += WORDS_PER_PHRASE

        # Preserve exact script spelling
        script_words = script.split()
        idx = 0
        for phrase in phrases:
            word_count = len(phrase["text"].split())
            original_words = script_words[idx:idx + word_count]
            if original_words:
                phrase["text"] = " ".join(original_words)
            idx += word_count

        return phrases

    except Exception as e:
        print(f"⚠ Whisper alignment failed: {e}", file=sys.stderr)
        return None


def generate_timestamps_proportional(script: str, duration: float) -> list[dict]:
    """Fallback: split script into phrases and assign proportional timestamps."""
    words = script.split()
    phrases = []
    for i in range(0, len(words), WORDS_PER_PHRASE):
        phrase_words = words[i:i + WORDS_PER_PHRASE]
        phrases.append(" ".join(phrase_words))

    time_per_phrase = duration / len(phrases) if phrases else 0
    result = []
    for i, phrase in enumerate(phrases):
        result.append({
            "text": phrase,
            "start": round(i * time_per_phrase, 2),
            "end": round((i + 1) * time_per_phrase, 2),
        })

    return result


def format_ass_time(seconds: float) -> str:
    """Convert seconds to ASS timestamp format: H:MM:SS.CC"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = int((seconds % 1) * 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def generate_ass_file(phrases: list[dict], output_path: str, video_format: str = "16:9"):
    """Generate ASS subtitle file with optimal Devanagari font styling."""
    font_name = "Nirmala UI" if platform.system() == "Windows" else "Noto Sans Devanagari"

    if video_format == "16:9":
        play_res_x, play_res_y = 1920, 1080
        margin_l = 880   # Left margin (pushes text to right panel)
        margin_r = 100   # Right margin
        margin_v = 200   # Vertical margin
        font_size = 52
    else:  # 9:16
        play_res_x, play_res_y = 1080, 1920
        margin_l = 60
        margin_r = 60
        margin_v = 100
        font_size = 46

    ass_content = f"""[Script Info]
Title: Marathi Book Summary Captions
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},{font_size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,2,5,{margin_l},{margin_r},{margin_v},0

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    for phrase in phrases:
        start = format_ass_time(phrase["start"])
        end = format_ass_time(phrase["end"])
        text = phrase["text"].replace("\n", "\\N")
        ass_content += f"Dialogue: 0,{start},{end},Caption,,0,0,0,,{text}\n"

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(ass_content)


def main():
    args = parse_args()
    book_id = args.book_id

    try:
        book = get_book(book_id)
        settings = get_settings()

        log_pipeline(book_id, "captions", "Starting caption synchronization stage")

        script = book.get("script_marathi")
        audio_url = book.get("audio_url")
        if not script:
            raise ValueError("No Marathi script found for this book")
        if not audio_url:
            raise ValueError("No audio URL found — run voice generation first")

        script = clean_caption_script(script)

        video_format = settings.get("video_format", "16:9")

        temp_dir = Path(tempfile.gettempdir())
        audio_path = str(temp_dir / f"narration_{book_id}.wav")

        if not os.path.exists(audio_path):
            log_pipeline(book_id, "captions", f"Downloading audio from {audio_url}")
            download_file(audio_url, audio_path)

        duration = get_audio_duration(audio_path)
        log_pipeline(book_id, "captions", f"Audio duration verified: {duration:.1f}s")

        phrases = generate_timestamps_with_gemini(audio_path, script)

        if not phrases:
            phrases = generate_timestamps_whisper(audio_path, script)

        if not phrases:
            log_pipeline(book_id, "captions", "Using proportional timestamp fallback", level="warning")
            phrases = generate_timestamps_proportional(script, duration)

        log_pipeline(book_id, "captions", f"Generated {len(phrases)} synchronized caption phrases")

        ass_path = str(temp_dir / f"{book_id}.ass")
        generate_ass_file(phrases, ass_path, video_format)
        log_pipeline(book_id, "captions", "ASS subtitle file created")

        subtitle_url = upload_to_storage(
            "agent-media", f"subtitles/{book_id}.ass",
            ass_path, "text/x-ssa"
        )
        update_book(book_id, {"subtitle_url": subtitle_url})
        log_pipeline(book_id, "captions", f"Captions complete: {subtitle_url}")

    except Exception as e:
        fail_book(book_id, "captions", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
