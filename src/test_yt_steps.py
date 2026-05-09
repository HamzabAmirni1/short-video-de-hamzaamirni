import sys
import os
sys.path.append(os.path.join(os.getcwd(), "src"))

from classes.YouTube import YouTube
from classes.Tts import TTS
from llm_provider import select_model

select_model("gemini-2.0-flash")
account_id = "c1f8e912-70b5-4db2-9f32-72cf37fd4a8b"
nickname = "hamzaamirni"
profile = "C:\\temp\\yt_profile"
niche = "General Information"
language = "Arabic"

yt = YouTube(account_id, nickname, profile, niche, language)
tts = TTS()

print("Generating topic...")
topic = yt.generate_topic()
print(f"Topic: {topic}")

print("Generating script...")
script = yt.generate_script()
print(f"Script: {script}")

print("Generating metadata...")
yt.generate_metadata()
print(f"Metadata: {yt.metadata}")

print("Generating prompts...")
yt.generate_prompts()
print(f"Prompts: {yt.image_prompts}")
