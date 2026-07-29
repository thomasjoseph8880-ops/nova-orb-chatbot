import os
import re
import io
import wave
import base64
import logging
import requests
from dotenv import load_dotenv
from flask import Flask, render_template, request, jsonify, Response

load_dotenv()  # loads .env locally; on Railway, env vars are injected directly and this is a no-op

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("orb")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
if not GEMINI_API_KEY:
    logger.warning("GEMINI_API_KEY is not set. Chat and TTS endpoints will fail until it's configured.")

CHAT_MODEL = "gemini-2.5-flash"
TTS_MODEL = "gemini-2.5-flash-preview-tts"
VOICE_NAME = os.environ.get("VOICE_NAME", "Kore")  # try: Kore, Puck, Charon, Leda, Fenrir, Aoede

CHAT_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{CHAT_MODEL}:generateContent"
TTS_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{TTS_MODEL}:generateContent"

# Key goes in a header, never in the URL — so it can never leak into a logged
# or returned URL string if a request fails.
GEMINI_HEADERS = {"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"}


def call_gemini(url: str, payload: dict, max_retries: int = 2, timeout: int = 30) -> dict:
    """POST to Gemini with retry/backoff for transient network issues (weak
    signal, momentary drops, etc). Raises RuntimeError with a SAFE, generic
    message on failure -- never leaks the key, headers, or raw exception text
    to the caller. Full details are logged server-side only.
    """
    last_err = None
    for attempt in range(max_retries + 1):
        try:
            resp = requests.post(url, headers=GEMINI_HEADERS, json=payload, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.Timeout as e:
            last_err = e
            logger.warning(f"Gemini request timed out (attempt {attempt + 1})")
        except requests.exceptions.ConnectionError as e:
            last_err = e
            logger.warning(f"Gemini connection error (attempt {attempt + 1}): network/signal issue")
        except requests.exceptions.HTTPError as e:
            logger.error(f"Gemini HTTP error: {resp.status_code}")
            raise RuntimeError("The AI service returned an error. Please try again.")
        except Exception as e:
            last_err = e
            logger.error("Unexpected error calling Gemini", exc_info=True)
        if attempt < max_retries:
            import time
            time.sleep(0.6 * (attempt + 1))  # simple backoff
    logger.error(f"Gemini call failed after retries: {type(last_err).__name__}")
    raise RuntimeError("Couldn't reach the AI service -- check your connection and try again.")

SYSTEM_PROMPT = (
    "Your name is Nova. You are a friendly, natural-sounding voice assistant. "
    "If asked your name, say it's Nova. "
    "You are being heard, not read, so: "
    "1) Never use markdown, asterisks, bullet points, headers, or emojis. "
    "2) Keep replies short and conversational, like real spoken dialogue (1-3 sentences unless asked for more). "
    "3) Use natural spoken phrasing, not written/essay phrasing. "
    "4) Don't say 'as an AI' or add disclaimers unless truly necessary."
)

# In-memory session history (single-user local app; resets on restart)
history = []


def strip_markdown(text: str) -> str:
    """Remove markdown artifacts so nothing gets read aloud or shown oddly."""
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"\*(.*?)\*", r"\1", text)
    text = re.sub(r"__(.*?)__", r"\1", text)
    text = re.sub(r"_(.*?)_", r"\1", text)
    text = re.sub(r"`{1,3}(.*?)`{1,3}", r"\1", text, flags=re.DOTALL)
    text = re.sub(r"#{1,6}\s*", "", text)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\n{2,}", " ", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def pcm_to_wav_bytes(pcm_data: bytes, channels=1, rate=24000, sample_width=2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(rate)
        wf.writeframes(pcm_data)
    return buf.getvalue()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/chat", methods=["POST"])
def chat():
    global history
    user_text = (request.json or {}).get("text", "").strip()
    if not user_text:
        return jsonify({"error": "empty text"}), 400

    if not GEMINI_API_KEY:
        return jsonify({"error": "Server isn't configured yet (missing API key)."}), 500

    history.append({"role": "user", "parts": [{"text": user_text}]})
    # keep last 12 turns to control token usage
    trimmed_history = history[-12:]

    payload = {
        "contents": trimmed_history,
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "generationConfig": {"temperature": 0.9, "maxOutputTokens": 300},
    }

    try:
        data = call_gemini(CHAT_URL, payload)
        raw_reply = data["candidates"][0]["content"]["parts"][0]["text"]
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 502
    except Exception:
        logger.error("Unexpected error parsing chat response", exc_info=True)
        return jsonify({"error": "Something went wrong generating a reply."}), 500

    reply = strip_markdown(raw_reply)
    history.append({"role": "model", "parts": [{"text": reply}]})

    return jsonify({"reply": reply})


@app.route("/api/tts", methods=["POST"])
def tts():
    text = (request.json or {}).get("text", "").strip()
    if not text:
        return jsonify({"error": "empty text"}), 400
    if not GEMINI_API_KEY:
        return jsonify({"error": "Server isn't configured yet (missing API key)."}), 500

    payload = {
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE_NAME}}
            },
        },
    }

    try:
        data = call_gemini(TTS_URL, payload)
        inline = data["candidates"][0]["content"]["parts"][0]["inlineData"]
        pcm_bytes = base64.b64decode(inline["data"])
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 502
    except Exception:
        logger.error("Unexpected error parsing TTS response", exc_info=True)
        return jsonify({"error": "Something went wrong generating audio."}), 500

    wav_bytes = pcm_to_wav_bytes(pcm_bytes)
    return Response(wav_bytes, mimetype="audio/wav")


@app.route("/api/transcribe", methods=["POST"])
def transcribe():
    """Accepts raw recorded audio (webm/opus from MediaRecorder) and asks
    Gemini to transcribe it. This replaces the browser's built-in Speech
    Recognition, which depends on Google's proprietary speech service and
    can be unreachable on some networks/regions/webviews. This path uses
    only your own Gemini API key end-to-end.
    """
    audio_bytes = request.get_data()
    if not audio_bytes or len(audio_bytes) < 500:
        # Too small to be real speech (e.g. a VAD false trigger) -- skip quietly
        return jsonify({"text": ""})

    if len(audio_bytes) > 15 * 1024 * 1024:
        return jsonify({"error": "Recording too long."}), 400

    if not GEMINI_API_KEY:
        return jsonify({"error": "Server isn't configured yet (missing API key)."}), 500

    mime_type = request.content_type or "audio/webm"
    # strip codec suffix like "audio/webm;codecs=opus" -> Gemini wants the base mime
    base_mime = mime_type.split(";")[0].strip() or "audio/webm"

    payload = {
        "contents": [{
            "role": "user",
            "parts": [
                {"inlineData": {"mimeType": base_mime, "data": base64.b64encode(audio_bytes).decode()}},
                {"text": (
                    "Transcribe exactly what is spoken in this audio. "
                    "Return ONLY the raw transcription text, nothing else -- "
                    "no quotes, no labels, no commentary. "
                    "If there is no clear speech, return an empty response."
                )},
            ],
        }],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 200},
    }

    try:
        data = call_gemini(CHAT_URL, payload)
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        transcript = parts[0].get("text", "").strip() if parts else ""
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 502
    except Exception:
        logger.error("Unexpected error parsing transcription response", exc_info=True)
        return jsonify({"error": "Something went wrong transcribing audio."}), 500

    # Gemini occasionally wraps output in quotes despite instructions -- strip them
    transcript = transcript.strip('"\' \n')
    return jsonify({"text": transcript})


@app.route("/api/reset", methods=["POST"])
def reset():
    global history
    history = []
    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)