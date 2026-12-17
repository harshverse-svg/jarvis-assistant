import importlib
import logging
import os
import re
import socket
import sys
from pathlib import Path
from threading import Lock

from flask import Flask, jsonify, request, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# your file: jarvis.py, or python.py if there is no jarvis.py
name = "jarvis" if (BASE_DIR / "jarvis.py").exists() else "python"
jarvis = importlib.import_module(name)

app = Flask(__name__)
lock = Lock()
logger = logging.getLogger(__name__)


def _strip_wake_word(text: str) -> str:
    return re.sub(
        r"^(?:(?:hey|hi|hello|ok|okay)\s+)?jarvis\b[,.:!?\s]*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    ).strip()


def _run_command(text: str) -> tuple[str, str | None]:
    """Run a command while capturing spoken replies and browser URLs safely."""
    replies: list[str] = []
    captured = {"url": None}

    def capture_speak(msg: str) -> None:
        replies.append(str(msg))

    def capture_open(url: str, *args, **kwargs) -> bool:
        captured["url"] = url
        return True

    with lock:
        prev_speak = jarvis.speak
        prev_open = jarvis.webbrowser.open
        # Online, the visitor's browser speaks and opens sites, not the server
        jarvis.speak = capture_speak
        jarvis.webbrowser.open = capture_open
        try:
            if text:
                jarvis.processCommand(text)
            else:
                capture_speak("yaa")
        except Exception:
            logger.exception("Command processing failed")
            replies.clear()
            captured["url"] = None
            capture_speak("Sorry, something went wrong while processing that command.")
        finally:
            jarvis.speak = prev_speak
            jarvis.webbrowser.open = prev_open

    reply = " ".join(r for r in replies if r).strip() or "Done."
    return reply, captured["url"]


@app.get("/")
def home():
    return send_from_directory(app.root_path, "index.html")


@app.get("/style.css")
def style():
    return send_from_directory(app.root_path, "style.css")


@app.get("/favicon.ico")
def favicon():
    return ("", 204)


@app.post("/command")
def command():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a JSON object with a 'text' field."), 400

    raw_text = payload.get("text", "")
    if raw_text is None:
        raw_text = ""
    text = _strip_wake_word(str(raw_text)[:500]).lower()
    reply, url = _run_command(text)
    return jsonify(reply=reply, url=url)


@app.post("/transcribe")
def transcribe():
    content_type = (request.content_type or "").split(";")[0].strip().lower()
    if content_type not in ("audio/wav", "audio/x-wav", "application/octet-stream"):
        return jsonify(error="Expected audio/wav payload."), 415

    transcribe_fn = getattr(jarvis, "transcribe_audio", None)
    if transcribe_fn is None:
        return jsonify(error="Server transcription is unavailable."), 503

    if request.content_length and request.content_length > 3 * 1024 * 1024:
        return jsonify(error="Audio recording is too large."), 413

    wav_bytes = request.get_data(cache=False)
    transcription_err = getattr(jarvis, "TranscriptionError", ())
    try:
        text = transcribe_fn(wav_bytes)
        return jsonify(text=text)
    except transcription_err as exc:
        return jsonify(error=str(exc)), exc.status_code
    except Exception:
        logger.exception("Audio transcription failed")
        return jsonify(error="Audio transcription failed."), 500


def _find_available_port(host: str, preferred: int = 8000) -> int:
    for candidate in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, candidate))
                return candidate
            except OSError:
                continue
    return preferred


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    env_port = os.environ.get("PORT")
    if env_port:
        port = int(env_port)
    else:
        port = _find_available_port(host, 8000)
        if port != 8000:
            print(f"Port 8000 is already in use; starting on http://{host}:{port}")
    app.run(host=host, port=port)
