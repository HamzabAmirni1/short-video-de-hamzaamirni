import os

import requests
import urllib3

# Global SSL Patch for Hugging Face Spaces (fixes _ssl.c:1010)
try:
    import requests.packages.urllib3.util.ssl_

    # Force a more compatible cipher suite and lower security level
    requests.packages.urllib3.util.ssl_.DEFAULT_CIPHERS = (
        "DEFAULT:!DH:!aNULL:@SECLEVEL=1"
    )

    import ssl

    # Additional workaround for some environments
    if hasattr(ssl, "_create_unverified_context"):
        ssl._create_default_https_context = ssl._create_unverified_context
except Exception:
    pass

from config import ROOT_DIR
from status import error, info, success, warning


class Facebook:
    """
    Class for direct Facebook Page Video Automation using Graph API.
    """

    def __init__(self, page_id: str = None, access_token: str = None) -> None:
        """
        Initializes the Facebook class with credentials.

        Args:
            page_id (str): The Facebook Page ID.
            access_token (str): The Page Access Token.
        """
        from config import get_facebook_access_token, get_facebook_page_id

        self.page_id = page_id or get_facebook_page_id()
        self.access_token = access_token or get_facebook_access_token()
        self.api_version = "v21.0"
        self.base_url = f"https://graph.facebook.com/{self.api_version}"

    def is_configured(self) -> bool:
        """Checks if the Facebook credentials are set."""
        return bool(self.page_id and self.access_token)

    def upload_video(self, video_path: str, title: str) -> bool:
        """
        Uploads a video to the Facebook Page via the Graph API using the requests library.
        Uses verify=False to bypass SSL handshake errors on Hugging Face Spaces (_ssl.c:1010).
        """
        if not self.is_configured():
            error("Facebook is not configured. Missing Page ID or Access Token.")
            return False

        url = f"https://graph.facebook.com/v21.0/{self.page_id}/videos"

        try:
            info(f"Uploading video to Facebook Page ({self.page_id}) via requests...")
            
            with open(video_path, "rb") as f:
                files = {"source": f}
                data = {
                    "access_token": self.access_token,
                    "title": title,
                    "description": title,
                }
                
                # We use verify=False because requests is patched globally to lower SECLEVEL
                # which fixes the Hugging Face SSL handshake issue
                response = requests.post(url, data=data, files=files, verify=False, timeout=3600)
                
            if response.status_code == 200:
                success("Video successfully uploaded to Facebook via requests!")
                return True
            else:
                try:
                    api_error = response.json().get("error", {})
                    error(
                        f"Facebook Graph API error {api_error.get('code', '?')}: "
                        f"{api_error.get('message', response.text)}"
                    )
                except Exception:
                    error(f"Facebook Graph API returned an error: {response.status_code} - {response.text}")
                return False

        except FileNotFoundError:
            error(
                f"Video file not found: {video_path}. Cannot upload to Facebook."
            )
            return False
        except Exception as e:
            error(f"Facebook upload exception: {str(e)}")
            return False
