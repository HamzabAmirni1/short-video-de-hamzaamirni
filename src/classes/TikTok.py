import json
import os

import requests

from config import ROOT_DIR
from status import error, info, success, warning


class TikTok:
    """Class to interact with TikTok using Session Cookies (Server-friendly)."""

    def __init__(self, config: dict):
        self.config = config
        self.session_id = os.environ.get("TIKTOK_SESSION_ID") or config.get("sessionid")

    def upload_video(self, video_path: str, title: str) -> bool:
        """
        Uploads a video to TikTok using a subprocess to avoid asyncio loop conflicts.
        """
        if not self.session_id:
            error(
                "TikTok error: TIKTOK_SESSION_ID is not set in Environment Variables or config.json."
            )
            return False

        info(
            f"Using TikTok SessionID: {self.session_id[:5]}***{self.session_id[-5:] if len(self.session_id) > 10 else ''}"
        )

        if not os.path.exists(video_path):
            error(f"TikTok error: Video file not found: {video_path}")
            return False

        info(f"Initiating TikTok upload via Subprocess for: {title}")

        try:
            import subprocess
            import sys

            video_path_safe = video_path.replace("\\", "/")
            title_safe = title.replace('"', '\\"').replace("\n", " ")
            session_id_safe = self.session_id

            script_content = f"""
import sys, tempfile, time, os
from tiktok_uploader.upload import upload_video

# Build a proper Netscape cookie file with domain+path (required by Playwright)
expiry = int(time.time() + 3600 * 24 * 30)
fd, cookie_file = tempfile.mkstemp(suffix='.txt')
with os.fdopen(fd, 'w', encoding='utf-8') as f:
    f.write("# Netscape HTTP Cookie File\\n")
    f.write("# https://curl.se/docs/http-cookies.html\\n")
    # Format: domain  include_subdomains  path  secure  expiry  name  value
    f.write(f".tiktok.com\\tTRUE\\t/\\tTRUE\\t{{expiry}}\\tsessionid\\t{session_id_safe}\\n")
    f.write(f".tiktok.com\\tTRUE\\t/\\tTRUE\\t{{expiry}}\\tsessionid_ss\\t{session_id_safe}\\n")
    f.write(f".tiktok.com\\tTRUE\\t/\\tTRUE\\t{{expiry}}\\ttt_chain_token\\t\\n")

try:
    result = upload_video(
        "{video_path_safe}",
        description="{title_safe}",
        cookies=cookie_file,
        headless=True
    )
    sys.exit(0 if result else 1)
except Exception as e:
    print(str(e))
    sys.exit(1)
finally:
    try:
        os.remove(cookie_file)
    except Exception:
        pass
"""
            # Run the script
            process = subprocess.run(
                [sys.executable, "-c", script_content], capture_output=True, text=True
            )

            if process.returncode == 0:
                success("Video successfully uploaded to TikTok via Subprocess!")
                return True
            else:
                error_output = process.stdout + process.stderr
                error(f"TikTok upload failed via Subprocess. Output: {error_output}")
                return False

        except Exception as e:
            error(f"Exception during TikTok upload: {str(e)}")
            return False
