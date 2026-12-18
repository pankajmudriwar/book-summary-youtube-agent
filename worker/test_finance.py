"""Offline end-to-end storyboard smoke test. Run with python worker/test_finance.py."""
import subprocess
import tempfile
from pathlib import Path
from caption_generator import generate_ass_file
from video_renderer import render, get_media_duration


def smoke(root):
    audio = root / "tone.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=300:duration=10", str(audio)], check=True)
    scenes = [
        {"headline": "पैसे गेले कुठे?", "text_marathi": "आज किती खर्च झाला?"},
        {"headline": "एक दिवसाचा हिशोब", "text_marathi": "खर्च तीस बचत वीस",
         "comparison": [{"label": "खर्च", "rupees": 30}, {"label": "बचत", "rupees": 20}]},
        {"headline": "बचत वेगळी ठेवा", "text_marathi": "आधी बचत बाजूला काढा", "visual": "wallet"},
        {"headline": "दररोजची सवय", "text_marathi": "रोजचा खर्च लिहून ठेवा", "visual": "time"},
        {"headline": "सुरक्षित बचत", "text_marathi": "अडचणीच्या वेळी उपयोग होईल", "visual": "shield"},
    ]
    phrases = [{"start": i*2, "end": i*2+2, "text": s["text_marathi"]}
               for i, s in enumerate(scenes)]
    for fmt, resolution in [("9:16", "1080x1920"), ("16:9", "1920x1080")]:
        ass = root / "lesson.ass"
        video = root / f"{resolution}.mp4"
        generate_ass_file(phrases, ass, fmt, scenes, 10)
        assert "₹30" in ass.read_text() and "₹20" in ass.read_text()
        render(audio, ass, video, fmt)
        size = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(video)], text=True)
        assert size.strip() == resolution and abs(get_media_duration(video)-10) < .1
        print(fmt, "passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        smoke(Path(folder))
