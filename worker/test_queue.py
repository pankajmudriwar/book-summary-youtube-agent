"""Regression coverage for storyboard handoff across both Supabase schemas."""
import unittest
from unittest.mock import patch

from utils import get_book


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
    def test_current_queue(self, get):
        get.return_value = [{"narration_segments": [{"video_format": "16:9"}]}]
        self.assertEqual(get_book("job")["video_format"], "16:9")
        get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
