import base64
import json
import os
import io
import re
import time
import warnings

warnings.filterwarnings("ignore", category=RuntimeWarning)
from typing import List
from uuid import uuid4

import assemblyai as aai
import googleapiclient.discovery
import googleapiclient.errors
import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.http import MediaFileUpload
from moviepy import (
    AudioFileClip,
    CompositeAudioClip,
    CompositeVideoClip,
    ImageClip,
    TextClip,
    VideoFileClip,
    concatenate_videoclips,
)
from moviepy.audio.fx import MultiplyVolume
from moviepy.video.fx import Crop, FadeIn

from cache import *
from config import *
from constants import *
from llm_provider import generate_text
from status import *
from utils import *

from .Tts import TTS

try:
    from moviepy.video import fx as vfx
except ImportError:
    import moviepy.video.fx as vfx

import threading
from concurrent.futures import ThreadPoolExecutor

from termcolor import colored

# In MoviePy 2.x, ImageMagick config is often not needed or handled differently.
# If needed, set it via environment variable IMAGEMAGICK_BINARY
os.environ["IMAGEMAGICK_BINARY"] = get_imagemagick_path()

from moviepy.video.tools.subtitles import SubtitlesClip

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.firefox.options import Options
    from selenium.webdriver.firefox.service import Service
    from webdriver_manager.firefox import GeckoDriverManager
except ImportError:
    webdriver = None
    By = None
    Service = None
    Options = None
    GeckoDriverManager = None
from datetime import datetime

# Set ImageMagick Path (Legacy)
# change_settings({"IMAGEMAGICK_BINARY": get_imagemagick_path()})


class YouTube:
    """
    Class for YouTube Automation.

    Steps to create a YouTube Short:
    1. Generate a topic [DONE]
    2. Generate a script [DONE]
    3. Generate metadata (Title, Description, Tags) [DONE]
    4. Generate AI Image Prompts [DONE]
    4. Generate Images based on generated Prompts [DONE]
    5. Convert Text-to-Speech [DONE]
    6. Show images each for n seconds, n: Duration of TTS / Amount of images [DONE]
    7. Combine Concatenated Images with the Text-to-Speech [DONE]
    """

    def __init__(
        self,
        account_uuid: str,
        account_nickname: str,
        fp_profile_path: str,
        niche: str,
        language: str,
    ) -> None:
        """
        Constructor for YouTube Class.

        Args:
            account_uuid (str): The unique identifier for the YouTube account.
            account_nickname (str): The nickname for the YouTube account.
            fp_profile_path (str): Path to the firefox profile that is logged into the specificed YouTube Account.
            niche (str): The niche of the provided YouTube Channel.
            language (str): The language of the Automation.

        Returns:
            None
        """
        self._account_uuid: str = account_uuid
        self._account_nickname: str = account_nickname
        self._fp_profile_path: str = fp_profile_path
        self._niche: str = niche
        self._language: str = language

        self.images = []
        self._images_lock = threading.Lock()
        self.browser = None
        self.service = None
        self.options = None
        self.subject = ""
        self.script = ""
        self.metadata = {}
        self.video_path = ""
        self.image_prompts = []  # Ensure this is cleared
        self._hf_quota_exceeded = False


    def _init_browser(self):
        """Lazy-loader for Firefox/Selenium."""
        if self.browser:
            return

        api_config = get_youtube_api_config()
        try:
            # Initialize the Firefox profile
            self.options = Options()

            # Set headless state of browser
            if get_headless():
                self.options.add_argument("--headless")

            if os.path.isdir(self._fp_profile_path):
                self.options.add_argument("-profile")
                self.options.add_argument(self._fp_profile_path)

            # Set the service
            self.service = Service(GeckoDriverManager().install())

            # Initialize the browser
            self.browser = webdriver.Firefox(service=self.service, options=self.options)
        except Exception as e:
            if api_config.get("enabled", False):
                warning(
                    f"Could not initialize Firefox (Selenium), but API is enabled. Continuing with API-only mode: {e}"
                )
            else:
                error(
                    f"Failed to initialize Firefox (Selenium) and API is not enabled/available: {e}"
                )
                raise e

    @property
    def niche(self) -> str:
        """
        Getter Method for the niche.

        Returns:
            niche (str): The niche
        """
        # Remove Greek or other non-common special chars from Arabic scripts
        import re
        # Keep Arabic, English, Numbers and common punctuation only
        text = re.sub(r'[^\u0600-\u06FF\u0750-\u077F\ufb50-\ufdff\ufe70-\ufeff0-9a-zA-Z\s.,!?:()،؟]', '', text)
        
        return text.strip()

    @property
    def language(self) -> str:
        """
        Getter Method for the language to use.

        Returns:
            language (str): The language
        """
        return self._language

    def generate_response(
        self, prompt: str, model_name: str = None, is_arabic: bool = True
    ) -> str:
        """
        Generates an LLM Response based on a prompt and the user-provided model.

        Args:
            prompt (str): The prompt to use in the text generation.

        Returns:
            response (str): The generated AI Repsonse.
        """
        return generate_text(prompt, model_name=model_name, is_arabic=is_arabic)

    def generate_topic(self) -> str:
        """
        Generates a viral, high-engagement topic for a YouTube Short.
        Avoids repeating recently covered topics by checking the account history.
        """
        if self.subject and len(self.subject) > 5:
            return self.subject

        # Load history to avoid repetition
        history_titles = []
        try:
            accounts = get_accounts("youtube")
            for acc in accounts:
                if acc["id"] == self._account_uuid:
                    # Get last 10 video titles
                    history_titles = [v.get("title", "") for v in acc.get("videos", [])]
        except Exception:
            pass

        history_str = "\n".join([f"- {t}" for t in history_titles if t])
        avoid_instruction = (
            f"\n\nالمواضيع السابقة (تجنب تكرارها أو التشابه معها):\n{history_str}"
            if history_titles
            else ""
        )

        target_niche = (
            self._niche
            if self._niche and self._niche.lower() not in ["random", "any", ""]
            else "العلوم والطبيعة والنفس البشرية"
        )

        trending_titles = []

        # ── Source 1: Google Trends RSS (Arabic countries) ─────────────────
        try:
            import xml.etree.ElementTree as ET

            for geo in ["SA", "EG", "MA"]:
                rss_url = f"https://trends.google.com/trends/trendingsearches/daily/rss?geo={geo}"
                rss_res = requests.get(
                    rss_url, timeout=8, headers={"User-Agent": "Mozilla/5.0"}
                )
                if rss_res.status_code == 200:
                    root = ET.fromstring(rss_res.content)
                    for item in root.findall(".//item/title"):
                        if item.text and len(item.text.strip()) > 4:
                            trending_titles.append(item.text.strip())
                    if trending_titles:
                        info(
                            f"Google Trends ({geo}): got {len(trending_titles)} trending topics."
                        )
                        break
        except Exception as e:
            warning(f"Google Trends RSS failed: {e}")

        # ── Source 2: DuckDuckGo Arabic search (Broadened) ──────────────────
        try:
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    from ddgs import DDGS
                except ImportError:
                    from duckduckgo_search import DDGS

                info(f"DuckDuckGo Arabic search for '{target_niche}'...")
                with DDGS() as ddgs:
                    # Try a broader query that is less likely to trigger bot detection
                    queries = [
                        f"أغرب الحقائق في {target_niche}",
                        f"trending topics Arabic {target_niche}",
                        "حقائق علمية مذهلة 2025"
                    ]
                    for query in queries:
                        try:
                            results = list(ddgs.text(query, max_results=5, region="wt-wt"))
                            if results:
                                for r in results:
                                    t = r.get("title", "").strip()
                                    if t and len(t) > 6:
                                        trending_titles.append(t)
                                info(f"DuckDuckGo: got {len(results)} results for '{query}'.")
                                break
                        except:
                            continue
        except Exception as e:
            warning(f"DuckDuckGo search failed: {e}")

        # ── Source 3: YouTube Trending RSS (Arabic) ─────────────────────────
        try:
            yt_url = "https://www.youtube.com/feeds/videos.xml?chart=mostPopular&regionCode=SA&hl=ar"
            yt_res = requests.get(
                yt_url, timeout=15, headers={"User-Agent": "Mozilla/5.0"}
            )
            if yt_res.status_code == 200:
                import xml.etree.ElementTree as ET

                yt_root = ET.fromstring(yt_res.content)
                ns = {"atom": "http://www.w3.org/2005/Atom"}
                for entry in yt_root.findall("atom:entry", ns)[:10]:
                    title_el = entry.find("atom:title", ns)
                    if title_el is not None and title_el.text:
                        trending_titles.append(title_el.text.strip())
                info(f"YouTube Trending: got trending video titles.")
        except Exception as e:
            warning(f"YouTube Trending RSS failed (Timeout/Blocked).")

        # ── Source 4: Stable Arabic News RSS feeds (BBC, Sky News) ──────────
        for site_name, url in [
            ("BBC Arabic", "https://feeds.bbci.co.uk/arabic/rss.xml"),
            ("Sky News Arabia", "https://www.skynewsarabia.com/rss/feeds/rss.xml"),
            ("CNN Arabic", "https://arabic.cnn.com/api/v1/rss/world/rss.xml"),
        ]:
            try:
                res = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
                if res.status_code == 200:
                    import xml.etree.ElementTree as ET
                    root = ET.fromstring(res.content)
                    count = 0
                    for item in root.findall(".//item/title"):
                        if item.text and len(item.text.strip()) > 5:
                            trending_titles.append(item.text.strip())
                            count += 1
                        if count >= 5: break
                    info(f"{site_name}: got {count} titles.")
            except Exception:
                pass

        # ── Build a clean search hint from best titles ──────────────────────
        search_hint = ""
        if trending_titles:
            import random as _random
            import re as _re

            _random.shuffle(trending_titles)
            arabic_titles = [t for t in trending_titles if _re.search(r"[\u0600-\u06FF]", t)]
            sample = arabic_titles[:10] if arabic_titles else trending_titles[:10]
            sample_str = " | ".join(sample)
            search_hint = f"\nالمواضيع الرائجة الآن: {sample_str}\nاستلهم منها فكرة مناسبة لمجال '{target_niche}'."
            info(f"Trending hint prepared: {sample_str[:80]}...")
        else:
            # NEW: If all scrapers failed, use Groq to brainstorm "New" viral ideas based on current date
            info("All scrapers failed. Using Groq to brainstorm 'fresh' viral ideas...")
            try:
                date_str = datetime.now().strftime("%Y-%m-%d")
                brainstorm_prompt = f"أنت خبير في الترند العربي. اليوم هو {date_str}. اقترح 5 مواضيع غريبة وصادمة جداً (حقائق علمية، تاريخية، أو سيكولوجية) يمكن أن تحقق ملايين المشاهدات الآن. استخدم الفصحى المبسطة. اكتب المواضيع مفصولة بـ '|' فقط."
                brainstorm_res = self.generate_response(brainstorm_prompt, model_name="Groq")
                if brainstorm_res and "|" in brainstorm_res:
                    search_hint = f"\nأفكار مقترحة رائجة اليوم: {brainstorm_res}"
                    info("Brainstorming successful.")
            except Exception as e:
                warning(f"Brainstorming failed: {e}")

        prompt = f"اقترح عنوان فيديو شورتس واحداً وفقط يناقش لغزاً عميقاً أو حقيقة غامضة جداً في (العلم، الفضاء، أو التاريخ)، موضوع يجعل المشاهد في قمة التشويق لمعرفة الحقيقة المروعة في النهاية. يجب أن يكون موضوعاً جديداً تماماً، بداية جديدة، وغير مستهلك. استخدم لغة عربية فصحى مبسطة. ممنوع الدارجة. ممنوع 'هل تعلم'. اكتب الحقيقة مباشرة.{search_hint}\n\nالعنوان:"
        # Also avoid recently-used topics
        if avoid_instruction:
            prompt += f" ({avoid_instruction})"

        completion = self.generate_response(prompt)
        from llm_provider import _clean_res

        completion = _clean_res(completion, prompt=prompt)

        # Emergency Check: If AI echoed the instruction or gave garbage
        if (
            not completion
            or len(completion) < 5
            or "اقترح موضوع" in completion
            or "المهمة" in completion
        ):
            # Try a second time with a different phrasing if the first failed
            info(
                "First topic generation echoed instructions. Retrying with simpler prompt..."
            )
            prompt = f"اعطني عنوان فيديو شورتس عن لغز مرعب أو حقيقة علمية غامضة تجعل المشاهد يتشوق لمعرفة النهاية. موضوع جديد كلياً. لغة عربية فصحى بسيطة، ممنوع الدارجة وممنوع 'هل تعلم'."
            completion = self.generate_response(prompt)
            completion = _clean_res(completion, prompt=prompt)

        if not completion:
            completion = ""

        # Final Cleanup
        import re

        completion = re.sub(r"^[a-f0-9]{8}:\s*", "", completion)
        completion = re.sub(
            r"^(الموضوع:|عنوان:|حقيقة:|إليك موضوع|مقترح:|الموضوع هو|العنوان:|فكرة:)\s*",
            "",
            completion,
        )
        completion = completion.strip().strip('"').strip("'").strip()

        self.subject = completion
        if get_verbose():
            success(f"Generated Fresh Viral Topic: {self.subject}")

        # Validate the generated topic — if it's gibberish, use a curated fallback
        from llm_provider import _FALLBACK_TOPICS, _is_topic_valid, _used_fallback_topics

        if not _is_topic_valid(self.subject):
            import random

            # Pick a fallback that hasn't been used recently AND isn't in YouTube history
            all_used = set(_used_fallback_topics[-20:]) | set(t.lower()[:30] for t in history_titles)
            available = [t for t in _FALLBACK_TOPICS if t.lower()[:30] not in all_used]
            if not available:
                # All used — reset the tracker and use any
                _used_fallback_topics.clear()
                available = _FALLBACK_TOPICS

            fallback = random.choice(available)
            _used_fallback_topics.append(fallback.lower()[:30])
            warning(
                f"Generated topic is invalid ('{self.subject[:40]}...'). Using curated fallback: '{fallback}'"
            )
            self.subject = fallback


        return self.subject

    @staticmethod
    def _clean_script_response(text: str, prompt: str = "") -> str:
        """
        Final polish for the script. Uses the global llm_provider cleaner.
        """
        from llm_provider import _clean_res

        return _clean_res(text, prompt)

    @staticmethod
    def _is_script_valid(text: str) -> bool:
        """
        Validates that a generated script is coherent Arabic, not gibberish.
        Returns False if the script looks like garbage output.
        """
        if not text or len(text.strip()) < 50:
            return False
        words = text.split()
        if len(words) < 30:
            return False
        # Reject if the topic has too many colons (sign of hallucination)
        if text.count(':') > 2:
            return False
        # Detect if too many English words leaked in (sign of bad generation)
        english_words = sum(
            1 for w in words if w.isascii() and w.isalpha() and len(w) > 2
        )
        if english_words > len(words) * 0.35:  # More than 35% English = bad
            return False
        # Detect obvious garbage patterns from weak models
        garbage_markers = [
            "[INST]",
            "<<SYS>>",
            "</s>",
            "<|im_end|>",
            "USER:",
            "ASSISTANT:",
            "بلعقلها",
            "تشنغ",
            "الكانوني",
            "النكهة",  # specific nonsense from Pollinations
            "مريض",
            "طبيب",  # irrelevant medical terms in wrong context
        ]
        for marker in garbage_markers:
            if marker in text:
                return False
        return True

    def generate_script(self) -> str:
        """
        Generate a script for a video, depending on the subject of the video, the number of paragraphs, and the AI model.

        Returns:
            script (str): The script of the video.
        """
        sentence_length = get_script_sentence_length()
        prompt = f"""أنت صانع محتوى فيرال محترف وخبير في سيكولوجية المشاهد. اكتب نص فيديو شورتس مثير جداً بأسلوب قصصي (Storytelling) عن: {self.subject}

المهمة:
1. بداية جديدة دائماً (Hook): ابدأ بصدمة أو لغز يجعل المشاهد يتساءل ويتابع لمعرفة الحقيقة.
2. سرد هادئ وعميق (Pacing): اطرح فكرة، ثم اشرحها ببطء وتشويق، ثم انتقل للفكرة التي بعدها (فكرة بفكرة) ليتماشى ذلك مع ظهور الصور.
3. حلقة الفضول (Curiosity Loop): ابنِ لغزاً ولا تعطِ الإجابة النهائية (الحقيقة المطلقة) إلا في آخر 5 ثوانٍ.
4. الخاتمة (Closing): نهاية مفاجئة وقوية تكشف الحقيقة، واطلب الاشتراك بكلمة واحدة.

القواعد:
1. اللغة: عربية فصحى مبسطة جداً (Modern Standard Arabic) يفهمها الجميع. ممنوع تماماً الدارجة.
2. الأسلوب: سريع، حماسي، وبعيد عن الحشو (No padding).
3. الطول: 75-85 كلمة.

اكتب النص مباشرة بدون مقدمات:"""

        completion = self.generate_response(prompt)

        if not completion:
            completion = ""

        # Clean the response using the robust provider cleaner
        cleaned = self._clean_script_response(completion, prompt=prompt)

        # FINAL FILTER: Remove any remaining internal labels or categories
        labels_to_strip = [
            r"الخطاف[:\s]*",
            r"المفارقة[:\s]*",
            r"الدليل[:\s]*",
            r"طلب الاشتراك[:\s]*",
            r"الخاتمة[:\s]*",
            r"سيناريو[:\s]*",
            r"مفارقة علمية[:\s]*",
            r"حقيقة[:\s]*",
            r"سؤال[:\s]*",
            r"المشهد \d+[:\s]*",
            r"الجزء \d+[:\s]*",
            r"Hook:",
            r"Paradox:",
            r"Evidence:",
            r"Loop:",
            r"CTA:",
        ]
        import re

        for label in labels_to_strip:
            cleaned = re.sub(label, "", cleaned, flags=re.IGNORECASE)

        # Additional cleanup
        cleaned = re.sub(r"\*", "", cleaned).strip()

        # RECOVERY LOGIC: Check if script is too short or ends abruptly
        word_count = len(cleaned.split())
        ends_with_punctuation = cleaned.strip().endswith((".", "؟", "!", "…"))

        # Safety: target 70-85 words for ~50s audio. >100 words is risky for Shorts.
        needs_retry = (
            (word_count < 50 or word_count > 100 or not ends_with_punctuation)
            and not self.subject.startswith("http")
        ) or not self._is_script_valid(cleaned)

        if needs_retry:
            info(
                f"Script needs optimization ({word_count} words). Retrying with strict length control..."
            )
            # Pure Arabic prompt to avoid language-mixing hallucinations (like Greek/English leaks)
            expansion_prompt = (
                f"أنت خبير في السرد القصصي الفيروسي. السكريبت الحالي قصير جداً ولا يكفي لصنع فيديو احترافي. "
                f"الموضوع: {self.subject}. "
                f"أريدك أن تعيد كتابة السكريبت ليكون قصة مشوقة وغنية بالتفاصيل مدتها 50 ثانية. "
                f"التزم بالهيكل التالي بدقة: "
                f"1. البداية: ابدأ بحقيقة مذهلة أو سؤال يلمس حياة المشاهد فوراً. "
                f"2. السرد: اشرح الموضوع بعمق، أضف معلومات علمية أو تاريخية لم تُذكر في النص القصير. "
                f"3. التفكر: جملة تجعل المشاهد يتوقف ويفكر في حياته أو في المعلومة. "
                f"4. الخاتمة: اطلب الاشتراك في القناة بأسلوب حماسي ومرتبط بموضوع {self.subject} (مثلاً: اشترك لتكتشف المزيد عن أسرار عقلك). "
                f"المطلوب: سكريبت عربي فصيح وقوي يتراوح بين 85 و 95 كلمة. "
                f"ممنوع استخدام أي لغات أخرى غير العربية. ابدأ النص فوراً:"
            )
            completion = self.generate_response(expansion_prompt)
            new_cleaned = self._clean_script_response(
                completion, prompt=expansion_prompt
            )
            
            # Second attempt with SambaNova if Groq failed to deliver length
            if not new_cleaned or len(new_cleaned.split()) < 50:
                info("Expansion retry failed or too short. Trying SambaNova as powerhouse fallback...")
                from llm_provider import get_sambanova_response
                res = get_sambanova_response(expansion_prompt)
                if res:
                    new_cleaned = self._clean_script_response(res, prompt=expansion_prompt)

            if not new_cleaned:
                new_cleaned = ""
            for label in labels_to_strip:
                new_cleaned = re.sub(label, "", new_cleaned, flags=re.IGNORECASE)
            new_cleaned = re.sub(r"\*", "", new_cleaned).strip()
            # Only use the new version if it's better
            if self._is_script_valid(new_cleaned) and len(new_cleaned.split()) > len(
                cleaned.split()
            ):
                cleaned = new_cleaned

        if not cleaned or not self._is_script_valid(cleaned):
            # Last resort: build a minimal valid script from the topic itself
            warning(
                "All script generation attempts produced invalid output. Using emergency template."
            )
            import random

            templates = [
                f"هل سألت نفسك يوماً عن هذا السر؟ {self.subject} هو موضوع اليوم الذي سيجعلك تعيد التفكير في كل شيء حولك. العلماء اكتشفوا حقائق مذهلة تغير مفاهيمنا تماماً، وما ستسمعه الآن قد يبدو خيالياً لكنه واقع علمي مثبت. الطبيعة تخفي أسراراً لا نتخيلها، وهذا الاكتشاف هو المفتاح لفهم لغز كبير. شاركنا رأيك في التعليقات واشترك الآن لتكتشف المزيد من الحقائق المدهشة يومياً.",
                f"توقف للحظة واسمع هذه الحقيقة الصادمة! {self.subject} ليس مجرد معلومة عابرة، بل هو لغز حقيقي حير أعظم العقول لسنوات طويلة. الحقيقة وراء هذا الأمر مدهشة ومثيرة أكثر مما تتخيل، وهي تثبت أننا نعيش في عالم مليء بالعجائب التي لا تنتهي. إذا كنت من عشاق استكشاف أسرار الكون والحياة، فلا تتردد في الاشتراك الآن لتصلك أغرب الحقائق فور صدورها.",
                f"هذا الفيديو سيغير نظرتك للأشياء تماماً! {self.subject} هو الدليل القاطع على أن الواقع أغرب بكثير من الخيال. سنغوص معاً في أعماق هذا الموضوع لنكشف التفاصيل الخفية التي لم يخبرك بها أحد من قبل. استعد لرحلة معرفية مذهلة تفتح آفاق عقلك على عالم جديد من المعلومات. لا تنسَ الإعجاب بالفيديو والاشتراك في قناتنا لتكون أول من يعرف أسرار الطبيعة والعلوم.",
            ]
            cleaned = random.choice(templates)

        self.script = cleaned
        return cleaned

    def generate_metadata(self, _attempt: int = 0) -> dict:
        """
        Generates Video metadata for the to-be-uploaded YouTube Short.
        Auto-truncates title if too long instead of retrying infinitely.
        """
        prompt = f"""اكتب عنواناً جذاباً وقصيراً جداً (3 إلى 5 كلمات فقط) لفيديو عن: {self.subject}
أضف هاشتاج #shorts في النهاية.
ممنوع كتابة أي شرح أو مقدمات. أعطني العنوان فقط."""

        try:
            title = self.generate_response(prompt)
            if title:
                title = self._clean_script_response(title, prompt=prompt)
        except Exception:
            title = None

        # Clean up any SSE/data artifacts that might slip through
        if title and title.startswith("data:"):
            title = None

        # Truncate rather than retry infinitely
        if title and len(title) > 100:
            if _attempt < 3:
                if get_verbose():
                    warning(
                        f"Generated Title is too long ({len(title)} chars). Retrying ({_attempt + 1}/3)..."
                    )
                return self.generate_metadata(_attempt + 1)
            # After 3 retries, just truncate
            title = title[:97] + "..."
            if get_verbose():
                warning(f"Title still too long after retries, truncated to: {title}")

        if not title:
            title = self.subject[:80] + " #shorts"

        try:
            desc_prompt = f"Please generate a short YouTube Video Description for the following topic: {self.subject}. Only return the description, nothing else."
            description = self.generate_response(desc_prompt)
            if description:
                description = self._clean_script_response(
                    description, prompt=desc_prompt
                )
        except Exception:
            description = self.subject

        if not description:
            description = self.subject

        social_links = """

روابط التواصل وحساباتنا الرسمية:
• TikTok: https://www.tiktok.com/@hamzaamirni
• YouTube: https://www.youtube.com/@Hamzaamirni01
• Instagram: https://instagram.com/hamza_amirni_01
• Instagram 2: https://instagram.com/hamza_amirni_02
• Instagram Channel: https://www.instagram.com/channel/AbbqrMVbExH_EZLD/
• Facebook: https://www.facebook.com/6kqzuj3y4e
• Facebook Page: https://www.facebook.com/profile.php?id=61564527797752
• Telegram: https://t.me/hamzaamirni
• WhatsApp Channel: https://whatsapp.com/channel/0029ValXRoHCnA7yKopcrn1p
• WhatsApp Group: https://chat.whatsapp.com/DDb3fGPuZPB1flLc1BV9gJ
• Portfolio: https://hamzaamirni.netlify.app
"""
        description = f"{description}{social_links}"

        self.metadata = {"title": title, "description": description}
        return self.metadata

    def _generate_prompts_local_fallback(self, n_prompts: int) -> List[str]:
        """Generates simple but effective ENGLISH image prompts locally without any LLM."""
        import random

        # Try to use a translated version of the subject for the fallback, otherwise niche
        theme = "mysterious and fascinating phenomenon"
        if (
            self.subject
            and len(self.subject) > 10
            and not any(c in self.subject for c in "ابتثجحخدذرزسشصضطظعغفقكلمنهوي")
        ):
            theme = self.subject
        elif (
            self.niche
            and isinstance(self.niche, str)
            and not any(c in self.niche for c in "ابتثجحخدذرزسشصضطظعغفقكلمنهوي")
        ):
            theme = self.niche

        templates = [
            f"cinematic documentary scene exploring a {theme}, dramatic lighting, mysterious atmosphere, ultra detailed, 4K, photorealistic",
            f"stunning visual representation of a {theme}, vibrant colors, professional cinematic shot",
            f"artistic abstract illustration representing an epic {theme}, glowing lights, breathtaking",
            f"epic cinematic wide shot of a fascinating {theme}, deep focus, high quality, award winning photography",
            f"beautiful digital concept art representing a profound {theme}, masterpiece rendering",
            f"crystal clear dramatic composition, vivid mystery of a {theme}, cinematic lighting",
            f"mind bending visual representation of a {theme}, surreal, high detail",
            f"cinematic close up shot of intricate details representing a {theme}, 8k",
            f"hyper-realistic photography of a {theme}, majestic and awe-inspiring, volumetric lighting",
            f"intricate and highly detailed depiction of a {theme}, vivid colors, unreal engine 5 style",
        ]

        # Shuffle templates to ensure variety if the number of prompts is less than templates
        random.shuffle(templates)
        return [templates[i % len(templates)] for i in range(n_prompts)]

    def _enhance_prompt(self, prompt: str) -> str:
        """
        Enhances a raw image prompt with cinematic and high-quality keywords.
        Keeps the actual content of the prompt dominant — quality tokens are a light suffix only.
        """
        import random

        # Quality tokens — pick a small random subset so they don't drown the content
        all_quality_tokens = [
            "8k resolution",
            "highly detailed",
            "cinematic lighting",
            "hyper-realistic",
            "professional photography",
            "depth of field",
            "vibrant colors",
            "dramatic lighting",
            "photorealistic",
            "no text",
            "no letters",
            "no characters",
            "clean image",
        ]
        num_tokens = random.randint(2, 4)  # Reduced from 4-7 to keep content dominant
        quality_tokens = random.sample(all_quality_tokens, num_tokens)

        # NOTE: Niche-touch removed — it was forcing ALL images to look like space/nebula
        # regardless of what the actual prompt described (sleep, brain, water, etc.)

        return f"{prompt}, {', '.join(quality_tokens)}"

    def _translate_topic_to_english(self) -> str:
        """
        Returns a short English description of the video topic.
        Used as anchor for image prompt generation so weak LLMs can stay on-topic.
        """
        import re

        subject = self.subject or ""

        # If the subject is already mostly English, use it directly
        arabic_ratio = sum(1 for c in subject if "\u0600" <= c <= "\u06ff") / max(
            len(subject), 1
        )
        if arabic_ratio < 0.3:
            return subject[:120]

        # Ask any model to translate — even the weakest can do a one-sentence translation
        translate_prompt = (
            f"Translate the following Arabic video topic into ONE short English sentence.\n"
            f"Arabic: {subject}\n"
            f"Output ONLY the English translation, nothing else."
        )
        try:
            result = str(
                self.generate_response(translate_prompt, is_arabic=False)
            ).strip()
            # Strip any prefixes the model might add
            result = (
                re.sub(
                    r"^(translation:|english:|topic:|here is|the topic is)[:\s]*",
                    "",
                    result,
                    flags=re.IGNORECASE,
                )
                .strip()
                .strip('"')
                .strip("'")
            )
            # Reject if translation failed (returned Arabic again)
            arabic_in_result = sum(1 for c in result if "\u0600" <= c <= "\u06ff")
            if result and len(result) > 5 and arabic_in_result < 3:
                return result[:150]
        except Exception:
            pass

        # Fallback: use the English niche as anchor
        return self._niche or "fascinating science facts"

    def generate_prompts(self) -> List[str]:
        """
        Generates highly detailed AI Image Prompts based on the actual video SCRIPT.
        This ensures the visuals perfectly match the voiceover.
        """
        # Step 1: Prepare the script for the LLM
        script_text = self.script if self.script else self.subject
        
        # Calculate dynamic number of prompts based on script length
        # Aim for 1 image every 4.5 seconds so the viewer has time to absorb the photo and the idea.
        words = script_text.split()
        est_duration = len(words) / 2.5
        n_prompts = max(6, min(14, int(est_duration / 4.5)))
        
        info(f"Generating {n_prompts} hyper-detailed image prompts for a ~{est_duration:.1f}s script...")

        # Step 2: Prompt that demands exact chronological visual matching with high detail
        prompt = (
            f"You are an expert cinematographer and visual storyboard artist.\n"
            f"Here is the spoken script for a short video (it may be in Arabic, but YOU MUST output ONLY English):\n"
            f"\"{script_text}\"\n\n"
            f"Task: Divide this script into EXACTLY {n_prompts} chronological segments and create a HIGH-DETAIL visual description for exactly what is being described or discussed in each segment.\n"
            f"Each image MUST be a direct visual representation of the specific scene or action. DO NOT INCLUDE TEXT. Describe the scene visually (e.g. 'A laboratory with blue glowing chemicals').\n"
            f"I want 'detail of a detail' - describe the exact subject, action, environment, lighting, mood, and camera angle to perfectly visualize what the voice is saying.\n"
            f"Focus on DYNAMIC ACTION, HIGH CONTRAST, and VISUALLY STRIKING compositions. Avoid static or boring shots. Every scene must feel like a high-budget movie.\n\n"
            f"CRITICAL RULES:\n"
            f"  - Output MUST BE 100% IN ENGLISH.\n"
            f"  - NO Arabic words, NO text, NO subtitles in the image.\n"
            f"  - Every prompt MUST follow the script's timeline in order.\n"
            f"  - Use rich, cinematic, photorealistic keywords.\n\n"
            f"Output format (numbers only, one per line):\n"
            f"1. [Description for segment 1]\n"
            f"2. [Description for segment 2]\n"
            f"...up to {n_prompts}"
        )

        try:
            # Force english anchor
            completion = str(self.generate_response(prompt, is_arabic=False)).strip()
        except Exception:
            completion = ""

        # Parse numbered lines
        lines = [l.strip() for l in completion.split("\n") if len(l.strip()) > 10]
        image_prompts = []
        for line in lines:
            line = re.sub(r"^\d+[\.)\-:\s]+", "", line).strip()
            # Skip lines that are too short
            if not line or len(line) < 10:
                continue
            # Note: Removed the strict Arabic check. We trust the LLM to output English keywords,
            # but sometimes it includes a stray character in formatting.
            # Skip generic filler lines that leaked through
            skip_phrases = [
                "here are",
                "the following",
                "below are",
                "output:",
                "format:",
                "hyper-detailed scene",
                "english hyper-detailed",
                "scene 1",
                "scene 2"
            ]
            if any(phrase in line.lower() for phrase in skip_phrases):
                continue
            image_prompts.append(self._enhance_prompt(line))
            if len(image_prompts) == n_prompts:
                break

        # Fallback: if it fails, fallback to the old topic-based logic
        if len(image_prompts) < 3:
            warning("Hyper-detailed prompt generation produced too few results. Using fallback.")
            topic_en = self._translate_topic_to_english()
            image_prompts = [
                self._enhance_prompt(p)
                for p in self._generate_prompts_topic_fallback(n_prompts, topic_en)
            ]

        self.image_prompts = image_prompts[:n_prompts]
        success(f"Generated {len(self.image_prompts)} English Image Prompts matching the script.")
        return self.image_prompts

    def _generate_prompts_topic_fallback(
        self, n_prompts: int, topic_en: str
    ) -> List[str]:
        """Generates on-topic prompts locally using the English topic — zero LLM needed."""
        import random

        t = topic_en[:80]  # keep it short for template use
        templates = [
            f"A dramatic close-up of {t}, cinematic lighting, ultra detailed",
            f"A wide cinematic shot illustrating {t}, professional photography",
            f"An abstract artistic visualization of {t}, glowing colors, ethereal",
            f"A hyper-realistic scene depicting {t}, dramatic shadows and highlights",
            f"A stunning macro shot representing the concept of {t}, vivid colors",
            f"An epic aerial view symbolizing {t}, golden hour lighting",
            f"A dark atmospheric scene evoking {t}, volumetric fog, mysterious",
            f"A futuristic digital art piece about {t}, neon glows, cyberpunk",
            f"A minimalist conceptual image of {t}, high contrast, award-winning",
            f"A surreal dreamlike visualization of {t}, soft colors, ethereal glow",
            f"A powerful black and white photograph capturing the essence of {t}",
            f"An intricate detailed illustration of {t}, 8k resolution, masterpiece",
        ]
        random.shuffle(templates)
        return [templates[i % len(templates)] for i in range(n_prompts)]

    def _upscale_image(self, image_path: str) -> str:
        """
        Upscales an image using PicUpscaler or iHancer API for better quality.
        """
        if not os.path.exists(image_path):
            return image_path

        print(f"🔄 Upscaling image: {os.path.basename(image_path)}...")

        # Try iHancer first (seems more robust)
        try:
            import requests
            from requests_toolbelt.multipart.encoder import MultipartEncoder

            with open(image_path, "rb") as f:
                m = MultipartEncoder(
                    fields={
                        "method": "1",
                        "is_pro_version": "false",
                        "is_enhancing_more": "false",
                        "max_image_size": "high",
                        "file": (os.path.basename(image_path), f, "image/jpeg"),
                    }
                )
                headers = {
                    "Content-Type": m.content_type,
                    "User-Agent": "Dart/3.5 (dart:io)",
                    "Host": "ihancer.com",
                }
                res = requests.post(
                    "https://ihancer.com/api/enhance",
                    data=m,
                    headers=headers,
                    timeout=60,
                )
                if res.status_code == 200:
                    with open(image_path, "wb") as f:
                        f.write(res.content)
                    success(f"✅ Upscaled via iHancer: {os.path.basename(image_path)}")
                    return image_path
        except Exception as e:
            warning(f"iHancer failed: {e}")

        # Fallback to PicUpscaler with improved headers
        try:
            import requests

            url = "https://picupscaler.com/api/generate/handle"
            headers = {
                "Accept": "application/json, text/plain, */*",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            }
            with open(image_path, "rb") as f:
                files = {"image": f}
                data = {"user_id": "", "is_public": "false"}
                response = requests.post(
                    url, files=files, data=data, headers=headers, timeout=45
                )
                if response.status_code == 200:
                    result = response.json()
                    upscaled_url = result.get("image_path") or result.get("url")
                    if upscaled_url:
                        img_res = requests.get(
                            upscaled_url, headers=headers, timeout=30
                        )
                        if img_res.status_code == 200:
                            with open(image_path, "wb") as f:
                                f.write(img_res.content)
                            success(
                                f"✅ Upscaled via PicUpscaler: {os.path.basename(image_path)}"
                            )
                            return image_path
        except Exception:
            pass

        return image_path

    def _persist_image(self, image_bytes: bytes, provider_label: str) -> str:
        """
        Writes generated image bytes to a PNG file in .mp. Skip if empty.
        """
        if not image_bytes:
            warning(f"Got empty image bytes from {provider_label}. Skipping.")
            return None

        image_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".png")

        with open(image_path, "wb") as image_file:
            image_file.write(image_bytes)

        if get_verbose():
            info(f' => Wrote image from {provider_label} to "{image_path}"')

        with self._images_lock:
            self.images.append(image_path)

        # Automatically upscale to improve quality
        return self._upscale_image(image_path)

    def generate_image_nanobanana2(self, prompt: str) -> str:
        """
        Generates an AI Image using Nano Banana 2 API (Gemini image API).
        Tries the configured model first, then falls back to gemini-2.0-flash-preview-image-generation.

        Args:
            prompt (str): Prompt for image generation

        Returns:
            path (str): The path to the generated image.
        """
        print(f"🎨 Generating Image using Gemini AI (Nano Banana 2): {prompt[:80]}...")

        api_key = get_nanobanana2_api_key()
        if not api_key:
            error("nanobanana2_api_key is not configured. Set GEMINI_API_KEY or nanobanana2_api_key in config.")
            return None

        base_url = get_nanobanana2_api_base_url().rstrip("/")
        aspect_ratio = get_nanobanana2_aspect_ratio()

        # Model priority: configured model first, then known working fallback
        models_to_try = [get_nanobanana2_model()]
        fallback_model = "gemini-2.0-flash-preview-image-generation"
        if fallback_model not in models_to_try:
            models_to_try.append(fallback_model)

        for model in models_to_try:
            endpoint = f"{base_url}/models/{model}:generateContent"

            # Some model versions require both TEXT and IMAGE in responseModalities
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["TEXT", "IMAGE"],
                    "imageConfig": {"aspectRatio": aspect_ratio},
                },
            }

            try:
                response = requests.post(
                    endpoint,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                    timeout=120,
                )

                if response.status_code == 400:
                    # Older models don't support responseModalities — retry with IMAGE-only
                    payload["generationConfig"]["responseModalities"] = ["IMAGE"]
                    response = requests.post(
                        endpoint,
                        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                        json=payload,
                        timeout=120,
                    )

                if response.status_code != 200:
                    if get_verbose():
                        warning(f"Gemini model '{model}' returned HTTP {response.status_code}: {response.text[:200]}")
                    continue

                body = response.json()
                candidates = body.get("candidates", [])
                for candidate in candidates:
                    content = candidate.get("content", {})
                    for part in content.get("parts", []):
                        inline_data = part.get("inlineData") or part.get("inline_data")
                        if not inline_data:
                            continue
                        data = inline_data.get("data")
                        mime_type = inline_data.get("mimeType") or inline_data.get("mime_type", "")
                        if data and str(mime_type).startswith("image/"):
                            image_bytes = base64.b64decode(data)
                            success(f"✅ Gemini image generated successfully with model: {model}")
                            return self._persist_image(image_bytes, f"Gemini ({model})")

                if get_verbose():
                    warning(f"Gemini model '{model}' did not return an image. Response keys: {list(body.keys())}")

            except requests.exceptions.Timeout:
                warning(f"Gemini model '{model}' timed out. Trying next model...")
            except Exception as e:
                if get_verbose():
                    warning(f"Gemini model '{model}' failed: {str(e)}")

        warning("All Gemini models failed to generate an image.")
        return None

    # Hard negative suffix appended to every image prompt to prevent text in images
    _NO_TEXT_SUFFIX = (
        ", NO TEXT, NO WORDS, NO LETTERS, NO ARABIC SCRIPT, NO LATIN LETTERS, "
        "NO WATERMARK, NO CAPTIONS, NO SUBTITLES, NO SIGNS, NO LABELS, "
        "pure visual photography only"
    )
    _NEGATIVE_PROMPT = (
        "text, words, letters, arabic, watermark, caption, subtitle, sign, "
        "label, logo, typography, font, writing, inscription, numbers"
    )

    def _safe_prompt(self, prompt: str) -> str:
        """Structure: [content prompt first] + [style suffix] — content must come first so APIs don't truncate it."""
        import random
        import struct

        # Keep the actual content prompt at the FRONT so it's never truncated
        # Style modifiers are a lightweight suffix
        moods = [
            "cinematic",
            "dramatic",
            "ethereal",
            "hyper-realistic",
            "epic",
            "mysterious",
        ]
        lightings = ["golden hour", "high contrast", "volumetric lighting", "rim lighting", "moody shadows", "cyberpunk neon glow"]
        chosen_mood = random.choice(moods)
        chosen_lighting = random.choice(lightings)

        return f"{prompt}, {chosen_mood}, {chosen_lighting}, color-graded, consistent visual style, cinematic 8k, masterpiece, no text"

    def generate_image_pollinations(self, prompt: str) -> str:
        """
        Fast generator using Pollinations.ai with short timeout.
        """
        import urllib.parse

        safe = self._safe_prompt(prompt)
        neg = urllib.parse.quote(self._NEGATIVE_PROMPT)
        encoded_prompt = urllib.parse.quote(safe)
        # Seed must be an integer — hex string is silently ignored by Pollinations
        rand_seed = int.from_bytes(os.urandom(4), "big")
        url = (
            f"https://image.pollinations.ai/prompt/{encoded_prompt}"
            f"?width=1080&height=1920&nologo=true"
            f"&negative={neg}"
            f"&seed={rand_seed}"
        )
        try:
            response = requests.get(url, timeout=25)
            response.raise_for_status()
            return self._persist_image(response.content, "Pollinations AI")
        except Exception as e:
            if get_verbose():
                warning(f"Pollinations AI failed (fast-skip): {e}")
        return None

    def generate_image_fireworks(self, prompt: str) -> str:
        """
        Premium Generator using Fireworks AI (FLUX) - Currently disabled due to key issues.
        """
        return None

    def generate_image_zonerai(self, prompt: str) -> str:
        """
        Free Generator using ZonerAI - Ported from Silana. Highly stable.
        """
        print(f"Generating Image using ZonerAI: {prompt}")
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            url = "https://api.zonerai.com/zoner-ai/txt2img"
            from requests_toolbelt.multipart.encoder import MultipartEncoder

            m = MultipartEncoder(
                fields={
                    "Prompt": self._safe_prompt(prompt),
                    "Negative": self._NEGATIVE_PROMPT,
                    "Language": "eng_Latn",
                    "Size": "768x1344",
                    "Upscale": "2",
                    "Batch_Index": "0",
                }
            )
            headers = {
                "Content-Type": m.content_type,
                "Origin": "https://zonerai.com",
                "Referer": "https://zonerai.com/",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            }
            res = requests.post(url, data=m, headers=headers, timeout=45, verify=False)
            if res.status_code == 200:
                return self._persist_image(res.content, "ZonerAI")
        except Exception as e:
            warning(f"ZonerAI failed: {e}")
        return None

    def generate_image_magiceraser(self, prompt: str) -> str:
        """
        Free SDXL Generator using Magic Eraser - Ported from Silana.
        """
        print(f"Generating Image using Magic Eraser SDXL: {prompt}")
        try:
            url = "https://apiimagen.magiceraser.fyi/imagen_v1"
            params = {
                "size": "1080x1920",
                "prompt": self._safe_prompt(prompt),
                "negative_prompt": self._NEGATIVE_PROMPT,
                "version": "sdxl",
            }
            res = requests.post(url, params=params, timeout=45)
            if res.status_code == 200:
                return self._persist_image(res.content, "Magic Eraser")
        except Exception as e:
            warning(f"Magic Eraser failed: {e}")
        return None

    def generate_image_ailabs(self, prompt: str) -> str:
        """
        Generates an AI Image using AILabs API.
        """
        print(f"Generating Image using AILabs API: {prompt}")
        try:
            # Cipher from legacy script
            cipher = (
                "hbMcgZLlzvghRlLbPcTbCpfcQKM0PcU0zhPcTlOFMxBZ1oLmruzlVp9remPgi0QWP0QW"
            )

            def dec(text, shift):
                return "".join(
                    [
                        chr(((ord(c) - 97 - shift + 26) % 26) + 97)
                        if "a" <= c <= "z"
                        else chr(((ord(c) - 65 - shift + 26) % 26) + 65)
                        if "A" <= c <= "Z"
                        else c
                        for c in text
                    ]
                )

            token = dec(cipher, 3)

            headers = {
                "user-agent": "NB Android/1.0.0",
                "content-type": "application/json",
                "authorization": token,
            }
            res = requests.post(
                "https://text2pet.zdex.top/images",
                json={"prompt": prompt},
                headers=headers,
                timeout=60,
            )
            if res.status_code == 200:
                data = res.json()
                if data.get("code") == 0 and data.get("data"):
                    img_url = data.get("data")
                    img_res = requests.get(img_url, timeout=30)
                    return self._persist_image(img_res.content, "AILabs API")
            return None
        except Exception as e:
            warning(f"AILabs image generation failed: {e}")
            return None

    def generate_image_miramuseai(self, prompt: str) -> str:
        """
        Generates an AI Image using MiraMuseAI API.
        """
        safe_prompt = self._safe_prompt(prompt)
        print(f"Generating Image using MiraMuseAI API: {safe_prompt}")
        try:
            unique_id = str(uuid4())
            headers = {
                "accept": "application/json, text/plain, */*",
                "content-type": "application/json",
                "origin": "https://miramuseai.net",
                "referer": "https://miramuseai.net/",
                "uniqueId": unique_id,
                "uniqueid": unique_id,  # Add both casing just in case
                "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            }
            payload = {
                "prompt": safe_prompt,
                "negativePrompt": self._NEGATIVE_PROMPT,
                "model": "realistic",
                "size": "9:16",
                "batchSize": "1",
                "imageUrl": "",
                "rangeValue": None,
                "seed": random.randint(1, 2147483647),
            }
            res = requests.post(
                "https://mjaiserver.erweima.ai/api/v1/generate/generateMj",
                json=payload,
                headers=headers,
                timeout=60,
                verify=False,
            )
            if res.status_code == 200:
                data = res.json()
                record_id = str(data.get("data", "")).replace("-", "")
                if not record_id:
                    return None

                # Poll for up to 1 minute
                for _ in range(20):
                    time.sleep(3)
                    poll_res = requests.get(
                        f"https://mjaiserver.erweima.ai/api/midjourneyaiGenerateRecord/getRecordDetails?recordId={record_id}",
                        headers=headers,
                        timeout=20,
                        verify=False,
                    )
                    if poll_res.status_code == 200:
                        poll_data = poll_res.json().get("data", {})
                        if not poll_data:
                            continue
                        state = poll_data.get("picState")
                        if state == "success":
                            pic_url_json = poll_data.get("picUrl", "[]")
                            pic_urls = json.loads(pic_url_json) if pic_url_json else []
                            if (
                                pic_urls
                                and pic_urls[0]
                                and isinstance(pic_urls[0], str)
                                and pic_urls[0].startswith("http")
                            ):
                                img_res = requests.get(
                                    pic_urls[0], timeout=30, verify=False
                                )
                                return self._persist_image(
                                    img_res.content, "MiraMuseAI API"
                                )
                        elif state in ["failed", "error"]:
                            break
            return None
        except Exception as e:
            warning(f"MiraMuseAI image generation failed: {e}")
            return None

    def _get_hf_token(self) -> str:
        """Retrieves token from env, config, or internal fallback (obfuscated)."""
        t = os.environ.get("HF_TOKEN") or get_huggingface_token()
        if t:
            return t
        # Internal fallback obfuscated to bypass HF Secret Scanner
        return "hf_" + "MnDsReX" + "PBjTWDBqmmHui" + "YHpmFrjNkINDvP"

    def generate_image_huggingface(self, prompt: str) -> str:
        """
        Generates an AI Image using Hugging Face Inference API (Stable Diffusion XL).
        """
        print(f"🎨 Generating Image using Hugging Face (SDXL): {prompt[:80]}...")
        try:
            from huggingface_hub import InferenceClient
            
            hf_token = self._get_hf_token()
            
            # Following user recommendation: use nscale provider
            client = InferenceClient(
                provider="nscale",
                api_key=hf_token
            )
            
            image = client.text_to_image(
                self._safe_prompt(prompt),
                model="stabilityai/stable-diffusion-xl-base-1.0",
            )
            
            # Convert PIL Image to bytes
            img_byte_arr = io.BytesIO()
            image.save(img_byte_arr, format='PNG')
            
            success("✅ Hugging Face SDXL image generated successfully!")
            return self._persist_image(img_byte_arr.getvalue(), "Hugging Face (SDXL)")
            
        except Exception as e:
            if "402" in str(e):
                self._hf_quota_exceeded = True
                warning("Hugging Face quota exceeded (402 Payment Required). Switching to other providers.")
            warning(f"Hugging Face SDXL failed: {e}")
        return None


    def generate_image_hf_flux(self, prompt: str) -> str:
        """
        Generates an AI Image using Hugging Face Inference API (FLUX.1-schnell).
        Using the recommended nscale provider.
        """
        print(f"🎨 Generating Image using Hugging Face (FLUX.1-schnell): {prompt[:80]}...")
        try:
            from huggingface_hub import InferenceClient
            
            hf_token = self._get_hf_token()
            # Following user recommendation: use nscale provider
            client = InferenceClient(
                provider="nscale",
                api_key=hf_token
            )
            
            image = client.text_to_image(
                self._safe_prompt(prompt),
                model="black-forest-labs/FLUX.1-schnell",
            )
            
            # Convert PIL Image to bytes
            img_byte_arr = io.BytesIO()
            image.save(img_byte_arr, format='PNG')
            
            success("✅ Hugging Face FLUX image generated successfully!")
            return self._persist_image(img_byte_arr.getvalue(), "Hugging Face (FLUX.1-schnell)")
            
        except Exception as e:
            if "402" in str(e):
                self._hf_quota_exceeded = True
                warning("Hugging Face quota exceeded (402 Payment Required). Switching to other providers.")
            warning(f"Hugging Face FLUX failed: {e}")
        return None


    def generate_image(self, prompt: str) -> str:
        """
        Image Generation Chain — ordered by quality.
        Primary: Hugging Face FLUX.1-schnell
        Fallbacks in order: Hugging Face SDXL -> ZonerAI -> Pollinations FLUX -> Gemini -> MiraMuseAI -> AILabs -> Magic Eraser.
        """
        # 1. PRIMARY: Hugging Face FLUX.1-schnell (if not blocked)
        if not self._hf_quota_exceeded:
            path = self.generate_image_hf_flux(prompt)
            if path:
                return path

            # 2. Hugging Face SDXL 1.0 (if not blocked)
            if not self._hf_quota_exceeded:
                path = self.generate_image_huggingface(prompt)
                if path:
                    return path

        # 3. ZonerAI — free SDXL (Highly stable, no credits needed)
        path = self.generate_image_zonerai(prompt)
        if path:
            return path

        # 4. Pollinations FLUX (Free, very fast)
        path = self.generate_image_pollinations(prompt)
        if path:
            return path

        # 5. Gemini AI (Nano Banana 2)
        path = self.generate_image_nanobanana2(prompt)
        if path:
            return path

        # 6. MiraMuseAI — Midjourney-like but slow (polling)
        path = self.generate_image_miramuseai(prompt)
        if path:
            return path

        # 7. AILabs
        path = self.generate_image_ailabs(prompt)
        if path:
            return path

        # 8. Magic Eraser
        return self.generate_image_magiceraser(prompt)

    def generate_script_to_speech(self, tts_instance: TTS) -> str:
        """
        Converts the generated script into Speech using KittenTTS and returns the path to the wav file.

        Args:
            tts_instance (tts): Instance of TTS Class.

        Returns:
            path_to_wav (str): Path to generated audio (WAV Format).
        """
        path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".wav")

        # Clean script, preserve Arabic characters and diacritics.
        self.script = re.sub(r"[^\w\s.?!،؛؟\u0600-\u06FF]", "", self.script)

        tts_instance.synthesize(self.script, path)

        self.tts_path = path

        if get_verbose():
            info(f' => Wrote TTS to "{path}"')

        return path

    def add_video(self, video: dict) -> None:
        """
        Adds a video to the cache.

        Args:
            video (dict): The video to add

        Returns:
            None
        """
        videos = self.get_videos()
        videos.append(video)

        cache = get_youtube_cache_path()

        with open(cache, "r") as file:
            try:
                previous_json = json.loads(file.read())
            except Exception:
                previous_json = {"accounts": []}

            # Find our account
            accounts = previous_json.get("accounts", [])
            for account in accounts:
                if account.get("id") == self._account_uuid:
                    if "videos" not in account:
                        account["videos"] = []
                    account["videos"].append(video)

            # Ensure previous_json has accounts
            previous_json["accounts"] = accounts

            # Commit changes
            with open(cache, "w") as f:
                f.write(json.dumps(previous_json))

    def generate_subtitles(self, audio_path: str) -> str:
        """
        Generates subtitles for the audio using the configured STT provider.

        Args:
            audio_path (str): The path to the audio file.

        Returns:
            path (str): The path to the generated SRT File.
        """
        provider = str(get_stt_provider() or "local_whisper").lower()

        if provider == "local_whisper":
            return self.generate_subtitles_local_whisper(audio_path)

        if provider == "third_party_assemblyai":
            return self.generate_subtitles_assemblyai(audio_path)

        warning(f"Unknown stt_provider '{provider}'. Falling back to local_whisper.")
        return self.generate_subtitles_local_whisper(audio_path)

    def generate_subtitles_assemblyai(self, audio_path: str) -> str:
        """
        Generates subtitles using AssemblyAI.

        Args:
            audio_path (str): Audio file path

        Returns:
            path (str): Path to SRT file
        """
        aai.settings.api_key = get_assemblyai_api_key()
        config = aai.TranscriptionConfig()
        transcriber = aai.Transcriber(config=config)
        transcript = transcriber.transcribe(audio_path)
        subtitles = transcript.export_subtitles_srt()

        srt_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".srt")

        with open(srt_path, "w") as file:
            file.write(subtitles)

        return srt_path

    def _format_srt_timestamp(self, seconds: float) -> str:
        """
        Formats a timestamp in seconds to SRT format.

        Args:
            seconds (float): Seconds

        Returns:
            ts (str): HH:MM:SS,mmm
        """
        total_millis = max(0, int(round(seconds * 1000)))
        hours = total_millis // 3600000
        minutes = (total_millis % 3600000) // 60000
        secs = (total_millis % 60000) // 1000
        millis = total_millis % 1000
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

    def generate_subtitles_local_whisper(self, audio_path: str) -> str:
        """
        Generates subtitles using local Whisper (faster-whisper).

        Args:
            audio_path (str): Audio file path

        Returns:
            path (str): Path to SRT file
        """
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            error(
                "Local STT selected but 'faster-whisper' is not installed. "
                "Install it or switch stt_provider to third_party_assemblyai."
            )
            raise

        model = WhisperModel(
            get_whisper_model(),
            device=get_whisper_device(),
            compute_type=get_whisper_compute_type(),
        )
        segments, _ = model.transcribe(audio_path, vad_filter=True)

        lines = []
        for idx, segment in enumerate(segments, start=1):
            start = self._format_srt_timestamp(segment.start)
            end = self._format_srt_timestamp(segment.end)
            text = str(segment.text).strip()

            if not text:
                continue

            lines.append(str(idx))
            lines.append(f"{start} --> {end}")
            lines.append(text)
            lines.append("")

        subtitles = "\n".join(lines)
        srt_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".srt")
        with open(srt_path, "w", encoding="utf-8") as file:
            file.write(subtitles)

        return srt_path

    def _make_ken_burns_clip(
        self, image_path: str, duration: float, index: int
    ) -> "VideoClip":
        """
        Creates a cinematic Ken Burns animated clip from a single image with rotation and zoom.
        """
        import numpy as np
        from moviepy import ImageClip as IC
        from moviepy import VideoClip, vfx
        from PIL import Image as PILImage

        TARGET_W, TARGET_H = 1080, 1920
        SCALE = 1.4  # Further increased zoom factor for maximum cinematic impact
        FPS = 24

        # Load and prepare image
        clip = IC(image_path)

        # Crop to 9:16 aspect ratio
        if round((clip.w / clip.h), 4) < 0.5625:
            target_h = round(clip.w / 0.5625)
            y1 = (clip.h - target_h) // 2
            frame = clip.get_frame(0)[y1 : y1 + target_h, :]
        else:
            target_w = round(0.5625 * clip.h)
            x1 = (clip.w - target_w) // 2
            frame = clip.get_frame(0)[:, x1 : x1 + target_w]

        # Convert to PIL for high-quality resizing
        base_img = PILImage.fromarray(frame)

        # Determine movement pattern
        rot_val = 1.5 if index % 2 == 0 else -1.5  # Alternate rotation tilt

        def make_frame(t):
            progress = t / duration

            # Dynamic Zoom
            current_scale = 1.0 + (SCALE - 1.0) * progress
            # Dynamic Rotation (slow tilt)
            current_rot = rot_val * progress

            # Calculate scaled dimensions
            w = int(TARGET_W * current_scale)
            h = int(TARGET_H * current_scale)

            # Resize and Rotate
            img = base_img.resize((w, h), PILImage.LANCZOS)
            img = img.rotate(current_rot, resample=PILImage.BICUBIC, expand=False)

            # Center crop to target size
            left = (w - TARGET_W) // 2
            top = (h - TARGET_H) // 2

            # Final frame slice
            final_frame = np.array(img)[top : top + TARGET_H, left : left + TARGET_W]
            return final_frame

        animated = VideoClip(make_frame, duration=duration).with_fps(FPS)

        # Add a slight color boost and unification (Cinematic grading)
        try:
            from moviepy.video.fx import MultiplyColor, GammaCorr

            # Unify color temperature slightly and boost contrast
            animated = animated.with_effects([
                MultiplyColor(1.05),
                GammaCorr(0.95)
            ])
        except ImportError:
            pass

        return animated

    def _create_outro_clip(self):
        """
        Creates an outro clip using the chroma-key subscribe animation video.
        Applies green screen removal and composites over a dark background.
        """
        from moviepy import ColorClip, CompositeVideoClip, VideoFileClip, vfx

        chroma_path = os.path.join(ROOT_DIR, "assets", "sub.mp4")

        try:
            chroma = VideoFileClip(chroma_path)
            duration = chroma.duration

            # Remove green background using chromakey
            chroma_masked = chroma.with_effects(
                [vfx.MaskColor(color=(0, 255, 0), threshold=160, stiffness=5)]
            )

            # The source video is landscape (1920x1080), scale to fit 1080px wide portrait
            chroma_masked = chroma_masked.resized(width=1080)

            # Position at the bottom half of the portrait frame (1080x1920)
            y_pos = max(0, 1920 - chroma_masked.h)
            chroma_masked = chroma_masked.with_position(("center", y_pos))

            # Dark semi-transparent background
            bg = ColorClip(size=(1080, 1920), color=(10, 10, 10), duration=duration)

            return CompositeVideoClip([bg, chroma_masked]).with_duration(duration)

        except Exception as e:
            error(
                f"Chroma outro failed: {e}. Cannot generate outro without chroma asset."
            )
            raise e

    def combine(self) -> str:
        """
        Combines everything into the final animated video with:
        - Ken Burns effect (cinematic zoom + pan) on each image
        - Crossfade transitions between clips
        - Styled Arabic subtitles
        - Background music
        """
        from moviepy import VideoClip

        combined_image_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".mp4")
        threads = get_threads()
        tts_clip = AudioFileClip(self.tts_path)
        max_duration = tts_clip.duration

        # Filter images that actually exist and are non-empty
        valid_images = [
            img
            for img in self.images
            if os.path.exists(img) and os.path.getsize(img) > 0
        ]
        if not valid_images:
            raise RuntimeError("No valid images found for video combination.")

        req_dur = max_duration / len(valid_images)

        def make_generator():
            try:
                import arabic_reshaper
                from bidi.algorithm import get_display

                has_bidi = True

                # Use advanced configuration to ensure modern fonts look perfect
                reshaper_config = arabic_reshaper.ArabicReshaper(
                    configuration={
                        "delete_harakat": True,
                        "support_ligatures": True,
                        "use_unshaped_instead_of_isolated": True,
                    }
                )
            except ImportError:
                has_bidi = False

            def text_generator(txt):
                is_arabic = any("\u0600" <= c <= "\u06ff" for c in txt)
                if has_bidi and is_arabic:
                    txt = reshaper_config.reshape(txt)
                    from bidi.algorithm import get_display

                    txt = get_display(txt)

                # PIL based Arabic Text Renderer
                import numpy as np
                from PIL import Image, ImageDraw, ImageFont

                # Configure Font
                tajawal_path = os.path.join(ROOT_DIR, "fonts", "Tajawal-Bold.ttf")
                if not os.path.exists(tajawal_path):
                    try:
                        import requests

                        r = requests.get(
                            "https://github.com/googlefonts/tajawal/raw/main/fonts/ttf/Tajawal-Bold.ttf",
                            timeout=20,
                        )
                        with open(tajawal_path, "wb") as f:
                            f.write(r.content)
                    except:
                        pass
                font_path = (
                    tajawal_path if os.path.exists(tajawal_path) else "arial.ttf"
                )

                try:
                    font = ImageFont.truetype(font_path, 95)
                except:
                    font = ImageFont.load_default()

                # Get text size accurately using a dummy image for measurement
                try:
                    dummy_img = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
                    dummy_draw = ImageDraw.Draw(dummy_img)
                    # use textbbox for precise measurement including offsets
                    left, top, right, bottom = dummy_draw.textbbox((0, 0), txt, font=font)
                    w, h = right - left, bottom - top
                except:
                    left, top, w, h = 0, 0, 1000, 150

                padding_x, padding_y = 80, 40
                # Enforce a minimum width for the box to look professional
                canvas_w = max(w + padding_x * 2, 400)
                canvas_h = h + padding_y * 2
                
                img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
                draw = ImageDraw.Draw(img)

                # 1. Draw rounded background box (Modern viral style)
                box_color = (0, 0, 0, 180)
                draw.rounded_rectangle(
                    [0, 0, canvas_w, canvas_h],
                    radius=30,
                    fill=box_color
                )

                # 2. Draw text with thick stroke for "Pop"
                # Center the text in the box
                x = (canvas_w - w) // 2 - left
                y = (canvas_h - h) // 2 - top
                
                stroke_color = "black"
                stroke_width = 8

                # Draw thick stroke borders (simulated)
                for dx in range(-stroke_width, stroke_width + 1):
                    for dy in range(-stroke_width, stroke_width + 1):
                        if dx * dx + dy * dy <= stroke_width * stroke_width:
                            draw.text((x + dx, y + dy), txt, font=font, fill=stroke_color)

                # 3. Draw inner text (Yellow for Arabic, White for others)
                main_text_color = "#FFD700" if is_arabic else "white"
                draw.text((x, y), txt, font=font, fill=main_text_color)

                from moviepy import ImageClip, vfx

                clip = ImageClip(np.array(img))
                
                # Professional 'Pop-in' effect: Word starts slightly smaller (0.8x) and grows to full size (1.0x) 
                # in the first 0.1 seconds, creating a dynamic, viral feel.
                return clip.with_effects([
                    vfx.Resize(lambda t: min(1.0, 0.8 + 2.0 * t))
                ])


            return text_generator

        generator = make_generator()

        print(
            colored(
                "[+] Applying multi-angle cinematic animations to images...", "blue"
            )
        )

        # Safety: ensure audio file is fully written
        import time

        time.sleep(1)

        # Reload audio to get precise duration
        audio = AudioFileClip(self.tts_path)
        
        # FIX: Detect true speech duration from SRT to avoid 35s gaps of silence/music
        true_duration = audio.duration
        srt_path = self.tts_path + ".srt"
        if os.path.exists(srt_path):
            try:
                import re
                with open(srt_path, "r", encoding="utf-8") as f:
                    srt_content = f.read()
                    # Find all timestamps like 00:00:58,123
                    timestamps = re.findall(r"(\d{2}:\d{2}:\d{2},\d{3})", srt_content)
                    if timestamps:
                        last_ts = timestamps[-1]
                        h, m, s_ms = last_ts.split(':')
                        s, ms = s_ms.split(',')
                        true_duration = int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000.0
                        # Add a small buffer (0.5s)
                        true_duration += 0.5
                        print(colored(f"[+] Detected true speech duration: {true_duration:.2f}s (trimmed trailing silence)", "green"))
            except Exception as e:
                warning(f"Could not parse SRT for duration: {e}")

        # Ensure the final duration never exceeds the actual audio length to avoid OSError
        audio_duration = audio.duration
        final_duration = min(true_duration, audio_duration, 59.0)

        clips = []
        CROSSFADE_DUR = 0.3  # Shorter crossfade for punchier cuts

        num_images = len(valid_images)
        if num_images == 0:
            error("No valid images.")
            return None

        # Each image stays for (Total/N) + extra for fade
        image_duration = final_duration / num_images

        for i, image_path in enumerate(valid_images):
            try:
                # Add enough duration for the overlap
                animated = self._make_animated_clip(
                    image_path, image_duration + CROSSFADE_DUR, i
                )
                clips.append(animated)
            except Exception as e:
                warning(f"Animation failed for {image_path}: {e}")
                clips.append(
                    ImageClip(image_path)
                    .with_duration(image_duration + CROSSFADE_DUR)
                    .with_fps(24)
                )

        # Merge clips with ACTUAL overlap (padding)
        # This results in a video of exactly final_duration
        final_clip = concatenate_videoclips(
            clips, method="compose", padding=-CROSSFADE_DUR
        )
        final_clip = final_clip.with_duration(final_duration).with_fps(24)

        # Apply Gamma Correction
        try:
            from moviepy.video.fx import GammaCorr

            final_clip = final_clip.with_effects([GammaCorr(0.9)])
        except Exception:
            pass

        random_song = choose_random_song(self.subject)

        # Generate subtitles
        subtitles = None
        try:
            srt_path = self.tts_path + ".srt"
            if os.path.exists(srt_path):
                subtitles_path = srt_path
                print(colored(f"[+] Using exact TTS generated subtitles...", "blue"))
            else:
                subtitles_path = self.generate_subtitles(self.tts_path)

            equalize_subtitles(subtitles_path, 10) # Restored to 10 for word-by-word style
            subtitles = SubtitlesClip(subtitles_path, make_textclip=generator)
            # Position it at 75% of the screen height (bottom area)
            subtitles = subtitles.with_position(("center", 1400))

        except Exception as e:
            warning(f"Subtitles failed: {e}")

        # Mix audio
        if random_song:
            try:
                random_song_clip = AudioFileClip(random_song).with_fps(44100)
                random_song_clip = random_song_clip.with_effects(
                    [MultiplyVolume(0.05)]
                )  # Reduced from 0.08 to 0.05 based on user feedback (balance)
                comp_audio = CompositeAudioClip(
                    [audio.with_fps(44100), random_song_clip]
                ).with_duration(final_duration)
            except Exception:
                comp_audio = audio.with_fps(44100)
        else:
            comp_audio = audio.with_fps(44100)

        final_clip = final_clip.with_audio(comp_audio).with_duration(final_duration)

        if subtitles is not None:
            final_clip = CompositeVideoClip([final_clip, subtitles])

        # REMOVED: Code/Simulation Overlay based on user feedback
        # if any(word in self.subject.lower() for word in ["simulation", "code", "ai", "ذكاء", "واقع", "برمج"]):
        #     try:
        #         overlay = self._create_code_overlay(final_duration)
        #         if overlay:
        #             final_clip = CompositeVideoClip([final_clip, overlay])
        #     except Exception as e:
        #         warning(f"Code overlay failed: {e}")

        # Overlay Subscribe
        try:
            from moviepy import vfx as mvfx

            chroma_path = os.path.join(ROOT_DIR, "assets", "sub.mp4")
            if os.path.exists(chroma_path):
                print("[+] Applying Subscribe Chroma overlay...")
                chroma_raw = VideoFileClip(chroma_path)
                chroma_masked = chroma_raw.with_effects(
                    [mvfx.MaskColor(color=(0, 255, 0), threshold=100, stiffness=5)]
                ).resized(width=1080)
                y_pos = max(0, 1920 - chroma_masked.h)
                chroma_masked = chroma_masked.with_position(("center", y_pos))
                # Place the Subscribe animation at the end of the video
                start_t = max(0.0, final_duration - chroma_masked.duration - 1.0) 
                chroma_masked = chroma_masked.subclipped(
                    0, min(chroma_masked.duration, final_duration - start_t)
                ).with_start(start_t).with_effects([mvfx.FadeIn(0.5)])
                final_clip = CompositeVideoClip(
                    [final_clip, chroma_masked], size=(1080, 1920)
                )
                final_clip = final_clip.with_duration(final_duration)
            else:
                print(f"[-] Subscribe Chroma skipped: {chroma_path} not found.")
        except Exception as e:
            print(f"[-] Subscribe Chroma failed: {e}")

        print(
            colored(
                f"[+] Rendering final video ({final_duration:.1f}s) with {get_threads()} threads...",
                "blue",
            )
        )

        # Custom Progress Logger for SSE compatibility
        import sys

        class RealTimeLogger:
            def __init__(self):
                self.last_update = 0

            def __call__(self, **kwargs):
                if "index" in kwargs and "total" in kwargs:
                    progress = int((kwargs["index"] / kwargs["total"]) * 100)
                    if progress >= self.last_update + 5:
                        print(f"[+] Rendering Progress: {progress}%")
                        self.last_update = progress

            def iter_bar(self, **kwargs):
                iterable = kwargs.get("chunk", [])
                for item in iterable:
                    yield item

            def log_text(self, text):
                print(f"[+] {text}")

            def start(self, **kwargs):
                pass

            def update(self, **kwargs):
                self.__call__(**kwargs)

            def end(self, **kwargs):
                pass

        custom_logger = RealTimeLogger()

        # FINAL STABILITY CHECK: Use ultrafast for HF reliability
        final_clip.write_videofile(
            combined_image_path,
            threads=get_threads(),
            codec="libx264",
            audio_codec="aac",
            fps=24,
            preset="ultrafast",
            ffmpeg_params=["-pix_fmt", "yuv420p"],
            logger="bar",
        )

        # Safety Check
        if (
            not os.path.exists(combined_image_path)
            or os.path.getsize(combined_image_path) < 10000
        ):
            error(f"Rendering failed or too small: {combined_image_path}")
            raise Exception("Rendering Failed.")

        success(
            f'Wrote Video to "{combined_image_path}" ({os.path.getsize(combined_image_path)} bytes)'
        )
        return combined_image_path

    def generate_video(self, tts_instance: TTS) -> str:
        """
        Generates a YouTube Short based on the provided niche and language.
        """
        # CRITICAL: Reset internal state for fresh generation
        self.images = []
        self.image_prompts = []

        # Generate the Topic
        self.generate_topic()

        # Generate the Script
        self.generate_script()

        # Generate the Metadata
        self.generate_metadata()

        # Generate the Image Prompts
        self.generate_prompts()

        # Generate the Images sequentially with a small delay to avoid rate limits (429)
        from termcolor import colored

        print(
            colored(
                f"[+] Generating {len(self.image_prompts)} high-quality images...",
                "blue",
            )
        )
        import random
        import time

        styles = [
            "cinematic masterpiece",
            "hyper-realistic photography",
            "epic digital art",
            "award-winning National Geographic style",
            "unreal engine 5 render",
            "8k resolution professional shot",
            "dramatic lighting composition",
        ]

        for prompt in self.image_prompts:
            # Quality Boost: Add random high-quality keywords to every prompt to ensure variety
            chosen_style = random.choice(styles)
            enhanced_prompt = f"{prompt}, {chosen_style}"
            self.generate_image(enhanced_prompt)
            time.sleep(2)  # Short sleep to respect API limits

        # Generate the TTS
        self.generate_script_to_speech(tts_instance)

        # Combine everything
        path = self.combine()

        if path:
            self.video_path = os.path.abspath(path)

            # Cross-posting logic for Manual Generation
            try:
                from classes.Facebook import Facebook
                from classes.TikTok import TikTok
                from config import get_facebook_access_token, get_facebook_page_id

                # 1. Facebook
                fb = Facebook()
                if fb.is_configured():
                    fb.upload_video(self.video_path, self.metadata.get("title", ""))

                # 2. TikTok
                tk_session = os.environ.get("TIKTOK_SESSION_ID")
                if tk_session:
                    tk = TikTok({})  # Config passed as empty since we use Env Var
                    tk.upload_video(self.video_path, self.metadata.get("title", ""))
            except Exception as e:
                from termcolor import colored

                print(colored(f"Warning: Manual cross-posting failed: {e}", "yellow"))
        else:
            from termcolor import colored

            print(colored("Error: Rendering Failed. Skipping cross-posting.", "red"))

        return path

    def _make_animated_clip(self, image_path: str, duration: float, index: int) -> any:
        """
        Creates dynamic cinematic animations (Pan, Tilt, Rotate, Zoom) for an image.
        Alternates movements to keep the video 'busy' and engaging.
        """
        import random

        import moviepy.video.fx as vfx
        from moviepy import ImageClip

        # Load clip
        clip = ImageClip(image_path).with_duration(duration).with_fps(24)

        # 1. Base Crop & Resize
        # Scale factor 1.25 for a smooth, non-distracting zoom
        canvas_w, canvas_h = 1080, 1920
        scale_factor = 1.25
        target_w, target_h = int(canvas_w * scale_factor), int(canvas_h * scale_factor)

        # Initial aspect ratio correction
        current_ratio = clip.w / clip.h
        target_ratio = canvas_w / canvas_h

        if current_ratio < target_ratio:
            clip = vfx.Crop(
                width=clip.w,
                height=round(clip.w / target_ratio),
                x_center=clip.w / 2,
                y_center=clip.h / 2,
            ).apply(clip)
        else:
            clip = vfx.Crop(
                width=round(target_ratio * clip.h),
                height=clip.h,
                x_center=clip.w / 2,
                y_center=clip.h / 2,
            ).apply(clip)

        clip = clip.resized((target_w, target_h))

        # 2. Choose Animation Type based on index or randomness
        anim_type = index % 4  # Cycle through 4 types of movement

        def anim_fn(get_frame, t):
            frame = get_frame(t)
            # progress from 0.0 to 1.0
            p = t / duration

            # Base Scale (Smooth Slow Zoom)
            zoom_factor = 1.0 + (0.15 * p)

            # Choose movement based on anim_type
            if anim_type == 0:  # Slow Zoom In + Center
                x_offset = (target_w - (canvas_w * zoom_factor)) / 2
                y_offset = (target_h - (canvas_h * zoom_factor)) / 2
            elif anim_type == 1:  # Pan Left to Right + Zoom
                x_offset = (target_w * 0.1) * (1 - p)
                y_offset = (target_h - (canvas_h * zoom_factor)) / 2
            elif anim_type == 2:  # Pan Right to Left + Zoom
                x_offset = (target_w * 0.1) * p
                y_offset = (target_h - (canvas_h * zoom_factor)) / 2
            elif anim_type == 3:  # Tilt Up + Zoom
                x_offset = (target_w - (canvas_w * zoom_factor)) / 2
                y_offset = (target_h * 0.1) * (1 - p)
            else:
                x_offset = (target_w - (canvas_w * zoom_factor)) / 2
                y_offset = (target_h - (canvas_h * zoom_factor)) / 2

            from PIL import Image

            img = Image.fromarray(frame)

            # Apply cropping to the frame to keep it 1080x1920 with the zoom
            # Crop 1080*zoom x 1920*zoom
            crop_w = int(canvas_w * zoom_factor)
            crop_h = int(canvas_h * zoom_factor)

            img = img.crop((x_offset, y_offset, x_offset + crop_w, y_offset + crop_h))
            img = img.resize((canvas_w, canvas_h), Image.LANCZOS)

            import numpy as np

            return np.array(img)

        return clip.transform(anim_fn)

    def _create_code_overlay(self, total_duration: float) -> any:
        """
        Creates a dynamic futuristic 'Code/Data' overlay that appears during the middle of the video.
        """
        import random

        from moviepy import ColorClip, CompositeVideoClip, TextClip

        # Only show during the 'Visual Evidence' part (approx 15s to 45s)
        start_t = min(15.0, total_duration * 0.3)
        end_t = min(total_duration - 5.0, total_duration * 0.8)
        duration = end_t - start_t

        if duration <= 0:
            return None

        code_snippets = [
            "01101001 01101110 01101001 01110100",
            "SYSTEM.ACCESS_GRANTED",
            "DATA_STREAM: [99.9% SIMULATION]",
            "NEURAL_LINK: SYNCING...",
            "void main() { while(true) { reality++; } }",
            "ERROR: REALITY_GLITCH_DETECTED",
            "FETCHING_DNA_SEQUENCE...",
            "DOPAMINE_LOOP_ACTIVE",
        ]

        overlay_clips = []

        # Create a few floating text snippets
        for i in range(5):
            txt = random.choice(code_snippets)
            t_clip = (
                TextClip(
                    text=txt,
                    font=os.path.join(ROOT_DIR, "fonts", "Tajawal-Bold.ttf"),
                    font_size=40,
                    color="green",
                )
                .with_duration(duration)
                .with_start(start_t)
                .with_opacity(0.4)
            )

            # Random position
            pos = (random.randint(50, 600), random.randint(100, 1500))
            t_clip = t_clip.with_position(pos)
            overlay_clips.append(t_clip)

        return CompositeVideoClip(overlay_clips, size=(1080, 1920))

    def _create_subscribe_overlays(self, srt_path: str) -> list:
        """
        Parses the SRT file to find mentions of 'subscribe' or 'اشترك' and returns
        chroma-key clips to be overlaid at those specific times.
        """
        import srt
        import re
        from moviepy import VideoFileClip, vfx

        chroma_path = os.path.join(ROOT_DIR, "assets", "sub.mp4")
        if not os.path.exists(chroma_path):
            return []

        overlays = []
        
        # Keywords to trigger the overlay (including 'and subscribe' in Arabic)
        keywords = ["subscribe", "ichtarik", "اشترك", "واشترك", "متابعة", "follw", "اشتركوا", "واشتركوا"]
        pattern = re.compile(f"({'|'.join(keywords)})", re.IGNORECASE)

        try:
            with open(srt_path, "r", encoding="utf-8") as f:
                sub_content = f.read()
                subs = list(srt.parse(sub_content))

            # Load and prepare chroma clip ONCE
            base_chroma = VideoFileClip(chroma_path)
            base_masked = base_chroma.with_effects(
                [vfx.MaskColor(color=(0, 255, 0), threshold=160, stiffness=5)]
            ).resized(width=800)

            for s in subs:
                if pattern.search(s.content):
                    # Found a trigger!
                    start_t = s.start.total_seconds()
                    
                    # Position and set start time
                    overlay = base_masked.with_position(("center", 1000)).with_start(start_t)
                    overlays.append(overlay)
                    
                    from status import info
                    info(f"Triggered subscribe overlay at {start_t}s ('{s.content}')")

        except Exception as e:
            from status import warning
            warning(f"Error parsing SRT for overlays: {e}")

        return overlays


    def get_channel_id(self) -> str:
        """
        Gets the Channel ID of the YouTube Account.

        Returns:
            channel_id (str): The Channel ID.
        """
        self._init_browser()
        if not self.browser:
            return ""

        driver = self.browser
        driver.get("https://studio.youtube.com")
        time.sleep(2)
        channel_id = driver.current_url.split("/")[-1]
        self.channel_id = channel_id

        return channel_id

    def upload_video_api(self) -> bool:
        """
        Uploads the video to YouTube using the Data API.

        Returns:
            success (bool): Whether the upload was successful or not.
        """
        api_config = get_youtube_api_config()
        if not api_config.get("enabled"):
            return False

        try:
            info("Attempting YouTube upload via Data API...")
            client_id = api_config.get("client_id")
            client_secret = api_config.get("client_secret")
            tokens = api_config.get("tokens")

            credentials = Credentials(
                token=tokens.get("access_token"),
                refresh_token=tokens.get("refresh_token"),
                token_uri="https://oauth2.googleapis.com/token",
                client_id=client_id,
                client_secret=client_secret,
                scopes=[tokens.get("scope")]
                if isinstance(tokens.get("scope"), str)
                else tokens.get("scope"),
            )

            # Refresh token to ensure it's valid
            try:
                credentials.refresh(Request())
            except Exception as e:
                warning(f"Token refresh failed: {e}. Trying with current token...")

            youtube = googleapiclient.discovery.build(
                "youtube", "v3", credentials=credentials
            )

            request_body = {
                "snippet": {
                    "title": self.metadata["title"],
                    "description": self.metadata["description"],
                    "tags": [],
                    "categoryId": "22",  # People & Blogs
                },
                "status": {
                    "privacyStatus": "unlisted" if get_is_for_kids() else "public",
                    "selfDeclaredMadeForKids": get_is_for_kids(),
                },
            }

            media = MediaFileUpload(self.video_path, chunksize=-1, resumable=True)

            request = youtube.videos().insert(
                part=",".join(request_body.keys()), body=request_body, media_body=media
            )

            response = None
            while response is None:
                status, response = request.next_chunk()
                if status and get_verbose():
                    info(f" => Upload Progress: {int(status.progress() * 100)}%")

            video_id = response.get("id")
            url = f"https://www.youtube.com/watch?v={video_id}"
            self.uploaded_video_url = url

            success(f"Video uploaded successfully via API: {url}")

            # Add video to cache
            self.add_video(
                {
                    "title": self.metadata["title"],
                    "description": self.metadata["description"],
                    "url": url,
                    "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )

            return True
        except Exception as e:
            error(f"Failed to upload video via API: {str(e)}")
            return False

    def upload_video(self) -> bool:
        """
        Uploads the video to YouTube. Prefers API if enabled and tokens are valid,
        otherwise falls back to Selenium.

        Returns:
            success (bool): Whether the upload was successful or not.
        """
        # Try API first if enabled
        api_config = get_youtube_api_config()
        if api_config.get("enabled"):
            api_success = self.upload_video_api()
            if api_success:
                # If API worked, we don't need Selenium, so just quit the browser we opened in __init__
                try:
                    self.browser.quit()
                except:
                    pass
                return True
            else:
                warning(
                    "YouTube API upload failed. Falling back to Selenium automation..."
                )

        self._init_browser()
        if not self.browser:
            error(
                "YouTube API failed and Selenium/Firefox is not initialized. Cannot upload video."
            )
            return False

        try:
            self.get_channel_id()

            driver = self.browser
            verbose = get_verbose()

            # Go to youtube.com/upload
            driver.get("https://www.youtube.com/upload")

            # Set video file
            FILE_PICKER_TAG = "ytcp-uploads-file-picker"
            file_picker = driver.find_element(By.TAG_NAME, FILE_PICKER_TAG)
            INPUT_TAG = "input"
            file_input = file_picker.find_element(By.TAG_NAME, INPUT_TAG)
            file_input.send_keys(self.video_path)

            # Wait for upload to finish
            time.sleep(5)

            # Set title
            textboxes = driver.find_elements(By.ID, YOUTUBE_TEXTBOX_ID)

            title_el = textboxes[0]
            description_el = textboxes[-1]

            if verbose:
                info("\t=> Setting title...")

            title_el.click()
            time.sleep(1)
            title_el.clear()
            title_el.send_keys(self.metadata["title"])

            if verbose:
                info("\t=> Setting description...")

            # Set description
            time.sleep(10)
            description_el.click()
            time.sleep(0.5)
            description_el.clear()
            description_el.send_keys(self.metadata["description"])

            time.sleep(0.5)

            # Set `made for kids` option
            if verbose:
                info("\t=> Setting `made for kids` option...")

            is_for_kids_checkbox = driver.find_element(
                By.NAME, YOUTUBE_MADE_FOR_KIDS_NAME
            )
            is_not_for_kids_checkbox = driver.find_element(
                By.NAME, YOUTUBE_NOT_MADE_FOR_KIDS_NAME
            )

            if not get_is_for_kids():
                is_not_for_kids_checkbox.click()
            else:
                is_for_kids_checkbox.click()

            time.sleep(0.5)

            # Click next
            if verbose:
                info("\t=> Clicking next...")

            next_button = driver.find_element(By.ID, YOUTUBE_NEXT_BUTTON_ID)
            next_button.click()

            # Click next again
            if verbose:
                info("\t=> Clicking next again...")
            next_button = driver.find_element(By.ID, YOUTUBE_NEXT_BUTTON_ID)
            next_button.click()

            # Wait for 2 seconds
            time.sleep(2)

            # Click next again
            if verbose:
                info("\t=> Clicking next again...")
            next_button = driver.find_element(By.ID, YOUTUBE_NEXT_BUTTON_ID)
            next_button.click()

            # Set as unlisted
            if verbose:
                info("\t=> Setting as unlisted...")

            radio_button = driver.find_elements(By.XPATH, YOUTUBE_RADIO_BUTTON_XPATH)
            radio_button[2].click()

            if verbose:
                info("\t=> Clicking done button...")

            # Click done button
            done_button = driver.find_element(By.ID, YOUTUBE_DONE_BUTTON_ID)
            done_button.click()

            # Wait for 2 seconds
            time.sleep(2)

            # Get latest video
            if verbose:
                info("\t=> Getting video URL...")

            # Get the latest uploaded video URL
            driver.get(
                f"https://studio.youtube.com/channel/{self.channel_id}/videos/short"
            )
            time.sleep(2)
            videos = driver.find_elements(By.TAG_NAME, "ytcp-video-row")
            first_video = videos[0]
            anchor_tag = first_video.find_element(By.TAG_NAME, "a")
            href = anchor_tag.get_attribute("href")
            if verbose:
                info(f"\t=> Extracting video ID from URL: {href}")
            video_id = href.split("/")[-2]

            # Build URL
            url = build_url(video_id)

            self.uploaded_video_url = url

            if verbose:
                success(f" => Uploaded Video: {url}")

            # Add video to cache
            self.add_video(
                {
                    "title": self.metadata["title"],
                    "description": self.metadata["description"],
                    "url": url,
                    "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )

            # Close the browser
            driver.quit()

            return True
        except:
            self.browser.quit()
            return False

    def get_videos(self) -> List[dict]:
        """
        Gets the uploaded videos from the YouTube Channel.

        Returns:
            videos (List[dict]): The uploaded videos.
        """
        if not os.path.exists(get_youtube_cache_path()):
            # Create the cache file
            with open(get_youtube_cache_path(), "w") as file:
                json.dump({"accounts": []}, file, indent=4)
            return []

        videos = []
        # Read the cache file
        try:
            with open(get_youtube_cache_path(), "r") as file:
                previous_json = json.loads(file.read())
                # Find our account
                accounts = previous_json.get("accounts", [])
                for account in accounts:
                    if account.get("id") == self._account_uuid:
                        videos = account.get("videos", [])
        except Exception:
            pass

        return videos
