"""Regression coverage for storyboard handoff, stage mapping, captions, and upload safety."""
import os
import unittest
from unittest.mock import MagicMock, patch

from utils import get_book
from report_failure import STATUS_TO_STAGE
from caption_generator import generate_timestamps_proportional, normalize_phrases
from youtube_uploader import resolve_privacy_status, verify_authenticated_channel


class QueueTest(unittest.TestCase):
    @patch("utils.supabase_get")
    def test_legacy_queue(self, get):
        scenes = [{"video_format": "9:16", "text_marathi": "बचत"}]
        get.side_effect = [[{"id": "job"}], [{"metadata": {"scenes": scenes}}]]
        book = get_book("job")
        self.assertEqual(book["narration_segments"], scenes)
        self.assertEqual(book["video_format"], "9:16")
        table, query = get.call_args.args
        self.assertEqual(table, "pipeline_logs")
        self.assertEqual(query["book_id"], "eq.job")
        self.assertEqual(query["status"], "eq.storyboard")
        self.assertEqual(query["order"], "created_at.desc")

    @patch("utils.supabase_get")
    def test_null_narration_segments_falls_back(self, get):
        scenes = [{"video_format": "9:16", "text_marathi": "बचत"}]
        get.side_effect = [[{"id": "job", "narration_segments": None}], [{"metadata": {"scenes": scenes}}]]
        book = get_book("job")
        self.assertEqual(book["narration_segments"], scenes)
        self.assertEqual(book["video_format"], "9:16")

    @patch("utils.supabase_get")
    def test_explicit_format_not_overwritten(self, get):
        get.return_value = [{"video_format": "9:16", "narration_segments": [{"video_format": "16:9"}]}]
        self.assertEqual(get_book("job")["video_format"], "9:16")

    @patch("utils.supabase_get")
    def test_current_queue(self, get):
        get.return_value = [{"narration_segments": [{"video_format": "16:9"}]}]
        self.assertEqual(get_book("job")["video_format"], "16:9")
        get.assert_called_once()

    def test_status_to_valid_stage_mapping(self):
        valid = {"cron", "research", "script", "voice", "captions", "render", "upload"}
        for stage in STATUS_TO_STAGE.values():
            self.assertIn(stage, valid)

    def test_proportional_timestamps_monotonic(self):
        phrases = generate_timestamps_proportional("एक दोन तीन चार पाच सहा सात", 14.0)
        self.assertEqual(len(phrases), 2)
        self.assertEqual(phrases[0]["start"], 0.0)
        self.assertEqual(phrases[-1]["end"], 14.0)
        self.assertLessEqual(phrases[0]["end"], phrases[1]["start"] + 0.01)

    def test_normalize_phrases_clamps(self):
        out = normalize_phrases([
            {"text": "पहिला", "start": -1, "end": 5},
            {"text": "दुसरा", "start": 3, "end": 20},
        ], 10.0)
        self.assertEqual(out[0], {"text": "पहिला", "start": 0.0, "end": 5.0})
        self.assertEqual(out[1], {"text": "दुसरा", "start": 5.0, "end": 10.0})

    def test_youtube_privacy_and_channel_gates(self):
        with patch.dict(os.environ, {"FORCE_PRIVATE_UPLOAD": "true"}):
            self.assertEqual(resolve_privacy_status({"youtube_privacy_status": "public"}), "private")
        with patch.dict(os.environ, {"FORCE_PRIVATE_UPLOAD": ""}, clear=False):
            with self.assertRaises(ValueError):
                resolve_privacy_status({"youtube_privacy_status": "unknown"})

        yt = MagicMock()
        yt.channels().list().execute.return_value = {
            "items": [{"id": "UC123", "snippet": {"title": "OtherChannel"}}]
        }
        with patch.dict(os.environ, {"EXPECTED_YOUTUBE_CHANNEL_NAME": "पैशांची शाळा"}, clear=False):
            with self.assertRaises(RuntimeError):
                verify_authenticated_channel(yt, "पैशांची शाळा")
        with patch.dict(os.environ, {"EXPECTED_YOUTUBE_CHANNEL_NAME": ""}, clear=False):
            info = verify_authenticated_channel(yt, "OtherChannel")
            self.assertEqual(info["id"], "UC123")


if __name__ == "__main__":
    unittest.main()
