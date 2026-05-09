# RUN THIS N AMOUNT OF TIMES
import sys

from status import *
from cache import get_accounts
from config import get_verbose, get_nanobanana2_api_key
from classes.Tts import TTS
from classes.YouTube import YouTube
from llm_provider import select_model
from post_bridge_integration import maybe_crosspost_youtube_short

def main():
    """Main function to post content to Twitter or upload videos to YouTube.

    This function determines its operation based on command-line arguments:
    - If the purpose is "twitter", it initializes a Twitter account and posts a message.
    - If the purpose is "youtube", it initializes a YouTube account, generates a video with TTS, and uploads it.

    Command-line arguments:
        sys.argv[1]: A string indicating the purpose, either "twitter" or "youtube".
        sys.argv[2]: A string representing the account UUID.

    The function also handles verbose output based on user settings and reports success or errors as appropriate.

    Args:
        None. The function uses command-line arguments accessed via sys.argv.

    Returns:
        None. The function performs operations based on the purpose and account UUID and does not return any value."""
    purpose = str(sys.argv[1])
    account_id = str(sys.argv[2])
    model = str(sys.argv[3]) if len(sys.argv) > 3 else None
    verbose = get_verbose()
    gemini_key = get_nanobanana2_api_key()

    if model:
        select_model(model)
    else:
        # The llm_provider.generate_text handles fallback logic automatically
        if verbose:
            info("Using multi-provider fallback chain for text generation.")

    if purpose == "twitter":
        from classes.Twitter import Twitter
        accounts = get_accounts("twitter")

        if not account_id:
            error("Account UUID cannot be empty.")

        for acc in accounts:
            if acc["id"] == account_id:
                if verbose:
                    info("Initializing Twitter...")
                twitter = Twitter(
                    acc["id"],
                    acc["nickname"],
                    acc["firefox_profile"],
                    acc["topic"]
                )
                twitter.post()
                if verbose:
                    success("Done posting.")
                break
    elif purpose == "youtube":
        from utils import fetch_songs
        fetch_songs()
        
        tts = TTS()

        accounts = get_accounts("youtube")

        if not account_id:
            error("Account UUID cannot be empty.")

        for acc in accounts:
            if acc["id"] == account_id:
                if verbose:
                    info("Initializing YouTube...")
                youtube = YouTube(
                    acc["id"],
                    acc["nickname"],
                    acc["firefox_profile"],
                    acc["niche"],
                    acc["language"]
                )
                youtube.generate_video(tts)
                upload_success = youtube.upload_video()
                if upload_success:
                    if verbose:
                        success("Uploaded to YouTube.")
                else:
                    warning("YouTube upload failed.")
                
                if hasattr(youtube, 'video_path') and youtube.video_path:
                    from config import get_tiktok_api_config
                    from classes.TikTok import TikTok
                    import os
                    tk_config = get_tiktok_api_config()
                    # Enable if sessionid is present in config, environment, or if access_token exists
                    if tk_config.get("enabled") or os.environ.get("TIKTOK_SESSION_ID"):
                        tiktok = TikTok(tk_config)
                        tiktok.upload_video(youtube.video_path, youtube.metadata.get("title", ""))
                    
                    # Cross-post regardless of YouTube upload status
                    maybe_crosspost_youtube_short(
                        video_path=youtube.video_path,
                        title=youtube.metadata.get("title", ""),
                        interactive=False,
                    )
                else:
                    warning("No video generated, skipping cross-post.")
                break
    else:
        error("Invalid Purpose, exiting...")
        sys.exit(1)

if __name__ == "__main__":
    main()
