import ast
import io
import json
import logging
import math
import operator
import random
import re
import urllib.error
import urllib.parse
import urllib.request
import wave
import webbrowser
from datetime import datetime

_tts_engine = None
logger = logging.getLogger(__name__)

SITE_URLS = {
    "youtube": ("https://www.youtube.com", "YouTube"),
    "yt": ("https://www.youtube.com", "YouTube"),
    "google": ("https://www.google.com", "Google"),
    "github": ("https://github.com", "GitHub"),
    "gmail": ("https://mail.google.com", "Gmail"),
    "mail": ("https://mail.google.com", "Gmail"),
    "facebook": ("https://www.facebook.com", "Facebook"),
    "instagram": ("https://www.instagram.com", "Instagram"),
    "twitter": ("https://x.com", "X"),
    "x": ("https://x.com", "X"),
    "linkedin": ("https://www.linkedin.com", "LinkedIn"),
    "reddit": ("https://www.reddit.com", "Reddit"),
    "wikipedia": ("https://www.wikipedia.org", "Wikipedia"),
    "wiki": ("https://www.wikipedia.org", "Wikipedia"),
    "chatgpt": ("https://chatgpt.com", "ChatGPT"),
    "gemini": ("https://gemini.google.com", "Gemini"),
    "claude": ("https://claude.ai", "Claude"),
    "spotify": ("https://open.spotify.com", "Spotify"),
    "netflix": ("https://www.netflix.com", "Netflix"),
    "amazon": ("https://www.amazon.com", "Amazon"),
    "flipkart": ("https://www.flipkart.com", "Flipkart"),
    "whatsapp": ("https://web.whatsapp.com", "WhatsApp"),
    "maps": ("https://maps.google.com", "Google Maps"),
    "google maps": ("https://maps.google.com", "Google Maps"),
    "drive": ("https://drive.google.com", "Google Drive"),
    "google drive": ("https://drive.google.com", "Google Drive"),
    "calendar": ("https://calendar.google.com", "Google Calendar"),
    "meet": ("https://meet.google.com", "Google Meet"),
    "stackoverflow": ("https://stackoverflow.com", "Stack Overflow"),
    "stack overflow": ("https://stackoverflow.com", "Stack Overflow"),
    "notion": ("https://www.notion.so", "Notion"),
    "vercel": ("https://vercel.com", "Vercel"),
    "discord": ("https://discord.com/app", "Discord"),
    "twitch": ("https://www.twitch.tv", "Twitch"),
    "leetcode": ("https://leetcode.com", "LeetCode"),
    "translate": ("https://translate.google.com", "Google Translate"),
    "google translate": ("https://translate.google.com", "Google Translate"),
    "news": ("https://news.google.com", "Google News"),
    "google news": ("https://news.google.com", "Google News"),
}

JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "Why did the developer go broke? Because they used up all their cache.",
    "There are 10 kinds of people in the world: those who understand binary, and those who don't.",
    "A SQL query walks into a bar, walks up to two tables, and asks: May I join you?",
    "Debugging is like being the detective in a crime movie where you are also the murderer.",
]

_BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?:/[^\s]*)?$",
    re.IGNORECASE,
)


def speak(text: str) -> None:
    """Speak text aloud when running locally, with console fallback."""
    print(f"Jarvis: {text}")
    try:
        import pyttsx3

        global _tts_engine
        if _tts_engine is None:
            _tts_engine = pyttsx3.init()
        _tts_engine.say(text)
        _tts_engine.runAndWait()
    except (ImportError, RuntimeError, OSError) as exc:
        logger.debug("Local TTS unavailable: %s", exc)


def _strip_wake_word(text: str) -> str:
    """Remove leading wake-word invocations while keeping inner references intact."""
    cleaned = text.strip()
    cleaned = re.sub(
        r"^(?:(?:hey|hi|hello|ok|okay)\s+)?jarvis\b[,.:!?\s]*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned.strip()


def _time_greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    if 5 <= hour < 12:
        return "Good morning!"
    if 12 <= hour < 17:
        return "Good afternoon!"
    if 17 <= hour < 22:
        return "Good evening!"
    return "Hello!"


def _open_site(url: str, label: str) -> str:
    reply = f"Opening {label}."
    speak(reply)
    webbrowser.open(url)
    return reply


def _safe_eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_safe_eval_ast(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _safe_eval_ast(node.left)
        right = _safe_eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 10_000):
            raise ValueError("Exponent too large")
        return _BINARY_OPS[type(node.op)](left, right)
    raise ValueError("Unsupported expression")


def _try_math(text: str) -> str | None:
    """Parse and evaluate simple spoken or typed arithmetic expressions."""
    lowered = text.lower().strip()
    lowered = re.sub(
        r"^(?:what(?:'s| is)\s+|calculate\s+|compute\s+|solve\s+|evaluate\s+)",
        "",
        lowered,
    ).strip(" ?.")

    pct_match = re.fullmatch(
        r"(-?\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(-?\d+(?:\.\d+)?)",
        lowered,
    )
    if pct_match:
        pct = float(pct_match.group(1))
        base = float(pct_match.group(2))
        val = (pct / 100.0) * base
        return _format_number(val)

    sqrt_match = re.fullmatch(
        r"(?:the\s+)?square\s+root\s+of\s+(\d+(?:\.\d+)?)",
        lowered,
    )
    if sqrt_match:
        num = float(sqrt_match.group(1))
        return _format_number(math.sqrt(num))

    expr = lowered
    word_ops = [
        (r"\bmultiplied\s+by\b", "*"),
        (r"\bdivided\s+by\b", "/"),
        (r"\bto\s+the\s+power\s+of\b", "**"),
        (r"\bplus\b", "+"),
        (r"\bminus\b", "-"),
        (r"\btimes\b", "*"),
        (r"\binto\b", "*"),
        (r"\bover\b", "/"),
        (r"\bmod\b", "%"),
        (r"\^", "**"),
    ]
    for pattern, repl in word_ops:
        expr = re.sub(pattern, f" {repl} ", expr)

    if not re.search(r"\d", expr) or not re.search(r"[+\-*/%]", expr):
        return None
    if not re.fullmatch(r"[\d\s.+\-*/()%]+", expr):
        return None

    try:
        tree = ast.parse(expr, mode="eval")
        result = _safe_eval_ast(tree)
    except ZeroDivisionError:
        return "You cannot divide by zero."
    except OverflowError:
        return "That number is too large to calculate."
    except (SyntaxError, TypeError, ValueError, ArithmeticError):
        return None

    return _format_number(result)


def _format_number(value: float) -> str:
    if isinstance(value, float) and value.is_integer():
        return f"The answer is {int(value)}."
    if isinstance(value, float):
        return f"The answer is {round(value, 6):g}."
    return f"The answer is {value}."


def _fetch_wikipedia_summary(topic: str) -> str | None:
    """Fetch a concise 1-2 sentence summary from Wikipedia if reachable."""
    slug = urllib.parse.quote(topic.strip().replace(" ", "_"), safe="")
    if not slug:
        return None
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "JarvisWebAssistant/1.0 (+http://localhost:8000)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None

    if payload.get("type") == "disambiguation":
        return None
    extract = (payload.get("extract") or "").strip()
    if not extract:
        return None
    sentences = re.split(r"(?<=[.!?])\s+", extract)
    return " ".join(sentences[:2]).strip()


def processCommand(c: str) -> str:
    """Interpret a natural-language command, speak a reply, and trigger actions."""
    raw = str(c or "").strip()
    cmd = _strip_wake_word(raw).lower().strip(" ?!.")

    if not cmd:
        reply = "Yes, I'm listening."
        speak(reply)
        return reply

    # Greetings & small talk
    if cmd in {"greet me", "greet"}:
        reply = f"{_time_greeting()} I'm Jarvis, ready to assist you."
        speak(reply)
        return reply

    if cmd in {"hi", "hello", "hey", "namaste", "yo"}:
        reply = f"{_time_greeting()} How can I help you today?"
        speak(reply)
        return reply

    if cmd in {"good morning", "good afternoon", "good evening"}:
        reply = f"{cmd.capitalize()}! What can I do for you?"
        speak(reply)
        return reply

    if cmd in {"good night", "bye", "goodbye", "exit", "quit", "stop"}:
        reply = "Goodbye! Call me whenever you need help."
        speak(reply)
        return reply

    if any(p in cmd for p in ("how are you", "how r u", "how's it going")):
        reply = "I'm doing great and ready to help. What would you like to do?"
        speak(reply)
        return reply

    if cmd in {"who are you", "what is your name", "what's your name", "introduce yourself", "who is jarvis"}:
        reply = "I am Jarvis, your voice and chat assistant. I can open sites, search the web, check the time or date, do math, and answer quick questions."
        speak(reply)
        return reply

    if any(p in cmd for p in ("thank you", "thanks", "thx")):
        reply = "You're welcome! Let me know if you need anything else."
        speak(reply)
        return reply

    if cmd in {"help", "what can you do", "commands", "show commands"}:
        reply = (
            "Try saying: open YouTube, search Google for Python, play lofi music, "
            "what time is it, calculate 25 times 4, tell me a joke, or ask a quick question."
        )
        speak(reply)
        return reply

    # Time & Date (match explicit questions so 'open time.com' or 'play good day' aren't hijacked)
    if re.fullmatch(
        r"(?:what(?:'s| is)\s+(?:the\s+)?|tell\s+me\s+(?:the\s+)?)?(?:time\s+and\s+date|date\s+and\s+time)",
        cmd,
    ):
        now = datetime.now()
        reply = now.strftime("It is %I:%M %p on %A, %B %d, %Y.").replace(" 0", " ")
        speak(reply)
        return reply

    if re.fullmatch(
        r"(?:what(?:'s| is)\s+(?:the\s+)?(?:current\s+)?|tell\s+me\s+(?:the\s+)?(?:current\s+)?|current\s+)?time(?:\s+(?:is\s+it|now))?",
        cmd,
    ):
        now = datetime.now()
        time_str = now.strftime("%I:%M %p").lstrip("0")
        reply = f"The current time is {time_str}."
        speak(reply)
        return reply

    if re.fullmatch(
        r"(?:what(?:'s| is)\s+(?:today'?s\s+|the\s+)?|tell\s+me\s+(?:today'?s\s+|the\s+)?|today'?s\s+)?(?:date|day)(?:\s+(?:is\s+it|today))?",
        cmd,
    ):
        now = datetime.now()
        reply = f"Today is {now.strftime('%A, %B')} {now.day}, {now.year}."
        speak(reply)
        return reply

    # Weather quick lookup
    weather_match = re.fullmatch(r"(?:what(?:'s| is)\s+(?:the\s+)?)?weather(?:\s+(?:in|for|at)\s+(.+))?", cmd)
    if weather_match:
        location = (weather_match.group(1) or "").strip()
        query = f"weather in {location}" if location else "weather today"
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(query)}"
        return _open_site(url, query)

    # Fun utilities
    if "joke" in cmd or "make me laugh" in cmd:
        reply = random.choice(JOKES)
        speak(reply)
        return reply

    if "flip a coin" in cmd or "toss a coin" in cmd:
        reply = f"It landed on {random.choice(['Heads', 'Tails'])}."
        speak(reply)
        return reply

    if "roll a die" in cmd or "roll a dice" in cmd or "roll dice" in cmd:
        reply = f"You rolled a {random.randint(1, 6)}."
        speak(reply)
        return reply

    # Math evaluation (before general web/knowledge handlers)
    math_reply = _try_math(cmd)
    if math_reply:
        speak(math_reply)
        return math_reply

    # Open website
    open_match = re.match(r"^(?:open|launch|go to|visit)\s+(.+)$", cmd)
    if open_match:
        target = open_match.group(1).strip()
        target_clean = re.sub(r"\s+(?:website|site|page|app)$", "", target).strip()

        if target_clean in SITE_URLS:
            url, label = SITE_URLS[target_clean]
            return _open_site(url, label)

        if _DOMAIN_RE.match(target_clean):
            url = f"https://{target_clean}"
            return _open_site(url, target_clean)

        query_url = f"https://www.google.com/search?q={urllib.parse.quote_plus(target_clean)}"
        return _open_site(query_url, f"search results for {target_clean}")

    # Play / search on YouTube
    play_match = re.match(r"^(?:play|watch)\s+(.+?)(?:\s+on\s+youtube)?$", cmd)
    if play_match:
        query = play_match.group(1).strip()
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
        return _open_site(url, f"YouTube for {query}")

    yt_match = re.match(r"^(?:search\s+)?youtube\s+(?:for\s+)?(.+)$", cmd)
    if yt_match:
        query = yt_match.group(1).strip()
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query)}"
        return _open_site(url, f"YouTube for {query}")

    # Google search
    search_match = re.match(
        r"^(?:search(?:\s+google)?(?:\s+for)?|google(?:\s+for)?|look\s+up|find)\s+(.+)$",
        cmd,
    )
    if search_match:
        query = search_match.group(1).strip()
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(query)}"
        return _open_site(url, f"Google search for {query}")

    # Concise factual lookup via Wikipedia with safe fallback to Google search
    fact_match = re.match(r"^(?:who\s+is|what\s+is|tell\s+me\s+about|define)\s+(?:an?\s+|the\s+)?(.+)$", cmd)
    if fact_match:
        topic = fact_match.group(1).strip()
        summary = _fetch_wikipedia_summary(topic)
        if summary:
            speak(summary)
            return summary
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(topic)}"
        return _open_site(url, f"Google search for {topic}")

    reply = (
        f"I'm not sure how to handle '{raw}'. "
        "Try 'open YouTube', 'search Google for ...', 'what time is it', or 'help'."
    )
    speak(reply)
    return reply


class TranscriptionError(Exception):
    """Raised when uploaded audio cannot be decoded or transcribed."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def transcribe_audio(wav_bytes: bytes, language: str = "en-IN") -> str:
    """Transcribe 16-bit PCM WAV bytes into text using SpeechRecognition."""
    if not wav_bytes or len(wav_bytes) < 44:
        raise TranscriptionError("Audio recording was empty.", 400)
    if len(wav_bytes) > 3 * 1024 * 1024:
        raise TranscriptionError("Audio recording is too large.", 413)

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
            if wav_file.getnframes() == 0 or wav_file.getframerate() <= 0:
                raise TranscriptionError("Audio recording was empty.", 400)
    except wave.Error as exc:
        raise TranscriptionError("Expected valid WAV audio.", 400) from exc

    try:
        import speech_recognition as sr
    except ImportError as exc:
        raise TranscriptionError("SpeechRecognition is not installed on the server.", 503) from exc

    recognizer = sr.Recognizer()
    try:
        with sr.AudioFile(io.BytesIO(wav_bytes)) as source:
            audio = recognizer.record(source)
        transcript = recognizer.recognize_google(audio, language=language)
    except sr.UnknownValueError as exc:
        raise TranscriptionError("Didn't catch that. Tap the mic and try again.", 422) from exc
    except sr.RequestError as exc:
        raise TranscriptionError(
            "Voice transcription needs internet access. Check your connection or type below.",
            502,
        ) from exc
    except (OSError, ValueError) as exc:
        raise TranscriptionError("Could not read the recorded audio.", 400) from exc

    cleaned = str(transcript).strip()
    if not cleaned:
        raise TranscriptionError("Didn't catch that. Tap the mic and try again.", 422)
    return cleaned


def _listen_cli() -> str:
    """Listen via microphone if available, otherwise prompt via terminal input."""
    try:
        import speech_recognition as sr
    except ImportError:
        return input("You: ")

    recognizer = sr.Recognizer()
    try:
        with sr.Microphone() as source:
            print("Listening...")
            recognizer.adjust_for_ambient_noise(source, duration=0.4)
            audio = recognizer.listen(source, timeout=5, phrase_time_limit=8)
        return recognizer.recognize_google(audio, language="en-IN")
    except (
        AttributeError,
        OSError,
        ValueError,
        TimeoutError,
        sr.WaitTimeoutError,
        sr.UnknownValueError,
        sr.RequestError,
    ) as exc:
        logger.debug("Microphone input unavailable (%s); falling back to stdin.", exc)
        return input("You: ")


if __name__ == "__main__":
    speak("Jarvis is online. Type or speak a command, or type 'exit' to quit.")
    while True:
        try:
            user_input = _listen_cli().strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user_input:
            continue
        processCommand(user_input)
        if _strip_wake_word(user_input).lower().strip(" ?!.") in {"exit", "quit", "bye", "goodbye"}:
            break
