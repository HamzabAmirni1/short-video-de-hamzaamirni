import sys
import os
import argparse
import requests
import time
from bs4 import BeautifulSoup

sys.path.append(os.path.join(os.getcwd(), "src"))
from classes.YouTube import YouTube
from classes.Tts import TTS
from utils import fetch_songs
from status import *
from post_bridge_integration import maybe_crosspost_youtube_short

def fetch_article_text(url: str) -> str:
    """Fetches and extracts the main text content from a news article URL."""
    info(f"Fetching article content from: {url}")
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Extract text mostly from paragraphs
        paragraphs = soup.find_all('p')
        article_text = " ".join([p.get_text() for p in paragraphs if len(p.get_text().split()) > 5])
        
        if not article_text:
            warn("Could not extract meaningful text from the URL paragraphs, trying full text.")
            article_text = soup.get_text(separator=' ', strip=True)
            
        # Truncate to reasonable length for the LLM prompt (e.g. 5000 chars)
        return article_text[:5000]
    except Exception as e:
        error(f"Failed to fetch article: {e}")
        return ""

def main():
    parser = argparse.ArgumentParser(description="Generate YouTube Shorts Automatically")
    parser.add_argument("--topic", type=str, default="", help="Optional URL or specific keyword to generate video about.")
    args = parser.parse_args()

    info("Starting Automatic Video Generation Pipeline...")
    
    niche = "General Knowledge and Mind-bending facts"
    if args.topic:
        if args.topic.startswith('http://') or args.topic.startswith('https://'):
            article_text = fetch_article_text(args.topic)
            if article_text:
                niche = f"the following article content: {article_text}"
                info("Successfully extracted article content. Passing to AI as the topic.")
        else:
            niche = f"the specific topic: {args.topic}"
            info(f"Using manual topic: {niche}")

    # Standard configuration parameters (could be loaded from config.json in future)
    account_id = "c1f8e912-70b5-4db2-9f32-72cf37fd4a8b"
    nickname = "hamzaamirni"
    profile = "C:\\temp\\yt_profile"
    language = "Arabic"

    yt = YouTube(account_id, nickname, profile, niche, language)
    tts = TTS()
    fetch_songs()

    # Pipeline Steps
    info("1️⃣ Generates Topic...")
    yt.generate_topic()
    info(f"Topic Generated: {yt.subject}")
    
    info("2️⃣ Generates Script...")
    yt.generate_script()
    info(f"Script Generated:\n{yt.script}")
    
    info("3️⃣ Generates Metadata...")
    yt.generate_metadata()
    
    info("4️⃣ Generates Image Prompts...")
    prompts = yt.generate_prompts()
    
    info("5️⃣ Generating images via AI APIs...")
    for prompt in prompts:
        try:
            yt.generate_image(prompt)
            time.sleep(1)
        except Exception as e:
            error(f"Failed to generate image: {e}")
    
    info("6️⃣ Generating Voiceover TTS...")
    yt.generate_script_to_speech(tts)
    
    info("7️⃣ Rendering Video with MoviePy...")
    video_path = yt.combine()
    yt.video_path = os.path.abspath(video_path)
    
    info(f"✅ Video successfully rendered at: {video_path}")
    
    info("8️⃣ Uploading to YouTube...")
    success_upload = yt.upload_video()
    
    if success_upload:
        success("YouTube upload successful.")
    else:
        error("YouTube upload failed. Proceeding to cross-post anyway.")

    info("9️⃣ Cross-posting to connected platforms...")
    if yt.video_path:
        # 1. Direct TikTok Upload (if sessionid exists)
        from config import get_tiktok_api_config
        from classes.TikTok import TikTok
        tk_config = get_tiktok_api_config()
        if tk_config.get("enabled") or os.environ.get("TIKTOK_SESSION_ID"):
            tiktok = TikTok(tk_config)
            tiktok.upload_video(yt.video_path, yt.metadata.get("title", ""))

        # 2. Other cross-posting (Facebook, Post Bridge)
        maybe_crosspost_youtube_short(
            video_path=yt.video_path,
            title=yt.metadata.get("title", ""),
            interactive=False
        )

    success("Process completed!")

if __name__ == "__main__":
    main()
