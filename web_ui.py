"""
JARVIS Web UI — Lightweight Flask server accessible from phone/laptop.
Run: sudo -E .venv/bin/python3 web_ui.py
Open: http://<pi-ip>:5000  from any device on same WiFi.

No Tkinter, no blocking, fast response.
"""

import os
import sys
import time
import json
import threading
import traceback
import subprocess
import re

# ─── Add project root to path ──────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
os.chdir(SCRIPT_DIR)

from dotenv import load_dotenv
load_dotenv(os.path.join(SCRIPT_DIR, '.env'), override=True)

# In Web UI mode, keep MQ-3 enabled by default unless overridden in .env.
os.environ.setdefault('MQ3_ENABLED', 'true')

import faulthandler
faulthandler.enable()

from flask import Flask, request, jsonify

# LangChain tool decorator
try:
    from langchain_core.tools import tool
except ImportError:
    try:
        from langchain.tools import tool
    except ImportError:
        def tool(func):
            return func

# ─── Globals ────────────────────────────────────────────────────────────────
app = Flask(__name__)
jarvis_core = None
voice_engine = None
sensor_manager = None
sensor_fusion_engine = None
log_buffer = []          # Circular buffer of last 200 log lines
log_buffer_lock = threading.Lock()
MAX_LOG_LINES = 200
_init_done = threading.Event()
_status_text = "Initializing..."

llm_manager = None
_speak_replies = True
_last_cmd_norm = ""
_last_cmd_time = 0.0
_cmd_dedupe_lock = threading.Lock()
_manual_override_until = 0.0
_interaction_runtime = {"companion_state": None}
_servo_cmd_state_lock = threading.Lock()
_servo_last_cmd = {
  "neck": {"angle": None, "at": 0.0},
  "arm_l": {"angle": None, "at": 0.0},
  "arm_r": {"angle": None, "at": 0.0},
}

# Scanner state (replaces main.py module-level globals)
last_scan_result = None
face_tracker = None
person_follower = None


def _log(msg, tag=None):
    """Thread-safe log: print + store in buffer."""
    global log_buffer
    ts = time.strftime("%H:%M:%S")
    entry = {"ts": ts, "msg": msg.rstrip(), "tag": tag or "info"}
    with log_buffer_lock:
        log_buffer.append(entry)
        if len(log_buffer) > MAX_LOG_LINES:
            log_buffer = log_buffer[-MAX_LOG_LINES:]
    try:
        clean = msg.replace('\r', '').replace('\x00', '')
        print(clean, end="" if clean.endswith('\n') else "\n", flush=True)
    except Exception:
        pass


def _set_status(s):
    global _status_text
    _status_text = s


def _normalize_voice_command(text: str) -> str:
  """Normalize common STT variants/typos so action routing is more reliable."""
  t = (text or "").strip()
  if not t:
    return t

  lower = t.lower()
  replacements = {
    "rortate": "rotate",
    "rotete": "rotate",
    "salyut": "salute",
    "selute": "salute",
    "sailut": "salute",
    "agge": "aage",
    "agoo": "aage",
    "aoo": "aao",
    "pichhe": "peeche",
    "piche": "peeche",
    "haath": "hath",
    "temprature": "temperature",
    "temperatue": "temperature",
    "senser": "sensor",
    "sensar": "sensor",
    "namaskaar": "namaskar",
  }
  for bad, good in replacements.items():
    lower = lower.replace(bad, good)

  return " ".join(lower.split())


def _sanitize_user_visible_response(text: str) -> str:
  """Second-pass cleanup in API layer for any leaked provider/model boilerplate."""
  if not text:
    return text
  clean = text
  clean = re.sub(r"(?im)^\s*(model|provider|engine)\s*:\s*.*$", "", clean)
  clean = re.sub(r"\[(?:NVIDIA|Gemini|LLM|model)[^\]]*\]", "", clean, flags=re.IGNORECASE)
  clean = re.sub(r"(?i)as an ai model[^\.\n]*[\.\n]?", "", clean)
  clean = re.sub(r"(?i)i am an ai[^\.\n]*[\.\n]?", "", clean)
  clean = re.sub(r"\n{2,}", "\n", clean)
  return clean.strip()


def _classify_input_type(text: str) -> str:
  """Classify input as command, question, conversation, or invalid."""
  t = _normalize_voice_command(text)
  if not t:
    return "invalid"

  command_patterns = (
    "go forward", "move forward", "go back", "move backward",
    "turn left", "turn right", "turn 360", "rotate 360",
    "stop", "follow me", "stop follow", "stop following",
    "start avoidance", "stop avoidance",
    "smart auto", "companion mode", "escort mode", "follow status",
    "namaste", "salute", "dance",
    "temperature", "humidity", "gas", "mq3", "sensor", "distance", "motion",
    "happy birthday", "birthday", "wish", "bday",
    "birthday wish", "janamdin", "janmdin", "wish kro", "wish karo",
    "kro", "karo", "bolo", "bolo na", "hath", "haath",
    "greet", "gesture", "wave", "raise", "arm", "servo",
    "aage", "peeche", "baaye", "daaye", "chal", "chalo", "jao",
    "ruko", "ruk", "ghumo", "ghoomo", "ghuma", "ghumao",
    "left", "right", "forward", "backward",
  )
  if any(p in t for p in command_patterns):
    return "command"

  question_patterns = (
    "what", "why", "how", "when", "where", "who", "which",
    "kya", "kaise", "kab", "kahan", "kyun", "kaun",
  )
  if "?" in t or any(re.search(rf"\b{q}\b", t) for q in question_patterns):
    return "question"

  conversation_patterns = (
    "hello", "hi", "how are you", "thanks", "thank you", "good morning", "good night",
  )
  if any(p in t for p in conversation_patterns):
    return "conversation"

  return "invalid"


def _apply_strict_response_policy(user_text: str, response_text: str) -> str:
  """Return safety-first responses for control commands while allowing natural Q&A."""
  t = _normalize_voice_command(user_text)
  cleaned = _sanitize_user_visible_response(response_text or "")
  r = cleaned.lower()

  if "network" in r and ("slow" in r or "offline" in r):
    return "Network slow hai Sir, offline mode active."

  if ("gas" in r or "alcohol" in r) and ("detect" in r or "alert" in r):
    return "Warning Sir, alcohol vapor detected."

  if "obstacle" in r:
    return "Warning Sir, obstacle detected."

  kind = _classify_input_type(t)
  if kind == "invalid":
    # If a structured action can still be inferred from Hinglish/transcribed text,
    # do not block with a false "command unclear" response.
    if _infer_structured_action_from_text(t):
      return cleaned or "Task completed, Sir."
    # Prefer returning any meaningful response over a hard failure phrase.
    if cleaned and len(cleaned.strip()) >= 2:
      return cleaned
    return "Sir, command clear nahi hai."
  if kind in ("question", "conversation"):
    if cleaned:
      return cleaned
    return "Ji Sir, please ask again."

  if any(p in t for p in ("stop", "stop follow", "stop following", "stop avoidance")):
    return "Stopped, Sir."
  if "follow me" in t:
    return "Following you, Sir."

  # For normal commands, keep meaningful response text if available.
  if cleaned and len(cleaned.strip()) >= 2:
    return cleaned

  return cleaned or "Task completed, Sir."


def _try_fast_offline_action(user_text: str) -> str:
  """Execute action commands via offline responder first for low-latency control."""
  if not jarvis_core:
    return ""
  try:
    if not hasattr(jarvis_core, "_is_action_request"):
      return ""
    if not jarvis_core._is_action_request(user_text):
      return ""
    offline = getattr(jarvis_core, "offline_responder", None)
    if not offline:
      return ""
    result = offline.respond(user_text, reason="Fast offline action")
    text = _sanitize_user_visible_response(str((result or {}).get("text", "")))
    # Ignore generic fallback lines; let full pipeline handle those.
    if not text:
      return ""
    generic_markers = (
      "i can assist with", "offline mode", "how can i help", "jarvis ready",
    )
    if any(m in text.lower() for m in generic_markers):
      return ""
    return text
  except Exception:
    return ""


def _infer_structured_action_from_text(text: str):
  """Infer action/next JSON from natural voice text (e.g. 'salute and check temperature')."""
  t = _normalize_voice_command(text)
  if not t:
    return None

  action_candidates = []

  def add_action(name: str):
    if name not in action_candidates:
      action_candidates.append(name)

  if any(k in t for k in ("salute", "sailut", "सल्यूट", "सैल्यूट")):
    add_action("salute")
  if any(k in t for k in ("hands up", "raise hand", "raise both", "hath utha", "हाथ उठाओ")):
    add_action("hands_up")
  if any(k in t for k in ("move forward", "aage badho", "aage chalo", "forward", "aage")):
    add_action("move_forward")
  if any(k in t for k in ("move backward", "peeche jao", "peeche aao", "backward", "back", "peeche")):
    add_action("move_backward")
  if any(k in t for k in ("stop", "ruk jao", "ruko", "band karo", "halt")):
    add_action("stop")
  if any(k in t for k in ("follow me", "follow mode", "follow karo", "mere saath chalo", "following you")):
    add_action("follow_mode_on")
  if any(k in t for k in ("stop follow", "follow off", "follow band", "mat follow", "stop following")):
    add_action("follow_mode_off")
  if any(k in t for k in ("smart auto on", "start companion mode", "companion mode on", "escort mode on")):
    add_action("smart_auto_on")
  if any(k in t for k in ("smart auto off", "stop companion mode", "companion mode off", "escort mode off")):
    add_action("smart_auto_off")
  if any(k in t for k in ("temperature", "temp", "तापमान", "weather in room")):
    add_action("get_temperature")
  if any(k in t for k in ("detect person", "camera check", "run camera", "person detect", "koi aya", "someone came")):
    add_action("detect_person")
  if any(k in t for k in ("play music", "music", "gaana", "song")):
    add_action("play_music")
  if any(k in t for k in ("stunt", "stunt karo", "stunt kro", "show stunt")):
    add_action("stunt_show")
  if any(k in t for k in ("birthday", "wish birthday", "janamdin", "जन्मदिन")):
    add_action("wish_birthday")
  if any(k in t for k in ("obstacle", "distance", "ir", "front clear", "रास्ता")):
    add_action("detect_obstacle")

  if not action_candidates:
    return None

  # Build action chain: first action, then next nested actions.
  root = {"action": action_candidates[0], "parameters": {}, "response": ""}
  cur = root
  for act in action_candidates[1:]:
    cur["next"] = {"action": act, "parameters": {}, "response": ""}
    cur = cur["next"]

  # Friendly response text for first hop (optional; executor may append results).
  pretty = {
    "salute": "Task completed, Sir.",
    "hands_up": "Task completed, Sir.",
    "move_forward": "Task completed, Sir.",
    "move_backward": "Task completed, Sir.",
    "stop": "Stopped, Sir.",
    "follow_mode_on": "Following you, Sir.",
    "follow_mode_off": "Stopped, Sir.",
    "smart_auto_on": "Smart Auto activated, Sir.",
    "smart_auto_off": "Smart Auto stopped, Sir.",
    "get_temperature": "Task completed, Sir.",
    "detect_person": "Task completed, Sir.",
    "play_music": "Task completed, Sir.",
    "stunt_show": "Stunt mode activated, Sir.",
    "wish_birthday": "Task completed, Sir.",
    "detect_obstacle": "Warning Sir, obstacle detected.",
  }
  root["response"] = pretty.get(action_candidates[0], "Task completed, Sir.")
  return root


# ─── HTML UI (single page, works on phone) ─────────────────────────────────
HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>J.A.R.V.I.S.</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
:root{--bg:#0a0e14;--surface:#141922;--surface2:#1a2030;--border:#1e2a3a;--accent:#58a6ff;--accent2:#1f6feb;--accent-glow:rgba(88,166,255,0.15);--text:#e0e6ed;--text2:#7d8da0;--green:#3fb950;--red:#f85149;--orange:#d29922;--gold:#e3b341;--radius:12px}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','Inter',sans-serif;background:var(--bg);color:var(--text);height:100vh;height:100dvh;display:flex;flex-direction:column;overflow:hidden;-webkit-tap-highlight-color:transparent}

/* Header */
#header{background:linear-gradient(135deg,var(--surface) 0%,var(--surface2) 100%);padding:10px 16px;display:flex;align-items:center;gap:10px;border-bottom:1px solid var(--border);box-shadow:0 2px 12px rgba(0,0,0,0.3)}
#header h1{font-size:17px;color:var(--accent);flex:1;letter-spacing:2px;font-weight:700;text-shadow:0 0 20px var(--accent-glow)}
#status{font-size:11px;color:var(--text2);max-width:55%;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* Tabs */
#tabs{display:flex;background:var(--surface);border-bottom:1px solid var(--border)}
.tab{flex:1;padding:9px 4px;text-align:center;font-size:12px;color:var(--text2);cursor:pointer;border-bottom:2px solid transparent;transition:all .2s ease;font-weight:500}
.tab.active{color:var(--accent);border-bottom-color:var(--accent);background:var(--accent-glow)}
.tab:active{background:var(--border)}
.tab-panel{display:none;flex:1;overflow-y:auto}
.tab-panel.active{display:flex;flex-direction:column}

/* Options bar */
#opts-bar{display:flex;align-items:center;gap:6px;padding:6px 12px;background:var(--surface);font-size:11px;flex-wrap:wrap;border-bottom:1px solid var(--border)}
#opts-bar label{color:var(--text2)}
.toggle{position:relative;width:34px;height:18px;display:inline-block;vertical-align:middle}
.toggle input{opacity:0;width:0;height:0}
.toggle .sl{position:absolute;cursor:pointer;inset:0;background:#30363d;border-radius:9px;transition:.2s}
.toggle input:checked+.sl{background:var(--accent2)}
.toggle .sl::before{content:'';position:absolute;height:12px;width:12px;left:3px;bottom:3px;background:#fff;border-radius:50%;transition:.2s}
.toggle input:checked+.sl::before{transform:translateX(16px)}
select.opt-sel{background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:3px 6px;font-size:11px}

/* Mic mode selector */
#mic-mode-wrap{display:flex;align-items:center;gap:4px;margin-left:8px}
.mic-mode-btn{padding:3px 8px;border:1px solid var(--border);border-radius:10px;background:transparent;color:var(--text2);font-size:10px;cursor:pointer;transition:all .15s}
.mic-mode-btn.active{background:var(--accent2);color:#fff;border-color:var(--accent)}

/* Quick buttons */
#quick-btns{display:flex;gap:5px;overflow-x:auto;padding:6px 10px;background:var(--surface);scrollbar-width:none}
#quick-btns::-webkit-scrollbar{display:none}
.qbtn{padding:6px 12px;border:1px solid var(--border);border-radius:20px;background:var(--surface2);color:var(--text2);font-size:11px;cursor:pointer;white-space:nowrap;transition:all .15s;font-weight:500}
.qbtn:hover{border-color:var(--accent);color:var(--text)}
.qbtn:active{background:var(--accent2);color:#fff;border-color:var(--accent);transform:scale(0.95)}

/* Live sensor dashboard */
#sensor-bar{display:grid;grid-template-columns:repeat(auto-fill,minmax(85px,1fr));gap:4px;padding:6px 8px;background:var(--bg);border-bottom:1px solid var(--border)}
.s-card{display:flex;flex-direction:column;align-items:center;padding:4px 2px;border-radius:8px;background:var(--surface);border:1px solid var(--border);transition:all .3s ease;min-width:0}
.s-card.alert{border-color:var(--red);background:rgba(248,81,73,0.08);animation:alert-pulse 2s infinite}
.s-card.warn{border-color:var(--orange);background:rgba(210,153,34,0.08)}
.s-icon{font-size:14px;line-height:1}
.s-val{font-size:10px;font-weight:600;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;text-align:center}
.s-label{font-size:8px;color:var(--text2);text-transform:uppercase;letter-spacing:0.5px}
@keyframes alert-pulse{0%,100%{box-shadow:0 0 0 0 rgba(248,81,73,0)}50%{box-shadow:0 0 8px 2px rgba(248,81,73,0.3)}}

/* Risk alert banner */
#risk-banner{display:none;padding:6px 12px;background:linear-gradient(90deg,rgba(248,81,73,0.15),rgba(210,153,34,0.1));border-bottom:1px solid var(--red);font-size:11px;color:var(--red);font-weight:600;text-align:center;animation:alert-pulse 2s infinite}

/* Log */
#log{flex:1;overflow-y:auto;padding:8px 12px;font-family:'SF Mono','Fira Code','JetBrains Mono','Courier New',monospace;font-size:12px;line-height:1.7;scroll-behavior:smooth}
.log-user{color:var(--green);font-weight:600}
.log-jarvis{color:var(--accent);font-weight:600}
.log-info{color:var(--text2)}
.log-error{color:var(--red)}
.log-warning{color:var(--orange)}
.log-risk{color:var(--red);font-weight:bold;text-shadow:0 0 8px rgba(248,81,73,0.3)}
.log-tool{color:var(--gold)}
.ts{color:#3d4556;font-size:10px;margin-right:6px;font-weight:400}

/* Remote Control Panel */
#rc-panel{padding:14px;display:flex;flex-direction:column;align-items:center;gap:14px;flex:1;justify-content:center}
#rc-panel h3{color:var(--accent);font-size:15px;letter-spacing:2px;font-weight:700}

.rc-grid{display:grid;grid-template-columns:72px 72px 72px;grid-template-rows:72px 72px 72px;gap:8px;justify-content:center}
.rc-btn{border:1px solid var(--border);border-radius:14px;background:var(--surface);color:var(--text);font-size:24px;cursor:pointer;display:flex;align-items:center;justify-content:center;transition:all .12s ease;user-select:none;-webkit-user-select:none;touch-action:none;box-shadow:0 2px 8px rgba(0,0,0,0.2)}
.rc-btn:active{background:var(--accent2);border-color:var(--accent);transform:scale(0.92);box-shadow:0 0 12px var(--accent-glow)}
.rc-btn.active{background:var(--accent2);border-color:var(--accent);transform:scale(0.96)}
.rc-btn.stop-btn{background:linear-gradient(135deg,#b62324,#8b1a1a);border-color:#f85149;color:#fff;font-size:13px;font-weight:bold;touch-action:none;text-shadow:0 1px 2px rgba(0,0,0,0.3)}
.rc-btn.stop-btn:active{background:linear-gradient(135deg,#da3633,#b62324)}
.rc-spacer{visibility:hidden}

/* Speed slider */
.rc-speed{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--text2);width:240px}
.rc-speed input[type=range]{flex:1;accent-color:var(--accent);height:6px}

/* Servo controls */
.servo-row{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--text2);width:270px}
.servo-row label{min-width:50px;font-weight:500}
.servo-row input[type=range]{flex:1;accent-color:var(--accent)}
.servo-row span{min-width:35px;text-align:right;color:var(--accent);font-weight:700;font-size:13px}

/* Gesture grid */
.gesture-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;width:100%;max-width:340px}
.gest-btn{padding:10px 4px;border:1px solid var(--border);border-radius:12px;background:var(--surface);color:var(--text2);font-size:11px;cursor:pointer;text-align:center;transition:all .15s;font-weight:500}
.gest-btn:hover{border-color:var(--accent);color:var(--text)}
.gest-btn:active{background:var(--accent2);color:#fff;border-color:var(--accent);transform:scale(0.95)}

/* Input bar */
#input-bar{background:var(--surface);padding:8px 10px;display:flex;gap:8px;border-top:1px solid var(--border);box-shadow:0 -2px 12px rgba(0,0,0,0.2)}
#cmd{flex:1;padding:10px 14px;font-size:14px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg);color:var(--text);outline:none;transition:border-color .2s}
#cmd:focus{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent-glow)}
#send-btn{padding:10px 18px;border:none;border-radius:var(--radius);background:linear-gradient(135deg,var(--accent2),#2b7fff);color:#fff;font-size:14px;font-weight:600;cursor:pointer;min-width:65px;transition:all .15s;box-shadow:0 2px 8px rgba(31,111,235,0.3)}
#send-btn:active{background:#1158c7;transform:scale(0.96)}
#send-btn:disabled{background:#21262d;color:#484f58;box-shadow:none}
#mic-btn{padding:10px 14px;border:none;border-radius:var(--radius);background:var(--bg);color:var(--text2);font-size:18px;cursor:pointer;border:1px solid var(--border);transition:all .2s;position:relative}
#mic-btn:active{background:var(--border)}
#mic-btn.listening{background:var(--red);color:#fff;border-color:var(--red);animation:mic-pulse 1s infinite}
#mic-btn.continuous-on{box-shadow:0 0 0 2px var(--green);color:var(--green)}
@keyframes mic-pulse{0%,100%{opacity:1}50%{opacity:.5}}
#mic-status{font-size:10px;color:var(--red);text-align:center;padding:3px 10px;background:var(--surface);display:none}

/* Scrollbar */
::-webkit-scrollbar{width:3px;height:3px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:#2a3040;border-radius:4px}
::-webkit-scrollbar-thumb:hover{background:#3a4050}

/* Visitor panel */
#visitor-panel{padding:12px;display:flex;flex-direction:column;gap:10px;align-items:center;flex:1}
#visitor-panel h3{color:var(--accent);font-size:14px;letter-spacing:1px}
.v-card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:12px 14px;width:100%;max-width:340px}
.v-card h4{color:var(--accent);font-size:13px;margin-bottom:8px;font-weight:600}
.v-row{display:flex;align-items:center;gap:8px;font-size:11px;color:var(--text2);margin:5px 0}
.v-row label{min-width:80px;color:var(--text2)}
.v-row input[type=text],.v-row input[type=password]{flex:1;padding:6px 10px;border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--text);font-size:11px}
.v-status{display:inline-block;padding:3px 10px;border-radius:12px;font-size:10px;font-weight:bold}
.v-status.on{background:#0d3b0d;color:var(--green);border:1px solid var(--green)}
.v-status.off{background:#3b0d0d;color:var(--red);border:1px solid var(--red)}
.v-list{max-height:150px;overflow-y:auto;width:100%;max-width:340px}
.v-item{display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-bottom:1px solid var(--border);font-size:11px}
.v-item:last-child{border-bottom:none}
.v-item .v-name{color:var(--text);font-weight:600}
.v-item .v-meta{color:var(--text2);font-size:10px}
.v-log-item{font-size:10px;color:var(--text2);padding:4px 10px;border-left:2px solid var(--border)}

</style>
</head>
<body>

<!-- Header -->
<div id="header">
  <h1>J.A.R.V.I.S.</h1>
  <div id="status">Connecting...</div>
</div>

<!-- Tabs -->
<div id="tabs">
  <div class="tab active" data-tab="chat" onclick="switchTab('chat')">💬 Chat</div>
  <div class="tab" data-tab="rc" onclick="switchTab('rc')">🎮 Remote</div>
  <div class="tab" data-tab="gestures" onclick="switchTab('gestures')">🤖 Gestures</div>
  <div class="tab" data-tab="visitors" onclick="switchTab('visitors')">👥 Visitors</div>
</div>

<!-- ═══════ TAB 1: Chat ═══════ -->
<div id="panel-chat" class="tab-panel active">

  <!-- Options -->
  <div id="opts-bar">
    <label>🔊</label>
    <label class="toggle"><input type="checkbox" id="tts-toggle" checked><span class="sl"></span></label>
    <label style="margin-left:6px">Lang:</label>
    <select id="voice-lang" class="opt-sel">
      <option value="hi-IN" selected>Hindi</option>
      <option value="en-IN">English (IN)</option>
      <option value="en-US">English (US)</option>
    </select>
    <label style="margin-left:6px">Model:</label>
    <select id="model-select" class="opt-sel" onchange="switchModel(this.value)">
      <option value="">Loading...</option>
    </select>
    <div id="mic-mode-wrap">
      <span style="color:var(--text2);font-size:10px">🎤</span>
      <button class="mic-mode-btn active" id="mm-push" onclick="setMicMode('push')">Push</button>
      <button class="mic-mode-btn" id="mm-cont" onclick="setMicMode('continuous')">Always On</button>
    </div>
  </div>

  <!-- Quick buttons -->
  <div id="quick-btns">
    <button class="qbtn" onclick="send('hello jarvis')">Hello</button>
    <button class="qbtn" onclick="send('scan environment')">Scan</button>
    <button class="qbtn" onclick="send('smart sensor report')">📊 Sensors</button>
    <button class="qbtn" onclick="send('room explore karo')">🏠 Explore</button>
    <button class="qbtn" onclick="send('follow me')">🐕 Follow</button>
    <button class="qbtn" onclick="send('capture and analyze')">📷 Vision</button>
    <button class="qbtn" onclick="send('guest introduction')">🎉 Guest</button>
    <button class="qbtn" onclick="send('start expo demo')">🎪 Expo</button>
    <button class="qbtn" onclick="send('enable security mode')">🔒 Guard</button>
    <button class="qbtn" onclick="send('watch status')">👁 Watch</button>
    <button class="qbtn" onclick="send('risk assessment')">⚡ Risk</button>
    <button class="qbtn" onclick="send('tell joke hindi')">😂 Joke</button>
    <button class="qbtn" onclick="send('fun fact')">💡 Fact</button>
    <button class="qbtn" onclick="send('daily briefing')">📋 Brief</button>
    <button class="qbtn" onclick="send('free weather chandigarh')">🌤️ Weather</button>
    <button class="qbtn" onclick="send('system health')">🖥️ System</button>
    <button class="qbtn" onclick="send('calculate 2+2')">🧮 Calc</button>
    <button class="qbtn" onclick="send('play music')">🎵 Music</button>
  </div>

  <!-- Sensor dashboard -->
  <div id="risk-banner"></div>
  <div id="sensor-bar">
    <div class="s-card" id="sc-temp"><span class="s-icon">🌡️</span><span class="s-val" id="s-temp">--</span><span class="s-label">Temp</span></div>
    <div class="s-card" id="sc-hum"><span class="s-icon">💧</span><span class="s-val" id="s-hum">--</span><span class="s-label">Humid</span></div>
    <div class="s-card" id="sc-dist"><span class="s-icon">📏</span><span class="s-val" id="s-dist">--</span><span class="s-label">Dist</span></div>
    <div class="s-card" id="sc-gas"><span class="s-icon">💨</span><span class="s-val" id="s-gas">--</span><span class="s-label">Alcohol</span></div>
    <div class="s-card" id="sc-smoke"><span class="s-icon">🔥</span><span class="s-val" id="s-smoke">--</span><span class="s-label">Smoke</span></div>
    <div class="s-card" id="sc-motion"><span class="s-icon">🚶</span><span class="s-val" id="s-motion">—</span><span class="s-label">Motion</span></div>
    <div class="s-card" id="sc-ir-fl"><span class="s-icon">🔦</span><span class="s-val" id="s-ir-fl">--</span><span class="s-label">IR FL</span></div>
    <div class="s-card" id="sc-ir-fr"><span class="s-icon">🔦</span><span class="s-val" id="s-ir-fr">--</span><span class="s-label">IR FR</span></div>
    <div class="s-card" id="sc-cliff"><span class="s-icon">⬇️</span><span class="s-val" id="s-cliff">--</span><span class="s-label">Cliff</span></div>
  </div>

  <!-- Log -->
  <div id="log"></div>
</div>

<!-- ═══════ TAB 2: Remote Control ═══════ -->
<div id="panel-rc" class="tab-panel">
  <div id="rc-panel">
    <h3>🎮 REMOTE CONTROL</h3>

    <!-- D-Pad (8-direction + stop) -->
    <div class="rc-grid">
      <button class="rc-btn" data-dir="forward_left" title="Forward Left">◤</button>
      <button class="rc-btn" data-dir="forward" title="Forward">▲</button>
      <button class="rc-btn" data-dir="forward_right" title="Forward Right">◥</button>
      <button class="rc-btn" data-dir="left" title="Left">◄</button>
      <button class="rc-btn stop-btn" onclick="rcCmd('stop')" title="Stop">STOP</button>
      <button class="rc-btn" data-dir="right" title="Right">►</button>
      <button class="rc-btn" data-dir="backward_left" title="Backward Left">◣</button>
      <button class="rc-btn" data-dir="backward" title="Backward">▼</button>
      <button class="rc-btn" data-dir="backward_right" title="Backward Right">◢</button>
    </div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin-top:8px">
      <button class="qbtn" onclick="rcPulse('left',650)">↺ Turn Left</button>
      <button class="qbtn" onclick="rcPulse('right',650)">↻ Turn Right</button>
      <button class="qbtn" onclick="rcSpin360('right')">🌀 Spin</button>
      <button class="qbtn" onclick="send('jarvis stunt kro')">🎯 Stunt</button>
    </div>

    <!-- Speed -->
    <div class="rc-speed">
      <label>Speed:</label>
      <input type="range" id="rc-speed" min="30" max="100" value="70" step="5">
      <span id="rc-speed-val">70%</span>
    </div>

    <div class="rc-speed">
      <label>Profile:</label>
      <select id="rc-profile" class="opt-sel" style="flex:1">
        <option value="eco">Eco</option>
        <option value="normal">Normal</option>
        <option value="power" selected>Power</option>
        <option value="turbo">Turbo</option>
      </select>
      <button class="qbtn" style="padding:4px 8px;font-size:10px" onclick="applyMotorConfig()">Apply</button>
    </div>

    <div class="rc-speed">
      <label>Power:</label>
      <input type="range" id="rc-power-gain" min="80" max="170" value="118" step="1">
      <span id="rc-power-gain-val">118%</span>
    </div>

    <div class="rc-speed">
      <label>Start:</label>
      <input type="range" id="rc-min-duty" min="20" max="65" value="38" step="1">
      <span id="rc-min-duty-val">38%</span>
    </div>

    <div class="rc-speed" style="justify-content:space-between">
      <label style="display:flex;align-items:center;gap:6px">
        <input type="checkbox" id="rc-boost"> Turbo Boost
      </label>
      <button class="qbtn" style="padding:4px 8px;font-size:10px" onclick="loadMotorConfig()">Refresh</button>
    </div>

    <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin-top:2px;max-width:280px">
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcPulse('forward',550)">⬆ Forward</button>
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcPulse('backward',550)">⬇ Backward</button>
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcPulse('left',650)">⬅ Left</button>
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcPulse('right',650)">➡ Right</button>
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcPulse('curve_left',700)">↖ Curve L</button>
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcPulse('curve_right',700)">↗ Curve R</button>
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcSpin360('left')">⟲ 360</button>
      <button class="qbtn" style="font-size:10px;padding:5px 8px" onclick="rcSpin360('right')">⟳ 360</button>
    </div>

    <hr style="border-color:var(--border);width:260px;margin:4px 0">

    <!-- Servo Calibration -->
    <h4 style="color:var(--accent);font-size:12px;letter-spacing:1px;margin:0">🔧 SERVO CALIBRATION</h4>
    <p style="font-size:9px;color:var(--text2);margin:0;width:260px;text-align:center">Live servo limits are loaded from backend to avoid jams and wrong ranges.</p>

    <!-- Neck Servo -->
    <div class="servo-row">
      <label>Neck:</label>
      <input type="range" id="servo-neck" min="30" max="140" value="100" step="1" oninput="servoMove('neck',this.value)" onchange="servoCommit('neck',this.value)">
      <span id="servo-neck-val">100°</span>
    </div>
    <div style="display:flex;justify-content:space-between;width:260px;font-size:8px;color:var(--text2);margin-top:-4px;padding:0 30px 0 30px"><span id="servo-neck-min-lbl">RIGHT 30°</span><span id="servo-neck-mid-lbl">FRONT 100°</span><span id="servo-neck-max-lbl">LEFT 140°</span></div>

    <!-- Arm L Servo -->
    <div class="servo-row">
      <label>Arm L:</label>
      <input type="range" id="servo-arm_l" min="0" max="180" value="150" step="1" oninput="servoMove('arm_l',this.value)" onchange="servoCommit('arm_l',this.value)">
      <span id="servo-arm_l-val">150°</span>
    </div>
    <div style="display:flex;justify-content:space-between;width:260px;font-size:8px;color:var(--text2);margin-top:-4px;padding:0 30px 0 30px"><span id="servo-arm_l-min-lbl">UP 0°</span><span id="servo-arm_l-mid-lbl">CENTER 59°</span><span id="servo-arm_l-max-lbl">DOWN 150°</span></div>

    <!-- Arm R Servo -->
    <div class="servo-row">
      <label>Arm R:</label>
      <input type="range" id="servo-arm_r" min="0" max="180" value="0" step="1" oninput="servoMove('arm_r',this.value)" onchange="servoCommit('arm_r',this.value)">
      <span id="servo-arm_r-val">0°</span>
    </div>
    <div style="display:flex;justify-content:space-between;width:260px;font-size:8px;color:var(--text2);margin-top:-4px;padding:0 30px 0 30px"><span id="servo-arm_r-min-lbl">DOWN 0°</span><span id="servo-arm_r-mid-lbl">CENTER 91°</span><span id="servo-arm_r-max-lbl">UP 160°</span></div>

    <!-- Quick test buttons -->
    <div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:center;margin-top:2px">
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('neck','right')">Neck Right</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('neck','center')">Neck Center</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('neck','left')">Neck Left</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoToggleReverse('neck')">Neck Reverse</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoSaveCurrent('neck','center')">Save Neck Front</button>
    </div>
    <div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:center">
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('arm_l','up')">ArmL Up</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('arm_l','center')">ArmL Center</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('arm_l','down')">ArmL Down</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoToggleReverse('arm_l')">ArmL Reverse</button>
    </div>
    <div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:center">
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoSaveCurrent('arm_l','up')">Save ArmL Up</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoSaveCurrent('arm_l','center')">Save ArmL Center</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoSaveCurrent('arm_l','down')">Save ArmL Down</button>
    </div>
    <div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:center">
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('arm_r','up')">ArmR Up</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('arm_r','center')">ArmR Center</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoTest('arm_r','down')">ArmR Down</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoToggleReverse('arm_r')">ArmR Reverse</button>
    </div>
    <div style="display:flex;gap:4px;flex-wrap:wrap;justify-content:center">
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoSaveCurrent('arm_r','up')">Save ArmR Up</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoSaveCurrent('arm_r','center')">Save ArmR Center</button>
      <button class="qbtn" style="font-size:9px;padding:4px 8px" onclick="servoSaveCurrent('arm_r','down')">Save ArmR Down</button>
    </div>
    <button class="qbtn" style="font-size:10px;padding:6px 16px;background:var(--accent2);color:var(--accent);border-color:var(--accent);margin-top:4px" onclick="servoTest('all','center')">🎯 Front + Hands Center</button>
    <button class="qbtn" style="font-size:10px;padding:6px 16px;background:var(--accent2);color:var(--accent);border-color:var(--accent);margin-top:4px" onclick="servoSaveAllCurrent()">💾 Save Current Calibration</button>
    <button class="qbtn" style="font-size:10px;padding:6px 16px;margin-top:4px" onclick="servoRelaxAll()">🪫 Relax All Servos</button>

    <hr style="border-color:var(--border);width:260px;margin:4px 0">

    <!-- IP Camera -->
    <div style="width:260px">
      <div style="display:flex;align-items:center;gap:4px">
        <input type="text" id="cam-url" placeholder="📹 IP Webcam base URL (e.g. 192.168.1.5:8080)" style="flex:1;padding:5px 8px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text);font-size:11px">
        <button class="qbtn" onclick="toggleCam()" id="cam-toggle-btn" style="padding:5px 8px">📹</button>
      </div>
      <div style="font-size:8px;color:var(--text2);margin-top:2px">IP Webcam / DroidCam / any MJPEG source</div>
      <div id="cam-feed" style="display:none;margin-top:6px;border-radius:8px;overflow:hidden;background:#000;position:relative">
        <img id="cam-img" style="width:100%;display:block" alt="Camera Feed">
        <div id="cam-status" style="position:absolute;top:4px;left:4px;font-size:9px;color:#0f0;background:rgba(0,0,0,0.6);padding:2px 6px;border-radius:4px">LIVE</div>
      </div>
      <div id="cam-actions" style="display:none;margin-top:4px;gap:4px;flex-wrap:wrap;justify-content:center">
        <button class="qbtn" style="font-size:9px;padding:3px 8px" onclick="camCapture()">📸 Capture</button>
        <button class="qbtn" style="font-size:9px;padding:3px 8px" onclick="send('capture and analyze image')">🔍 Analyze</button>
        <button class="qbtn" style="font-size:9px;padding:3px 8px" onclick="send('security scan full')">🔫 Security</button>
        <button class="qbtn" style="font-size:9px;padding:3px 8px" onclick="send('check environment visual')">🏠 Env Check</button>
      </div>
    </div>

    <!-- Quick RC actions -->
    <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin-top:4px">
      <button class="qbtn" onclick="send('scan environment')">🔍 Scan</button>
      <button class="qbtn" onclick="send('start avoidance drive')">🛡 Auto-Avoid</button>
      <button class="qbtn" onclick="send('stop avoidance drive')">✋ Stop Avoid</button>
      <button class="qbtn" onclick="send('start companion mode')">🤖 Smart Auto ON</button>
      <button class="qbtn" onclick="send('stop companion mode')">⏹ Smart Auto OFF</button>
      <button class="qbtn" onclick="send('type mode on')">⌨️ Type Mode</button>
      <button class="qbtn" onclick="send('voice mode on')">🔊 Voice Mode</button>
      <button class="qbtn" onclick="send('follow me')">🐕 Follow</button>
      <button class="qbtn" onclick="send('stop following')">🛑 Stop Follow</button>
      <button class="qbtn" onclick="send('room explore karo')">🏠 Explore</button>
    </div>
    <div style="margin-top:10px;width:100%;padding:10px;border:1px solid var(--border);border-radius:10px;background:rgba(255,255,255,0.02)">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px">
        <h4 style="font-size:12px;color:var(--accent)">Interaction Modes</h4>
        <button class="qbtn" style="padding:3px 8px;font-size:10px" onclick="pollInteractionStatus()">Refresh</button>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin-bottom:8px">
        <span id="mode-smart-chip" style="padding:4px 8px;border-radius:999px;background:#3a1f1f;color:#ffb3b3;font-size:10px">Smart Auto OFF</span>
        <span id="mode-follow-chip" style="padding:4px 8px;border-radius:999px;background:#3a1f1f;color:#ffb3b3;font-size:10px">Follow OFF</span>
        <span id="mode-reply-chip" style="padding:4px 8px;border-radius:999px;background:#1a2a1a;color:#b7ffb7;font-size:10px">Voice Reply ON</span>
      </div>
      <div id="interaction-summary" style="font-size:10px;color:var(--text2);text-align:center;line-height:1.45">Checking interaction status...</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin-top:8px">
        <button class="qbtn" onclick="send('escort mode on')">🚶 Escort ON</button>
        <button class="qbtn" onclick="send('escort mode off')">🛑 Escort OFF</button>
        <button class="qbtn" onclick="send('smart auto status')">📡 Smart Status</button>
        <button class="qbtn" onclick="send('follow mode status')">🐕 Follow Status</button>
        <button class="qbtn" onclick="send('aage jao')">⬆ Aage Jao</button>
        <button class="qbtn" onclick="send('peeche aao')">⬇ Pichhe Jao</button>
        <button class="qbtn" onclick="send('ruk jao')">✋ Ruko</button>
      </div>
    </div>
  </div>
</div>

<!-- ═══════ TAB 3: Gestures ═══════ -->
<div id="panel-gestures" class="tab-panel">
  <div style="padding:12px;display:flex;flex-direction:column;gap:10px;align-items:center;flex:1">
    <h3 style="color:var(--accent);font-size:14px">🤖 GESTURES & COMBOS</h3>
    <div class="gesture-grid">
      <button class="gest-btn" onclick="gesture('namaste')">🙏 Namaste</button>
      <button class="gest-btn" onclick="gesture('wave')">👋 Wave</button>
      <button class="gest-btn" onclick="gesture('salute')">🫡 Salute</button>
      <button class="gest-btn" onclick="gesture('nod_yes')">✅ Nod Yes</button>
      <button class="gest-btn" onclick="gesture('nod_no')">❌ Nod No</button>
      <button class="gest-btn" onclick="gesture('raise_both')">🙌 Raise Both</button>
      <button class="gest-btn" onclick="gesture('bow')">🎩 Bow</button>
      <button class="gest-btn" onclick="gesture('look_around')">👀 Look</button>
      <button class="gest-btn" onclick="gesture('excited')">🎉 Excited</button>
      <button class="gest-btn" onclick="gesture('thinking')">🤔 Think</button>
      <button class="gest-btn" onclick="gesture('center_all')">🎯 Center</button>
      <button class="gest-btn" onclick="gesture('alert')">⚠️ Alert</button>
    </div>
    <h4 style="color:var(--text2);font-size:12px;margin-top:4px">Combos (Voice + Gesture + LCD)</h4>
    <div class="gesture-grid">
      <button class="gest-btn" onclick="send('perform combo dance')">💃 Dance</button>
      <button class="gest-btn" onclick="send('perform combo celebrate')">🎊 Celebrate</button>
      <button class="gest-btn" onclick="send('perform combo introduce')">📢 Introduce</button>
      <button class="gest-btn" onclick="send('perform combo bow')">🤵 Bow</button>
      <button class="gest-btn" onclick="send('perform combo alert')">🚨 Alert</button>
      <button class="gest-btn" onclick="send('perform combo namaste')">🙏 Namaste+</button>
      <button class="gest-btn" onclick="send('greet visitor')">🎉 Greet</button>
      <button class="gest-btn" onclick="send('showcase sensors')">📊 Showcase</button>
    </div>
  </div>
</div>

<!-- ═══════ TAB 4: Visitors ═══════ -->
<div id="panel-visitors" class="tab-panel">
  <div id="visitor-panel">
    <h3>👥 VISITOR MANAGEMENT</h3>

    <!-- Tracking Controls -->
    <div class="v-card">
      <h4>🔍 Visitor Tracking</h4>
      <div class="v-row">
        <label>Status:</label>
        <span id="vt-status" class="v-status off">OFF</span>
        <button class="qbtn" style="padding:4px 10px;font-size:10px;margin-left:auto" onclick="vtToggle()" id="vt-btn">▶ Start</button>
      </div>
      <div class="v-row">
        <label>Face Detect:</label>
        <label class="toggle"><input type="checkbox" id="vt-face" onchange="vtFaceToggle(this.checked)"><span class="slider"></span></label>
        <span id="vt-face-status" style="font-size:10px;color:var(--text2)">OFF</span>
      </div>
      <div class="v-row">
        <label>Current:</label>
        <span id="vt-current" style="color:var(--text)">No one</span>
      </div>
    </div>

    <!-- Owner Enrollment -->
    <div class="v-card">
      <h4>👑 Owner Voice</h4>
      <div id="owner-enrolled-info" style="display:none">
        <div class="v-row"><label>Owner:</label><span id="owner-name-disp" style="color:var(--green)">—</span>
          <span id="owner-verify-badge" class="v-status off">Not Verified</span>
        </div>
        <div class="v-row">
          <input type="text" id="owner-passphrase-verify" placeholder="Speak passphrase to verify...">
          <button class="qbtn" style="padding:4px 8px;font-size:10px" onclick="ownerVerify()">🔓 Verify</button>
        </div>
        <div class="v-row"><button class="qbtn" style="padding:3px 8px;font-size:9px;color:var(--red)" onclick="ownerReset()">Reset Enrollment</button></div>
      </div>
      <div id="owner-enroll-form">
        <div class="v-row"><label>Name:</label><input type="text" id="owner-name-input" placeholder="Your name" value=""></div>
        <div class="v-row"><label>Passphrase:</label><input type="text" id="owner-passphrase-input" placeholder="Secret phrase (3+ words)"></div>
        <button class="qbtn" style="padding:5px 12px;font-size:11px;margin-top:4px;width:100%" onclick="ownerEnroll()">👑 Enroll as Owner</button>
      </div>
    </div>

    <!-- Register Visitor -->
    <div class="v-card">
      <h4>📝 Register Visitor</h4>
      <div class="v-row">
        <input type="text" id="visitor-name-input" placeholder="Visitor's name">
        <button class="qbtn" style="padding:4px 10px;font-size:10px" onclick="registerVisitor()">Add</button>
      </div>
    </div>

    <!-- Visitor List -->
    <div class="v-card">
      <h4>📋 Known Visitors <span id="v-count" style="color:var(--text2);font-size:10px">(0)</span></h4>
      <div class="v-list" id="v-list">
        <div style="color:var(--text2);font-size:11px;padding:8px;text-align:center">No visitors yet</div>
      </div>
    </div>

    <!-- Visit Log -->
    <div class="v-card">
      <h4>📜 Recent Activity</h4>
      <div id="v-log" style="max-height:120px;overflow-y:auto">
        <div style="color:var(--text2);font-size:11px;padding:8px;text-align:center">No activity</div>
      </div>
    </div>

    <!-- Quick Actions -->
    <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;max-width:320px">
      <button class="qbtn" onclick="send('visitor tracking status')">📊 Status</button>
      <button class="qbtn" onclick="send('who is speaking')">🗣 Who</button>
      <button class="qbtn" onclick="send('list visitors')">📋 List</button>
      <button class="qbtn" onclick="send('visitor log')">📜 Log</button>
    </div>
  </div>
</div>

<!-- Mic status + Input (always visible) -->
<div id="mic-status"></div>
<div id="input-bar">
  <button id="mic-btn" onclick="toggleMic()" title="Voice input (tap or hold)">🎤</button>
  <input id="cmd" type="text" placeholder="Type or tap 🎤..." autocomplete="off">
  <button id="send-btn" onclick="sendInput()">Send</button>
</div>

<script>
/* ── Elements ── */
const logEl=document.getElementById('log'),cmdEl=document.getElementById('cmd'),
      statusEl=document.getElementById('status'),sendBtn=document.getElementById('send-btn'),
      micBtn=document.getElementById('mic-btn'),micStatus=document.getElementById('mic-status'),
      ttsToggle=document.getElementById('tts-toggle'),voiceLang=document.getElementById('voice-lang');
let lastIdx=0,polling=null,busy=false;
const modelSelectEl=document.getElementById('model-select');

/* ═══════ TABS ═══════ */
function switchTab(name){
  document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t.dataset.tab===name));
  document.querySelectorAll('.tab-panel').forEach(p=>p.classList.toggle('active',p.id==='panel-'+name));
  if(name==='rc'){loadMotorConfig();loadServoConfig();}
  if(name==='visitors'){refreshVisitorData();startVtPoll();}else{stopVtPoll();}
}

/* ═══════ LOG ═══════ */
function addLog(e){
  const d=document.createElement('div');
  d.className='log-'+(e.tag||'info');
  d.innerHTML='<span class="ts">'+e.ts+'</span>'+escHtml(e.msg);
  logEl.appendChild(d);
  while(logEl.children.length>300)logEl.removeChild(logEl.firstChild);
  logEl.scrollTop=logEl.scrollHeight;
  // RPi speaker handles TTS — browser TTS disabled to avoid double-speak
}
function escHtml(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')}
function poll(){
  fetch('/api/logs?since='+lastIdx).then(r=>r.json()).then(d=>{
    d.logs.forEach(addLog);lastIdx=d.next_idx;statusEl.textContent=d.status;
  }).catch(()=>{statusEl.textContent='Disconnected';});
}

function setModeChip(id,on,onText,offText){
  const el=document.getElementById(id);
  if(!el)return;
  el.textContent=on?onText:offText;
  el.style.background=on?'#1a2a1a':'#3a1f1f';
  el.style.color=on?'#b7ffb7':'#ffb3b3';
}

function pollInteractionStatus(){
  fetch('/api/interaction_status').then(r=>r.json()).then(d=>{
    if(d.error)return;
    setModeChip('mode-smart-chip',!!d.smart_auto_running,'Smart Auto ON','Smart Auto OFF');
    setModeChip('mode-follow-chip',!!d.follow_active,'Follow ON','Follow OFF');
    setModeChip('mode-reply-chip',!!d.voice_reply,'Voice Reply ON','Type Reply ON');
    const bits=[];
    if(d.active_mode) bits.push('Mode: '+d.active_mode);
    if(d.smart_state) bits.push('State: '+d.smart_state);
    if(d.smart_status) bits.push('Status: '+d.smart_status);
    if(d.mode_reason) bits.push('Reason: '+d.mode_reason);
    if(Array.isArray(d.sensor_sources) && d.sensor_sources.length) bits.push('Sensors: '+d.sensor_sources.join(', '));
    if(d.person_following) bits.push('Camera follow active');
    document.getElementById('interaction-summary').textContent=bits.join(' | ')||'Interaction modes idle.';
  }).catch(()=>{});
}

/* ═══════ SEND ═══════ */
let lastSentText='',lastSentTime=0;
function send(text){cmdEl.value=text;sendInput();}
function normalizeCommandText(v){return (v||'').toLowerCase().replace(/\s+/g,' ').trim();}
function shouldBypassUiDedupe(n){
  return n.startsWith('perform combo ') || n.startsWith('greet visitor') || n.startsWith('showcase sensors');
}
function sendInput(){
  const t=cmdEl.value.trim();if(!t||busy)return;
  const n=normalizeCommandText(t);
  const now=Date.now();if(!shouldBypassUiDedupe(n)&&n===lastSentText&&now-lastSentTime<2500)return;
  lastSentText=n;lastSentTime=now;
  busy=true;sendBtn.disabled=true;sendBtn.textContent='...';cmdEl.value='';
  _doSend(t,0);
}
function _doSend(t,attempt){
  fetch('/api/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:t})})
  .then(r=>{
    if(r.status===429 && attempt<5){
      // JARVIS is speaking — retry after short delay
      micStatus.textContent='⏳ Waiting for JARVIS...';micStatus.style.display='block';
      setTimeout(()=>_doSend(t,attempt+1),1500);
    } else {
      return r.json().then(()=>{busy=false;sendBtn.disabled=false;sendBtn.textContent='Send';cmdEl.focus();setTimeout(pollInteractionStatus,250);});
    }
  })
  .catch(()=>{busy=false;sendBtn.disabled=false;sendBtn.textContent='Send';});
}

/* ═══════ REMOTE CONTROL ═══════ */
let rcInterval=null;
let rcStopTimeout=null;
let rcPressStartedAt=0;
let rcRequestState={inFlight:false,pending:null,lastSentAt:0,lastKey:''};
const rcTapMinimumMs={forward:260,backward:260,left:520,right:520};
const rcSpeedEl=document.getElementById('rc-speed'),rcSpeedVal=document.getElementById('rc-speed-val');
const rcProfileEl=document.getElementById('rc-profile');
const rcPowerGainEl=document.getElementById('rc-power-gain');
const rcPowerGainVal=document.getElementById('rc-power-gain-val');
const rcMinDutyEl=document.getElementById('rc-min-duty');
const rcMinDutyVal=document.getElementById('rc-min-duty-val');
const rcBoostEl=document.getElementById('rc-boost');
rcSpeedEl.oninput=()=>{rcSpeedVal.textContent=rcSpeedEl.value+'%'};
if(rcPowerGainEl){rcPowerGainEl.oninput=()=>{rcPowerGainVal.textContent=rcPowerGainEl.value+'%';};}
if(rcMinDutyEl){rcMinDutyEl.oninput=()=>{rcMinDutyVal.textContent=rcMinDutyEl.value+'%';};}

function loadMotorConfig(){
  fetch('/api/motor_config').then(r=>r.json()).then(d=>{
    if(!d || d.error || !d.config) return;
    const c=d.config;
    if(rcProfileEl && c.profile) rcProfileEl.value=c.profile;
    if(rcPowerGainEl && c.power_gain!=null){
      const v=Math.max(80,Math.min(170,Math.round(Number(c.power_gain)*100)));
      rcPowerGainEl.value=v;
      rcPowerGainVal.textContent=v+'%';
    }
    if(rcMinDutyEl && c.min_drive_duty!=null){
      const v=Math.max(20,Math.min(65,Math.round(Number(c.min_drive_duty))));
      rcMinDutyEl.value=v;
      rcMinDutyVal.textContent=v+'%';
    }
  }).catch(()=>{});
}

function applyMotorConfig(){
  const payload={
    profile:(rcProfileEl?.value||'power'),
    power_gain:parseInt(rcPowerGainEl?.value||'118',10)/100,
    min_drive_duty:parseInt(rcMinDutyEl?.value||'38',10)
  };
  fetch('/api/motor_config',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload)
  }).then(r=>r.json()).then(()=>{}).catch(()=>{});
}

function rcCmd(dir, extra){
  const payload={
    action:dir,
    speed:parseInt(rcSpeedEl.value,10),
    boost:!!(rcBoostEl&&rcBoostEl.checked)
  };
  if(extra && typeof extra==='object'){
    Object.assign(payload, extra);
  }
  const key=JSON.stringify(payload);
  const now=Date.now();
  if(key===rcRequestState.lastKey && now-rcRequestState.lastSentAt<120){
    return Promise.resolve();
  }
  rcRequestState.pending=payload;
  return flushRcCmd();
}
function flushRcCmd(){
  if(rcRequestState.inFlight || !rcRequestState.pending) return Promise.resolve();
  const payload=rcRequestState.pending;
  rcRequestState.pending=null;
  rcRequestState.inFlight=true;
  rcRequestState.lastKey=JSON.stringify(payload);
  rcRequestState.lastSentAt=Date.now();
  return fetch('/api/rc',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload)})
    .catch(()=>{})
    .finally(()=>{
      rcRequestState.inFlight=false;
      if(rcRequestState.pending) flushRcCmd();
    });
}
let rcActiveDir='';
function clearRcStopDelay(){
  if(rcStopTimeout){
    clearTimeout(rcStopTimeout);
    rcStopTimeout=null;
  }
}
function rcMinimumHoldMs(dir){
  return rcTapMinimumMs[dir] || 220;
}
function setRcActiveButton(dir){
  document.querySelectorAll('.rc-btn[data-dir]').forEach(btn=>{
    btn.classList.toggle('active', btn.getAttribute('data-dir')===dir && !!dir);
  });
}
function rcStart(dir){
  if(!dir) return;
  clearRcStopDelay();
  if(rcActiveDir===dir) return;
  rcActiveDir=dir;
  rcPressStartedAt=Date.now();
  setRcActiveButton(dir);
  rcCmd(dir);
  clearInterval(rcInterval);
  rcInterval=setInterval(()=>{
    if(rcActiveDir===dir) rcCmd(dir);
  },260);
}
function rcStop(force=false){
  if(!force && !rcActiveDir && !rcInterval) return;
  if(!force && rcStopTimeout) return;
  const activeDir=rcActiveDir;
  const heldMs=activeDir && rcPressStartedAt ? (Date.now()-rcPressStartedAt) : 0;
  const remainingMs=!force && activeDir ? (rcMinimumHoldMs(activeDir)-heldMs) : 0;
  if(remainingMs>0){
    rcStopTimeout=setTimeout(()=>rcStop(true), remainingMs);
    return;
  }
  clearRcStopDelay();
  rcActiveDir='';
  rcPressStartedAt=0;
  setRcActiveButton('');
  clearInterval(rcInterval);rcInterval=null;
  rcCmd('stop');
}
function rcPulse(dir, ms){
  const durationMs=Math.max(120, Math.min(4000, parseInt(ms||500,10)));
  rcCmd(dir,{duration_ms:durationMs});
}
function rcSpin360(direction){
  rcCmd('spin360',{direction:(direction||'right'),duration_ms:1350});
}
// Attach touch events properly to prevent missed touchend
document.querySelectorAll('.rc-btn').forEach(btn=>{
  btn.addEventListener('mousedown',e=>{if(e.button!==0) return;const d=btn.getAttribute('data-dir');if(d)rcStart(d);});
  btn.addEventListener('mouseup',()=>rcStop());
  btn.addEventListener('mouseleave',()=>rcStop());
  btn.addEventListener('touchstart',e=>{e.preventDefault();const d=btn.getAttribute('data-dir');if(d)rcStart(d);},{passive:false});
  btn.addEventListener('touchend',e=>{e.preventDefault();rcStop();},{passive:false});
  btn.addEventListener('touchcancel',e=>{e.preventDefault();rcStop();},{passive:false});
  btn.addEventListener('pointerdown',e=>{if(e.pointerType!=='mouse'){const d=btn.getAttribute('data-dir');if(d)rcStart(d);}});
  btn.addEventListener('pointerup',()=>rcStop());
  btn.addEventListener('pointercancel',()=>rcStop());
});
// Global failsafe: if release happens outside buttons, force stop.
window.addEventListener('mouseup',()=>rcStop());
window.addEventListener('touchend',()=>rcStop(),{passive:true});
window.addEventListener('blur',()=>rcStop(true));
document.addEventListener('visibilitychange',()=>{if(document.hidden)rcStop(true);});

// Keyboard directional control (arrows / WASD) as remote-control fallback.
const rcKeyToDir={
  ArrowUp:'forward',ArrowDown:'backward',ArrowLeft:'left',ArrowRight:'right',
  w:'forward',W:'forward',s:'backward',S:'backward',a:'left',A:'left',d:'right',D:'right'
};
document.addEventListener('keydown',e=>{
  const tag=(e.target&&e.target.tagName)||'';
  if(tag==='INPUT'||tag==='TEXTAREA'||(e.target&&e.target.isContentEditable)) return;
  const dir=rcKeyToDir[e.key];
  if(!dir) return;
  if(e.repeat && rcActiveDir===dir) return;
  e.preventDefault();
  rcStart(dir);
});
document.addEventListener('keyup',e=>{
  const dir=rcKeyToDir[e.key];
  if(!dir) return;
  e.preventDefault();
  rcStop();
});

/* ═══════ SERVO CONTROL ═══════ */
function servoMove(name,val){
  const safeAngle = clampServoAngle(name, parseInt(val, 10));
  document.getElementById('servo-'+name).value=safeAngle;
  document.getElementById('servo-'+name+'-val').textContent=safeAngle+'°';
  queueServoSend(name, safeAngle, false);
}

function servoCommit(name,val){
  const safeAngle = clampServoAngle(name, parseInt(val, 10));
  const st = servoSendState[name] || (servoSendState[name] = {timer:null, inFlight:false, queued:null});
  st.queued = {angle:safeAngle, detach:false};
  if (st.timer){
    clearTimeout(st.timer);
    st.timer = null;
  }
  flushServoSend(name);
}

// Throttle servo slider updates to prevent request floods that can cause lag/hangs.
const SERVO_DRAG_DEBOUNCE_MS = 220;
const servoSendState = {
  neck: {timer:null, inFlight:false, queued:null},
  arm_l: {timer:null, inFlight:false, queued:null},
  arm_r: {timer:null, inFlight:false, queued:null},
};
const servoCenters = {neck:100, arm_l:150, arm_r:0};
const servoMidpoints = {neck:100, arm_l:59, arm_r:91};
const servoIdleAngles = {neck:100, arm_l:59, arm_r:91};
const servoRanges = {
  neck: {min:30, max:140},
  arm_l: {min:0, max:180},
  arm_r: {min:0, max:180},
};
const servoNamedAngles = {
  neck: {left:140, center:100, right:30},
  arm_l: {up:0, center:59, mid:59, idle:59, down:150},
  arm_r: {down:0, center:91, mid:91, idle:91, up:160, salute:10},
};

function clampServoAngle(name, angle){
  const r = servoRanges[name] || {min:0, max:180};
  const a = Number.isFinite(angle) ? angle : parseInt(angle, 10);
  return Math.min(r.max, Math.max(r.min, Number.isFinite(a) ? a : 90));
}

function queueServoSend(name, angle, detach=false){
  const st = servoSendState[name] || (servoSendState[name] = {timer:null, inFlight:false, queued:null});
  st.queued = {angle:clampServoAngle(name, angle), detach:!!detach};
  if (st.timer) clearTimeout(st.timer);
  st.timer = setTimeout(()=>flushServoSend(name), SERVO_DRAG_DEBOUNCE_MS);
}

function flushServoSend(name){
  const st = servoSendState[name];
  if (!st) return;
  st.timer = null;

  if (st.inFlight){
    st.timer = setTimeout(()=>flushServoSend(name), 50);
    return;
  }

  if (st.queued === null || st.queued === undefined) return;
  const queued = st.queued;
  const angle = clampServoAngle(name, queued.angle);
  const detach = !!queued.detach;
  st.queued = null;
  st.inFlight = true;

  fetch('/api/servo',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({servo:name,angle:angle,detach:detach})
  }).then(async (resp)=>{
    let payload = null;
    try { payload = await resp.json(); } catch(e) {}
    // Servo lock contention can happen during gestures; retry the latest value.
    if (resp.status === 429 || (payload && payload.busy)) {
      st.queued = {angle:angle, detach:detach};
      return;
    }
    if (payload && payload.ok) {
      const appliedAngle = clampServoAngle(name, payload.angle);
      const slider = document.getElementById('servo-'+name);
      const valEl = document.getElementById('servo-'+name+'-val');
      if (slider) slider.value = String(appliedAngle);
      if (valEl) valEl.textContent = appliedAngle + '°';
    }
  }).catch(()=>{
    st.queued = {angle:angle, detach:detach};
  }).finally(()=>{
    st.inFlight = false;
    if (st.queued !== null && st.queued !== undefined){
      st.timer = setTimeout(()=>flushServoSend(name), SERVO_DRAG_DEBOUNCE_MS);
    }
  });
}

function servoRelaxAll(){
  fetch('/api/servo_detach',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({servo:'all'})
  }).catch(()=>{});
}

function servoToggleReverse(name){
  fetch('/api/servo_reverse',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({servo:name})
  }).then(r=>r.json()).then(d=>{
    if(!d || !d.ok) return;
    const st = servoSendState[name];
    if(st){
      if(st.timer) clearTimeout(st.timer);
      st.timer = null;
      st.queued = null;
    }
    return loadServoConfig();
  }).catch(()=>{});
}

function servoSaveCurrent(name,target){
  const slider = document.getElementById('servo-'+name);
  if(!slider) return Promise.resolve(false);
  const angle = clampServoAngle(name, parseInt(slider.value, 10));
  return fetch('/api/servo_calibration',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({servo:name,target:target,angle:angle,persist_reverse:true})
  }).then(r=>r.json()).then(d=>{
    if(!d || !d.ok) return false;
    return loadServoConfig().then(()=>true);
  }).catch(()=>false);
}

function servoSaveAllCurrent(){
  return Promise.all([
    servoSaveCurrent('neck','center'),
    servoSaveCurrent('arm_l','up'),
    servoSaveCurrent('arm_l','center'),
    servoSaveCurrent('arm_l','down'),
    servoSaveCurrent('arm_r','up'),
    servoSaveCurrent('arm_r','center'),
    servoSaveCurrent('arm_r','down')
  ]).catch(()=>{});
}

function loadServoConfig(){
  return fetch('/api/servo_config').then(r=>r.json()).then(d=>{
    if (!d || !d.ok || !d.servos) return;
    applyServoConfig(d.servos);
    return true;
  }).catch(()=>false);
}

function applyServoConfig(cfg){
  ['neck','arm_l','arm_r'].forEach(name=>{
    const c = cfg[name];
    const slider = document.getElementById('servo-'+name);
    const valEl = document.getElementById('servo-'+name+'-val');
    if (!c || !slider || !valEl) return;

    const min = Number(c.min_angle);
    const max = Number(c.max_angle);
    const preferredCenter = Number.isFinite(c.center_angle) ? Number(c.center_angle) : Math.round((min + max) / 2);
    const preferredMid = Number.isFinite(c.mid_angle) ? Number(c.mid_angle) : Math.round((min + preferredCenter) / 2);
    const preferredIdle = Number.isFinite(c.idle_angle) ? Number(c.idle_angle) : preferredMid;
    const preferredUp = Number.isFinite(c.up_angle) ? Number(c.up_angle) : (c.reverse ? max : min);
    const center = Number.isFinite(c.current_angle) ? Number(c.current_angle) : preferredCenter;
    servoCenters[name] = Math.min(max, Math.max(min, preferredCenter));
    servoMidpoints[name] = Math.min(max, Math.max(min, preferredMid));
    servoIdleAngles[name] = Math.min(max, Math.max(min, preferredIdle));
    servoRanges[name] = {min:min, max:max};

    slider.min = String(min);
    slider.max = String(max);
    slider.value = String(Math.min(max, Math.max(min, center)));
    valEl.textContent = slider.value + '°';

    const minLbl = document.getElementById('servo-'+name+'-min-lbl');
    const midLbl = document.getElementById('servo-'+name+'-mid-lbl');
    const maxLbl = document.getElementById('servo-'+name+'-max-lbl');

    if (name === 'neck'){
      servoNamedAngles[name] = c.reverse
        ? {left:max, center:servoCenters[name], right:min}
        : {left:max, center:servoCenters[name], right:min};
      if (c.reverse){
        if (minLbl) minLbl.textContent = 'LEFT ' + min + '°';
        if (midLbl) midLbl.textContent = 'FRONT ' + servoCenters[name] + '°';
        if (maxLbl) maxLbl.textContent = 'RIGHT ' + max + '°';
      } else {
        if (minLbl) minLbl.textContent = 'RIGHT ' + min + '°';
        if (midLbl) midLbl.textContent = 'FRONT ' + servoCenters[name] + '°';
        if (maxLbl) maxLbl.textContent = 'LEFT ' + max + '°';
      }
    } else {
      const upAngle = preferredUp;
      const downAngle = servoCenters[name];
      const midAngle = servoMidpoints[name];
      const idleAngle = servoIdleAngles[name];
      servoNamedAngles[name] = {up:upAngle, center:midAngle, mid:midAngle, idle:idleAngle, down:downAngle};
      if (c.reverse){
        if (minLbl) minLbl.textContent = 'DOWN ' + min + '°';
        if (midLbl) midLbl.textContent = 'CENTER ' + midAngle + '°';
        if (maxLbl) maxLbl.textContent = 'UP ' + upAngle + '°';
      } else {
        if (minLbl) minLbl.textContent = 'UP ' + min + '°';
        if (midLbl) midLbl.textContent = 'CENTER ' + midAngle + '°';
        if (maxLbl) maxLbl.textContent = 'DOWN ' + downAngle + '°';
      }
    }
  });
}
function servoTest(name,angle){
  if(typeof angle === 'string'){
    const named = servoNamedAngles[name] || {};
    if(Object.prototype.hasOwnProperty.call(named, angle)){
      angle = named[angle];
    }
  }
  if(name==='all'&&angle==='center'){
    ['neck','arm_l','arm_r'].forEach(s=>{
      let v=s==='neck' ? (servoCenters[s] ?? 90) : (servoIdleAngles[s] ?? servoMidpoints[s] ?? 90);
      document.getElementById('servo-'+s).value=v;
      document.getElementById('servo-'+s+'-val').textContent=v+'°';
      servoCommit(s,v);
    });
    return;
  }
  const safeAngle = clampServoAngle(name, parseInt(angle,10));
  document.getElementById('servo-'+name).value=safeAngle;
  document.getElementById('servo-'+name+'-val').textContent=safeAngle+'°';
  servoCommit(name,safeAngle);
}

/* ═══════ IP CAMERA ═══════ */
let _camUrl='';
function toggleCam(){
  let url=document.getElementById('cam-url').value.trim();
  const feed=document.getElementById('cam-feed');
  const img=document.getElementById('cam-img');
  const btn=document.getElementById('cam-toggle-btn');
  const actions=document.getElementById('cam-actions');
  const status=document.getElementById('cam-status');
  if(feed.style.display==='none'||feed.style.display===''){
    if(!url){alert('Enter IP Webcam URL\\ne.g. 192.168.1.5:8080');return;}
    // Auto-fix URL: add http:// if missing, append /video if no path
    if(!url.startsWith('http'))url='http://'+url;
    const u=new URL(url);
    if(u.pathname==='/'||u.pathname===''){
      // Try common MJPEG paths
      url=u.origin+'/video';
    }
    _camUrl=url.replace(/\/video$/,'')||url;
    img.onerror=()=>{
      // Try /shot.jpg for still image fallback
      status.textContent='STILL';
      img.onerror=()=>{feed.style.display='none';actions.style.display='none';btn.textContent='📹';addLog({ts:new Date().toLocaleTimeString(),msg:'Camera failed — check URL & IP Webcam app',tag:'error'});};
      _camStillMode=true;_camStillRefresh();
    };
    img.onload=()=>{status.textContent='LIVE';};
    img.src=url;
    feed.style.display='block';actions.style.display='flex';btn.textContent='⏹️';
    // Save URL to server
    fetch('/api/cam_url',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:_camUrl})}).catch(()=>{});
  } else {
    img.src='';feed.style.display='none';actions.style.display='none';btn.textContent='📹';
    _camStillMode=false;clearInterval(_camStillTimer);
  }
}
let _camStillMode=false,_camStillTimer=null;
function _camStillRefresh(){
  clearInterval(_camStillTimer);
  const img=document.getElementById('cam-img');
  _camStillTimer=setInterval(()=>{
    if(!_camStillMode)return clearInterval(_camStillTimer);
    img.src=_camUrl+'/shot.jpg?t='+Date.now();
  },500);
  img.src=_camUrl+'/shot.jpg?t='+Date.now();
}
function camCapture(){
  const img=document.getElementById('cam-img');
  const c=document.createElement('canvas');c.width=img.naturalWidth;c.height=img.naturalHeight;
  c.getContext('2d').drawImage(img,0,0);
  const a=document.createElement('a');a.href=c.toDataURL('image/jpeg');a.download='jarvis_capture.jpg';a.click();
  addLog({ts:new Date().toLocaleTimeString(),msg:'Photo captured',tag:'info'});
}

/* ═══════ GESTURE ═══════ */
let _gestBusy=false;
function gesture(name){
  if(_gestBusy)return;
  _gestBusy=true;
  fetch('/api/gesture',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:name})}).catch(()=>{}).finally(()=>{setTimeout(()=>{loadServoConfig();_gestBusy=false;},2000);});
}

/* ═══════ VISITOR MANAGEMENT ═══════ */
let vtPoll=null;
function vtToggle(){
  const btn=document.getElementById('vt-btn');
  const st=document.getElementById('vt-status');
  if(st.textContent==='ON'){
    fetch('/api/visitor/stop',{method:'POST'}).then(()=>{st.textContent='OFF';st.className='v-status off';btn.textContent='▶ Start';stopVtPoll();}).catch(()=>{});
  } else {
    const face=document.getElementById('vt-face').checked;
    fetch('/api/visitor/start',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({face:face})})
    .then(()=>{st.textContent='ON';st.className='v-status on';btn.textContent='⏹ Stop';startVtPoll();}).catch(()=>{});
  }
}
function vtFaceToggle(on){
  if(on) fetch('/api/visitor/face_track',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'start'})}).catch(()=>{});
  else fetch('/api/visitor/face_track',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'stop'})}).catch(()=>{});
  document.getElementById('vt-face-status').textContent=on?'ON':'OFF';
}
function ownerEnroll(){
  const name=document.getElementById('owner-name-input').value.trim()||'Sir';
  const pass=document.getElementById('owner-passphrase-input').value.trim();
  if(!pass||pass.split(' ').length<2){alert('Enter a passphrase with at least 2-3 words');return;}
  send('enroll owner '+pass+' | '+name);
  setTimeout(refreshVisitorData,2000);
}
function ownerVerify(){
  const pass=document.getElementById('owner-passphrase-verify').value.trim();
  if(!pass){alert('Enter your passphrase');return;}
  send('verify owner '+pass);
  setTimeout(refreshVisitorData,2000);
}
function ownerReset(){
  if(!confirm('Reset owner enrollment?'))return;
  send('reset owner');
  setTimeout(refreshVisitorData,2000);
}
function registerVisitor(){
  const name=document.getElementById('visitor-name-input').value.trim();
  if(!name){alert('Enter visitor name');return;}
  fetch('/api/visitor/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:name})})
  .then(r=>r.json()).then(d=>{
    if(d.ok){document.getElementById('visitor-name-input').value='';refreshVisitorData();}
  }).catch(()=>{});
}

/* ═══════ MODEL SELECTOR ═══════ */
function loadModels(){
  if(!modelSelectEl) return;
  fetch('/api/models').then(r=>r.json()).then(d=>{
    if(!d || !Array.isArray(d.models)){
      modelSelectEl.innerHTML='<option value="">Offline</option>';
      modelSelectEl.disabled=true;
      modelSelectEl.title='No model data available';
      return;
    }
    const activeModel=d.active_model||'';
    const activeName=d.active||'Offline';
    const opts=[];
    d.models.forEach(m=>{
      const id=(m&&(m.model_id||m.id))?(m.model_id||m.id):'';
      const name=(m&&m.name)?m.name:id;
      if(!id) return;
      const selected=(id===activeModel)?' selected':'';
      opts.push('<option value="'+id+'"'+selected+'>'+name+'</option>');
    });
    if(!opts.length){
      modelSelectEl.innerHTML='<option value="">Offline</option>';
      modelSelectEl.disabled=true;
      modelSelectEl.title=d.error||'No online models configured';
      return;
    }
    modelSelectEl.innerHTML=opts.join('');
    modelSelectEl.disabled=false;
    modelSelectEl.title='Active: '+activeName;
  }).catch(()=>{});
}

function switchModel(modelId){
  if(!modelId) return;
  fetch('/api/models',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({model:modelId})
  }).then(r=>r.json()).then(d=>{
    if(d && d.ok){
      addLog({ts:new Date().toLocaleTimeString(),msg:'Model switched to '+(d.name||modelId),tag:'info'});
      loadModels();
    }
  }).catch(()=>{});
}
function refreshVisitorData(){
  fetch('/api/visitor/data').then(r=>r.json()).then(d=>{
    /* Tracking status */
    const st=document.getElementById('vt-status');
    st.textContent=d.tracking_active?'ON':'OFF';
    st.className='v-status '+(d.tracking_active?'on':'off');
    document.getElementById('vt-btn').textContent=d.tracking_active?'⏹ Stop':'▶ Start';
    document.getElementById('vt-current').textContent=d.current_visitor||'No one';
    /* Face tracking */
    document.getElementById('vt-face').checked=d.face_detection;
    document.getElementById('vt-face-status').textContent=d.face_detection?'ON':'OFF';
    /* Owner */
    if(d.owner_enrolled){
      document.getElementById('owner-enrolled-info').style.display='block';
      document.getElementById('owner-enroll-form').style.display='none';
      document.getElementById('owner-name-disp').textContent=d.owner_name||'Sir';
      const badge=document.getElementById('owner-verify-badge');
      badge.textContent=d.owner_verified?'✅ Verified':'Not Verified';
      badge.className='v-status '+(d.owner_verified?'on':'off');
    } else {
      document.getElementById('owner-enrolled-info').style.display='none';
      document.getElementById('owner-enroll-form').style.display='block';
    }
    /* Visitor list */
    const vl=document.getElementById('v-list');
    const visitors=d.visitors||[];
    document.getElementById('v-count').textContent='('+visitors.length+')';
    if(!visitors.length){vl.innerHTML='<div style="color:var(--text2);font-size:11px;padding:8px;text-align:center">No visitors yet</div>';
    } else {
      vl.innerHTML=visitors.map(v=>{
        const last=v.last_visit?(v.last_visit.split('T')[0]):'';
        return '<div class="v-item"><span class="v-name">'+v.name+'</span><span class="v-meta">'+v.visit_count+' visits · '+last+'</span></div>';
      }).join('');
    }
    /* Visit log */
    const vlg=document.getElementById('v-log');
    const log=d.visit_log||[];
    if(!log.length){vlg.innerHTML='<div style="color:var(--text2);font-size:11px;padding:8px;text-align:center">No activity</div>';
    } else {
      vlg.innerHTML=log.slice(-15).reverse().map(e=>{
        const ts=e.timestamp?(e.timestamp.split('T')[1]||'').substring(0,8):'';
        return '<div class="v-log-item">['+ts+'] '+e.name+' — '+e.event+'</div>';
      }).join('');
    }
  }).catch(()=>{});
}
function startVtPoll(){if(!vtPoll)vtPoll=setInterval(refreshVisitorData,3000);}
function stopVtPoll(){clearInterval(vtPoll);vtPoll=null;}

/* ═══════ MIC MODES ═══════ */
let recognition=null,isListening=false,micMode='push',continuousActive=false;
let speechFinalText='',speechGotFinal=false;

function normalizeMicTranscript(s){
  let t=(s||'').trim();
  if(!t) return t;
  t=t.toLowerCase();
  const map={
    'rortate':'rotate','rotete':'rotate',
    'salyut':'salute','selute':'salute','sailut':'salute',
    'temprature':'temperature','temperatue':'temperature',
    'senser':'sensor','sensar':'sensor',
    'namaskaar':'namaskar'
  };
  Object.keys(map).forEach(k=>{t=t.split(k).join(map[k]);});
  return t.replace(/\s+/g,' ').trim();
}

function setMicMode(mode){
  micMode=mode;
  document.getElementById('mm-push').classList.toggle('active',mode==='push');
  document.getElementById('mm-cont').classList.toggle('active',mode==='continuous');
  if(mode==='push'){
    stopContinuous();
    micBtn.classList.remove('continuous-on');
    micBtn.title='Tap to speak';
  } else {
    micBtn.title='Continuous listening (tap to pause)';
    startContinuous();
  }
}

function initSpeech(){
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!SR){micBtn.title='Speech not supported';micBtn.style.opacity='0.3';return;}
  recognition=new SR();
  recognition.continuous=false;
  recognition.interimResults=true;
  recognition.maxAlternatives=1;
  recognition.lang=voiceLang.value;
  recognition.onstart=()=>{
    speechFinalText='';
    speechGotFinal=false;
    cmdEl.value='';
    isListening=true;micBtn.classList.add('listening');
    micStatus.style.display='block';micStatus.textContent='🔴 Listening...';
  };
  recognition.onresult=(ev)=>{
    let interim='',final_='';
    for(let i=ev.resultIndex;i<ev.results.length;i++){
      if(ev.results[i].isFinal) final_+=ev.results[i][0].transcript;
      else interim+=ev.results[i][0].transcript;
    }
    if(final_){
      const normalized=normalizeMicTranscript(final_);
      speechFinalText=normalized;
      speechGotFinal=true;
      cmdEl.value=normalized;
      micStatus.textContent='✅ '+normalized;
    }
    else if(interim){
      const preview=normalizeMicTranscript(interim);
      cmdEl.value=preview;
      micStatus.textContent='...'+preview;
    }
  };
  recognition.onend=()=>{
    isListening=false;micBtn.classList.remove('listening');
    // Submit only when we received a final transcript.
    // In push mode, allow fallback to current text to avoid accidental drops.
    const finalCmd=(speechFinalText||'').trim();
    const fallbackCmd=(cmdEl.value||'').trim();
    const submitCmd = finalCmd || (micMode==='push' ? fallbackCmd : '');

    if(submitCmd && submitCmd.length>=2){
      cmdEl.value=submitCmd;
      micStatus.textContent='📤 '+submitCmd;
      sendInput();
    }
    if(micMode==='continuous' && continuousActive){
      // Restart after a small gap
      setTimeout(()=>{
        if(continuousActive && !isListening){
          try{recognition.lang=voiceLang.value;recognition.start();}
          catch(e){}
        }
      },800);
    } else {
      setTimeout(()=>{micStatus.style.display='none';},1500);
    }
  };
  recognition.onerror=(ev)=>{
    isListening=false;micBtn.classList.remove('listening');
    if(ev.error==='not-allowed'){micStatus.textContent='⛔ Mic permission denied';continuousActive=false;micBtn.classList.remove('continuous-on');}
    else if(ev.error==='no-speech'){
      // No speech — just restart in continuous mode
      if(micMode==='continuous' && continuousActive){
        setTimeout(()=>{try{recognition.lang=voiceLang.value;recognition.start();}catch(e){}},500);
        return;
      }
      micStatus.textContent='🔇 No speech detected';
    } else {
      micStatus.textContent='⚠️ '+ev.error;
    }
    micStatus.style.display='block';
    setTimeout(()=>{micStatus.style.display='none';},3000);
  };
}

function startContinuous(){
  if(!recognition) initSpeech();
  if(!recognition) return;
  continuousActive=true;
  micBtn.classList.add('continuous-on');
  micStatus.style.display='block';micStatus.textContent='🟢 Always listening...';
  try{recognition.lang=voiceLang.value;recognition.start();}catch(e){}
}
function stopContinuous(){
  continuousActive=false;
  micBtn.classList.remove('continuous-on');
  if(isListening) try{recognition.stop();}catch(e){}
  micStatus.style.display='none';
}

function toggleMic(){
  if(!recognition) initSpeech();
  if(!recognition) return;
  recognition.lang=voiceLang.value;
  if(micMode==='continuous'){
    if(continuousActive) stopContinuous(); else startContinuous();
  } else {
    if(isListening){recognition.stop();}
    else{window.speechSynthesis&&window.speechSynthesis.cancel();recognition.start();}
  }
}

/* ═══════ PHONE TTS ═══════ */
function speakOnPhone(text){
  if(!window.speechSynthesis) return;
  window.speechSynthesis.cancel();
  const u=new SpeechSynthesisUtterance(text);
  u.lang=voiceLang.value.startsWith('hi')?'hi-IN':'en-IN';
  u.rate=1.0;u.pitch=1.0;
  window.speechSynthesis.speak(u);
}

/* ═══════ LIVE SENSORS ═══════ */
let _sensorCache={};
function _sc(id,val,cls){
  const el=document.getElementById(id);if(!el)return;
  el.textContent=val;
  const card=el.closest('.s-card');
  if(card){card.className='s-card'+(cls?' '+cls:'');}
}
function pollSensors(){
  fetch('/api/sensors').then(r=>r.json()).then(d=>{
    if(d.error)return;
    _sensorCache=d;
    const t=d.temperature_c,h=d.humidity_percent,dist=d.distance_cm,alcohol=d.alcohol_detected,smoke=d.smoke_detected;
    const mq3On=!(d.sensor_status&&d.sensor_status.mq3===false);
    const mq2On=!(d.sensor_status&&d.sensor_status.mq2===false);
    _sc('s-temp',t!=null?t.toFixed(1)+'°C':'--',t!=null&&t>40?'alert':'');
    _sc('s-hum',h!=null?h.toFixed(0)+'%':'--',h!=null&&h>80?'warn':'');
    _sc('s-dist',dist!=null?dist.toFixed(0)+' cm':'--',dist!=null&&dist<15?'alert':dist!=null&&dist<30?'warn':'');
    if(!mq3On||alcohol==null){_sc('s-gas','--','');}
    else{_sc('s-gas',alcohol?'⚠️ YES':'CLEAR',alcohol?'alert':'');}
    if(!mq2On||smoke==null){_sc('s-smoke','--','');}
    else{_sc('s-smoke',smoke?'⚠️ YES':'CLEAR',smoke?'alert':'');}
    const mt=d.last_motion_timestamp;
    if(mt){const ago=Date.now()/1000-mt;_sc('s-motion',ago<60?Math.round(ago)+'s':'—',ago<5?'warn':'');}
    else _sc('s-motion','—','');
    const il=d.ir_front_left_blocked,ir=d.ir_front_right_blocked,cs=d.cliff_safe;
    _sc('s-ir-fl',il==null?'--':il?'⚠️BLOCK':'✓',il?'alert':'');
    _sc('s-ir-fr',ir==null?'--':ir?'⚠️BLOCK':'✓',ir?'alert':'');
    _sc('s-cliff',cs==null?'--':cs?'SAFE':'⚠️EDGE!',cs===false?'alert':'');
    /* Risk banner */
    const rb=document.getElementById('risk-banner');
    const alerts=[];
    if(smoke)alerts.push('🔥 SMOKE DETECTED');
    if(alcohol)alerts.push('💨 ALCOHOL DETECTED');
    if(cs===false)alerts.push('⚠️ CLIFF EDGE');
    if(il||ir)alerts.push('🚧 OBSTACLE');
    if(t!=null&&t>40)alerts.push('🌡️ HIGH TEMP');
    if(alerts.length){rb.textContent=alerts.join(' │ ');rb.style.display='block';}
    else{rb.style.display='none';}
  }).catch(()=>{});
}

/* ═══════ INIT ═══════ */
cmdEl.addEventListener('keydown',e=>{if(e.key==='Enter')sendInput()});
polling=setInterval(poll,800);poll();
setInterval(pollSensors,2000);pollSensors();
setInterval(pollInteractionStatus,5000);pollInteractionStatus();
initSpeech();
loadModels();
// Retry servo/motor config a few times during startup
let _initRetries=0;
const _initTimer=setInterval(()=>{
  _initRetries++;
  loadServoConfig();
  if(_initRetries>=3){clearInterval(_initTimer);loadMotorConfig();}
},2000);
// Periodic sync for calibration changes
setInterval(loadServoConfig, 30000);
setInterval(loadModels, 60000);
</script>
</body>
</html>"""


# ─── Flask Routes ───────────────────────────────────────────────────────────

@app.route('/')
def index():
    return HTML_PAGE


@app.after_request
def add_cache_headers(resp):
  # API endpoints: no caching. HTML page: short cache for fast reload.
  path = request.path
  if path.startswith('/api/'):
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
  else:
    # HTML page — cache 60s, revalidate after
    resp.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
  return resp


@app.route('/api/logs')
def api_logs():
    since = int(request.args.get('since', 0))
    with log_buffer_lock:
        total = len(log_buffer)
        if since < total:
            entries = log_buffer[since:]
        else:
            entries = []
    return jsonify({"logs": entries, "next_idx": total, "status": _status_text})


@app.route('/api/health')
def api_health():
    """Lightweight health status for service checks and uptime monitors."""
    return jsonify({
        "ok": True,
        "initialized": _init_done.is_set(),
        "status": _status_text,
        "sensor_manager": sensor_manager is not None,
        "jarvis_core": jarvis_core is not None,
        "timestamp": time.time(),
    })


@app.route('/api/send', methods=['POST'])
def api_send():
    global _last_cmd_norm, _last_cmd_time, _manual_override_until
    data = request.get_json(force=True, silent=True) or {}
    text = (data.get('text') or data.get('message') or '').strip()
    if not text:
        return jsonify({"error": "empty"}), 400
    if not _init_done.is_set():
        return jsonify({"error": "still initializing"}), 503

    # Normalize STT noise/variants for better action mapping.
    text = _normalize_voice_command(text)

    # Server-side dedupe for repeated STT/mic submissions.
    # If same normalized command arrives within 3 seconds, ignore duplicates.
    now = time.time()
    norm = " ".join(text.lower().split())
    bypass_dedupe = norm.startswith("perform combo ") or norm.startswith("greet visitor") or norm.startswith("showcase sensors")
    with _cmd_dedupe_lock:
        if (not bypass_dedupe) and norm and norm == _last_cmd_norm and (now - _last_cmd_time) < 3.0:
            return jsonify({"ok": True, "deduped": True})
        _last_cmd_norm = norm
        _last_cmd_time = now

    # Manual commands get temporary priority over autonomous loop transitions.
    _manual_override_until = now + 2.0

    # NOTE: Speaking lock removed from web API - text input has no mic echo issue.
    # Speech runs in background thread and won't overlap due to _speech_lock in voice_engine.

    _log(f"You: {text}\n", "user")

    # Process inline for low-latency command start.
    # Background thread scheduling was delaying command execution under load.
    def _process():
        try:
            _set_status("Thinking...")

            # --- Visitor context (optional) ---
            # Fast mode is default to keep command latency low on Raspberry Pi.
            processed_text = text
            context_prefix = ""
            fast_mode = os.getenv("FAST_COMMAND_MODE", "1") == "1"
            if not fast_mode:
                try:
                    from tools.visitor_manager import _conversation_ctx
                    processed_text = _conversation_ctx.process_input(text)
                    if not processed_text:
                        # Was handled (name registration or owner verification)
                        _set_status("Ready.")
                        return
                except Exception:
                    pass

                try:
                    from tools.visitor_manager import _conversation_ctx as ctx
                    context_prefix = ctx.get_context_prefix()
                except Exception:
                    pass

            input_with_context = context_prefix + processed_text if context_prefix else processed_text

            # Fast path: execute action commands through offline responder for low latency.
            fast_text = _try_fast_offline_action(input_with_context)
            if fast_text:
              fast_text = _apply_strict_response_policy(text, fast_text)
              _log(f"Jarvis {fast_text}\n", "jarvis")
              _set_status("Ready")
              if voice_engine and fast_text and _speak_replies:
                try:
                  threading.Thread(
                    target=voice_engine.speak,
                    kwargs={"text": fast_text, "priority": "high"},
                    daemon=True,
                  ).start()
                except Exception:
                  pass
              return

            # Direct structured-action bridge at API layer for voice reliability.
            # If user sends JSON action payload, execute immediately via offline tool bridge.
            try:
                if jarvis_core and hasattr(jarvis_core, "_extract_structured_command"):
                    payload = jarvis_core._extract_structured_command(input_with_context)
                    if not payload:
                        payload = _infer_structured_action_from_text(input_with_context)
                    if payload and hasattr(jarvis_core, "_execute_structured_action_chain"):
                        bridged_text = jarvis_core._execute_structured_action_chain(payload)
                        if bridged_text:
                            bridged_text = _sanitize_user_visible_response(str(bridged_text))
                            bridged_text = _apply_strict_response_policy(text, bridged_text)
                            _log(f"Jarvis {bridged_text}\n", "jarvis")
                            _set_status("Ready")
                            if voice_engine and bridged_text and _speak_replies:
                                try:
                                    threading.Thread(
                                        target=voice_engine.speak,
                                        kwargs={"text": bridged_text, "priority": "high"},
                                        daemon=True,
                                    ).start()
                                except Exception as e:
                                    _log(f"Speech error: {e}\n", "warning")
                            return
            except Exception:
                pass

            response_payload = jarvis_core.process_input(input_with_context)
            response_text = _sanitize_user_visible_response(str(response_payload.get("text", "")))
            response_text = _apply_strict_response_policy(text, response_text)
            _log(f"Jarvis {response_text}\n", "jarvis")
            _set_status("Ready")

            # Speak response on RPi speaker.
            # Do not gate this on global tool flags because background alerts may toggle them.
            if voice_engine and response_text and _speak_replies:
                try:
                    threading.Thread(
                        target=voice_engine.speak,
                        kwargs={"text": response_text, "priority": "high"},
                        daemon=True,
                    ).start()
                except Exception as e:
                    _log(f"Speech error: {e}\n", "warning")
        except Exception as e:
            _log(f"Error: {e}\n", "error")
            _log(f"{traceback.format_exc()}\n", "error")
            _set_status("Ready (recovered)")

    threading.Thread(target=_process, daemon=True).start()
    return jsonify({"ok": True})


_sensor_cache = {"data": None, "ts": 0}
_sensor_cache_ttl = 1.0  # seconds — avoid reading sensors more than once per second
_filtered_sensor_facade = None

@app.route('/api/sensors')
def api_sensors():
  if not sensor_manager:
    return jsonify({"error": "no sensors"}), 503
  try:
    global _filtered_sensor_facade
    now = time.time()
    if _sensor_cache["data"] and (now - _sensor_cache["ts"]) < _sensor_cache_ttl:
      return jsonify(_sensor_cache["data"])
    if _filtered_sensor_facade is None:
      from sensor_manager import FilteredSensorManager
      _filtered_sensor_facade = FilteredSensorManager(sensor_manager)
    else:
      _filtered_sensor_facade.bind(sensor_manager)
    r = _filtered_sensor_facade.snapshot()
    try:
      r["sensor_status"] = dict(getattr(sensor_manager, "sensor_status", {}) or {})
    except Exception:
      r["sensor_status"] = {}
    _sensor_cache["data"] = r
    _sensor_cache["ts"] = now
    return jsonify(r)
  except Exception as e:
    return jsonify({"error": str(e)}), 500


@app.route('/api/interaction_status')
def api_interaction_status():
  try:
    from controller import get_robot_controller
    companion_state = _interaction_runtime.get("companion_state") or {}
    reactive_follow = bool(companion_state.get("reactive_follow", False))
    camera_follow = bool(person_follower and getattr(person_follower, "is_following", lambda: False)())
    controller_snapshot = get_robot_controller().snapshot()
    return jsonify({
      "smart_auto_running": bool(companion_state.get("running", False)),
      "smart_state": companion_state.get("state", "IDLE"),
      "smart_status": companion_state.get("last_status", "idle"),
      "sensor_sources": list(companion_state.get("last_sensor_sources") or []),
      "active_mode": controller_snapshot.get("mode", "IDLE"),
      "mode_reason": controller_snapshot.get("reason", ""),
      "reactive_follow": reactive_follow,
      "person_following": camera_follow,
      "follow_active": reactive_follow or camera_follow,
      "voice_reply": bool(_speak_replies),
      "manual_override": time.time() < _manual_override_until,
      "initialized": _init_done.is_set(),
    })
  except Exception as e:
    return jsonify({"error": str(e)}), 500


@app.route('/api/models', methods=['GET', 'POST'])
def api_models():
  """GET: list available models.  POST: switch active model."""
  if not llm_manager:
    return jsonify({"models": [], "active": "Offline", "active_model": "", "error": "No LLM manager"}), 200

  if request.method == 'GET':
    models = llm_manager.get_available_models()
    return jsonify({
      "models": models,
      "active": llm_manager.current().name,
      "active_model": llm_manager.current().model_id,
    })

  data = request.get_json(force=True, silent=True) or {}
  model_id = (data.get('model') or '').strip()
  if not model_id:
    return jsonify({"error": "no model specified"}), 400

  provider = llm_manager.switch_model(model_id)
  if provider:
    try:
      jarvis_core._build_agent(provider)
      _log(f"Model switched to {provider.name}\n", "info")
      _set_status("JARVIS Online")
      return jsonify({"ok": True, "name": provider.name, "status": "Active"})
    except Exception as e:
      _log(f"Model switch error: {e}\n", "error")
      return jsonify({"error": str(e)}), 500

  return jsonify({"error": f"Could not load model: {model_id}"}), 400


_cam_base_url = None

@app.route('/api/cam_url', methods=['POST'])
def api_cam_url():
    global _cam_base_url
    data = request.get_json(force=True, silent=True) or {}
    url = (data.get('url') or '').strip()
    if url:
        _cam_base_url = url
        _log(f"Camera URL set: {url}\n", "info")
    return jsonify({"ok": True, "url": _cam_base_url})


@app.route('/api/gesture', methods=['POST'])
def api_gesture():
  data = request.get_json(force=True, silent=True) or {}
  name_raw = (data.get('name') or '').strip().lower()
  if not name_raw:
    return jsonify({"error": "no gesture name"}), 400

  try:
    from core.body_language import body_language_engine
    from tools.robot_tools import _resolve_gesture

    gesture_aliases = {
      "wave": "greeting_wave",
      "wave_right": "wave_right",
      "wave_left": "wave_left",
      "nod_yes": "nod",
      "nod_no": "shake_head",
      "raise_both": "raise_both_hands",
      "raise_hand": "raise_hand",
      "raise_right_hand": "raise_right",
      "right_arm": "raise_right",
      "raise_left_hand": "raise_left",
      "left_arm": "raise_left",
      "thinking": "think",
      "center_all": "reset_position",
      "center": "reset_position",
      "reset": "reset_position",
      "look": "look_around",
      "bow": "bow_deep",
      "hello": "greeting_wave",
      "hi": "greeting_wave",
      "happy": "happy",
      "sad": "sad",
    }
    name = gesture_aliases.get(name_raw, name_raw)
    resolved = _resolve_gesture(name) or name

    gesture_messages = {
      'wave_right': 'Hello there!',
      'wave_left': 'Hey!',
      'namaste': 'Namaste!',
      'namaste_sync': 'Namaste, Sir!',
      'salute': 'Salute!',
      'raise_right': 'Right arm up!',
      'raise_left': 'Left arm up!',
      'raise_both_hands': 'Both hands up!',
      'raise_both_sync': 'Hands raised!',
      'celebrate_sync': 'Let us celebrate!',
      'nod': 'Yes, Sir!',
      'shake_head': 'No, Sir.',
      'think': 'Let me think about that...',
      'greeting_wave': 'Welcome!',
      'bow_deep': 'Bowing now.',
      'reset_position': 'Back to center.',
      'look_around': 'Looking around.',
      'happy': 'Feeling good!',
      'sad': 'A little low.',
    }
    msg = gesture_messages.get(resolved, resolved.replace('_', ' ').title())

    try:
      from actuators.display import display
      display.clear()
      display.write_text(msg[:16], row=0, col=0)
      display.write_text("Gesture Active", row=1, col=1)
    except Exception:
      pass

    if resolved == 'reset_position':
      body_language_engine.center_all()
    elif resolved in body_language_engine.parallel_gestures or resolved in body_language_engine.gestures:
      body_language_engine.perform_parallel_gesture(resolved, blocking=False)
    else:
      return jsonify({"error": f"unknown gesture: {name_raw}"}), 404

    _log(f"Jarvis {msg} [Gesture: {resolved}]\n", "jarvis")
    return jsonify({"ok": True, "gesture": resolved, "message": msg})
  except Exception as e:
    return jsonify({"error": str(e)}), 500


# ─── Remote Control routes ──────────────────────────────────────────────────

@app.route('/api/rc', methods=['POST'])
def api_rc():
    data = request.get_json(force=True, silent=True) or {}
    action = str(data.get('action') or 'stop').strip().lower()
    alias = {
        'up': 'forward',
        'down': 'backward',
        'back': 'backward',
        'l': 'left',
        'r': 'right',
    'turn_left': 'left',
    'turn_right': 'right',
    '360': 'spin360',
    'rotate360': 'spin360',
    'turn360': 'spin360',
    'back_left': 'backward_left',
    'back_right': 'backward_right',
    }
    action = alias.get(action, action)
    try:
        speed = int(float(data.get('speed', 70)))
    except (TypeError, ValueError):
        speed = 70
    speed = max(20, min(100, speed))
    raw_boost = data.get('boost', False)
    if isinstance(raw_boost, str):
        boost = raw_boost.strip().lower() in ('1', 'true', 'yes', 'on')
    else:
        boost = bool(raw_boost)
    try:
        duration_ms = int(float(data.get('duration_ms'))) if data.get('duration_ms') is not None else None
    except (TypeError, ValueError):
        duration_ms = None
    duration_s = None
    if duration_ms is not None and duration_ms > 0:
        duration_s = max(0.05, min(8.0, duration_ms / 1000.0))

    allowed = {
        'forward', 'backward', 'left', 'right', 'stop',
        'curve_left', 'curve_right', 'forward_left', 'forward_right',
        'backward_left', 'backward_right',
        'spin360'
    }
    if action not in allowed:
        return jsonify({"error": f"unknown action: {action}"}), 400
    try:
        from tools.motor_tools import motor_controller
        effective_speed = min(100, int(speed * (1.12 if boost else 1.0)))
        if action == 'stop':
            motor_controller.stop()
        elif action == 'forward':
            motor_controller.forward(speed=effective_speed, duration=duration_s)
        elif action == 'backward':
            motor_controller.backward(speed=effective_speed, duration=duration_s)
        elif action == 'left':
            motor_controller.left(speed=effective_speed, duration=duration_s)
        elif action == 'right':
            motor_controller.right(speed=effective_speed, duration=duration_s)
        elif action in ('curve_left', 'forward_left'):
            curve_ratio = float(data.get('curve_ratio', 0.55))
            curve_ratio = max(0.25, min(0.9, curve_ratio))
            motor_controller.forward_left(speed=effective_speed, curve_ratio=curve_ratio, duration=duration_s)
        elif action in ('curve_right', 'forward_right'):
            curve_ratio = float(data.get('curve_ratio', 0.55))
            curve_ratio = max(0.25, min(0.9, curve_ratio))
            motor_controller.forward_right(speed=effective_speed, curve_ratio=curve_ratio, duration=duration_s)
        elif action == 'backward_left':
            curve_ratio = float(data.get('curve_ratio', 0.55))
            curve_ratio = max(0.25, min(0.9, curve_ratio))
            motor_controller.backward_left(speed=effective_speed, curve_ratio=curve_ratio, duration=duration_s)
        elif action == 'backward_right':
            curve_ratio = float(data.get('curve_ratio', 0.55))
            curve_ratio = max(0.25, min(0.9, curve_ratio))
            motor_controller.backward_right(speed=effective_speed, curve_ratio=curve_ratio, duration=duration_s)
        elif action == 'spin360':
            direction = str(data.get('direction', 'right')).strip().lower()
            if direction not in ('left', 'right', 'cw', 'ccw', 'anticlockwise', 'anti-clockwise'):
                direction = 'right'
            spin_duration = duration_s if duration_s is not None else float(os.getenv('RC_SPIN_360_SEC', '1.05'))
            spin_duration = max(0.4, min(3.5, spin_duration))
            motor_controller.spin_360(speed=effective_speed, direction=direction, duration=spin_duration)
        cfg = motor_controller.get_power_config() if hasattr(motor_controller, "get_power_config") else {}
        return jsonify({"ok": True, "action": action, "speed": speed, "effective_speed": effective_speed, "boost": boost, "duration_s": duration_s, "config": cfg})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/motor_config', methods=['GET', 'POST'])
def api_motor_config():
    try:
        from tools.motor_tools import motor_controller
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    if request.method == 'GET':
        if hasattr(motor_controller, "get_power_config"):
            return jsonify({"ok": True, "config": motor_controller.get_power_config()})
        return jsonify({"ok": True, "config": {}})

    data = request.get_json(force=True, silent=True) or {}
    try:
        if hasattr(motor_controller, "update_power_config"):
            cfg = motor_controller.update_power_config(data)
        elif hasattr(motor_controller, "set_power_profile") and data.get("profile"):
            cfg = motor_controller.set_power_profile(str(data.get("profile")))
        else:
            cfg = {}
        return jsonify({"ok": True, "config": cfg})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _env_flag(name: str, default: str = 'false') -> bool:
  return os.getenv(name, default).lower() in ('true', '1', 'yes', 'on')


def _arm_l_guard_limits() -> tuple[bool, int, int]:
  enabled = _env_flag('SERVO_ARM_L_RUNAWAY_GUARD', 'true')
  safe_min = int(os.getenv('SERVO_ARM_L_SAFE_MIN', '85'))
  safe_max = int(os.getenv('SERVO_ARM_L_SAFE_MAX', '125'))
  if safe_min > safe_max:
    safe_min, safe_max = safe_max, safe_min
  return enabled, safe_min, safe_max


def _apply_arm_l_guard(servo_name: str, angle: int) -> int:
  enabled, safe_min, safe_max = _arm_l_guard_limits()
  if not enabled or servo_name != 'arm_l':
    return angle
  return max(safe_min, min(safe_max, angle))


def _stabilize_neck_command(angle: int) -> tuple[int, bool]:
  """Stabilize neck commands to reduce slider-induced oscillation."""
  if not _env_flag('SERVO_NECK_STABILIZER', 'true'):
    return angle, False

  deadband = max(0, int(os.getenv('SERVO_NECK_DEADBAND_DEG', '2')))
  min_interval_s = max(0.0, float(os.getenv('SERVO_NECK_MIN_INTERVAL_MS', '120')) / 1000.0)
  now = time.time()

  with _servo_cmd_state_lock:
    state = _servo_last_cmd.setdefault('neck', {"angle": None, "at": 0.0})
    prev_angle = state.get('angle')
    prev_at = float(state.get('at', 0.0))

    if prev_angle is not None and abs(int(angle) - int(prev_angle)) <= deadband and (now - prev_at) < min_interval_s:
      return int(prev_angle), True

    state['angle'] = int(angle)
    state['at'] = now

  return int(angle), False


@app.route('/api/servo', methods=['POST'])
def api_servo():
  global _manual_override_until
  data = request.get_json(force=True, silent=True) or {}
  servo_name = (data.get('servo') or 'neck').strip().lower()
  servo_hold_s = max(0.12, float(os.getenv('SERVO_COMMAND_HOLD_MS', '450')) / 1000.0)
  auto_detach = _env_flag('SERVO_AUTO_DETACH', 'true')
  if 'detach' in data:
    auto_detach = bool(data.get('detach'))
  try:
    requested_angle = int(float(data.get('angle', 90)))
  except (TypeError, ValueError):
    requested_angle = 90

  angle = requested_angle
  try:
    from actuators.multi_servo_controller import multi_servo_controller

    servo = multi_servo_controller.get_servo(servo_name)
    lock = multi_servo_controller.get_lock(servo_name)
    if servo is None:
      return jsonify({"error": f"unknown servo: {servo_name}"}), 404

    angle = max(getattr(servo, 'min_angle', 0), min(getattr(servo, 'max_angle', 180), angle))

    # Treat slider control as manual priority so autonomous loops don't fight the neck.
    _manual_override_until = max(_manual_override_until, time.time() + 1.2)

    if servo_name == 'neck':
      angle, skipped = _stabilize_neck_command(int(angle))
      if skipped:
        return jsonify({"ok": True, "servo": servo_name, "angle": angle, "requested_angle": requested_angle, "stabilized": True, "skipped": True})

    # Arm-L runaway guard: keep commands around neutral and release PWM quickly.
    arm_l_guard_enabled = _arm_l_guard_limits()[0]
    angle = _apply_arm_l_guard(servo_name, angle)
    if servo_name == 'arm_l' and arm_l_guard_enabled:
      auto_detach = True
      servo_hold_s = min(servo_hold_s, 0.16)

    if lock and not lock.acquire(blocking=False):
      return jsonify({"ok": False, "busy": True, "servo": servo_name}), 429
    try:
      servo.set_angle(angle)
      import time as _time

      _time.sleep(servo_hold_s)
      if auto_detach:
        servo.detach()  # release PWM so servo does not hold/vibrate
    finally:
      if lock:
        lock.release()

    return jsonify({"ok": True, "servo": servo_name, "angle": angle, "requested_angle": requested_angle})
  except Exception as e:
    return jsonify({"error": str(e)}), 500


@app.route('/api/servo_detach', methods=['POST'])
def api_servo_detach():
  data = request.get_json(force=True, silent=True) or {}
  servo_name = (data.get('servo') or 'all').strip().lower()
  try:
    from actuators.multi_servo_controller import multi_servo_controller

    if servo_name == 'all':
      multi_servo_controller.detach_all()
      return jsonify({"ok": True, "servo": "all", "detached": True})

    servo = multi_servo_controller.get_servo(servo_name)
    if servo is None:
      return jsonify({"error": f"unknown servo: {servo_name}"}), 404

    multi_servo_controller.detach(servo_name)
    return jsonify({"ok": True, "servo": servo_name, "detached": True})
  except Exception as e:
    return jsonify({"error": str(e)}), 500

@app.route('/api/servo_config')
def api_servo_config():
    """Expose runtime servo limits/reverse/current angle so UI sliders match real hardware config."""
    try:
        from actuators.multi_servo_controller import multi_servo_controller
        out = {}
        for name in ('neck', 'arm_l', 'arm_r'):
            s = multi_servo_controller.get_servo(name)
            if s is None:
                continue
            config = getattr(multi_servo_controller, 'servo_configs', {}).get(name, {})
            default_center = int(
                config.get(
                    'center_angle',
                    round((getattr(s, 'min_angle', 0) + getattr(s, 'max_angle', 180)) / 2),
                )
            )
            center_env_key = f"SERVO_CENTER_{name.upper()}"
            try:
                center_angle = int(os.getenv(center_env_key, str(default_center)))
            except Exception:
                center_angle = default_center
            center_angle = max(int(getattr(s, 'min_angle', 0)), min(int(getattr(s, 'max_angle', 180)), center_angle))
            min_angle = int(getattr(s, 'min_angle', 0))
            max_angle = int(getattr(s, 'max_angle', 180))

            arm_l_guard, safe_min, safe_max = _arm_l_guard_limits()
            if name == 'arm_l' and arm_l_guard:
              min_angle = max(min_angle, safe_min)
              max_angle = min(max_angle, safe_max)

            current_angle = int(getattr(s, 'current_angle', center_angle) if getattr(s, 'current_angle', None) is not None else center_angle)
            current_angle = max(min_angle, min(max_angle, current_angle))
            default_mid = int(round((min_angle + center_angle) / 2))
            mid_angle = int(config.get('mid_angle', default_mid))
            mid_angle = max(min_angle, min(max_angle, mid_angle))
            idle_angle = int(config.get('idle_angle', mid_angle))
            idle_angle = max(min_angle, min(max_angle, idle_angle))
            up_angle = int(config.get('up_angle', max_angle if bool(getattr(s, 'reverse', False)) else min_angle))
            up_angle = max(min_angle, min(max_angle, up_angle))

            out[name] = {
                "min_angle": min_angle,
                "max_angle": max_angle,
                "reverse": bool(getattr(s, 'reverse', False)),
                "current_angle": current_angle,
                "center_angle": center_angle,
                "mid_angle": mid_angle,
                "idle_angle": idle_angle,
              "up_angle": up_angle,
            }
        return jsonify({"ok": True, "servos": out})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route('/api/servo_reverse', methods=['POST'])
def api_servo_reverse():
    data = request.get_json(force=True, silent=True) or {}
    servo_name = (data.get('servo') or '').strip().lower()
    if not servo_name:
        return jsonify({"error": "no servo name"}), 400
    try:
        from actuators.multi_servo_controller import multi_servo_controller
        s = multi_servo_controller.get_servo(servo_name)
        if s is None:
            return jsonify({"error": f"unknown servo: {servo_name}"}), 404
        s.reverse = not s.reverse
        return jsonify({"ok": True, "servo": servo_name, "reverse": s.reverse})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


    def _jarvis_env_path() -> str:
      return os.path.join(SCRIPT_DIR, '.env')


    def _update_env_values(updates: dict[str, str]) -> None:
      env_path = _jarvis_env_path()
      try:
        with open(env_path, 'r', encoding='utf-8') as f:
          lines = f.readlines()
      except FileNotFoundError:
        lines = []

      pending = dict(updates)
      new_lines = []
      for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith('#') or '=' not in line:
          new_lines.append(line)
          continue
        key = stripped.split('=', 1)[0]
        if key in pending:
          new_lines.append(f"{key}={pending.pop(key)}\n")
        else:
          new_lines.append(line)

      for key, value in pending.items():
        new_lines.append(f"{key}={value}\n")

      with open(env_path, 'w', encoding='utf-8') as f:
        f.writelines(new_lines)


    @app.route('/api/servo_calibration', methods=['POST'])
    def api_servo_calibration():
      data = request.get_json(force=True, silent=True) or {}
      servo_name = (data.get('servo') or '').strip().lower()
      target = (data.get('target') or 'center').strip().lower()
      persist_reverse = bool(data.get('persist_reverse', True))
      try:
        angle = int(float(data.get('angle', 90)))
      except (TypeError, ValueError):
        return jsonify({"error": "invalid angle"}), 400

      if servo_name not in ('neck', 'arm_l', 'arm_r'):
        return jsonify({"error": f"unknown servo: {servo_name}"}), 404

      try:
        from actuators.multi_servo_controller import multi_servo_controller

        servo = multi_servo_controller.get_servo(servo_name)
        if servo is None:
          return jsonify({"error": f"servo unavailable: {servo_name}"}), 404
        angle = max(int(getattr(servo, 'min_angle', 0)), min(int(getattr(servo, 'max_angle', 180)), angle))
        angle = _apply_arm_l_guard(servo_name, angle)

        env_updates = {}
        cfg = multi_servo_controller.servo_configs.get(servo_name, {})
        suffix = servo_name.upper()

        if servo_name == 'neck':
          if target != 'center':
            return jsonify({"error": "neck only supports center save"}), 400
          env_updates[f'SERVO_CENTER_{suffix}'] = str(angle)
          cfg['center_angle'] = angle
        else:
          if target == 'center':
            env_updates[f'SERVO_MID_ANGLE_{suffix}'] = str(angle)
            env_updates[f'SERVO_IDLE_ANGLE_{suffix}'] = str(angle)
            cfg['mid_angle'] = angle
            cfg['idle_angle'] = angle
          elif target == 'up':
            env_updates[f'SERVO_UP_ANGLE_{suffix}'] = str(angle)
            cfg['up_angle'] = angle
          elif target == 'down':
            env_updates[f'SERVO_CENTER_{suffix}'] = str(angle)
            cfg['center_angle'] = angle
          else:
            return jsonify({"error": f"unsupported target: {target}"}), 400

        if persist_reverse:
          env_updates[f'SERVO_REVERSE_{suffix}'] = 'true' if bool(getattr(servo, 'reverse', False)) else 'false'
          cfg['reverse'] = bool(getattr(servo, 'reverse', False))

        _update_env_values(env_updates)
        for key, value in env_updates.items():
          os.environ[key] = value

        return jsonify({"ok": True, "servo": servo_name, "target": target, "angle": angle, "updated": env_updates})
      except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── Visitor API Routes ─────────────────────────────────────────────────────

@app.route('/api/visitor/data')
def api_visitor_data():
    try:
        from tools.visitor_manager import get_visitors_data
        return jsonify(get_visitors_data())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/visitor/start', methods=['POST'])
def api_visitor_start():
    try:
        from tools.visitor_manager import _visitor_tracker
        result = _visitor_tracker.start()
        return jsonify({"ok": True, "msg": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/visitor/stop', methods=['POST'])
def api_visitor_stop():
    try:
        from tools.visitor_manager import _visitor_tracker
        result = _visitor_tracker.stop()
        return jsonify({"ok": True, "msg": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/visitor/register', methods=['POST'])
def api_visitor_register():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({"error": "no name"}), 400
    try:
        from tools.visitor_manager import _visitor_tracker
        result = _visitor_tracker.set_visitor_name(name)
        return jsonify({"ok": True, "msg": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/visitor/face_track', methods=['POST'])
def api_visitor_face_track():
    data = request.get_json(force=True, silent=True) or {}
    action = (data.get('action') or '').strip().lower()
    try:
        if action == 'start':
            from tools.visitor_manager import _get_face_tracker
            ft = _get_face_tracker()
            if ft and not getattr(ft, 'tracking', False):
                ft.start_tracking()
            return jsonify({"ok": True, "tracking": True})
        else:
            from tools.visitor_manager import _get_face_tracker
            ft = _get_face_tracker()
            if ft and getattr(ft, 'tracking', False):
                ft.stop_tracking()
            return jsonify({"ok": True, "tracking": False})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── Initialization (background thread) ────────────────────────────────────

def _init_jarvis():
    """Initialize all JARVIS subsystems in background."""
    global jarvis_core, voice_engine, sensor_manager, sensor_fusion_engine
    global last_scan_result, face_tracker, person_follower, llm_manager

    try:
        from actuators.multi_servo_controller import multi_servo_controller
        from navigation.scanner import perform_scan, human_readable_summary
        from navigation.face_tracker import get_face_tracker
        from navigation.person_follower import get_person_follower

        # Ensure runtime reverse flags always match .env calibration values.
        def _env_bool(key: str, default: bool = False) -> bool:
            v = os.getenv(key, str(default)).strip().lower()
            return v in ("1", "true", "yes", "on")

        for _name, _env_key in (("neck", "SERVO_REVERSE_NECK"), ("arm_l", "SERVO_REVERSE_ARM_L"), ("arm_r", "SERVO_REVERSE_ARM_R")):
            _servo = multi_servo_controller.get_servo(_name)
            if _servo is None:
                continue
            _servo.reverse = _env_bool(_env_key, getattr(_servo, "reverse", False))

        # --- Local tool definitions (same as main.py but self-contained) ---

        @tool
        def scan_environment(_: str = "") -> str:
            """Scan the room by moving the neck servo and using ultrasonic sensor."""
            global last_scan_result
            neck_servo = multi_servo_controller.get_servo('neck')
            if not neck_servo:
                return "Neck servo not available."
            if not sensor_manager:
                return "Ultrasonic sensor not initialized."
            lock = multi_servo_controller.get_lock('neck')
            if not lock.acquire(blocking=False):
                return "Neck servo busy."
            try:
                scan = perform_scan(neck_servo, sensor_manager)
                last_scan_result = scan
                return human_readable_summary(scan)
            except Exception as e:
                return f"Scan failed: {e}"
            finally:
                lock.release()

        @tool
        def scan_environment_custom(params: str) -> str:
            """Custom scan: start_angle,end_angle,step (e.g. '40,140,20')."""
            global last_scan_result
            neck_servo = multi_servo_controller.get_servo('neck')
            if not neck_servo:
                return "Neck servo not available."
            if not sensor_manager:
                return "Ultrasonic sensor not initialized."
            lock = multi_servo_controller.get_lock('neck')
            if not lock.acquire(blocking=False):
                return "Neck servo busy."
            try:
                parts = [int(p.strip()) for p in params.split(',') if p.strip()]
                if len(parts) != 3:
                    return "Format: start,end,step (e.g. 40,140,20)"
                s, e, st = parts
                scan = perform_scan(neck_servo, sensor_manager, start_angle=s, end_angle=e, step=st)
                last_scan_result = scan
                return human_readable_summary(scan)
            except ValueError:
                return "Invalid numbers."
            except Exception as e:
                return f"Scan failed: {e}"
            finally:
                lock.release()

        @tool
        def get_last_scan(_: str = "") -> str:
            """Return summary of most recent scan."""
            if last_scan_result is None:
                return "No scans yet."
            d = last_scan_result.to_dict()
            samples_str = ', '.join(f"{a}:{dist:.0f}" if dist >= 0 else f"{a}:X" for a, dist in d['samples'])
            summary = d['summary']
            return (f"Samples[{samples_str}] | Best {summary.get('best_angle')} -> "
                    f"{summary.get('best_clearance_cm')}cm | Avg {summary.get('average_distance_cm')}cm")

        @tool
        def track_face(_: str = "") -> str:
            """Start face tracking mode."""
            global face_tracker
            if face_tracker is None:
                face_tracker = get_face_tracker(multi_servo_controller)
            if face_tracker.is_tracking():
                return "Already tracking."
            if face_tracker.start_tracking():
                return "Face tracking started."
            return "Failed to start face tracking."

        @tool
        def stop_face_tracking(_: str = "") -> str:
            """Stop face tracking."""
            global face_tracker
            if face_tracker is None or not face_tracker.is_tracking():
                return "Not tracking."
            face_tracker.stop_tracking()
            return "Face tracking stopped."

        @tool
        def follow_me(_: str = "") -> str:
            """Start follow me mode."""
            global person_follower
            if person_follower is None:
                from actuators.motor_controller import MotorController
                try:
                    motors = MotorController()
                except Exception:
                    motors = None
                person_follower = get_person_follower(motors, sensor_manager, multi_servo_controller)
            if person_follower.is_following():
                return "Already following."
            if person_follower.start_following():
                return "Follow mode activated."
            return "Failed to start follow mode."

        @tool
        def stop_following(_: str = "") -> str:
            """Stop follow me mode."""
            global person_follower
            if person_follower is None or not person_follower.is_following():
                return "Not following."
            person_follower.stop_following()
            return "Follow mode stopped."

        @tool
        def get_tracking_status(_: str = "") -> str:
            """Check tracking/following status."""
            status = []
            status.append(f"Face tracking: {'Active' if face_tracker and face_tracker.is_tracking() else 'Inactive'}")
            status.append(f"Follow me: {'Active' if person_follower and person_follower.is_following() else 'Inactive'}")
            return " | ".join(status)

        @tool
        def get_mode_status(_: str = "") -> str:
            """Get offline/online mode status."""
            try:
                from core.mode_optimizer import get_mode_optimizer
                optimizer = get_mode_optimizer()
                s = optimizer.get_status()
                return (f"Mode: {'Online' if s['mode']=='auto' else 'Offline'} | "
                        f"Internet: {'Connected' if s['online'] else 'Disconnected'} | "
                        f"API Failures: {s['api_failures']}")
            except Exception as e:
                return f"Mode optimizer not available: {e}"

        @tool
        def switch_mode(mode: str) -> str:
            """Switch to offline, online, or auto mode."""
            try:
                from core.mode_optimizer import get_mode_optimizer
                optimizer = get_mode_optimizer()
                if mode.lower() not in ["offline", "online", "auto"]:
                    return "Use 'offline', 'online', or 'auto'."
                optimizer.force_mode(mode.lower())
                return f"Mode switched to {mode.lower()}."
            except Exception as e:
                return f"Failed: {e}"

        @tool
        def set_servo_angle(servo_name: str, angle: int) -> str:
            """Set a servo angle. neck: 30-140 (100=front, 30=right, 140=left). arm_l: 0-150 (150=down, 0=up). arm_r: 0-150 (150=down, 0=up)."""
            try:
                angle = int(angle)
                if not (0 <= angle <= 180):
                    return "Angle out of range."
                multi_servo_controller.set_angle(servo_name, angle)
                return f"Servo '{servo_name}' set to {angle}°."
            except Exception as e:
                return f"Error: {e}"

        @tool
        def calibrate_servo(servo_name: str) -> str:
            """Run calibration sweep on a servo."""
            servo = multi_servo_controller.get_servo(servo_name)
            if not servo:
                return f"Servo '{servo_name}' not found."
            lock = multi_servo_controller.get_lock(servo_name)
            if not lock.acquire(blocking=False):
                return f"Servo '{servo_name}' busy."
            try:
                servo.center()
                time.sleep(0.5)
                servo.sweep(step=45, delay=0.4)
                time.sleep(0.5)
                servo.center()
                return f"Calibration of '{servo_name}' complete."
            except Exception as e:
                return f"Calibration failed: {e}"
            finally:
                lock.release()

        @tool
        def get_current_system_time(_: str = "") -> str:
            """Returns current date and time."""
            return time.strftime("%I:%M %p on %A, %B %d, %Y")

        @tool
        def get_risk_assessment(_: str = "") -> str:
            """Get risk summary from Sensor Fusion Engine."""
            if sensor_fusion_engine:
                return sensor_fusion_engine.get_risk_summary()
            return "Sensor Fusion Engine not active."

        # --- Hardware ---
        try:
            from core.hardware_manager import hardware_manager as hw_mgr
            _log("Hardware manager initialized.\n", "info")
        except Exception as e:
            _log(f"Hardware warning: {e}\n", "warning")

        # --- Sensors ---
        all_sensor_tools = []
        try:
            from sensors.sensor_manager import SensorManager
            from tools.sensor_tools import SensorToolsFactory
            sensor_manager = SensorManager()
            sensor_manager.start()
            _log("Sensor manager initialized.\n", "info")

            try:
                from core.sensor_health import start_health_monitor
                start_health_monitor(sensor_manager, _log)
            except Exception:
                pass

            sensor_tools_factory = SensorToolsFactory(sensor_manager)
            all_sensor_tools = sensor_tools_factory.get_tools()
            _log(f"{len(all_sensor_tools)} sensor tools created.\n", "info")

            try:
                from tools import motor_tools
                motor_tools.attach_sensor_manager(sensor_manager)
            except Exception:
                pass
        except Exception as e:
            _log(f"Sensor init warning: {e}\n", "warning")
            sensor_manager = None

        # --- Display ---
        try:
            from actuators.display import display
            display.clear()
            display.write_text("JARVIS WebUI", row=0, col=2)
            display.write_text("Starting...", row=1, col=3)
            _log("Display initialized.\n", "info")
        except Exception as e:
            _log(f"Display warning: {e}\n", "warning")

        # --- Heavy imports ---
        _log("Loading core components...\n")
        from core.jarvis_core import JarvisCore
        from core.memory import JarvisMemory
        from core.persona import persona
        from user_profile import user_profile
        from core.sensor_fusion import SensorFusionEngine

        # --- External tool imports ---
        from tools.file_system_tools import list_files, read_file, write_file, delete_file
        from tools.memory_tools import read_from_memory, write_to_memory, delete_from_memory
        from tools.system_tools import get_os_version, get_cpu_usage, get_ram_usage
        from tools.network_tools import get_ip_address, check_internet_connection
        from tools.web_tools import search_web
        try:
            from tools.automation_tools import get_installed_apps, launch_app
        except Exception:
            @tool
            def get_installed_apps(_: str = "") -> str:
                """List installed apps (unavailable in headless mode)."""
                return "Automation tools not available in headless mode."
            @tool
            def launch_app(_: str = "") -> str:
                """Launch an application (unavailable in headless mode)."""
                return "Automation tools not available in headless mode."
        from tools.calendar_tools import get_calendar_events, create_calendar_event
        from tools.api_tools import get_weather, get_news
        from tools.vision_tools import capture_image_and_describe, security_scan
        from tools.display_tools import display_text, clear_display, show_face
        from tools.greeting_tools import greet_user, welcome_gesture, show_thinking_process
        from tools.safety_tools import check_front_obstacle, safe_move_forward, emergency_stop
        from tools.avoidance_tools import start_avoidance_drive, stop_avoidance_drive, get_avoidance_status
        from tools.expo_demo_tools import (
            start_expo_demo, stop_expo_demo, get_expo_demo_status,
            start_alert_monitor, stop_alert_monitor,
            greet_visitor, showcase_sensors, perform_combo, lcd_status_display,
            start_pet_mode, stop_pet_mode,
            enable_security_mode, disable_security_mode,
            enable_gas_watch, enable_temp_watch,
            get_watch_status, configure_watch,
            explore_room, stop_exploration,
            capture_and_analyze, identify_person, check_environment_visual,
            guest_introduction, exit_guest_mode,
            smart_sensor_report,
        )
        from tools.smart_tools import (
            tell_joke, set_timer, cancel_timer, list_timers,
            calculate, free_weather, system_health, fun_fact,
            play_music, stop_music, daily_briefing,
        )
        from tools.visitor_manager import (
            start_visitor_tracking, stop_visitor_tracking,
            register_visitor, list_visitors, visitor_log,
            enroll_owner, verify_owner, owner_status, reset_owner,
            who_is_speaking, start_face_tracking_interactive,
            stop_face_tracking_interactive, get_visitor_tracking_status,
        )

        try:
            from tools.motor_tools import move_forward, move_backward, turn_left, turn_right, stop_moving
        except ImportError:
            @tool
            def move_forward(_: str = "") -> str:
                """Move forward."""
                return "Motors not available"
            move_backward = turn_left = turn_right = stop_moving = move_forward

        # --- Smart autonomous companion mode (sensor-fusion driven micro-patrol) ---
        companion_state = {
            "thread": None,
            "stop_event": threading.Event(),
            "running": False,
            "reactive_follow": False,
            "mode": "IDLE",
            "last_greet": 0.0,
            "last_patrol": 0.0,
            "last_alert": 0.0,
            "last_status": "idle",
          "state": "IDLE",
          "state_lock": False,
          "lock_until": 0.0,
          "last_action": None,
          "last_action_ts": 0.0,
          "last_camera_check": 0.0,
          "last_face_seen": 0.0,
          "person_present": False,
          "person_greeted": False,
          "last_search_announce": 0.0,
          "last_pir_gate": 0.0,
          "ir_block_latch": 0,
          "gas_low_streak": 0,
          "last_sensor_sources": [],
          "last_greeting_ts": 0.0,
        }
        _interaction_runtime["companion_state"] = companion_state

        def _speak_async(message: str, priority: str = "high"):
            global _speak_replies
            if not voice_engine or not _speak_replies:
                return
            try:
                threading.Thread(
                    target=voice_engine.speak,
                    kwargs={"text": message, "priority": priority},
                    daemon=True,
                ).start()
            except Exception:
                pass

        def _companion_loop():
          """Central brain loop: event-based multi-sensor decisions with priority + state machine."""
          try:
            from core.body_language import body_language_engine
          except Exception:
            body_language_engine = None

          def _dedup_action(action_key: str, dedupe_s: float = 2.5) -> bool:
            now_local = time.time()
            if (
              companion_state.get("last_action") == action_key
              and (now_local - float(companion_state.get("last_action_ts", 0.0))) < dedupe_s
            ):
              return False
            companion_state["last_action"] = action_key
            companion_state["last_action_ts"] = now_local
            return True

          def _set_state(new_state: str, duration_s: float = 2.0) -> bool:
            """State lock system: active state should not be immediately overridden."""
            now_local = time.time()
            if companion_state.get("state_lock") and now_local < float(companion_state.get("lock_until", 0.0)):
              return False
            companion_state["state"] = new_state
            companion_state["state_lock"] = True
            companion_state["lock_until"] = now_local + max(0.2, duration_s)
            return True

          def _update_lock() -> None:
            if companion_state.get("state_lock") and time.time() > float(companion_state.get("lock_until", 0.0)):
              companion_state["state_lock"] = False

          def _stable_distance(first_value):
            """Reduce ultrasonic flicker by averaging up to 5 quick samples."""
            vals = []
            if first_value is not None and first_value >= 0:
              vals.append(float(first_value))
            for _ in range(4):
              try:
                d = sensor_manager.get_distance(retries=1)
              except Exception:
                d = None
              if d is not None and d >= 0:
                vals.append(float(d))
              time.sleep(0.02)
            if not vals:
              return None
            return sum(vals) / len(vals)

          def _camera_face_pulse(now_local: float) -> int:
            """Run camera check only when motion event is present. Returns face count (best effort)."""
            if now_local - float(companion_state.get("last_camera_check", 0.0)) < 10.0:
              return 0
            companion_state["last_camera_check"] = now_local
            try:
              import cv2
              from core.vision import get_vision_agent

              vision = get_vision_agent()
              frame = vision.capture_image()
              gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
              cascade = cv2.CascadeClassifier(
                cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
              )
              faces = cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=4)
              face_count = len(faces) if faces is not None else 0
              if face_count > 0:
                companion_state["last_face_seen"] = now_local
              return face_count
            except Exception:
              return 0

          def _scan_direction_guess(ir_left_blocked: bool, ir_right_blocked: bool):
            """Approximate target/open direction using IR side blocks when camera is not used."""
            if ir_left_blocked and not ir_right_blocked:
              turn_right("")
              return "right"
            if ir_right_blocked and not ir_left_blocked:
              turn_left("")
              return "left"
            # If both/neither are blocked, pick a short deterministic sweep.
            turn_left("")
            time.sleep(0.25)
            stop_moving("")
            return "left"

          def _reactive_follow_step(pir_recent: bool, valid_dist: bool, dist_val, ir_left_blocked: bool, ir_right_blocked: bool):
            """Sensor-only reactive follow: PIR for motion, ultrasonic for spacing, IR for obstacle routing."""
            if pir_recent:
              # Obstacle priority while following.
              if (valid_dist and dist_val < 15) or ir_left_blocked or ir_right_blocked:
                if _dedup_action("FOLLOW_OBSTACLE", dedupe_s=1.5):
                  stop_moving("")
                return "P1 FOLLOW: obstacle stop"

              # Distance-keeping behavior.
              if valid_dist:
                if dist_val > 40:
                  if _dedup_action("FOLLOW_FORWARD", dedupe_s=1.1):
                    move_forward("")
                  return f"P1 FOLLOW: forward ({int(dist_val)}cm)"
                if 20 <= dist_val <= 40:
                  if _dedup_action("FOLLOW_HOLD", dedupe_s=1.8):
                    stop_moving("")
                  return f"P1 FOLLOW: hold ({int(dist_val)}cm)"
                if dist_val < 20:
                  if _dedup_action("FOLLOW_BACK", dedupe_s=1.2):
                    move_backward("")
                  return f"P1 FOLLOW: back ({int(dist_val)}cm)"

              # PIR motion but no valid distance reading.
              if _dedup_action("FOLLOW_ALIGN", dedupe_s=2.0):
                _scan_direction_guess(ir_left_blocked, ir_right_blocked)
              return "P1 FOLLOW: align target"

            # Lost target search mode.
            companion_state["person_greeted"] = False
            if _dedup_action("FOLLOW_SEARCH", dedupe_s=3.0):
              stop_moving("")
              turn_left("")
              time.sleep(0.35)
              stop_moving("")
            return "P2 FOLLOW: searching"

          while not companion_state["stop_event"].is_set():
            now = time.time()
            _update_lock()
            status = "all clear"
            priority = "P3"
            state = companion_state.get("state", "IDLE")

            try:
              if not sensor_manager:
                companion_state["last_status"] = "sensor offline"
                companion_state["state"] = "IDLE"
                time.sleep(2)
                continue

              readings = sensor_manager.get_all_readings() or {}
              dist = readings.get("distance_cm")
              dist = _stable_distance(dist)
              temp = readings.get("temperature_c")
              hum = readings.get("humidity_percent")
              alcohol = readings.get("alcohol_detected")
              smoke = readings.get("smoke_detected")
              motion_ts = readings.get("last_motion_timestamp")
              ir_left = bool(readings.get("ir_left_blocked", False))
              ir_right = bool(readings.get("ir_right_blocked", False))
              ir_blocked_raw = ir_left or ir_right
              if ir_blocked_raw:
                companion_state["ir_block_latch"] = min(3, int(companion_state.get("ir_block_latch", 0)) + 1)
              else:
                companion_state["ir_block_latch"] = max(0, int(companion_state.get("ir_block_latch", 0)) - 1)
              ir_blocked = int(companion_state.get("ir_block_latch", 0)) >= 2

              if alcohol is True:
                companion_state["gas_low_streak"] = int(companion_state.get("gas_low_streak", 0)) + 1
              else:
                companion_state["gas_low_streak"] = 0
              gas_detected = int(companion_state.get("gas_low_streak", 0)) >= 3

              valid_dist = dist is not None and dist >= 0
              pir_recent = bool(motion_ts and (now - motion_ts) < 5)
              if pir_recent:
                # PIR debounce gate to avoid rapid multi-trigger flicker.
                last_gate = float(companion_state.get("last_pir_gate", 0.0))
                if (now - last_gate) < 1.0:
                  pir_recent = False
                else:
                  companion_state["last_pir_gate"] = now
              face_count = _camera_face_pulse(now) if pir_recent else 0
              human_confidence = 0
              if pir_recent:
                human_confidence += 1
              if valid_dist and dist <= 80:
                human_confidence += 1
              if ir_blocked:
                human_confidence += 1
              if face_count > 0:
                human_confidence += 2

              near_human = bool(
                pir_recent
                and (
                  (face_count > 0 and (not valid_dist or dist <= 120))
                  or human_confidence >= 3
                )
              )
              far_motion = bool(motion_ts and (now - motion_ts) < 5 and (not valid_dist or dist >= 150))
              obstacle_close = bool((valid_dist and dist < 15) or ir_blocked)

              # Cliff/edge detection
              cliff_safe = readings.get("cliff_safe", True)
              cliff_danger = not cliff_safe

              sensor_sources = []
              if pir_recent:
                sensor_sources.append("PIR")
              if valid_dist:
                sensor_sources.append("ULTRASONIC")
              if ir_blocked_raw:
                sensor_sources.append("IR")
              if alcohol is True:
                sensor_sources.append("MQ3")
              if smoke is True:
                sensor_sources.append("MQ2")
              if temp is not None or hum is not None:
                sensor_sources.append("DHT")
              if face_count > 0:
                sensor_sources.append("CAMERA")
              companion_state["last_sensor_sources"] = sensor_sources

              # User commands have temporary priority over autonomous state changes.
              if now < _manual_override_until:
                companion_state["last_status"] = "manual override"
                time.sleep(0.2)
                continue

              # Reactive Follow Mode (sensor-based, no camera dependency)
              if companion_state.get("reactive_follow"):
                companion_state["mode"] = "FOLLOW"
                state = "FOLLOW"
                priority = "P1"
                _set_state("FOLLOW", duration_s=1.2)
                status = _reactive_follow_step(pir_recent, valid_dist, dist, ir_left, ir_right)
                companion_state["last_status"] = status
                prev_state = companion_state.get("state", "IDLE")
                if prev_state != state:
                  _log(f"[BRAIN] State {prev_state} -> {state}\n", "info")
                companion_state["state"] = state
                time.sleep(0.6)
                continue

              if not near_human and companion_state.get("person_present"):
                companion_state["person_present"] = False
                companion_state["person_greeted"] = False

              # Priority 1: human detect / interaction
              if near_human:
                priority = "P1"
                state = "INTERACT"
                if _set_state("INTERACT", duration_s=2.0):
                  companion_state["person_present"] = True
                if (not companion_state.get("person_greeted")) and (now - float(companion_state.get("last_greeting_ts", 0.0))) > 10.0:
                  if _dedup_action("HUMAN_GREETING", dedupe_s=10.0):
                    _speak_async("Hello Sir, welcome.", priority="normal")
                    auto_greeting_gesture = os.getenv("AUTO_GREETING_GESTURE", "false").lower() in ("true", "1", "yes", "on")
                    if body_language_engine and auto_greeting_gesture:
                      try:
                        body_language_engine.perform_gesture("greeting_wave", blocking=False)
                      except Exception:
                        pass
                  companion_state["person_greeted"] = True
                  companion_state["last_greeting_ts"] = now
                status = f"human near ({int(dist)}cm)"

              # Priority 1b: far motion warning
              elif far_motion:
                priority = "P1"
                state = "ALERT"
                if _set_state("ALERT", duration_s=1.4) and _dedup_action("MOTION_FAR", dedupe_s=8.0) and now - companion_state["last_alert"] > 8:
                  _speak_async("Motion detected far away.", priority="normal")
                  companion_state["last_alert"] = now
                status = "motion detected far"

              # Priority 2: obstacle avoidance
              elif obstacle_close:
                priority = "P2"
                state = "AVOID"
                companion_state["mode"] = "AVOIDANCE"
                if _set_state("AVOID", duration_s=1.2) and _dedup_action("AVOID_OBSTACLE", dedupe_s=2.0):
                  stop_moving("")
                  if ir_left and not ir_right:
                    turn_right("")
                  elif ir_right and not ir_left:
                    turn_left("")
                  else:
                    turn_right("")
                if valid_dist:
                  status = f"obstacle ({int(dist)}cm)"
                else:
                  status = "obstacle detected"

              # Priority 3: idle / patrol
              else:
                priority = "P3"
                state = "IDLE"
                companion_state["mode"] = "IDLE"
                _set_state("IDLE", duration_s=0.8)
                status = "path clear"
                if (
                  valid_dist and dist > 65
                  and now - companion_state["last_patrol"] > 14
                  and _dedup_action("IDLE_PATROL", dedupe_s=6.0)
                ):
                  move_forward("")
                  time.sleep(0.45)
                  stop_moving("")
                  companion_state["last_patrol"] = now

              # Additional environment advisories (does not override priority decision)
              if smoke and now - companion_state["last_alert"] > 6:
                if _dedup_action("SMOKE_ALERT", dedupe_s=8.0):
                  stop_moving("")
                  _speak_async("Emergency! Smoke or gas detected by MQ-2 sensor! Evacuate area!")
                  companion_state["last_alert"] = now
                status = "smoke alert"
                state = "ALERT"
                priority = "P1"

              elif gas_detected and now - companion_state["last_alert"] > 6:
                if _dedup_action("ALCOHOL_ALERT", dedupe_s=8.0):
                  stop_moving("")
                  _speak_async("Warning Sir, alcohol vapor detected.")
                  companion_state["last_alert"] = now
                status = "alcohol alert"
                state = "ALERT"
                priority = "P1"

              elif temp is not None and hum is not None and temp > 38 and hum > 70 and now - companion_state["last_alert"] > 14:
                if _dedup_action("HEAT_ALERT", dedupe_s=10.0):
                  _speak_async(f"Warning, temperature {temp:.0f} and humidity {hum:.0f}.")
                  companion_state["last_alert"] = now

              # State transition trace (useful for debugging and stable behavior)
              prev_state = companion_state.get("state", "IDLE")
              if prev_state != state and not companion_state.get("state_lock"):
                _log(f"[BRAIN] State {prev_state} -> {state}\n", "info")
              companion_state["state"] = state

              # Keep LCD updated with state + priority
              try:
                from actuators.display import display as _disp
                _disp.clear()
                _disp.write_text("Smart Brain ON", row=0, col=1)
                if valid_dist:
                  line2 = f"{priority}-{state[:4]} D:{int(dist)}"
                else:
                  line2 = f"{priority}-{state[:10]}"
                _disp.write_text(line2[:16], row=1, col=0)
              except Exception:
                pass

              companion_state["last_status"] = f"{priority} {state}: {status}"
              if sensor_sources:
                companion_state["last_status"] += f" | via {', '.join(sensor_sources)}"

            except Exception as e:
              companion_state["last_status"] = f"error: {e}"

            time.sleep(1.0)

          stop_moving("")

        @tool
        def start_companion_mode(_: str = "") -> str:
            """Start Smart Companion mode: combined-sensor automation with patrol, greeting, and safety reactions."""
            from controller import RobotMode, get_robot_controller
            if companion_state["running"]:
                return "Smart Companion mode is already running, Sir."
            if not sensor_manager:
                return "Cannot start Smart Companion mode: sensors are unavailable, Sir."

            ctl = get_robot_controller()
            ctl.set_mode(RobotMode.IDLE, reason="companion_start")
            ctl.mark_component("companion", True)
            companion_state["stop_event"].clear()
            companion_state["running"] = True
            companion_state["mode"] = "NORMAL"
            companion_state["last_status"] = "starting"
            companion_state["thread"] = threading.Thread(target=_companion_loop, daemon=True)
            companion_state["thread"].start()
            _log("Smart Companion mode started.\n", "info")
            return (
                "Smart Companion mode activated, Sir. "
                "I will combine sensors for autonomous patrol, safety alerts, and visitor greeting."
            )

        @tool
        def stop_companion_mode(_: str = "") -> str:
            """Stop Smart Companion autonomous mode."""
            from controller import get_robot_controller
            if not companion_state["running"]:
                return "Smart Companion mode is already stopped, Sir."

            companion_state["stop_event"].set()
            companion_state["running"] = False
            companion_state["reactive_follow"] = False
            companion_state["mode"] = "IDLE"
            companion_state["last_status"] = "stopped"
            ctl = get_robot_controller()
            ctl.mark_component("companion", False)
            ctl.stop_all_modes(reason="companion_stop")
            stop_moving("")
            _log("Smart Companion mode stopped.\n", "info")
            return "Stopped, Sir."

        @tool
        def get_companion_mode_status(_: str = "") -> str:
            """Get current status of Smart Companion mode."""
            state = "running" if companion_state["running"] else "stopped"
            sources = companion_state.get("last_sensor_sources") or []
            src_text = f" Sensor source: {', '.join(sources)}." if sources else ""
            return f"Smart Companion mode is {state}, Sir. State: {companion_state.get('state', 'IDLE')}. Status: {companion_state['last_status']}.{src_text}"

        @tool
        def start_reactive_follow_mode(_: str = "") -> str:
            """Enable sensor-based reactive follow mode inside Smart Companion."""
            from controller import RobotMode, get_robot_controller
            if not companion_state["running"]:
                start_companion_mode("")
            ctl = get_robot_controller()
            ctl.set_mode(RobotMode.FOLLOW, reason="reactive_follow_start")
            ctl.mark_component("reactive_follow", True)
            companion_state["reactive_follow"] = True
            companion_state["mode"] = "FOLLOW"
            companion_state["person_greeted"] = False
            companion_state["last_status"] = "reactive follow enabled"
            _log("Reactive Follow mode enabled.\n", "info")
            return "Following you, Sir."

        @tool
        def stop_reactive_follow_mode(_: str = "") -> str:
            """Disable sensor-based reactive follow mode."""
            from controller import get_robot_controller
            companion_state["reactive_follow"] = False
            companion_state["mode"] = "IDLE"
            companion_state["person_greeted"] = False
            ctl = get_robot_controller()
            ctl.mark_component("reactive_follow", False)
            ctl.stop_all_modes(reason="reactive_follow_stop")
            stop_moving("")
            _log("Reactive Follow mode disabled.\n", "info")
            return "Stopped, Sir."

        @tool
        def get_reactive_follow_status(_: str = "") -> str:
          """Get current reactive follow state."""
          on = "ON" if companion_state.get("reactive_follow") else "OFF"
          return f"Reactive Follow mode is {on}, Sir."

        @tool
        def set_reply_voice_mode(mode: str) -> str:
            """Set reply style. Use 'voice' for spoken replies or 'type' for text-only replies in logs/UI."""
            global _speak_replies
            m = (mode or "").strip().lower()
            if m in ("voice", "speak", "audio", "on"):
                _speak_replies = True
                return "Voice reply mode enabled, Sir. I will speak responses."
            if m in ("type", "text", "silent", "off", "mute"):
                _speak_replies = False
                return "Type mode enabled, Sir. I will respond in text without speaking."
            return "Invalid mode, Sir. Say voice mode or type mode."

        @tool
        def get_reply_voice_mode(_: str = "") -> str:
            """Get current response mode: spoken voice replies or text-only replies."""
            return "Voice mode is ON, Sir." if _speak_replies else "Type mode is ON, Sir."

        try:
            from tools.ir_tools import (ir_list_remotes, ir_list_commands, ir_send_command,
                                         ir_learn_command, ir_record_signal, ir_send_saved_signal,
                                         ir_list_saved_signals, ir_delete_signal)
        except ImportError:
            @tool
            def ir_list_remotes(_: str = "") -> str:
                """IR not available."""
                return "IR tools not available"
            ir_list_commands = ir_send_command = ir_learn_command = ir_list_remotes
            ir_record_signal = ir_send_saved_signal = ir_list_saved_signals = ir_delete_signal = ir_list_remotes

        all_robot_tools = []
        try:
            from tools.robot_tools import all_robot_tools
        except ImportError:
            pass

        _log("Components loaded.\n", "info")

        # --- LLM ---
        llm_manager = None
        try:
            from core.llm_manager import LLMManager
            llm_manager = LLMManager()
            for w in llm_manager.warnings:
                _log(f"[LLM] {w}\n", "info")
        except Exception as e:
            _log(f"LLM init failed: {e}\n", "error")

        from core.offline_responder import OfflineResponder

        # --- User Profile & Memory ---
        user_name = user_profile.get("name", "Sir")
        memory = JarvisMemory()

        # --- Sensor Fusion ---
        if sensor_manager:
            sensor_fusion_engine = SensorFusionEngine(sensor_manager, None, None)
            sensor_fusion_engine.start()
            _log("Sensor Fusion Engine started.\n", "info")

        # --- Expo auto-start ---
        if sensor_manager:
            try:
                from tools.expo_demo_tools import _alert_monitor, _pet_behavior
                _alert_monitor.start(pir_auto_greet=True)
                _log("Alert monitor started.\n", "info")
                _pet_behavior.start()
                _log("AI pet behavior started.\n", "info")
            except Exception as e:
                _log(f"Alert/pet warning: {e}\n", "warning")

        # --- Build tools list ---
        all_tools = [
            get_current_system_time, get_os_version, get_cpu_usage, get_ram_usage,
            search_web, get_ip_address, check_internet_connection,
            scan_environment, scan_environment_custom, get_last_scan,
            set_servo_angle, calibrate_servo,
            capture_image_and_describe, security_scan,
            list_files, read_file, write_file, delete_file,
            read_from_memory, write_to_memory, delete_from_memory,
            get_installed_apps, launch_app,
            get_calendar_events, create_calendar_event, get_weather, get_news,
            display_text, clear_display, show_face,
            greet_user, welcome_gesture, show_thinking_process,
            ir_list_remotes, ir_list_commands, ir_send_command, ir_learn_command,
            ir_record_signal, ir_send_saved_signal, ir_list_saved_signals, ir_delete_signal,
            move_forward, move_backward, turn_left, turn_right, stop_moving,
            check_front_obstacle, safe_move_forward, emergency_stop,
            start_avoidance_drive, stop_avoidance_drive, get_avoidance_status,
            start_expo_demo, stop_expo_demo, get_expo_demo_status,
            start_alert_monitor, stop_alert_monitor,
            greet_visitor, showcase_sensors, perform_combo, lcd_status_display,
            start_pet_mode, stop_pet_mode,
            enable_security_mode, disable_security_mode,
            enable_gas_watch, enable_temp_watch,
            get_watch_status, configure_watch,
            explore_room, stop_exploration,
            capture_and_analyze, identify_person, check_environment_visual,
            guest_introduction, exit_guest_mode,
            smart_sensor_report,
            track_face, stop_face_tracking,
            follow_me, stop_following, get_tracking_status,
            get_mode_status, switch_mode,
            get_risk_assessment,
            start_companion_mode, stop_companion_mode, get_companion_mode_status,
            start_reactive_follow_mode, stop_reactive_follow_mode, get_reactive_follow_status,
            set_reply_voice_mode, get_reply_voice_mode,
            tell_joke, set_timer, cancel_timer, list_timers,
            calculate, free_weather, system_health, fun_fact,
            play_music, stop_music, daily_briefing,
            start_visitor_tracking, stop_visitor_tracking,
            register_visitor, list_visitors, visitor_log,
            enroll_owner, verify_owner, owner_status, reset_owner,
            who_is_speaking, start_face_tracking_interactive,
            stop_face_tracking_interactive, get_visitor_tracking_status,
        ]
        all_tools.extend(all_robot_tools)
        all_tools.extend(all_sensor_tools)

        # Deduplicate tools by name (Gemini rejects duplicate function declarations)
        seen_names = set()
        unique_tools = []
        for t in all_tools:
            name = getattr(t, 'name', None) or str(t)
            if name not in seen_names:
                seen_names.add(name)
                unique_tools.append(t)
            else:
                _log(f"[TOOLS] Skipping duplicate tool: {name}\n", "warning")
        all_tools = unique_tools

        offline_responder = OfflineResponder(all_tools)

        # --- Jarvis Core ---
        jarvis_core = JarvisCore(
            persona=persona,
            memory=memory,
            tools=all_tools,
            user_profile=user_profile,
            ui_mode=False,
            llm_manager=llm_manager,
            offline_responder=offline_responder,
            status_callback=_set_status,
        )

        # --- Voice Engine (TTS only — STT via phone browser mic) ---
        try:
            from core.voice_engine import VoiceEngine
            voice_engine = VoiceEngine(
                wake_word=None,
                transcript_callback=None,  # No STT — phone mic handles this
            )
            # Don't start listening (no BT mic needed), just enable TTS
            _log("Voice Engine loaded (TTS only, STT via phone browser).\n", "info")
        except Exception as e:
            _log(f"Voice Engine error: {e}\n", "warning")

        # --- Greeting with sensor status report ---
        sensor_report = ""
        if sensor_manager:
            ss = sensor_manager.sensor_status
            working = [k for k, v in ss.items() if v]
            failed = [k for k, v in ss.items() if not v]
            sensor_names = {
                'pir': 'PIR', 'ultrasonic': 'Ultrasonic', 'mq3': 'Alcohol',
                'dht': 'Temperature', 'ir_left': 'IR Obstacle', 'ir_right': 'IR Right'
            }
            working_names = [sensor_names.get(s, s) for s in working]
            if working_names:
                sensor_report = f"{len(working)} sensors online: {', '.join(working_names)}."
            if failed:
                failed_names = [sensor_names.get(s, s) for s in failed if s != 'ir_right']
                if failed_names:
                    sensor_report += f" {', '.join(failed_names)} offline."

        greeting_text = "Booting complete, Sir. JARVIS at your service."
        _log(f"Jarvis {greeting_text}\n", "jarvis")
        if sensor_report:
            _log(f"Sensors: {sensor_report}\n", "info")
        if voice_engine:
            try:
                threading.Thread(target=voice_engine.speak, args=(greeting_text,), daemon=True).start()
            except Exception:
                pass

        try:
            from actuators.display import display
            display.clear()
            display.write_text("J.A.R.V.I.S.", row=0, col=1)
            display.write_text("Systems Online", row=1, col=1)
            if not getattr(display, "simulation_mode", True):
                display.start_idle_animation()
        except Exception:
            pass

        if llm_manager:
          _set_status("JARVIS Online")
        else:
          _set_status("JARVIS Online")

        _init_done.set()
        _log("JARVIS Web UI ready! Open from any device on WiFi.\n", "info")

    except Exception as e:
        _log(f"FATAL init error: {e}\n", "error")
        _log(f"{traceback.format_exc()}\n", "error")
        _set_status("Fatal error. Check logs.")
        _init_done.set()  # Unblock anyway


# ─── Main ───────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    # Get Pi's IP for display
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except Exception:
        ip = "0.0.0.0"

    # Generate self-signed SSL cert for HTTPS (required for mic permission on phone)
    import ssl
    cert_dir = os.path.join(SCRIPT_DIR, '.ssl')
    cert_file = os.path.join(cert_dir, 'cert.pem')
    key_file = os.path.join(cert_dir, 'key.pem')
    san_ext = os.path.join(cert_dir, 'san.cnf')
    # Regenerate if cert missing or IP changed (check CN in existing cert)
    regen = not os.path.exists(cert_file)
    if not regen:
        try:
            out = subprocess.check_output(['openssl', 'x509', '-in', cert_file, '-noout', '-subject'],
                                          stderr=subprocess.DEVNULL).decode()
            if ip not in out:
                regen = True
        except Exception:
            regen = True
    if regen:
        os.makedirs(cert_dir, exist_ok=True)
        # Write SAN extension config (required by modern browsers)
        with open(san_ext, 'w') as f:
            f.write(f"[req]\ndistinguished_name=dn\nx509_extensions=san\n[dn]\n"
                    f"[san]\nsubjectAltName=IP:{ip},IP:127.0.0.1\n"
                    f"basicConstraints=CA:TRUE\n")
        print("Generating self-signed SSL certificate for HTTPS (mic permission)...")
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048',
            '-keyout', key_file, '-out', cert_file,
            '-days', '365', '-nodes',
            '-subj', f'/CN={ip}/O=JARVIS/C=IN',
            '-extensions', 'san', '-config', san_ext
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"SSL certificate generated for {ip} (with SAN).")

    print(f"\n{'='*50}")
    print("  JARVIS Web UI")
    print(f"  HTTPS: https://{ip}:5443")
    print(f"  HTTP:  http://{ip}:5000  (auto-redirect)")
    print("  From phone/laptop on same WiFi")
    print("  (Accept the self-signed cert warning)")
    print(f"{'='*50}\n")

    # Start JARVIS init in background
    threading.Thread(target=_init_jarvis, daemon=True).start()

    # Start HTTP→HTTPS redirect on port 5000 (plain HTTP)
    # Main HTTPS server on port 5443
    from werkzeug.serving import make_server as _make_server
    import ssl as _ssl

    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ready = True
    try:
      ssl_ctx.load_cert_chain(cert_file, key_file)
    except Exception as e:
      ssl_ready = False
      print(f"[SSL] Failed to load certificate/key ({e}). Falling back to HTTP on port 5000.")

    if ssl_ready:
      # HTTP redirect app
      from flask import Flask as _Flask, redirect as _redirect
      _redir_app = _Flask("redirect")

      @_redir_app.route('/', defaults={'path': ''})
      @_redir_app.route('/<path:path>')
      def _http_redirect(path):
        return _redirect(f"https://{ip}:5443/{path}", code=301)

      def _run_http_redirect():
        try:
          srv = _make_server('0.0.0.0', 5000, _redir_app, threaded=True)
          srv.serve_forever()
        except Exception as e:
          print(f"[HTTP redirect] {e}")

      threading.Thread(target=_run_http_redirect, daemon=True).start()
      app.run(host='0.0.0.0', port=5443, threaded=True, debug=False, ssl_context=ssl_ctx)
    else:
      app.run(host='0.0.0.0', port=5000, threaded=True, debug=False)
