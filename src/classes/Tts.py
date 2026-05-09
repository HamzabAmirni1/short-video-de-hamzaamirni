import os
import re
import subprocess
import sys
from config import ROOT_DIR


class TTS:
    # Arabic voices for edge-tts (fallback)
    ARABIC_VOICES = [
        'ar-SA-HamedNeural',    # Saudi Arabic - Male (The professional/strong voice for viral content)
        'ar-MA-JamalNeural',    # Moroccan Arabic - Male
        'ar-EG-ShakirNeural',   # Egyptian Arabic - Male
        'ar-SA-ZariyahNeural',  # Saudi Arabic - Female (Fallback)
        'ar-AE-FatimaNeural',   # UAE Arabic - Female
    ]
    # English voices for edge-tts (fallback)
    ENGLISH_VOICES = [
        'en-US-GuyNeural',          # Very natural US male
        'en-US-ChristopherNeural',  # Professional US male
        'en-GB-RyanNeural',         # British male - clear
    ]

    def __init__(self) -> None:
        self._initialized = True

    def _try_synthesize_edge(self, text: str, output_file: str, voice: str) -> bool:
        """Try to synthesize with a specific voice using edge-tts. Returns True on success."""
        try:
            srt_file = output_file + ".srt"
            # Use sys.executable to ensure we use the same python environment
            subprocess.run(
                [sys.executable, "-m", "edge_tts",
                 "--text", text,
                 "--voice", voice,
                 "--rate", "+0%", # Reset to natural speed to avoid robotic artifacts
                 "--write-subtitles", srt_file,
                 "--write-media", output_file],
                check=True,
                capture_output=True,
                timeout=120,
            )
            return os.path.exists(output_file) and os.path.getsize(output_file) > 0
        except Exception:
            return False

    def synthesize(self, text: str, output_file: str = os.path.join(ROOT_DIR, ".mp", "audio.wav")) -> str:
        # Detect language
        is_arabic = bool(re.search(r'[\u0600-\u06FF]', text))
        
        if is_arabic:
            print("Detected Arabic content. Using high-quality Neural voices via Edge-TTS...")
        else:
            print("Using natural English voices via Edge-TTS...")

        # Pick voice list for edge-tts based on language
        voices = self.ARABIC_VOICES if is_arabic else self.ENGLISH_VOICES

        for voice in voices:
            if self._try_synthesize_edge(text, output_file, voice):
                return output_file

        # Fallback: gtts
        try:
            from gtts import gTTS
            lang = 'ar' if is_arabic else 'en'
            tts = gTTS(text=text, lang=lang, slow=False)
            tts.save(output_file)
            return output_file
        except Exception as e:
            print(f"All TTS providers failed: {e}")
            return ""
