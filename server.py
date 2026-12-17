import json
import logging
import os
import re
import socket
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.parse import urlsplit

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import jarvis  # your file: jarvis.py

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
        replies.append(str(msg))  # the browser speaks it

    def capture_open(url: str, *args, **kwargs) -> bool:
        captured["url"] = url
        return True

    with lock:
        prev_speak = jarvis.speak
        prev_open = jarvis.webbrowser.open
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


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def _send_json(self, status_code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # serve only the two frontend files
        route = urlsplit(self.path).path
        if route == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if route == "/":
            self.path = "/index.html"
        elif route in ("/index.html", "/style.css"):
            self.path = route
        else:
            return self.send_error(404)
        super().do_GET()

    def _handle_command(self, content_type: str):
        if content_type != "application/json":
            return self.send_error(404)

        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._send_json(400, {"error": "Invalid Content-Length header."})

        if length < 0 or length > 8192:
            return self._send_json(400, {"error": "Request body size out of range."})

        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._send_json(400, {"error": "Invalid JSON body."})

        if not isinstance(data, dict):
            return self._send_json(400, {"error": "Expected a JSON object with a 'text' field."})

        raw_text = data.get("text", "")
        if raw_text is None:
            raw_text = ""
        text = _strip_wake_word(str(raw_text)[:500]).lower()
        reply, url = _run_command(text)
        self._send_json(200, {"reply": reply, "url": url})

    def _handle_transcribe(self, content_type: str):
        if content_type not in ("audio/wav", "audio/x-wav", "application/octet-stream"):
            return self._send_json(415, {"error": "Expected audio/wav payload."})

        transcribe_fn = getattr(jarvis, "transcribe_audio", None)
        if transcribe_fn is None:
            return self._send_json(503, {"error": "Server transcription is unavailable."})

        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._send_json(400, {"error": "Invalid Content-Length header."})

        if length < 44 or length > 3 * 1024 * 1024:
            return self._send_json(400, {"error": "Audio recording size out of range."})

        wav_bytes = self.rfile.read(length)
        transcription_err = getattr(jarvis, "TranscriptionError", ())
        try:
            text = transcribe_fn(wav_bytes)
            self._send_json(200, {"text": text})
        except transcription_err as exc:
            self._send_json(exc.status_code, {"error": str(exc)})
        except Exception:
            logger.exception("Audio transcription failed")
            self._send_json(500, {"error": "Audio transcription failed."})

    def do_POST(self):
        route = urlsplit(self.path).path
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        # the JSON check stops other websites from sending commands
        if route == "/command":
            return self._handle_command(content_type)
        if route == "/transcribe":
            return self._handle_transcribe(content_type)
        return self.send_error(404)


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
    host = "127.0.0.1"
    env_port = os.environ.get("PORT")
    if env_port:
        port = int(env_port)
    else:
        port = _find_available_port(host, 8000)
        if port != 8000:
            print(f"Port 8000 is already in use; starting on http://{host}:{port}")
    print(f"Open http://localhost:{port} in Chrome")
    ReusableThreadingHTTPServer((host, port), Handler).serve_forever()
