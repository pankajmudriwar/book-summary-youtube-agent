"""Render the timed Marathi finance storyboard with FFmpeg and libass."""
import os
import sys
import subprocess
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from utils import (
    parse_args, get_book, get_settings, update_book,
    log_pipeline, upload_to_storage, download_file, fail_book,
)


def get_media_duration(file_path: str) -> float:
    """Get duration of audio/video file."""
    result = subprocess.run([
        "ffprobe", "-v", "quiet", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ], capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def render(audio_path, ass_path, output_path, video_format):
    if video_format not in ("9:16", "16:9"):
        raise ValueError(f"Unsupported video_format '{video_format}'. Expected '9:16' or '16:9'.")
    duration = get_media_duration(audio_path)
    if duration <= 0:
        raise ValueError(f"Invalid audio duration: {duration}s")
    short = video_format == "9:16"
    if short and duration > 179:
        raise ValueError("Narration too long for a Short. Regenerate a shorter script.")
    size = "1080x1920" if short else "1920x1080"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=0x081621:s={size}:r=30:d={duration}",
        "-i", str(Path(audio_path).resolve()),
        "-vf", f"ass={Path(ass_path).name}:shaping=complex",
        "-r", "30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
        "-movflags", "+faststart", "-shortest", str(Path(output_path).resolve()),
    ], cwd=Path(ass_path).resolve().parent, check=True)
    if not os.path.exists(output_path) or os.path.getsize(output_path) < 1024:
        raise RuntimeError("FFmpeg completed but output MP4 is missing or empty")


def verify_rendered_mp4(video_path: str, expected_format: str) -> dict:
    """Verify rendered MP4 streams, resolution, and duration via ffprobe."""
    expected_w, expected_h = (1080, 1920) if expected_format == "9:16" else (1920, 1080)
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(video_path)
    ], text=True)
    import json
    info = json.loads(raw)
    streams = info.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream or not a_stream:
        raise RuntimeError("Rendered MP4 is missing video or audio stream")
    if v_stream.get("width") != expected_w or v_stream.get("height") != expected_h:
        raise RuntimeError(
            f"Rendered resolution {v_stream.get('width')}x{v_stream.get('height')} "
            f"does not match expected {expected_w}x{expected_h}"
        )
    return {
        "width": v_stream.get("width"),
        "height": v_stream.get("height"),
        "duration": float((info.get("format") or {}).get("duration") or 0),
        "r_frame_rate": v_stream.get("r_frame_rate"),
        "video_codec": v_stream.get("codec_name"),
        "audio_codec": a_stream.get("codec_name"),
    }


def main():
    args = parse_args()
    book_id = args.book_id

    try:
        book = get_book(book_id)
        settings = get_settings()

        update_book(book_id, {"status": "rendering"})
        log_pipeline(book_id, "render", "Starting video rendering stage")

        audio_url = book.get("audio_url")
        subtitle_url = book.get("subtitle_url")
        if not audio_url:
            raise ValueError("No audio URL — run voice cloning first")
        if not subtitle_url:
            raise ValueError("No subtitle URL — run caption generation first")

        video_format = book.get("video_format") or settings.get("video_format", "16:9")

        temp_dir = Path(tempfile.gettempdir())
        audio_path = str(temp_dir / f"narration_{book_id}.wav")
        ass_path = str(temp_dir / f"{book_id}.ass")
        output_path = str(temp_dir / f"rendered_{book_id}.mp4")

        # Always fetch latest assets from storage to avoid stale temp-dir files on reruns
        log_pipeline(book_id, "render", "Downloading audio")
        download_file(audio_url, audio_path)

        log_pipeline(book_id, "render", "Downloading subtitles")
        download_file(subtitle_url, ass_path)

        log_pipeline(book_id, "render", f"Animating {video_format} finance lesson")
        render(audio_path, ass_path, output_path, video_format)

        probe = verify_rendered_mp4(output_path, video_format)
        size_mb = os.path.getsize(output_path) / (1024 * 1024)
        log_pipeline(
            book_id, "render",
            f"FFmpeg render verified ({probe['width']}x{probe['height']}, {probe['duration']:.1f}s, {size_mb:.1f} MB)",
            metadata=probe,
        )

        video_url = upload_to_storage(
            "agent-media", f"videos/{book_id}.mp4",
            output_path, "video/mp4"
        )
        update_book(book_id, {"video_url": video_url})
        log_pipeline(book_id, "render", f"Video rendering complete: {video_url}")

    except Exception as e:
        fail_book(book_id, "render", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
