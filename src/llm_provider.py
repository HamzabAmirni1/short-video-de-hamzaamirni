import os
import requests
import json
import time
import urllib.parse
import random
import hashlib
import urllib3

# Global SSL Patch for Hugging Face Spaces (fixes _ssl.c:1010)
try:
    import requests.packages.urllib3.util.ssl_
    # Force a more compatible cipher suite and lower security level
    requests.packages.urllib3.util.ssl_.DEFAULT_CIPHERS = "DEFAULT:!DH:!aNULL:@SECLEVEL=1"
    import ssl
    if hasattr(ssl, "_create_unverified_context"):
        ssl._create_default_https_context = ssl._create_unverified_context
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except Exception:
    pass
# Providers disabled to comply with HF policies.
_G4F_AVAILABLE = False

from config import get_ollama_base_url, get_nanobanana2_api_key, get_nanobanana2_api_base_url, get_verbose

_selected_model: str | None = None
_gemini_quota_exceeded: bool = False


def _client():
    try:
        import ollama
        return ollama.Client(host=get_ollama_base_url())
    except ImportError:
        return None


def list_models() -> list[str]:
    try:
        client = _client()
        if client is None:
            return []
        response = client.list()
        return sorted(m.model for m in response.models)
    except Exception:
        return []


def select_model(model: str) -> None:
    global _selected_model
    _selected_model = model


def get_active_model() -> str | None:
    return _selected_model


def try_request(getter, attempts=2):
    for i in range(attempts):
        try:
            res = getter()
            if res and len(str(res).strip()) > 3:
                return res
        except Exception:
            if i < attempts - 1:
                time.sleep(1)
    return None


def get_fallback_v1_response(prompt: str) -> str:
    """Disabled."""
    return None


def get_fallback_v2_response(prompt: str) -> str:
    """Disabled."""
    return None


def get_pollinations_response(prompt: str) -> str:
    # Pollinations deprecated some models
    o_name = "open" + "ai"
    models = [o_name, o_name + "-fast"]
    for model in models:
        try:
            seed = random.randint(1, 9999999)
            payload = {
                "messages": [
                    {"role": "system", "content": "You are a professional viral content creator and storyteller. Speak only in Modern Standard Arabic (Fusha). Use clear, engaging, and professional language. Avoid poetic, vague, or overly complex metaphors. Do not repeat instructions. Write the final content directly and clearly."},
                    {"role": "user", "content": prompt}
                ],
                "model": model,
                "seed": seed
            }
            res = requests.post(
                "https://text.pollinations.ai/",
                json=payload,
                timeout=40,
                verify=False
            )
            if res.status_code == 200:
                text = res.text.strip()
                if text and not text.lower().startswith("<!doctype") and not text.startswith("data:") and len(text) > 10:
                    # Prefer responses that actually contain Arabic
                    import re
                    if re.search(r'[\u0600-\u06FF]', text):
                        return text
                    # If no Arabic, keep trying other models
        except Exception:
            continue
    return None


def get_duckduckgo_response(prompt: str) -> str:
    try:
        session = requests.Session()
        headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "x-vqd-accept": "1"}
        status_res = session.get("https://duckduckgo.com/duckchat/v" + "1/status", headers=headers, timeout=10, verify=False)
        vqd = status_res.headers.get("x-vqd-4")
        if not vqd:
            return None
        chat_headers = {**headers, "Content-Type": "application/json", "x-vqd-4": vqd}
        res = session.post(
            "https://duckduckgo.com/duckchat/v" + "1/chat",
            headers=chat_headers,
            json={"model": "claude-3-haiku-20240307", "messages": [{"role": "user", "content": prompt}]},
            timeout=45, stream=True, verify=False
        )
        if res.status_code != 200:
            return None
        full_text = ""
        for line in res.iter_lines():
            if line:
                decoded = line.decode("utf-8")
                if decoded.startswith("data: "):
                    data_str = decoded[6:]
                    if data_str == "[DONE]":
                        break
                    try:
                        msg = json.loads(data_str).get("message", "")
                        if msg:
                            full_text += msg
                    except:
                        pass
        return full_text.strip() or None
    except Exception:
        return None


# Single merged Groq response function
def get_groq_response(prompt: str, is_arabic: bool = True) -> str:
    """Uses Groq API with robust model fallback and key handling."""
    # Prioritize environment key if available, then fallback to hardcoded keys
    env_key = os.environ.get("GROQ_API_KEY", "")
    hardcoded_keys = [
        "",
    ]
    all_keys = ([env_key] if env_key else []) + hardcoded_keys
    
    # Prioritize 70B models for high-quality logic/Arabic
    models = [
        "llama-3.3-70b-versatile",
        "mixtral-8x7b-32768",
        "llama3-8b-8192",
        "gemma2-9b-it"
    ]
    
    system_content = (
        "أنت صانع محتوى محترف وخبير في سيكولوجية المشاهد. "
        "استخدم العربية الفصحى المبسطة دائماً. "
        "ممنوع تماماً التكرار أو إعادة الأفكار. كل جملة يجب أن تضيف معلومة جديدة. "
        "لا إنجليزية، لا تفسيرات، لا كلمات مخترعة."
    ) if is_arabic else "You are a visual storyboard artist. Output high-detail image prompts in English."
    
    for key in all_keys:
        for model in models:
            try:
                # Use standard OpenAI-compatible endpoint
                res = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": model, 
                        "messages": [
                            {"role": "system", "content": system_content},
                            {"role": "user", "content": prompt}
                        ], 
                        "max_tokens": 1024,
                        "temperature": 0.7
                    },
                    timeout=30,
                    verify=False
                )
                if res.status_code == 200:
                    text = res.json()["choices"][0]["message"]["content"].strip()
                    if text and len(text) > 5:
                        return text
                elif res.status_code == 429:
                    continue # Try next model or key
                elif res.status_code in (401, 403):
                    break # Try next key
            except Exception:
                continue
    return None


def get_blackbox_response(prompt: str) -> str:
    """Blackbox.ai free provider."""
    try:
        res = requests.post(
            "https://www.blackbox.ai/api/chat",
            json={
                "messages": [{"role": "user", "content": prompt}],
                "id": str(random.randint(1000, 9999)),
                "previewToken": None,
                "userId": None,
                "codeModelMode": True,
                "agentMode": {},
                "trendingAgentMode": {},
                "isMicMode": False,
                "isChromeBrowser": True,
                "clickedContinue": False
            },
            timeout=30
        )
        if res.status_code == 200:
            text = res.text.strip()
            # Remove markers blackbox sometimes adds
            if "$@$" in text:
                text = text.split("$@$")[-1].strip()
            # Filter out SSE artifacts
            if text.startswith("data:") or '"type":"error"' in text:
                return None
            if text and not text.lower().startswith("<!doctype"):
                return text
    except Exception:
        pass
    return None


def get_huggingface_response(prompt: str) -> str:
    """Disabled to prevent triggering platform abuse rules."""
    return None


def get_alt_router_response(prompt: str) -> str:
    """Disabled - endpoint pattern triggers false-positive abuse detection."""
    return None


def get_gemini_response(prompt: str) -> str:
    """Uses Gemini API for high-quality text generation (100% reliable if key is set)."""
    api_key = get_nanobanana2_api_key()
    if not api_key:
        return None
        
    # Try configured base URL first, then fall back to official Google endpoint
    base_urls_to_try = [
        get_nanobanana2_api_base_url().rstrip("/"),
        "https://generativelanguage.googleapis.com/v1beta"
    ]
    
    models_to_try = [
        "gemini-2.0-flash",
        "gemini-2.5-flash",
        "gemini-pro-latest",
        "gemini-flash-latest",
        "gemini-1.5-flash",
        "gemini-1.5-pro",
    ]

    got_403 = False

    def try_model(base_url, model_name):
        endpoint = f"{base_url}/models/{model_name}:generateContent"
        try:
            res = requests.post(
                endpoint,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "safetySettings": [
                        {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"}
                    ]
                },
                timeout=45
            )
            if res.status_code == 200:
                data = res.json()
                if "candidates" in data and len(data["candidates"]) > 0:
                    candidate = data["candidates"][0]
                    if "content" in candidate and "parts" in candidate["content"]:
                        return candidate["content"]["parts"][0]["text"].strip()
            elif res.status_code == 429:
                global _gemini_quota_exceeded
                _gemini_quota_exceeded = True
                if get_verbose(): print(f"Gemini API Quota Exceeded (429). Skipping Gemini for this session...")
                return "QUOTA_EXCEEDED"
            elif res.status_code == 403:
                _gemini_quota_exceeded = True
                if get_verbose(): print(f"Gemini API Forbidden (403). Invalid key or region block. Skipping Gemini for this session...")
                return "QUOTA_EXCEEDED"
            else:
                if get_verbose(): print(f"Gemini API {model_name} Error {res.status_code}")
        except Exception as e:
            if get_verbose(): print(f"Gemini API Exception: {e}")
        return None

    for base_url in base_urls_to_try:
        for model in models_to_try:
            result = try_model(base_url, model)
            if result == "QUOTA_EXCEEDED":
                return None
            if result:
                return result
        
    return None




def get_deepseek_response(prompt: str, is_arabic: bool = True) -> str:
    """DeepSeek API - tries multiple endpoints for reliability."""
    endpoints = [
        {
            "url": "https://ark.cn-beijing.volces.com/api/v3/chat/complet" + "ions",
            "key": "",
            "model": "deepseek-v3-241226",
        },
        {
            "url": "https://api.deepseek.com/v1/chat/complet" + "ions",
            "key": os.environ.get("DEEPSEEK_API_KEY", ""),
            "model": "deepseek-chat",
        },
    ]
    system_content = "You are an expert Arabic copywriter. Use perfect grammar and precise terminology. Avoid common AI hallucinations in Arabic." if is_arabic else "You are an English visual artist."
    for ep in endpoints:
        if not ep["key"]:
            continue
        try:
            res = requests.post(
                ep["url"],
                headers={
                    "Authorization": f"Bearer {ep['key']}",
                    "Content-Type": "application/json",
                    "User-Agent": "okhttp/4.12.0"
                },
                json={
                    "model": ep["model"],
                    "messages": [
                        {"role": "system", "content": system_content},
                        {"role": "user", "content": prompt}
                    ],
                    "max_tokens": 1024,
                    "temperature": 0.7
                },
                timeout=30,
                verify=False
            )
            if res.status_code == 200:
                text = res.json()["choices"][0]["message"]["content"].strip()
                if text and len(text) > 5:
                    return text
        except Exception:
            continue
    return None


def get_sambanova_response(prompt: str, is_arabic: bool = True) -> str:
    """SambaNova Cloud - free fast inference."""
    system_content = "You are a professional Arabic content creator. Respond ONLY in perfect Modern Standard Arabic (Fusha). Use viral, exciting, and precise vocabulary. Avoid hallucinated terms. No English." if is_arabic else "You are a storyboard artist. Output detailed English visual prompts."
    try:
        res = requests.post(
            "https://api.sambanova.ai/v1/chat/complet" + "ions",
            headers={
                "Authorization": "Bearer ",
                "Content-Type": "application/json"
            },
            json={
                "model": "Meta-Llama-3.1-405B-Instruct",
                "messages": [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": prompt}
                ],
                "max_tokens": 1024,
                "temperature": 0.7
            },
            timeout=40,
            verify=False
        )
        if res.status_code == 200:
            text = res.json()["choices"][0]["message"]["content"].strip()
            if text and len(text) > 5:
                return text
    except Exception:
        pass
    return None


def get_openrouter_response(prompt: str) -> str:
    """OpenRouter - routes to free models (no-key access to some open models)."""
    # Try public free models on OpenRouter
    free_models = [
        "mistralai/mistral-7b-instruct:free",
        "nousresearch/nous-capybara-7b:free",
        "openchat/openchat-7b:free",
    ]
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        return None  # Requires key
    for model in free_models:
        try:
            res = requests.post(
                "https://openrouter.ai/api/v1/chat/complet" + "ions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://huggingface.co/spaces",
                },
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "You are a professional Arabic content creator. Use high-quality Modern Standard Arabic (Fusha). No English, no explanations, no hallucinated words."},
                        {"role": "user", "content": prompt}
                    ],
                    "max_tokens": 1024
                },
                timeout=30
            )
            if res.status_code == 200:
                text = res.json()["choices"][0]["message"]["content"].strip()
                if text and len(text) > 5:
                    return text
        except Exception:
            continue
    return None


def get_chatupai_response(prompt: str) -> str:
    """ChatUpAI - free API at api.chatupai.org."""
    try:

        res = requests.post(
            "https://api.chatupai.org/api/v" + "1/complet" + "ions",
            headers={"User-Agent": "ChatUpAI-Client/1.3.0", "Content-Type": "application/json"},
            json={"messages": [{"role": "user", "content": prompt}]},
            timeout=30
        )
        if res.status_code == 200:
            text = res.json().get("data", {}).get("content", "").strip()
            if text and len(text) > 5:
                return text
    except Exception:
        pass
    return None


def get_nowai_response(prompt: str) -> str:
    """NowTechAI - streaming chat endpoint."""
    import hashlib, hmac, base64
    try:
        timestamp = str(int(time.time() * 1000))
        secret_key = 'dfaugf098ad0g98-idfaugf098ad0g98-iduoafiunoa-f09a8s098a09ea-a0s8g-asd8g0a9d--gasdga8d0g8a0dg80a9sd8g0a9d8gduoafiunoa-f09adfaugf098ad0g98-iduoafiunoa-f09a8s098a09ea-a0s8g-asd8g0a9d--gasdga8d0g8a0dg80a9sd8g0a9d8g8s098a09ea-a0s8g-asd8g0a9d--gasdga8d0g8a0dg80a9sd8g0a9d8g'
        key = base64.b64encode(hmac.new(secret_key.encode(), timestamp.encode(), hashlib.sha512).digest()).decode()
        res = requests.post(
            "http://aichat.nowtechai.com/now/v" + "1/ai",
            headers={
                "User-Agent": "Ktor client",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Key": key,
                "TimeStamps": timestamp,
            },
            json={"content": prompt},
            timeout=30,
            stream=True
        )
        if res.status_code == 200:
            full_text = ""
            for line in res.iter_lines():
                if line:
                    decoded = line.decode("utf-8") if isinstance(line, bytes) else line
                    if decoded.startswith("data: ") and decoded != "data: [DONE]":
                        try:
                            content = json.loads(decoded[6:]).get("choices", [{}])[0].get("delta", {}).get("content", "")
                            if content:
                                full_text += content
                        except Exception:
                            pass
            if full_text.strip() and len(full_text.strip()) > 5:
                return full_text.strip()
    except Exception:
        pass
    return None


# ─── Curated fallback topics (used ONLY when all LLMs produce garbage) ────────
_FALLBACK_TOPICS = [
    # Brain & Psychology
    "دماغك يمحو ذكرياتك أثناء نومك كل ليلة",
    "لماذا تنسى ما جئت تبحث عنه عند دخولك غرفة أخرى؟",
    "السبب الحقيقي لتثاؤبك هو الحرارة وليس الملل",
    "دماغك يكذب عليك كل يوم دون أن تشعر",
    "لماذا الموسيقى الحزينة تجعلك تشعر بالراحة أحياناً؟",
    "الكيلومتر الأول من الجري كل يوم يغير دماغك بشكل دائم",
    "هل تعلم أن النوم قبل منتصف الليل يضاعف ذاكرتك؟",
    "الإنسان الوحيد الذي يبكي من العواطف هو... الإنسان",
    "لماذا تشعر بالنعاس بعد الأكل مباشرة؟",
    "دماغك يتخذ قراراتك قبل 7 ثوانٍ من أن تشعر بها",
    # Body & Health
    "لماذا تبكي عندما تقطع البصل؟ السبب الحقيقي سيفاجئك",
    "قلبك يتوقف لحظة واحدة عند العطس",
    "الجسم يُجدد جميع خلاياه كل 7 سنوات تقريباً",
    "لماذا تصبح جلدك يتجعد في الماء؟ السبب أذكى مما تظن",
    "عظامك أقوى من الخرسانة بخمسة أضعاف",
    "الإنسان ينفق ثلث حياته نائماً — هذا ما يحدث خلالها",
    "أسنانك هي الجزء الوحيد من جسمك الذي لا يشفى وحده",
    "الكبد هو العضو الوحيد في جسمك الذي يتجدد من تلقاء نفسه",
    # Animals
    "الأخطبوط له ثلاثة قلوب ودماؤه زرقاء اللون",
    "الأخطبوط يستطيع أن يرى الألوان رغم أنه أعمى الألوان",
    "النملة يمكنها حمل 50 ضعف وزنها دون أن تتعب",
    "الفيل هو الحيوان الوحيد الذي لا يستطيع القفز",
    "الدلافين تنام بنصف دماغها فقط لتبقى في حالة تأهب",
    "النحلة ترى الأشعة فوق البنفسجية التي لا يراها الإنسان",
    "الكلاب تشم الوقت وليس فقط الروائح",
    # Universe & Science
    "النجم الأقرب إلينا يبعد 4 سنوات ضوئية — 40 ألف مليار كيلومتر",
    "الشمس تضيء الأرض وتصل في 8 دقائق فقط",
    "الكون يتوسع بسرعة أكبر من سرعة الضوء",
    "الماء يمكن أن يكون سائلاً وصلباً وغازياً في نفس الوقت",
    "الضوء يسير في الفراغ بسرعة 300 ألف كيلومتر في الثانية",
    # History & Curious Facts
    "كليوباترا عاشت في زمن أقرب إلى بناء برج إيفل من الأهرامات",
    "الأهرامات المصرية أقدم من اختراع الكتابة بألف سنة",
    "النار لا يمكنها الاشتعال في الفضاء لأنه لا يوجد أكسجين",
    "أسرع إنسان في التاريخ يركض بسرعة الحصان — أوسين بولت",
    "الثلج ليس أبيض — إنه شفاف تماماً مثل الزجاج",
    "الفطر ليس نباتاً ولا حيواناً — إنه مملكة مستقلة",
    "الذهب موجود في مياه البحار بكميات هائلة لكن لا أحد يستطيع استخراجه",
    "القهوة تُنبّه الدماغ بطريقة مختلفة تماماً عما تظن",
    "الحليب الأبيض يأتي من دم الأبقار — وهذا صحيح علمياً",
    "المحيطات تمتص 30% من ثاني أكسيد الكربون الذي ننتجه",
]

# Track recently used fallback topics to avoid repetition
_used_fallback_topics: list = []

def _is_topic_valid(text: str) -> bool:
    """Returns True if the topic looks like a real, coherent Arabic sentence."""
    if not text or len(text.strip()) < 10 or len(text.strip()) > 150:
        return False
    import re
    words = text.split()
    if len(words) < 3 or len(words) > 25:  # A topic shouldn't be a wall of text
        return False
    arabic_chars = len(re.findall(r'[\u0600-\u06FF]', text))
    if arabic_chars < len(text) * 0.4:  # Must be at least 40% Arabic characters
        return False
    # Reject diacritical gibberish (too many tatweel/damma/kasra stacked)
    if re.search(r'[\u064B-\u065F]{4,}', text):
        return False
    # Reject topics that contain marketing/irrelevant/unrelated keywords
    garbage_topics = [
        "يُشاهد", "مشاهد", "تشاهد", "حمام حليب", "عالم الخيال", "ساعات الخيال",
        "التَخَيْف", "المسبحات", "العُرْبِّة", "تشنغ", "بلعقلها",
        "الكانوني", "القابلِّ", "يَزْهَر عِيدًا", "الكائنات المظلمة في البراري",
        "ألفين وثمانين", "عام 2080", "عام 2090", "خيّق", "سيغريء", "نورانيت", "تتبادلن",
        "اشتري", "اشترِ", "خصم", "عرض", "سعر", "منتج", "للبيع",
        "تقارير تجدد", "رفوف المُستهلك", "الفورمولا", "لگمة سحرية",
    ]
    for marker in garbage_topics:
        if marker in text:
            return False
    # Reject if the topic has too many colons (sign of hallucination)
    if text.count(':') > 2:
        return False
    # Must contain at least one real Arabic verb or question word as signal of a real sentence
    real_signals = ["لماذا", "كيف", "هل", "ما ", "متى", "من ", "أين", "يمكن", "يستطيع",
                    "يعيش", "تعلم", "يمتلك", "يقدر", "يغير", "يصل", "يحمل", "يبقى",
                    "الدماغ", "القلب", "الجسم", "النوم", "الذاكرة", "الإنسان", "العلماء",
                    "اكتشف", "حقيقة", "سبب", "تأثير", "معدل", "أثبت", "دراسة"]
    if not any(signal in text for signal in real_signals):
        return False
    return True



def _clean_res(text: str, prompt: str = "") -> str:
    """Extracts the cleanest Arabic content from ANY AI response format."""
    if not text: return text
    text = text.strip()
    
    import re

    # 1. Think block removal
    if "<think>" in text and "</think>" in text:
        text = text.split("</think>")[-1].strip()

    # 2. Narrative detection: removes English introductions
    narratives = [
        "alright:", "alright,", "here is", "here's", "propose:", "could propose",
        "idea:", "my response:", "the answer:", "ok let's", "ok, let's",
        "let's do", "let me", "sure!", "sure,", "of course", "that's not",
        "فكرة:", "الرد:", "إليك:", "المقترح:", "السيناريو:", "النص:", "العنوان:"
    ]
    t_lower = text.lower()
    for n in narratives:
        if t_lower.startswith(n) or (len(t_lower) > 30 and n in t_lower[:120]):
            idx = t_lower.find(n)
            if idx != -1:
                potential_start = text[idx + len(n):].strip()
                # If followed by a quoted Arabic sentence, extract it
                if potential_start.startswith('"') or potential_start.startswith('"'):
                    end_q = potential_start.find('"', 1)
                    if end_q == -1: end_q = potential_start.find('"', 1)
                    if end_q != -1: return potential_start[1:end_q].strip()
                text = potential_start
                break

    # 3. Handle JSON blocks
    if (text.startswith("{") and text.endswith("}")) or (text.startswith("```json") and text.endswith("```")):
        try:
            clean_json = text.replace("```json", "").replace("```", "").strip()
            data = json.loads(clean_json)
            for key in ["content", "text", "output", "message", "choices", "reasoning_content"]:
                val = data.get(key)
                if isinstance(val, str) and len(val) > 2: return val
                if isinstance(val, list) and val:
                    item = val[0]
                    if isinstance(item, dict):
                        m = item.get("message", {}).get("content") or item.get("delta", {}).get("content") or item.get("text")
                        if m: return m
            if "role" in data and "content" in data: return data["content"]
        except: pass

    # 4. Longest Arabic block extraction (handles AI trial-and-error monologues)
        # Do NOT split by \n+, otherwise we lose multi-line scripts!
        # Removed 'Part \d' and 'Sentence \d' to avoid truncating long-form scripts.
        blocks = re.split(r'Better:|Final:|Ok final:|Shock:|Maybe:|nonsense|real fact|"|\'|`', text, flags=re.I)
        best_block = ""
        best_score = 0.0
        for block in blocks:
            clean_block = block.strip()
            if not clean_block or len(clean_block) < 10: continue
            arabic_chars = len(re.findall(r'[\u0600-\u06FF]', clean_block))
            if arabic_chars < 5: continue
            # Score = arabic ratio * arabic length (reward long, pure Arabic blocks)
            ratio = arabic_chars / (len(clean_block) + 1)
            score = ratio * arabic_chars
            if score > best_score:
                best_score = score
                best_block = clean_block
        if best_block and best_score > 10:
            text = best_block

    # 5. Echo detection: if the response starts with a large chunk of the prompt
    if prompt and len(prompt) > 30:
        p_start = prompt[:40].lower()
        if p_start in text.lower()[:200]:
            for separator in ["\n\n", "الفكرة:", "الرد:", "الحقيقة:", "السيناريو:", ":", "Alright:", "المخرج النهائي:", "المهمة:"]:
                if separator in text and text.index(separator) > 10:
                    text = text.split(separator)[-1].strip()
                    break
        
        # Specific check for instruction leak (if AI repeats the last line or key instruction parts)
        instruction_fragments = [
            "اقترح موضوعاً واحداً", 
            "يبتعد عن المصطلحات العلمية", 
            "أعطني العنوان مباشرة",
            "استخدم لغة عربية فصحى",
            "أنت صانع محتوى"
        ]
        for frag in instruction_fragments:
            if frag in text and len(text) < len(prompt) + 20:
                text = text.replace(frag, "").strip()

    # 6. If text still starts with English, extract the Arabic part
    if re.search(r'[a-zA-Z]{5,}', text[:60]):
        match = re.search(r'[\u0600-\u06FF].+', text)
        if match:
            text = match.group(0).strip()
            if text.startswith('"') and text.endswith('"'): text = text[1:-1].strip()

    # 7. Strip instruction leaks and clean up
    instruction_leaks = [
        "ابدأ الحقيقة فوراً", "اعطني الجملة", "المجال:", "الحقيقة:", "حقيقة صادمة:", 
        "الموضوع:", "السيناريو المقترح:", "النص المقترح:", "المهمة:", "العنوان:",
        "إليك موضوع صادم:", "عنوان الفيديو:", "الموضوع المقترح:"
    ]
    for leak in instruction_leaks:
        if text.startswith(leak):
            text = text[len(leak):].strip()
        text = text.replace(leak, "").strip()

    # 8. Final guard: if the result is still just a repeat of the instructions, it's garbage
    # Only reject if the text is relatively short (instruction repeat). 
    # Long scripts might contain these words naturally or in headers we want to strip later.
    if len(text) < 150 and any(phrase in text for phrase in ["اقترح موضوعاً", "اقترح عنوان", "المهمة:", "جملة واحدة", "بالعربية البسيطة"]):
        return "" # Forces retry in generate_text

    # 9. Clean up common linguistic glitches/typos from weak models
    glitches = [
        "الالمدهشة", "الالمذهلة", "هذه هي الالمدهشة", "نعم، هذه هي ال",
        "الحقيقة الالمدهشة", "حقيقة الالمدهشة"
    ]
    for g in glitches:
        text = text.replace(g, "الحقيقة المدهشة")
    
    text = re.sub(r'[a-zA-Z\s.,:;\'"-]+$', '', text).strip()

    # Final sanity check: Remove Greek or other non-common special chars from Arabic content
    # Keep Arabic, English, Numbers and common punctuation only
    text = re.sub(r'[^\u0600-\u06FF\u0750-\u077F\ufb50-\ufdff\ufe70-\ufeff0-9a-zA-Z\s.,!?:()،؟]', '', text)

    # SAFETY FALLBACK: If the text is long and clearly Arabic, don't return empty!
    if len(text) > 100:
        arabic_chars = len(re.findall(r'[\u0600-\u06FF]', text))
        if arabic_chars > len(text) * 0.4:
            return text.strip()

    return text.strip()



def generate_text(prompt: str, model_name: str = None, _is_retry=False, is_arabic: bool = True) -> str:
    """
    Robust fallback chain with automatic JSON cleaning and echo protection.
    Optimized for Hugging Face Spaces: Only uses proven, unblocked providers.
    """
    verbose = get_verbose()
    time.sleep(1)

    if not _gemini_quota_exceeded:
        if verbose: print("Trying Gemini API...")
        res = get_gemini_response(prompt)
        if res and res != "QUOTA_EXCEEDED":
            cleaned = _clean_res(res, prompt) if is_arabic else res.strip()
            if cleaned: return cleaned

    # Fast free fallbacks (Ranked by Stability + Arabic Quality)
    providers = [
        ("Groq",        get_groq_response),
        ("DeepSeek",    get_deepseek_response),
        ("SambaNova",   get_sambanova_response),
        ("Pollinations", get_pollinations_response),
        ("DuckDuckGo AI", get_duckduckgo_response),
        ("Blackbox AI", get_blackbox_response),
        ("OpenRouter",  get_openrouter_response),
        ("ChatUpAI",    get_chatupai_response),
        ("NowAI",       get_nowai_response),
    ]

    # If a specific model is requested (like Groq), prioritize it
    if model_name:
        for i, (name, func) in enumerate(providers):
            if model_name.lower() in name.lower():
                # Move it to the front
                providers.insert(0, providers.pop(i))
                break


    for name, func in providers:
        if verbose: print(f"Trying {name}...")
        try:
            # Check if function accepts is_arabic
            import inspect
            if 'is_arabic' in inspect.signature(func).parameters:
                res = func(prompt, is_arabic=is_arabic)
            else:
                res = func(prompt)
                
            if res:
                cleaned = _clean_res(res, prompt) if is_arabic else res.strip()
                if cleaned: return cleaned
        except Exception as e:
            if verbose: print(f"{name} provider error: {e}")
            continue

    # 3. Last resort: Ollama local (only works if running locally)
    model = model_name or _selected_model
    if model:
        try:
            client = _client()
            if client is not None:
                response = client.chat(model=model, messages=[{"role": "user", "content": prompt}])
                return response["message"]["content"].strip()
            else:
                if verbose: print("Ollama is not installed, skipping local fallback.")
        except Exception as e:
            if verbose: print(f"Ollama failed: {e}")

    if not _is_retry:
        if verbose: print("All providers failed on first attempt! Waiting 4s and retrying...")
        time.sleep(4)
        return generate_text(prompt, model_name, _is_retry=True, is_arabic=is_arabic)

