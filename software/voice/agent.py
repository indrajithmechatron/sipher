#!/usr/bin/env python3
# agent.py — Sipher voice agent: wake word "sipher" / "buddy" → Groq STT → Groq LLM → TTS
#
# Pipeline (all speech handling is cloud-side, light on the Pi 4 CPU):
#   1. arecord streams 16 kHz mono frames from the USB mic
#   2. Adaptive energy VAD detects an utterance and captures it until silence
#   3. WAV goes to Groq whisper-large-v3-turbo for transcription
#   4. Transcript must contain the wake word ("sipher" / "buddy") to open the
#      chat; with SIPHER_ACTIVE_SECONDS=0 (default) the chat stays open until
#      the service restarts, so you only say the wake word once.
#   5. Question goes to Groq openai/gpt-oss-20b, short spoken-style answer;
#      data questions get live /api/voice/context telemetry in the prompt
#   6. "rotate channel 0 to 100 degrees" is parsed and sent to the robot bridge
#      through the command endpoint (/api/voice/command)
#   7. Every transcript/action/answer is mirrored to the dashboard
#      (/api/voice/log) so the voice console, the TFT chat view and other
#      agents see it live
#   8. Answer is spoken with piper/espeak only when SIPHER_TTS=1
#
# Secrets: GROQ_API_KEY is read from the environment — never committed.
# Run: python3 agent.py   (or via deploy/systemd/sipher-voice.service)
#
# Env vars:
#   GROQ_API_KEY          required for cloud STT/LLM
#   SIPHER_MIC            ALSA device (default plughw:CARD=Device,DEV=0)
#   SIPHER_ACTIVE_SECONDS 0 = sticky chat after the wake word (default)
#   SIPHER_TTS            1 = speak answers (default 0: text on the TFT only)
#   SIPHER_AGENT_MODEL    chat model (default openai/gpt-oss-20b)

import io
import json
import os
import re
import sys
import time
import wave
import struct
import shutil
import subprocess
import threading
import math
import urllib.request

# ---------------------------------------------------------------- config

MIC = os.getenv("SIPHER_MIC", "plughw:CARD=Device,DEV=0")
RATE = 16000
FRAME_MS = 200                      # arecord chunk size
FRAME_BYTES = RATE * 2 * FRAME_MS // 1000   # S16_LE mono
SILENCE_END_S = 0.9                 # trailing silence that closes an utterance
MAX_UTTERANCE_S = 20.0              # hard cap so runaway noise still gets sent
VAD_DELTA = float(os.getenv("SIPHER_VAD_DELTA", "40"))  # rms above floor to count as speech
ACTIVE_SECONDS = float(os.getenv("SIPHER_ACTIVE_SECONDS", "0"))
CHAT_MODEL = os.getenv("SIPHER_AGENT_MODEL", "openai/gpt-oss-20b")
SESSION_STICKY = ACTIVE_SECONDS <= 0        # wake once, then keep answering
TTS_ENABLED = os.getenv("SIPHER_TTS", "0").strip().lower() in (
    "1", "true", "yes", "on")               # text-only on the TFT by default
API = os.getenv("SIPHER_API", "http://127.0.0.1:8888").rstrip("/")
STT_MODEL = "whisper-large-v3-turbo"
WAKE_WORDS = ("sipher", "cipher", "cypher", "sifer", "syfer", "buddy")
SYSTEM_PROMPT = (
    "You are Sipher, a friendly four-legged spider-style quadruped robot built "
    "around a Raspberry Pi 4. Your human talks to you by voice, so reply with "
    "short conversational speech: 1-3 sentences, no markdown, no lists, no "
    "emoji. Be direct, accurate, and a little playful."
)

# Optional env file outside the tree: ~/.config/sipher/voice.env (key=value)
ENV_FILE = os.path.expanduser("~/.config/sipher/voice.env")
if os.path.exists(ENV_FILE):
    for line in open(ENV_FILE, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())

# ---------------------------------------------------------------- groq client

def groq():
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return None
    try:
        from groq import Groq
        return Groq(api_key=key)
    except Exception as e:
        print("groq client unavailable:", e, flush=True)
        return None

CLIENT = groq()

# ---------------------------------------------------------------- helpers

def rms(frame):
    """Loudness of a raw int16 frame."""
    if len(frame) < 2:
        return 0
    n = len(frame) // 2
    vals = struct.unpack(f"<{n}h", frame)
    return math.sqrt(sum(v * v for v in vals) / n)


def wav_bytes(samples):
    """Wrap raw int16 mono PCM in a WAV container for the STT upload."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples)
    return buf.getvalue()


# ---------------------------------------------------------------- dashboard feed

def api(path, payload=None, timeout=4):
    """Call the Pi command endpoint (Layer 4/1 seam)."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        API + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode() or "{}")


def publish(role, text, action=None):
    """Mirror an exchange to the dashboard voice console (best effort)."""
    try:
        api("/api/voice/log", {"role": role, "text": text, "action": action})
    except Exception as e:
        print("feed error:", e, flush=True)


def live_context():
    """Compact live sensor/Pi snapshot so answers use real dashboard data."""
    try:
        snap = api("/api/voice/context", timeout=3)
    except Exception:
        return ""
    return json.dumps(
        {"sensors": snap.get("sensors") or {}, "pi": snap.get("pi") or {}},
        default=str)[:4000]


# ---------------------------------------------------------------- intent parsing

SERVO_CHANNEL = re.compile(
    r"(?:channel|servo|ch)\s*(\d{1,2})\s*(?:to|at|->|=)?\s*(\d{1,3})\s*"
    r"(?:degrees?|deg|°)",
    re.I)
SERVO_PLAIN = re.compile(
    r"(?:rotate|move|turn|swing|set|drive)\s+(?:the\s+)?"
    r"(?:servo\s+|channel\s+|ch\s+)?(\d{1,2})\s*(?:to|at|->|=)\s*(\d{1,3})",
    re.I)

DATA_WORDS = (
    "battery", "voltage", "current", "power", "temperature", "temp", "cpu",
    "memory", "ram", "disk", "sensor", "sensors", "distance", "range",
    "lidar", "tof", "imu", "pitch", "roll", "yaw", "gps", "status", "health",
    "data", "reading", "readings", "uptime",
)


def parse_servo(text):
    """'rotate channel 0 to 100 degrees' -> (0, 100); None if not a servo move."""
    for rx in (SERVO_CHANNEL, SERVO_PLAIN):
        m = rx.search(text)
        if m:
            ch, deg = int(m.group(1)), int(m.group(2))
            if 0 <= ch <= 15 and 0 <= deg <= 180:
                return ch, deg
    return None


def speak(text, speaking_flag):
    """TTS off the hot path; the mic is ignored while the flag is set."""
    if not TTS_ENABLED:
        print("say:", text, flush=True)
        return

    def run():
        speaking_flag.set()
        try:
            if shutil.which("piper"):
                # piper is dropped in ~/piper with a voice model when installed
                subprocess.run(
                    ["piper", "-m", "en_US-amy-medium.onnx", "-f", "/tmp/say.wav"],
                    input=text.encode(), check=False)
                subprocess.run(["aplay", "/tmp/say.wav"], check=False)
            elif shutil.which("espeak"):
                subprocess.run(["espeak", "-s", "150", text],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                print("TTS:", text, flush=True)
        finally:
            speaking_flag.clear()
            time.sleep(0.2)   # let the speaker/mic echo die out
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------- groq calls

def transcribe(audio):
    """WAV bytes → text via Groq STT."""
    if CLIENT is None:
        return ""
    try:
        tr = CLIENT.audio.transcriptions.create(
            file=("speech.wav", audio, "audio/wav"),
            model=STT_MODEL,
            language="en",
            response_format="text",
        )
        return str(tr).strip().lower()
    except Exception as e:
        print("STT error:", e, flush=True)
        return ""


HISTORY = []


def answer(question, context=""):
    """Question text → spoken-style answer from Groq chat."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    if context:
        messages.append({
            "role": "system",
            "content": ("Live dashboard telemetry for this question (use the real "
                        "numbers, do not invent values): " + context),
        })
    HISTORY.append({"role": "user", "content": question})
    del HISTORY[:-8]
    kwargs = dict(
        model=CHAT_MODEL,
        messages=messages + HISTORY,
        max_tokens=200,
        temperature=0.6,
    )
    if CHAT_MODEL.startswith("openai/gpt-oss"):
        kwargs["reasoning_effort"] = "low"   # keep voice answers fast
    try:
        try:
            res = CLIENT.chat.completions.create(**kwargs)
        except Exception:
            kwargs.pop("reasoning_effort", None)
            res = CLIENT.chat.completions.create(**kwargs)
        reply = res.choices[0].message.content.strip()
        HISTORY.append({"role": "assistant", "content": reply})
        del HISTORY[:-8]
        return reply
    except Exception as e:
        print("chat error:", e, flush=True)
        return "Sorry, my brain connect failed just now."


# ---------------------------------------------------------------- vad + loop

class Listener:
    """arecord pipe → adaptive energy VAD → utterance byte buffer."""

    def __init__(self):
        mic = MIC
        if mic.startswith("pw:"):
            mic = mic[3:]
        if mic.startswith(("bluez_input.", "alsa_input.", "pipewire:")):
            target = mic.split("pipewire:", 1)[1] if mic.startswith("pipewire:") else mic
            cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                   "-f", "pulse", "-i", target,
                   "-f", "s16le", "-acodec", "pcm_s16le",
                   "-ac", "1", "-ar", str(RATE), "-"]
        else:
            cmd = ["arecord", "-D", mic, "-f", "S16_LE", "-r", str(RATE),
                   "-c", "1", "-t", "raw", "-q"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.floor = 300.0          # ambient noise floor, adapts over time

    def read_frame(self):
        buf = self.proc.stdout.read(FRAME_BYTES)
        if len(buf) < FRAME_BYTES:
            rc = self.proc.poll()
            raise RuntimeError(
                f"arecord stream ended (rc={rc}) - mic busy? "
                "check `sudo fuser -v /dev/snd/*` or another voice service")
        return buf

    def utterance(self, speaking):
        """Block until a full utterance is captured."""
        pre = []
        voiced = 0
        silence = 0
        chunks = []
        while True:
            frame = self.read_frame()
            level = rms(frame)
            loud = level > self.floor + VAD_DELTA
            # adapt floor to ambient noise (slowly)
            self.floor = max(50.0, self.floor * 0.995 + level * 0.005)
            if speaking.is_set():
                pre = []; chunks = []; voiced = 0; silence = 0
                continue
            if loud:
                voiced += 1
                silence = 0
                if voiced >= 2:                       # 2 frames = speech starts
                    chunks = pre + [frame]
                    pre = []
                elif chunks:
                    chunks.append(frame)
            else:
                voiced = 0
                if chunks:
                    chunks.append(frame)
                    silence += 1
                    dur = len(chunks) * FRAME_MS / 1000
                    if silence * FRAME_MS / 1000 >= SILENCE_END_S or dur >= MAX_UTTERANCE_S:
                        return b"".join(chunks)
                else:
                    pre.append(frame)
                    if len(pre) > 3:          # keep ~0.6 s of pre-roll only
                        pre = pre[-3:]


def main():
    if CLIENT is None:
        sys.exit("GROQ_API_KEY missing — set it or use ~/.config/sipher/voice.env")
    speaking = threading.Event()
    while True:
        lis = None
        try:
            lis = Listener()
            print(f"listening on {MIC} — say 'sipher' or 'buddy'", flush=True)
            serve(lis, speaking)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            print("audio stream error:", e, "— restarting in 2s", flush=True)
            try:
                lis.proc.kill()
            except Exception:
                pass
            time.sleep(2)


def serve(lis, speaking):
    active_until = 0.0
    while True:
        audio = lis.utterance(speaking)
        text = transcribe(wav_bytes(audio))
        if not text:
            continue
        now = time.time()
        woke = any(w in text for w in WAKE_WORDS)
        chat_open = bool(re.search(r"\b(open|show)\b.*\b(chat|conversation|dashboard)\b|\bchat\s*box\b", text))
        if woke:
            body = re.sub(r"\b(?:sipher|cipher|cypher|sifer|syfer|buddy)\b", " ", text)
            body = re.sub(r"^(?:hey|ok|okay|yo)\b", " ", body.strip())
            body = body.strip(" ,.!?")
            tag = "wake"
        else:
            body = text
            tag = "follow-up"
        if woke or chat_open:
            # wake word or "open chat box" opens the chat; sticky mode keeps it open
            active_until = float("inf") if SESSION_STICKY else now + ACTIVE_SECONDS
        elif now > active_until:
            continue                                   # chatter before the wake word
        print(f"[{tag}] heard: {body or text!r}", flush=True)
        if not body:                                   # just the wake word
            publish("wake", "listening")
            speak("Yes?", speaking)
            continue
        publish("user", body)

        # Voice command: open/show the TFT conversation view
        if re.search(r"\b(open|show)\b.*\b(chat|conversation|dashboard)\b|\bchat\s*box\b", body):
            reply = "Chat is open. I'm listening."
            print("reply:", reply, flush=True)
            publish("assistant", reply)
            active_until = max(active_until, time.time() + 15)
            speak(reply, speaking)
            continue

        # Voice command: open/show the TFT conversation view
        if re.search(r"\b(open|show)\b.*\b(chat|conversation|dashboard)\b|\bchat\s*box\b", body):
            reply = "Chat is open. I'm listening."
            print("reply:", reply, flush=True)
            publish("assistant", reply)
            active_until = max(active_until, time.time() + 15)
            speak(reply, speaking)
            continue

        move = parse_servo(body)
        if move:
            ch, deg = move
            try:
                res = api("/api/voice/command", {"ch": ch, "deg": deg})
                publish("action", f"servo ch{ch} -> {deg} deg", res)
                ok = bool(res.get("ok"))
                reply = (f"moving channel {ch} to {deg} degrees" if ok
                         else "the bridge rejected that move")
            except Exception as e:
                publish("error", f"servo ch{ch} -> {deg} deg failed: {e}")
                reply = "I could not reach the robot bridge."
            print("reply:", reply, flush=True)
            publish("assistant", reply)
            active_until = max(active_until, time.time() + 15)
            speak(reply, speaking)
            continue

        context = ""
        if any(w in body for w in DATA_WORDS):
            context = live_context()
        reply = answer(body, context)
        print("reply:", reply, flush=True)
        publish("assistant", reply)
        # keep the session alive a beat longer than the answer duration
        active_until = max(active_until, time.time() + 15)
        speak(reply, speaking)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass

