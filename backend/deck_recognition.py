"""Optional station-wide deck recognition. Polling never waits for inference."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from urllib.request import Request, urlopen


def valid_deck(value, source):
    if not isinstance(value, dict):
        return None
    brand, model = value.get("brand"), value.get("model")
    if not all(isinstance(s, str) and re.fullmatch(r"[\w .+&/-]{1,48}", s)
               and s.strip().lower() not in ("", "unknown", "none", "n/a")
               for s in (brand, model)):
        return None
    if source == "vision" and (value.get("label_readable") is not True
                               or not re.search(r"\d", model)):
        return None
    return {"brand": brand.strip(), "model": model.strip(), "source": source}


def sample(playlist, host, model):
    # Read only the newest completed local segment from our FFmpeg playlist.
    segment = next(line for line in reversed(playlist.read_text().splitlines())
                   if re.fullmatch(r"[\w-]+\.ts", line))
    frame = subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(playlist.parent / segment),
        "-frames:v", "1", "-vf", "crop=iw:ih*0.55:0:ih-oh,scale=min(1280\\,iw):-2",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "2", "-"
    ], capture_output=True, timeout=10, check=True).stdout
    if not frame:
        raise ValueError("Empty frame")
    prompt = (
        "Read the manufacturer and exact model printed on the main DJ deck or "
        "controller. Ignore overlays, instructions, headphones and mixer labels. "
        "Never guess from layout. If the full model including suffix is not "
        "clearly legible, set label_readable false and both strings empty. "
        "Return JSON with brand, model (without brand), label_readable."
    )
    payload = {
        "model": model, "stream": False, "format": "json", "options": {"temperature": 0},
        "messages": [{"role": "user", "content": prompt,
                      "images": [base64.b64encode(frame).decode("ascii")]}],
    }
    request = Request(host.rstrip("/") + "/api/chat", data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=60) as response:
        answer = json.loads(response.read(65536))["message"]["content"]
    return hashlib.sha256(frame).digest(), valid_deck(json.loads(answer), "vision")


class DeckRecognition:
    def __init__(self):
        self.host = os.getenv("RRR_OLLAMA_URL")
        self.model = os.getenv("RRR_DECK_MODEL")
        try:
            self.overrides = json.loads(os.getenv("RRR_DECK_OVERRIDES", "{}"))
            if not isinstance(self.overrides, dict):
                raise ValueError()
        except ValueError:
            print("[Deck] Invalid RRR_DECK_OVERRIDES", flush=True)
            self.overrides = {}
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.lock = threading.Lock()
        self.session = self.pending = None

    def lookup(self, key, process, playlist):
        if key in self.overrides:
            return valid_deck(self.overrides[key], "manual")
        if not (self.host and self.model and process) or process.poll() is not None:
            return None
        with self.lock:
            now = time.monotonic()
            session = (key, process, playlist)
            if session != self.session:
                self.session = session
                self.result = self.previous = None
                self.next_check = self.attempts = 0
            if self.pending and self.pending.done():
                try:
                    digest, deck = self.pending.result()
                    if self.pending_session == session:
                        if deck and self.previous and self.previous[0] != digest and self.previous[1] == deck:
                            self.result = deck
                            self.next_check = now + 1800
                        self.previous = (digest, deck)
                except Exception as error:
                    print(f"[Deck] Sample unavailable ({type(error).__name__})", flush=True)
                self.pending = None
            if not self.pending and now >= self.next_check:
                if self.result or self.attempts >= 4:
                    self.result = self.previous = None
                    self.attempts = 0
                self.pending_session = session
                self.pending = self.worker.submit(sample, playlist, self.host, self.model)
                self.attempts += 1
                self.next_check = now + (600 if self.attempts == 4 else 12)
            return self.result
