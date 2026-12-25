"""
Stage 7: Automated YouTube Upload
Authenticates with YouTube Data API v3 using OAuth2 refresh token,
performs a resumable video upload, and saves the YouTube URL to Supabase.
"""

import os
import sys
import json
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from datetime import datetime, timezone

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

from utils import (
    parse_args, get_book, get_settings, update_book,
    log_pipeline, download_file, fail_book,
)


def get_youtube_service(settings: dict):
    """Build YouTube Data API v3 service using OAuth2 refresh token."""
    client_id = os.environ.get("YOUTUBE_CLIENT_ID")
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET")
    refresh_token = settings.get("youtube_refresh_token")

    if not client_id or not client_secret:
        raise ValueError("YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET must be set")

    if not refresh_token:
        raise ValueError(
            "YouTube not connected — use the Admin Dashboard Settings "
            "page to connect your YouTube channel"
        )

    credentials = Credentials(
        token=None,
        refresh_token=refresh_token,
        client_id=client_id,
        client_secret=client_secret,
        token_uri="https://oauth2.googleapis.com/token",
    )

    return build("youtube", "v3", credentials=credentials)


def upload_video(youtube, video_path: str, title: str, description: str,
                 tags: list[str], privacy: str = "private") -> dict:
    """Perform resumable upload to YouTube."""
    body = {
        "snippet": {
            "title": title[:100],  # YouTube title limit
            "description": description[:5000],
            "tags": tags[:30] if tags else ["Marathi", "Finance", "Financial Literacy"],
            "categoryId": "27",  # Education
            "defaultAudioLanguage": "mr",
            "defaultLanguage": "mr",
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(
        video_path,
        mimetype="video/mp4",
        resumable=True,
        chunksize=10 * 1024 * 1024,  # 10MB chunks
    )

    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            progress_pct = int(status.progress() * 100)
            print(f"  Upload progress: {progress_pct}%")

    return response


def verify_authenticated_channel(youtube, expected_name: str | None = None) -> dict:
    """Verify the actual authenticated YouTube channel identity via Data API v3."""
    resp = youtube.channels().list(part="id,snippet", mine=True).execute()
    items = resp.get("items") or []
    if not items:
        raise RuntimeError(
            "YouTube OAuth succeeded, but no channel was returned for this account. "
            "Skipping upload for safety."
        )
    channel = items[0]
    channel_id = channel.get("id", "")
    actual_title = (channel.get("snippet") or {}).get("title", "").strip()
    if not channel_id or not actual_title:
        raise RuntimeError("Could not determine authenticated YouTube channel identity. Skipping upload.")

    expected_env = (os.environ.get("EXPECTED_YOUTUBE_CHANNEL_NAME") or "").strip()
    check_name = expected_env or (expected_name or "").strip()
    if check_name and check_name.lower() != "connected channel" and actual_title.lower() != check_name.lower():
        raise RuntimeError(
            f"YouTube channel mismatch: authenticated channel is '{actual_title}' "
            f"(id={channel_id}), expected '{check_name}'. Aborting upload for safety."
        )
    return {"id": channel_id, "title": actual_title}


def resolve_privacy_status(settings: dict) -> str:
    """Determine safe upload privacy status; fail closed to private if forced or invalid."""
    if os.environ.get("FORCE_PRIVATE_UPLOAD", "").strip().lower() in ("1", "true", "yes"):
        return "private"
    raw = str(settings.get("youtube_privacy_status") or "").strip().lower()
    if raw not in ("private", "unlisted", "public"):
        raise ValueError(
            f"Uncertain or invalid youtube_privacy_status '{raw}'. "
            "Set it explicitly in Studio Settings before uploading."
        )
    return raw


def main():
    args = parse_args()
    book_id = args.book_id

    if os.environ.get("SKIP_UPLOAD", "").strip().lower() in ("1", "true", "yes"):
        print(f"⏭ [UPLOAD] SKIP_UPLOAD is enabled — skipping YouTube upload for {book_id}", flush=True)
        return

    try:
        book = get_book(book_id)
        settings = get_settings()

        update_book(book_id, {"status": "uploading"})
        log_pipeline(book_id, "upload", "Starting YouTube upload stage")

        video_url = book.get("video_url")
        if not video_url:
            raise ValueError("No video URL found — run video rendering first")

        privacy = resolve_privacy_status(settings)
        expected_channel = settings.get("youtube_channel_name")

        # Build YouTube service & verify identity BEFORE downloading/uploading
        youtube = get_youtube_service(settings)
        verified_channel = verify_authenticated_channel(youtube, expected_channel)
        channel_name = verified_channel["title"]
        log_pipeline(
            book_id, "upload",
            f"YouTube API verified channel '{channel_name}' (id={verified_channel['id']})"
        )

        temp_dir = Path(tempfile.gettempdir())
        video_path = str(temp_dir / f"rendered_{book_id}.mp4")

        # Always download fresh video unless explicitly passed from local pipeline run
        log_pipeline(book_id, "upload", "Downloading rendered video file from storage")
        download_file(video_url, video_path)

        # Get metadata
        title = book.get("youtube_title") or book.get("book_title") or "Marathi Finance"
        description = book.get("youtube_description") or ""
        tags = book.get("youtube_tags") or []

        file_size_mb = os.path.getsize(video_path) / (1024 * 1024)
        log_pipeline(book_id, "upload", f"Uploading {file_size_mb:.1f} MB video to YouTube (privacy: {privacy})")

        response = upload_video(youtube, video_path, title, description, tags, privacy)

        video_id = response.get("id")
        if not video_id:
            raise RuntimeError(f"YouTube upload succeeded but no video ID returned: {response}")

        youtube_url = f"https://youtu.be/{video_id}"

        # Update Supabase
        published_timestamp = datetime.now(timezone.utc).isoformat()
        update_book(book_id, {
            "youtube_video_id": video_id,
            "youtube_url": youtube_url,
            "status": "published",
            "published_at": published_timestamp,
        })

        log_pipeline(
            book_id, "upload",
            f"✅ Video uploaded to YouTube ({privacy}): {youtube_url}",
            metadata={
                "video_id": video_id,
                "privacy": privacy,
                "channel": channel_name,
                "channel_id": verified_channel["id"],
            }
        )

        print(f"\n🎉 Video uploaded to YouTube ({privacy}): {youtube_url}", flush=True)

    except HttpError as e:
        error_detail = json.loads(e.content.decode()) if e.content else str(e)
        fail_book(book_id, "upload", f"YouTube API error: {error_detail}")
        sys.exit(1)
    except Exception as e:
        fail_book(book_id, "upload", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
