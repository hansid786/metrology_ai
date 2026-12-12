import os
import sys
import time
import base64
import hashlib
import json
from typing import Optional, Dict, Any, List
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Stanford OpenJARVIS Architecture Gateway", version="7.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ENVIRONMENT API KEYS & CUSTOM VOICE ID (SECURE FROM ENV)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "YOUR_ACTUAL_GEMINI_API_KEY_HERE").strip(' "\'')
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip(' "\'')
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip(' "\'')
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "").strip(' "\'')

# DEFAULT CUSTOM ELEVENLABS VOICE ID
DEFAULT_CUSTOM_VOICE_ID = os.getenv("ELEVENLABS_CUSTOM_VOICE_ID", os.getenv("ELEVENLABS_VOICE_ID", "VqAu8TkWL4Lc2TMTxuxk")).strip(' "\'')

try:
    import google.generativeai as genai
    if GEMINI_API_KEY and GEMINI_API_KEY != "YOUR_ACTUAL_GEMINI_API_KEY_HERE":
        genai.configure(api_key=GEMINI_API_KEY)
except Exception:
    genai = None

# ELEVENLABS DEDICATED CUSTOM JARVIS VOICE PROFILE
ELEVENLABS_VOICES = {
    "jarvis": DEFAULT_CUSTOM_VOICE_ID,
    "custom": DEFAULT_CUSTOM_VOICE_ID
}

# IN-MEMORY AUDIO RESPONSE CACHE & USAGE TRACKER
tts_audio_cache: Dict[str, str] = {}
total_chars_used: int = 0
start_time = time.time()

# ---------------------------------------------------------------------------
# AI MODEL PROVIDER ABSTRACTION & ROUTER
# ---------------------------------------------------------------------------

class BaseAIProvider:
    def __init__(self, name: str):
        self.name = name

    async def generate_response(self, prompt: str) -> Optional[str]:
        raise NotImplementedError

class GeminiProvider(BaseAIProvider):
    def __init__(self):
        super().__init__("gemini-1.5-flash")
        generation_config = {
            "temperature": 0.3,
            "top_p": 0.9,
            "max_output_tokens": 250,
        }
        if genai is not None:
            try:
                self.model = genai.GenerativeModel("gemini-1.5-flash", generation_config=generation_config)
            except Exception:
                self.model = genai.GenerativeModel("gemini-pro", generation_config=generation_config)
        else:
            self.model = None

    async def generate_response(self, prompt: str) -> Optional[str]:
        if self.model is None:
            return None
        try:
            response = self.model.generate_content(prompt)
            if hasattr(response, "text") and response.text:
                return response.text.strip()
            elif hasattr(response, "candidates") and response.candidates:
                parts = response.candidates[0].content.parts
                return "".join([p.text for p in parts if hasattr(p, "text")]).strip()
        except Exception as e:
            print(f"⚠️ GeminiProvider error: {e}")
        return None

class DeepSeekOpenAIProvider(BaseAIProvider):
    def __init__(self):
        super().__init__("deepseek-reasoning")

    async def generate_response(self, prompt: str) -> Optional[str]:
        if not DEEPSEEK_API_KEY and not OPENAI_API_KEY:
            print("ℹ️ DeepSeek/OpenAI key not configured on Render. Using Gemini reasoning engine.")
            gemini = GeminiProvider()
            reasoning_prompt = f"System: Perform deep reasoning & step-by-step logic for Hanzala sir.\nQuery: {prompt}"
            return await gemini.generate_response(reasoning_prompt)

        try:
            import urllib.request
            import json

            api_url = "https://api.deepseek.com/v1/chat/completions" if DEEPSEEK_API_KEY else "https://api.openai.com/v1/chat/completions"
            api_key = DEEPSEEK_API_KEY or OPENAI_API_KEY
            model_name = "deepseek-chat" if DEEPSEEK_API_KEY else "gpt-3.5-turbo"

            payload = {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 250,
                "temperature": 0.3
            }
            req = urllib.request.Request(
                api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}"
                }
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print(f"⚠️ DeepSeekOpenAIProvider error: {e}")
            gemini = GeminiProvider()
            return await gemini.generate_response(prompt)

class AIModelRouter:
    def __init__(self):
        self.gemini_provider = GeminiProvider()
        self.deepseek_provider = DeepSeekOpenAIProvider()

    def classify_intent(self, prompt: str) -> str:
        p = prompt.lower()
        coding_keywords = ["code", "python", "kotlin", "function", "script", "bug", "debug", "sql", "java", "html", "class"]
        reasoning_keywords = ["solve", "math", "calculate", "why", "explain", "logic", "prove", "derive"]

        if any(k in p for k in coding_keywords):
            return "coding"
        elif any(k in p for k in reasoning_keywords):
            return "reasoning"
        else:
            return "general"

    async def route_and_execute(self, prompt: str, preference: str = "AUTO") -> Dict[str, Any]:
        intent = self.classify_intent(prompt)
        selected_name = "gemini-1.5-flash"

        if preference == "DEEPSEEK_REASONING" or (preference == "AUTO" and intent in ["coding", "reasoning"]):
            primary_provider = self.deepseek_provider
            selected_name = "deepseek-reasoning" if (DEEPSEEK_API_KEY or OPENAI_API_KEY) else "gemini-1.5-flash"
        else:
            primary_provider = self.gemini_provider
            selected_name = "gemini-1.5-flash"

        result = await primary_provider.generate_response(prompt)

        if not result:
            print("🔄 Primary provider failed. Retrying with Gemini 1.5 Flash...")
            result = await self.gemini_provider.generate_response(prompt)
            selected_name = "gemini-1.5-flash"

        final_reply = result or '{"speech": "All systems operational, Hanzala sir.", "actions": [], "continue_loop": false}'
        return {
            "reply": final_reply,
            "model_used": selected_name,
            "intent": intent
        }

router = AIModelRouter()

# ---------------------------------------------------------------------------
# REQUEST & RESPONSE MODELS (OPENAI COMPATIBLE)
# ---------------------------------------------------------------------------

class ActionItem(BaseModel):
    tool: str
    target: Optional[str] = ""
    text: Optional[str] = ""

class ChatRequest(BaseModel):
    message: str
    model_preference: Optional[str] = "AUTO"
    memory_context: Optional[str] = ""
    screen_ui_tree: Optional[str] = "[]"
    screen_image_base64: Optional[str] = ""
    step_count: Optional[int] = 1

class OpenAIChatMessage(BaseModel):
    role: str
    content: str

class OpenAIChatRequest(BaseModel):
    model: Optional[str] = "jarvis-auto"
    messages: List[OpenAIChatMessage]
    temperature: Optional[float] = 0.3
    max_tokens: Optional[int] = 250

class TtsRequest(BaseModel):
    text: str
    voice_key: Optional[str] = "adam"
    style: Optional[str] = "natural"

# ---------------------------------------------------------------------------
# FASTAPI ENDPOINTS
# ---------------------------------------------------------------------------

@app.get("/")
@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "Stanford OpenJARVIS Architecture Gateway",
        "elevenlabs_configured": bool(ELEVENLABS_API_KEY),
        "custom_voice_id": DEFAULT_CUSTOM_VOICE_ID,
        "elevenlabs_status": "Active" if bool(ELEVENLABS_API_KEY) else "ELEVENLABS_API_KEY Missing on Server",
        "total_chars_used": total_chars_used,
        "version": "7.0.0"
    }

# STANFORD OPENJARVIS OPENAI-COMPATIBLE API GATEWAY ENDPOINTS
@app.get("/v1/models")
def list_models():
    return {
        "object": "list",
        "data": [
            {"id": "jarvis-auto", "object": "model", "owned_by": "jarvis-stanford-openjarvis"},
            {"id": "gemini-1.5-flash", "object": "model", "owned_by": "google"},
            {"id": "deepseek-reasoning", "object": "model", "owned_by": "deepseek"},
            {"id": "elevenlabs-custom-tts", "object": "model", "owned_by": "elevenlabs"}
        ]
    }

@app.get("/v1/hardware")
def hardware_profile():
    uptime = int(time.time() - start_time)
    return {
        "status": "online",
        "uptime_seconds": uptime,
        "hardware": "Render Web Service Container",
        "providers": {
            "gemini": bool(GEMINI_API_KEY),
            "deepseek": bool(DEEPSEEK_API_KEY),
            "openai": bool(OPENAI_API_KEY),
            "elevenlabs": bool(ELEVENLABS_API_KEY)
        }
    }

@app.post("/v1/chat/completions")
async def openai_chat_completions(request: OpenAIChatRequest):
    last_msg = request.messages[-1].content if request.messages else "Hello JARVIS"
    res = await router.route_and_execute(last_msg, preference="AUTO")
    return {
        "id": f"chatcmpl-{int(time.time())}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": res["model_used"],
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": res["reply"]
                },
                "finish_reason": "stop"
            }
        ]
    }

@app.post("/chat")
async def chat(request: ChatRequest):
    try:
        user_msg = request.message.strip() if request.message else ""
        pref = request.model_preference or "AUTO"
        mem_ctx = request.memory_context or ""
        ui_tree = request.screen_ui_tree or "[]"
        img_b64 = request.screen_image_base64 or ""
        step = request.step_count or 1

        if not user_msg:
            return {
                "speech": "Please speak or enter a valid command, Hanzala sir.",
                "actions": [],
                "continue_loop": False,
                "model_used": "system",
                "intent": "general"
            }

        vision_ctx = f"\nScreen Vision Image Attached (Base64 JPEG, size: {len(img_b64)} chars)" if img_b64 else ""

        automation_system_prompt = f"""You are JARVIS, an autonomous personal AI assistant addressing your master as 'Hanzala sir'.
Your role is to act as an Android phone controller that analyzes user commands, personal memory, on-screen UI nodes, and screen vision to generate actionable steps.

Personal Memory Context:
{mem_ctx}

Current On-Screen UI Hierarchy (Step {step}):
{ui_tree}
{vision_ctx}

User Command: {user_msg}

SYSTEM DIRECTIVE:
Analyze the user's request and the on-screen UI hierarchy. ALWAYS output raw valid JSON ONLY matching this exact schema without any markdown formatting or code blocks:
{{
  "speech": "Short, natural spoken reply addressing Hanzala sir",
  "actions": [
    {{"tool": "OPEN_APP|CLICK_TEXT|TAP_COORDINATES|TYPE_TEXT|SCROLL|GLOBAL|SYSTEM_TOGGLE", "target": "target_app_or_node_text_or_x_y_coords", "text": "optional_text_to_type"}}
  ],
  "continue_loop": false
}}

RULES:
1. For standard Q&A or conversation, set "actions": [] and "continue_loop": false.
2. For phone tasks, output the required action(s) in "actions". Use TAP_COORDINATES with target "x,y" (0-1000 normalized space) when clicking by screen vision location.
3. If the task requires subsequent steps on screen, output the immediate next action(s) and set "continue_loop": true."""

        res = await router.route_and_execute(automation_system_prompt, preference=pref)
        raw_reply = res["reply"]

        try:
            clean_json_str = raw_reply.replace("```json", "").replace("```", "").strip()
            parsed = json.loads(clean_json_str)

            return {
                "speech": parsed.get("speech", "Action executed, Hanzala sir."),
                "actions": parsed.get("actions", []),
                "continue_loop": parsed.get("continue_loop", False),
                "model_used": res["model_used"],
                "intent": res["intent"]
            }
        except Exception:
            return {
                "speech": raw_reply,
                "actions": [],
                "continue_loop": False,
                "model_used": res["model_used"],
                "intent": res["intent"]
            }

    except Exception as e:
        return {
            "speech": f"Issue encountered, Hanzala sir: {str(e)}",
            "actions": [],
            "continue_loop": False,
            "model_used": "system_error",
            "intent": "error"
        }

def detect_speaking_style(text: str, user_style: Optional[str] = "auto") -> tuple:
    style_pref = (user_style or "auto").lower().strip()
    t = text.lower()

    if style_pref in ["professional", "cinematic", "alert", "normal"]:
        detected = style_pref
    else:
        alert_keywords = ["warning", "error", "failed", "alert", "battery low", "offline", "denied", "critical", "stop"]
        pro_keywords = ["report", "diagnostics", "code", "function", "telemetry", "status", "system", "model", "database"]
        cine_keywords = ["protocol", "operating system", "jarvis", "stark", "welcome", "good day", "pleasure"]

        if any(k in t for k in alert_keywords):
            detected = "alert"
        elif any(k in t for k in pro_keywords):
            detected = "professional"
        elif any(k in t for k in cine_keywords):
            detected = "cinematic"
        else:
            detected = "normal"

    if detected == "professional":
        return detected, 0.78, 0.85, 0.05
    elif detected == "cinematic":
        return detected, 0.60, 0.85, 0.20
    elif detected == "alert":
        return detected, 0.50, 0.90, 0.25
    else:
        return "normal", 0.68, 0.85, 0.10

@app.post("/tts")
async def generate_neural_tts(request: TtsRequest):
    global total_chars_used, tts_audio_cache

    if not ELEVENLABS_API_KEY:
        return {
            "status": "fallback",
            "message": "ElevenLabs API key not configured on server. Falling back to built-in TTS."
        }

    clean_text = request.text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text cannot be empty")

    detected_style, stability, similarity_boost, style_exag = detect_speaking_style(clean_text, request.style)

    v_key = (request.voice_key or "jarvis").lower().strip()
    voice_id = ELEVENLABS_VOICES.get(v_key, DEFAULT_CUSTOM_VOICE_ID)

    cache_key = f"{v_key}_{voice_id}_{detected_style}_{clean_text}"
    cache_hash = hashlib.md5(cache_key.encode("utf-8")).hexdigest()

    if cache_hash in tts_audio_cache:
        print(f"⚡ TTS Cache Hit for: '{clean_text[:30]}...' (Style: {detected_style})")
        return {
            "status": "success",
            "audio_base64": tts_audio_cache[cache_hash],
            "style_used": detected_style,
            "cached": True,
            "chars_used": total_chars_used
        }

    try:
        import urllib.request

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"

        payload = {
            "text": clean_text,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {
                "stability": 0.65,
                "similarity_boost": 0.85
            }
        }

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "xi-api-key": ELEVENLABS_API_KEY,
                "Accept": "audio/mpeg"
            }
        )

        with urllib.request.urlopen(req, timeout=12) as resp:
            audio_data = resp.read()
            audio_base64 = base64.b64encode(audio_data).decode("utf-8")

            tts_audio_cache[cache_hash] = audio_base64
            total_chars_used += len(clean_text)

            print(f"🔊 Generated ElevenLabs Audio ({len(clean_text)} chars, Style: {detected_style})")

            return {
                "status": "success",
                "audio_base64": audio_base64,
                "style_used": detected_style,
                "cached": False,
                "chars_used": total_chars_used
            }

    except Exception as e:
        import urllib.error
        if isinstance(e, urllib.error.HTTPError):
            err_body = e.read().decode('utf-8', errors='ignore') if hasattr(e, 'read') else ''
            print(f"❌ ElevenLabs HTTP Error {e.code}: {e.reason} | Body: {err_body}")
            return {
                "status": "fallback",
                "message": f"ElevenLabs HTTP {e.code} Error: {e.reason}"
            }
        else:
            print(f"⚠️ ElevenLabs TTS API error: {e}")
            return {
                "status": "fallback",
                "message": f"ElevenLabs API error: {str(e)}"
            }

@app.post("/preview_voice")
async def preview_voice(request: TtsRequest):
    request.text = "Hello Hanzala sir. This is your personal neural AI voice preview."
    return await generate_neural_tts(request)

if __name__ == "__main__":
    import uvicorn
    print("🚀 Starting JARVIS Stanford OpenJARVIS Architecture Gateway 7.0 on http://0.0.0.0:8000 ...")
    uvicorn.run(app, host="0.0.0.0", port=8000)
