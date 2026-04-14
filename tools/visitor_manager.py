"""
Visitor Management System for JARVIS IoT
- Ultrasonic proximity-based visitor detection
- Name-based visitor profiles (saved to JSON)
- Owner voice enrollment & recognition
- Face tracking integration for interactive experience
- Multi-person conversation handling (owner priority)
"""

import os
import sys
import json
import time
import hashlib
import threading
from typing import Optional, Dict, List
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPT_DIR)

try:
    from langchain_core.tools import tool
except ImportError:
    try:
        from langchain.tools import tool
    except ImportError:
        def tool(func):
            return func

# ─── Paths ──────────────────────────────────────────────────────────────────
DATA_DIR = os.path.join(SCRIPT_DIR, 'data')
VISITORS_FILE = os.path.join(DATA_DIR, 'visitors.json')
OWNER_PROFILE_FILE = os.path.join(DATA_DIR, 'owner_voice.json')

# ─── Helpers ────────────────────────────────────────────────────────────────

def _get_sensor_manager():
    for mod_name in ('web_ui', 'main'):
        try:
            import importlib
            m = importlib.import_module(mod_name)
            sm = getattr(m, 'sensor_manager', None)
            if sm:
                return sm
        except Exception:
            pass
    return None


def _get_face_tracker():
    for mod_name in ('web_ui', 'main'):
        try:
            import importlib
            m = importlib.import_module(mod_name)
            ft = getattr(m, 'face_tracker', None)
            if ft:
                return ft
        except Exception:
            pass
    # Try direct import
    try:
        from navigation.face_tracker import get_face_tracker
        from actuators.multi_servo_controller import get_multi_servo
        servo = get_multi_servo()
        neck_servo = servo.servos.get('neck') if servo else None
        if neck_servo:
            return get_face_tracker(neck_servo)
    except Exception:
        pass
    return None


def _speak(text: str, blocking=True):
    try:
        from tools.expo_demo_tools import _speak as _expo_speak
        _expo_speak(text, blocking)
    except Exception:
        print(f"[VISITOR] {text}")


def _lcd_show(line1: str, line2: str = "", face: str = None):
    try:
        from tools.expo_demo_tools import _lcd_show as _expo_lcd
        _expo_lcd(line1, line2, face)
    except Exception:
        pass


def _web_log(msg: str, tag: str = "info"):
    for mod_name in ('web_ui', 'main'):
        try:
            import importlib
            m = importlib.import_module(mod_name)
            fn = getattr(m, '_log', None)
            if fn:
                fn(msg + "\n", tag)
                return
        except Exception:
            pass
    print(f"[{tag.upper()}] {msg}")


# ─── Visitor Database ───────────────────────────────────────────────────────

class VisitorDB:
    """Simple JSON-based visitor storage."""

    def __init__(self):
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if os.path.exists(VISITORS_FILE):
            try:
                with open(VISITORS_FILE, 'r') as f:
                    return json.load(f)
            except Exception:
                pass
        return {"visitors": [], "visit_log": []}

    def _save(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(VISITORS_FILE, 'w') as f:
            json.dump(self._data, f, indent=2, default=str)

    def add_visitor(self, name: str, info: str = "") -> dict:
        with self._lock:
            name_lower = name.strip().lower()
            # Check if visitor already exists
            for v in self._data["visitors"]:
                if v["name"].lower() == name_lower:
                    v["visit_count"] += 1
                    v["last_visit"] = datetime.now().isoformat()
                    if info and info not in v.get("notes", []):
                        v.setdefault("notes", []).append(info)
                    self._save()
                    return v
            # New visitor
            visitor = {
                "id": len(self._data["visitors"]) + 1,
                "name": name.strip(),
                "first_visit": datetime.now().isoformat(),
                "last_visit": datetime.now().isoformat(),
                "visit_count": 1,
                "notes": [info] if info else [],
                "conversations": 0,
            }
            self._data["visitors"].append(visitor)
            self._save()
            return visitor

    def get_visitor(self, name: str) -> Optional[dict]:
        with self._lock:
            name_lower = name.strip().lower()
            for v in self._data["visitors"]:
                if v["name"].lower() == name_lower:
                    return v
        return None

    def get_all_visitors(self) -> List[dict]:
        with self._lock:
            return list(self._data["visitors"])

    def log_visit(self, name: str, event: str):
        with self._lock:
            entry = {
                "name": name,
                "event": event,
                "timestamp": datetime.now().isoformat(),
            }
            self._data["visit_log"].append(entry)
            # Keep last 100 entries
            if len(self._data["visit_log"]) > 100:
                self._data["visit_log"] = self._data["visit_log"][-100:]
            self._save()

    def get_visit_log(self, limit: int = 20) -> List[dict]:
        with self._lock:
            return list(self._data["visit_log"][-limit:])

    def increment_conversations(self, name: str):
        with self._lock:
            name_lower = name.strip().lower()
            for v in self._data["visitors"]:
                if v["name"].lower() == name_lower:
                    v["conversations"] = v.get("conversations", 0) + 1
                    self._save()
                    return


# ─── Owner Voice Profile ────────────────────────────────────────────────────

class OwnerVoiceProfile:
    """
    Owner voice enrollment — stores a voice passphrase.
    When owner speaks the passphrase, JARVIS recognizes them.
    Simple but effective for single-owner RPi setup.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._data = self._load()
        self._verified = False
        self._verified_at = 0.0
        self._verify_timeout = 1800  # 30 min voice verification window

    def _load(self) -> dict:
        if os.path.exists(OWNER_PROFILE_FILE):
            try:
                with open(OWNER_PROFILE_FILE, 'r') as f:
                    return json.load(f)
            except Exception:
                pass
        return {"enrolled": False, "passphrase_hash": None, "owner_name": None}

    def _save(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(OWNER_PROFILE_FILE, 'w') as f:
            json.dump(self._data, f, indent=2)

    @property
    def is_enrolled(self) -> bool:
        return self._data.get("enrolled", False)

    @property
    def owner_name(self) -> str:
        return self._data.get("owner_name", "Sir")

    def enroll(self, passphrase: str, owner_name: str = "Sir") -> str:
        """One-time owner enrollment with a voice passphrase."""
        with self._lock:
            passphrase_clean = passphrase.strip().lower()
            if len(passphrase_clean) < 3:
                return "Passphrase too short. Use at least 3 words."
            self._data = {
                "enrolled": True,
                "passphrase_hash": hashlib.sha256(passphrase_clean.encode()).hexdigest(),
                "owner_name": owner_name.strip(),
                "enrolled_at": datetime.now().isoformat(),
            }
            self._save()
            self._verified = True
            self._verified_at = time.time()
            return f"Owner enrolled as '{owner_name}'. Passphrase saved. You're now verified."

    def verify(self, spoken_text: str) -> bool:
        """Check if spoken text contains the passphrase."""
        if not self.is_enrolled:
            return False
        spoken_clean = spoken_text.strip().lower()
        expected_hash = self._data.get("passphrase_hash", "")
        # Check exact match or if passphrase is contained in speech
        if hashlib.sha256(spoken_clean.encode()).hexdigest() == expected_hash:
            self._verified = True
            self._verified_at = time.time()
            return True
        # Check substring — passphrase might be part of a sentence
        # We need to check each possible substring of the spoken words
        words = spoken_clean.split()
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                candidate = ' '.join(words[i:j])
                if hashlib.sha256(candidate.encode()).hexdigest() == expected_hash:
                    self._verified = True
                    self._verified_at = time.time()
                    return True
        return False

    def is_owner_verified(self) -> bool:
        """Check if owner is currently verified (within timeout window)."""
        if not self._verified:
            return False
        if time.time() - self._verified_at > self._verify_timeout:
            self._verified = False
            return False
        return True

    def reset_enrollment(self) -> str:
        """Reset owner enrollment."""
        with self._lock:
            self._data = {"enrolled": False, "passphrase_hash": None, "owner_name": None}
            self._save()
            self._verified = False
            return "Owner enrollment reset."


# ─── Visitor Tracker (Ultrasonic + PIR) ─────────────────────────────────────

class VisitorTracker:
    """
    Tracks visitors using ultrasonic sensor proximity.
    When someone approaches (< threshold), triggers greeting flow.
    Integrates with face tracking for interactive look-at behavior.
    """

    DETECT_DISTANCE = 80    # cm — trigger greeting
    MIN_DISTANCE = 15       # cm — too close
    GREETING_COOLDOWN = 30  # seconds between greetings

    def __init__(self):
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._current_visitor: Optional[str] = None
        self._awaiting_name = False
        self._last_greeting_time = 0.0

    @property
    def current_visitor(self) -> Optional[str]:
        return self._current_visitor

    @property
    def is_awaiting_name(self) -> bool:
        return self._awaiting_name

    def start(self) -> str:
        if self._running:
            return "Visitor tracker already running."
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._track_loop, daemon=True)
        self._thread.start()
        self._running = True
        _web_log("👥 Visitor tracking started (ultrasonic)", "info")
        return "Visitor tracker active. JARVIS will greet approaching visitors using ultrasonic sensor."

    def stop(self) -> str:
        if not self._running:
            return "Visitor tracker not running."
        self._stop_event.set()
        self._running = False
        self._current_visitor = None
        self._awaiting_name = False
        _web_log("👥 Visitor tracking stopped", "info")
        return "Visitor tracker stopped."

    def set_visitor_name(self, name: str) -> str:
        """Called when visitor tells their name (from web UI or voice)."""
        if not name.strip():
            return "Please tell me your name."

        self._awaiting_name = False
        self._current_visitor = name.strip()

        visitor = _visitor_db.add_visitor(name.strip())
        _visitor_db.log_visit(name.strip(), "arrived")

        visit_count = visitor.get("visit_count", 1)

        if visit_count > 1:
            msg = (f"Welcome back, {name}! Aapko dubara dekh ke accha laga. "
                   f"Aap {visit_count} baar aa chuke hain. How can I help you today?")
            _lcd_show(f"Welcome Back!", name[:16], "happy")
            _web_log(f"🔄 Returning visitor: {name} (visit #{visit_count})", "info")
        else:
            msg = (f"Nice to meet you, {name}! Main JARVIS hoon, aapka AI assistant. "
                   f"Aap mujhse kuch bhi pooch sakte hain ya mere features dekh sakte hain!")
            _lcd_show(f"New: {name}", "Welcome!", "happy")
            _web_log(f"🆕 New visitor registered: {name}", "info")

        _speak(msg, True)
        _visitor_db.increment_conversations(name.strip())

        return msg

    def _track_loop(self):
        """Background loop: detect approaching visitors via ultrasonic."""
        sensor_mgr = None
        for _ in range(20):
            sensor_mgr = _get_sensor_manager()
            if sensor_mgr:
                break
            time.sleep(0.5)

        if not sensor_mgr:
            print("[VISITOR] Sensor manager not available.")
            self._running = False
            return

        was_near = False

        while not self._stop_event.is_set():
            try:
                readings = sensor_mgr.get_all_readings()
                dist = readings.get('distance_cm')

                if dist is not None:
                    d = float(dist)

                    # Someone approaching
                    if d < self.DETECT_DISTANCE and d > self.MIN_DISTANCE and not was_near:
                        was_near = True
                        now = time.time()
                        if now - self._last_greeting_time >= self.GREETING_COOLDOWN:
                            self._last_greeting_time = now
                            self._on_visitor_approach(d)

                    # Person left
                    elif d >= self.DETECT_DISTANCE and was_near:
                        was_near = False
                        if self._current_visitor:
                            _visitor_db.log_visit(self._current_visitor, "departed")
                            _web_log(f"👋 {self._current_visitor} left", "info")
                            self._current_visitor = None
                            self._awaiting_name = False

            except Exception as e:
                print(f"[VISITOR] Track error: {e}")

            time.sleep(0.8)

    def _on_visitor_approach(self, distance: float):
        """Someone approached — greet and ask for name."""
        _web_log(f"🚶 Person detected at {distance:.0f}cm", "info")
        _lcd_show("Someone's here!", f"{distance:.0f}cm away", "happy")

        # Check if owner is verified
        if _owner_profile.is_owner_verified():
            owner_name = _owner_profile.owner_name
            self._current_visitor = owner_name
            msg = f"Welcome back, {owner_name}. Main aapki seva mein hazir hoon."
            _speak(msg, True)
            _lcd_show(f"Owner: {owner_name}", "Ready Sir!", "happy")
            _web_log(f"👑 Owner detected: {owner_name}", "info")
            return

        # Unknown visitor — ask name
        self._awaiting_name = True
        msg = ("Namaste! Main JARVIS hoon. Aapka naam kya hai? "
               "Please apna naam web UI pe type karein ya bol ke batayein.")
        _speak(msg, True)
        _lcd_show("Hello Visitor!", "Name please?", "happy")
        _web_log("❓ Asking visitor for name...", "info")


# ─── Conversation Context Manager ──────────────────────────────────────────

class ConversationContextManager:
    """
    Manages multi-person conversations.
    Owner gets priority. Visitors get polite interaction.
    Tracks who is currently speaking.
    """

    def __init__(self):
        self._current_speaker: Optional[str] = None
        self._is_owner = False
        self._lock = threading.Lock()

    @property
    def current_speaker(self) -> Optional[str]:
        return self._current_speaker

    @property
    def is_owner_speaking(self) -> bool:
        return self._is_owner

    def set_speaker(self, name: str, is_owner: bool = False):
        with self._lock:
            self._current_speaker = name
            self._is_owner = is_owner

    def get_context_prefix(self) -> str:
        """Returns context to prepend to LLM prompts."""
        if self._is_owner:
            return f"[Speaking: Owner ({self._current_speaker})] "
        elif self._current_speaker:
            visitor = _visitor_db.get_visitor(self._current_speaker)
            visits = visitor.get("visit_count", 1) if visitor else 1
            return f"[Speaking: Visitor '{self._current_speaker}' (visit #{visits})] "
        return ""

    def process_input(self, text: str) -> str:
        """
        Process input with multi-person awareness.
        Check if owner is verifying, or if visitor is giving name.
        Returns modified text to pass to JARVIS core, or empty string if handled.
        """
        text_lower = text.strip().lower()

        # Check if this is owner verification attempt
        if _owner_profile.is_enrolled and not _owner_profile.is_owner_verified():
            if _owner_profile.verify(text):
                owner_name = _owner_profile.owner_name
                self.set_speaker(owner_name, is_owner=True)
                _speak(f"Welcome, {owner_name}. Voice verified. Main aapke liye hazir hoon.", True)
                _web_log(f"🔓 Owner verified: {owner_name}", "info")
                _lcd_show(f"Owner: {owner_name}", "Verified!", "happy")
                return ""  # Handled

        # Check if visitor tracker is awaiting a name
        if _visitor_tracker.is_awaiting_name:
            # Treat input as visitor's name (filter common filler words)
            name = text.strip()
            for prefix in ['my name is ', 'mera naam ', 'i am ', 'main ', 'hi i am ',
                           'hello i am ', 'i\'m ', 'this is ']:
                if name.lower().startswith(prefix):
                    name = name[len(prefix):].strip()
                    break
            if name:
                result = _visitor_tracker.set_visitor_name(name)
                self.set_speaker(name, is_owner=False)
                return ""  # Handled
            return text  # Couldn't parse — pass through

        # Normal flow — set speaker context
        if _owner_profile.is_owner_verified():
            self.set_speaker(_owner_profile.owner_name, is_owner=True)
        elif _visitor_tracker.current_visitor:
            self.set_speaker(_visitor_tracker.current_visitor, is_owner=False)

        return text  # Pass through to JARVIS


# ─── Singleton Instances ────────────────────────────────────────────────────
_visitor_db = VisitorDB()
_owner_profile = OwnerVoiceProfile()
_visitor_tracker = VisitorTracker()
_conversation_ctx = ConversationContextManager()


# ─── LangChain Tool Functions ──────────────────────────────────────────────

@tool
def start_visitor_tracking(_: str = "") -> str:
    """Start visitor tracking using ultrasonic sensor. Greets approaching people, asks their name, and saves visitor profiles."""
    return _visitor_tracker.start()


@tool
def stop_visitor_tracking(_: str = "") -> str:
    """Stop visitor tracking."""
    return _visitor_tracker.stop()


@tool
def register_visitor(name: str) -> str:
    """Register a visitor's name manually. Use when a visitor tells their name."""
    if not name.strip():
        return "Please provide a name."
    return _visitor_tracker.set_visitor_name(name.strip())


@tool
def list_visitors(_: str = "") -> str:
    """List all known visitors with their visit counts."""
    visitors = _visitor_db.get_all_visitors()
    if not visitors:
        return "No visitors recorded yet."
    lines = ["📋 Known Visitors:"]
    for v in visitors:
        last = v.get("last_visit", "unknown")
        if "T" in str(last):
            last = str(last).split("T")[0]
        lines.append(f"  • {v['name']} — {v['visit_count']} visits, "
                     f"last: {last}, conversations: {v.get('conversations', 0)}")
    return "\n".join(lines)


@tool
def visitor_log(_: str = "") -> str:
    """Show recent visitor activity log."""
    log = _visitor_db.get_visit_log(20)
    if not log:
        return "No visitor activity yet."
    lines = ["📜 Recent Visitor Activity:"]
    for entry in reversed(log):
        ts = entry.get("timestamp", "")
        if "T" in ts:
            ts = ts.split("T")[1][:8]
        lines.append(f"  [{ts}] {entry['name']} — {entry['event']}")
    return "\n".join(lines)


@tool
def enroll_owner(info: str = "") -> str:
    """Enroll owner's voice passphrase. Format: 'passphrase | owner_name'. Example: 'jarvis main hoon naitik | Naitik'. This is a one-time setup."""
    parts = info.split('|')
    passphrase = parts[0].strip() if parts else ""
    name = parts[1].strip() if len(parts) > 1 else "Sir"
    if not passphrase:
        return ("Please provide a passphrase and optional name. "
                "Format: 'your secret phrase | Your Name'. "
                "Example: 'jarvis main hoon naitik | Naitik'")
    result = _owner_profile.enroll(passphrase, name)
    _web_log(f"👑 Owner enrolled as: {name}", "info")
    _lcd_show("Owner Enrolled", name[:16], "happy")
    return result


@tool
def verify_owner(passphrase: str = "") -> str:
    """Verify owner identity by speaking the passphrase."""
    if not _owner_profile.is_enrolled:
        return "Owner not enrolled yet. Use 'enroll owner' first."
    if not passphrase.strip():
        return "Please speak your passphrase to verify."
    if _owner_profile.verify(passphrase):
        name = _owner_profile.owner_name
        _web_log(f"🔓 Owner verified: {name}", "info")
        return f"Voice verified! Welcome, {name}."
    return "Verification failed. Passphrase didn't match."


@tool
def owner_status(_: str = "") -> str:
    """Check owner enrollment and verification status."""
    enrolled = _owner_profile.is_enrolled
    verified = _owner_profile.is_owner_verified()
    name = _owner_profile.owner_name
    return (f"Owner: {'enrolled' if enrolled else 'not enrolled'} "
            f"as '{name}', "
            f"{'✅ verified' if verified else '❌ not verified'}")


@tool
def reset_owner(_: str = "") -> str:
    """Reset owner enrollment (will need to re-enroll)."""
    return _owner_profile.reset_enrollment()


@tool
def who_is_speaking(_: str = "") -> str:
    """Check who is currently speaking/interacting with JARVIS."""
    speaker = _conversation_ctx.current_speaker
    is_owner = _conversation_ctx.is_owner_speaking
    visitor = _visitor_tracker.current_visitor
    if not speaker and not visitor:
        return "No one currently identified. Say your passphrase or register as visitor."
    parts = []
    if speaker:
        role = "Owner" if is_owner else "Visitor"
        parts.append(f"Current speaker: {speaker} ({role})")
    if visitor and visitor != speaker:
        parts.append(f"Visitor present: {visitor}")
    return " | ".join(parts)


@tool
def start_face_tracking_interactive(_: str = "") -> str:
    """Start face detection using chest webcam. Detects faces and logs presence (webcam is fixed on chest, no servo movement)."""
    ft = _get_face_tracker()
    if not ft:
        return "Face tracker not available. Check webcam connection."
    if getattr(ft, 'tracking', False):
        return "Face detection already running."
    try:
        result = ft.start_tracking()
        if result:
            _web_log("👁 Face detection ON (chest webcam)", "info")
            _lcd_show("Face Detect", "ON - Watching", "happy")
            return "Face detection started! Webcam on chest will detect faces."
        return "Failed to start face detection."
    except Exception as e:
        return f"Face detection error: {e}"


@tool
def stop_face_tracking_interactive(_: str = "") -> str:
    """Stop face tracking."""
    ft = _get_face_tracker()
    if not ft:
        return "Face tracker not available."
    try:
        ft.stop_tracking()
        _web_log("👁 Face tracking OFF", "info")
        return "Face tracking stopped."
    except Exception as e:
        return f"Error stopping face tracking: {e}"


@tool
def get_visitor_tracking_status(_: str = "") -> str:
    """Get current visitor tracking status."""
    parts = []
    # Tracker status
    if _visitor_tracker._running:
        parts.append("🟢 Visitor tracking: ACTIVE")
    else:
        parts.append("🔴 Visitor tracking: OFF")

    # Current visitor
    if _visitor_tracker.current_visitor:
        parts.append(f"Current visitor: {_visitor_tracker.current_visitor}")

    # Owner status
    if _owner_profile.is_enrolled:
        verified = "✅ verified" if _owner_profile.is_owner_verified() else "❌ not verified"
        parts.append(f"Owner ({_owner_profile.owner_name}): {verified}")
    else:
        parts.append("Owner: not enrolled")

    # Face tracking
    ft = _get_face_tracker()
    if ft and getattr(ft, 'tracking', False):
        parts.append("👁 Face tracking: ON")
    else:
        parts.append("👁 Face tracking: OFF")

    # Total visitors
    all_v = _visitor_db.get_all_visitors()
    parts.append(f"Total known visitors: {len(all_v)}")

    return "\n".join(parts)


# ─── API Data for Web UI ───────────────────────────────────────────────────

def get_visitors_data() -> dict:
    """Returns all visitor data for web UI API."""
    return {
        "visitors": _visitor_db.get_all_visitors(),
        "visit_log": _visitor_db.get_visit_log(30),
        "tracking_active": _visitor_tracker._running,
        "current_visitor": _visitor_tracker.current_visitor,
        "awaiting_name": _visitor_tracker.is_awaiting_name,
        "owner_enrolled": _owner_profile.is_enrolled,
        "owner_name": _owner_profile.owner_name if _owner_profile.is_enrolled else None,
        "owner_verified": _owner_profile.is_owner_verified(),
        "face_detection": bool(_get_face_tracker() and getattr(_get_face_tracker(), 'tracking', False)),
    }
