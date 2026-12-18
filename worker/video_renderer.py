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
    duration = get_media_duration(audio_path)
    short = video_format == "9:16"
    if short and duration > 179:
        raise ValueError("Narration too long for a Short. Regenerate a shorter script.")
    size = "1080x1920" if short else "1920x1080"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"color=c=0x081621:s={size}:r=30:d={duration}",
        "-i", str(Path(audio_path).resolve()),
        "-vf", f"ass={Path(ass_path).name}:shaping=complex",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart", "-shortest", str(Path(output_path).resolve()),
    ], cwd=Path(ass_path).resolve().parent, check=True)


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

        # Download assets
        if not os.path.exists(audio_path):
            log_pipeline(book_id, "render", "Downloading audio")
            download_file(audio_url, audio_path)

        if not os.path.exists(ass_path):
            log_pipeline(book_id, "render", "Downloading subtitles")
            download_file(subtitle_url, ass_path)

        log_pipeline(book_id, "render", f"Animating {video_format} finance lesson")
        render(audio_path, ass_path, output_path, video_format)

        log_pipeline(book_id, "render", f"FFmpeg render complete ({os.path.getsize(output_path)/(1024*1024):.1f} MB)")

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
