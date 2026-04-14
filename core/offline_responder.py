"""Lightweight rule-based responder for offline Jarvis operation."""
from __future__ import annotations

import re
import random
import time
import hashlib
import json
import os
from typing import Callable, Dict, Iterable, Optional


class OfflineResponder:
    """Fallback handler that maps keyword intents to built-in tools."""

    def __init__(self, tools: Iterable, logger: Optional[Callable[[str], None]] = None) -> None:
        self._logger = logger
        self._tool_lookup: Dict[str, Callable] = {}
        for tool in tools:
            name = getattr(tool, "name", getattr(tool, "__name__", None))
            if not name:
                continue
            func = getattr(tool, "func", None)
            if callable(func):
                self._tool_lookup[name] = func
            elif callable(tool):
                self._tool_lookup[name] = tool
        self._log("Offline responder initialised with tools: " + ", ".join(sorted(self._tool_lookup)))
        
        # Offline response cache for repeated questions (saves API credits)
        self._cache_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "response_cache.json")
        self._response_cache: Dict[str, dict] = {}
        self._load_cache()

    # ------------------------------------------------------------------
    def _log(self, message: str) -> None:
        if self._logger:
            self._logger(message)

    def _call_tool(self, name: str, *args, **kwargs) -> Optional[str]:
        func = self._tool_lookup.get(name)
        if not func:
            return None
        try:
            return func(*args, **kwargs)
        except Exception as exc:  # pragma: no cover - hardware dependent
            return f"Error executing '{name}': {exc}"

    def _extract_greet_target(self, text: str) -> str:
        """Extract a person's name from greet/welcome commands."""
        norm = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
        norm = re.sub(r"\bisr\b", "sir", norm)
        norm = re.sub(r"\s+", " ", norm).strip()

        patterns = [
            r"([a-z][a-z0-9\s]{0,30})\s+(?:sir\s+)?ko\s+(?:greet|welcome|swagat|namaste|namaskar)",
            r"(?:greet|welcome|swagat)\s+(?:to\s+)?([a-z][a-z0-9\s]{0,30})",
        ]
        for pat in patterns:
            m = re.search(pat, norm)
            if not m:
                continue
            target = re.sub(r"\s+", " ", m.group(1)).strip()
            if not target:
                continue
            # Drop common filler words that can leak from STT transcripts.
            target = re.sub(r"\b(please|plz|jarvis|hey|ok)\b", "", target).strip()
            if target:
                return target.title()
        return "Sir"

    def _extract_birthday_target(self, text: str) -> str:
        """Extract a person's name for birthday wishes."""
        norm = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
        norm = re.sub(r"\bisr\b", "sir", norm)
        norm = re.sub(r"\s+", " ", norm).strip()

        patterns = [
            r"happy birthday\s+(?:to\s+)?([a-z][a-z0-9\s]{0,20}?)\s*(?:ko|wish|bolo|(?:karo|kro)\b)",
            r"([a-z][a-z0-9\s]{0,20}?)\s+ko\s+(?:happy birthday|birthday wish)",
            r"birthday wish\s+(?:to\s+)?([a-z][a-z0-9\s]{0,20})(?:\s+ko)?",
        ]
        for pat in patterns:
            m = re.search(pat, norm)
            if not m:
                continue
            target = re.sub(r"\b(please|plz|jarvis|hey|ok|karo|kro|ko|wish|bolo|to)\b", "", m.group(1)).strip()
            target = re.sub(r"\s+", " ", target)
            if target:
                return target.title()
        return "Sir"

    def _salute_with_components(self) -> str:
        """Execute salute gesture with optional display component support."""
        gesture_result = self._call_tool("perform_gesture", "salute")
        self._call_tool("show_face", "happy")
        self._call_tool("display_text", "Salute Sir")

        if gesture_result and "error executing" in gesture_result.lower():
            return gesture_result
        return "Salute complete, Sir."

    # ------------------------------------------------------------------
    # Offline response cache
    # ------------------------------------------------------------------
    def _load_cache(self):
        try:
            if os.path.exists(self._cache_file):
                with open(self._cache_file, 'r') as f:
                    self._response_cache = json.load(f)
        except Exception:
            self._response_cache = {}

    def _save_cache(self):
        try:
            os.makedirs(os.path.dirname(self._cache_file), exist_ok=True)
            with open(self._cache_file, 'w') as f:
                json.dump(self._response_cache, f)
        except Exception:
            pass

    def cache_response(self, user_input: str, response: str):
        """Cache an LLM response for future offline use."""
        key = hashlib.md5(user_input.lower().strip().encode()).hexdigest()
        self._response_cache[key] = {
            "input": user_input.strip(),
            "response": response,
            "cached_at": time.time()
        }
        # Keep cache under 200 entries
        if len(self._response_cache) > 200:
            oldest = sorted(self._response_cache.items(), key=lambda x: x[1].get("cached_at", 0))
            for k, _ in oldest[:50]:
                del self._response_cache[k]
        self._save_cache()

    def get_cached_response(self, user_input: str) -> Optional[str]:
        """Get a cached response if available."""
        key = hashlib.md5(user_input.lower().strip().encode()).hexdigest()
        entry = self._response_cache.get(key)
        if entry:
            return entry.get("response")

    # ------------------------------------------------------------------
    def respond(self, user_input: str, reason: Optional[str] = None) -> Dict[str, object]:
        """Generate an offline response for a natural-language command."""
        # Interactive mode toggle
        if hasattr(self, "set_interactive_mode"):
            text_lower = user_input.lower().strip()
            if text_lower in ["jarvis interactive mode on", "interactive mode on", "enable interactive mode"]:
                self.set_interactive_mode(True)
                return {
                    "text": "Interactive mode ON: All sensors and functions are now active!",
                    "provider": "Offline",
                    "fallback_used": True,
                    "raw": {"mode": "offline", "interactive_mode": True},
                }
            elif text_lower in ["jarvis interactive mode off", "interactive mode off", "disable interactive mode"]:
                self.set_interactive_mode(False)
                return {
                    "text": "Interactive mode OFF: Normal operation.",
                    "provider": "Offline",
                    "fallback_used": True,
                    "raw": {"mode": "offline", "interactive_mode": False},
                }

        text = user_input.lower().strip()
        text = text.replace("agge", "aage")
        text = text.replace("pichhe", "peeche")
        text = text.replace("piche", "peeche")
        text = text.replace("aoo", "aao")
        # Strip "jarvis" prefix in all forms
        for prefix in ('jarvis ', 'jarvis, ', 'जार्विस ', 'hey jarvis ', 'ok jarvis '):
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
                break
        
        # Devanagari keyword injection — append transliterated versions so regex/keyword matching works
        _devanagari_map = {
            'सैल्यूट': 'salute', 'सेल्यूट': 'salute', 'सलूट': 'salute',
            'नमस्ते': 'namaste', 'नमस्कार': 'namaskar',
            'आगे': 'aage', 'पीछे': 'peeche', 'रुको': 'ruko', 'रुक': 'ruk',
            'बाएं': 'baaye', 'दाएं': 'daaye', 'घूमो': 'ghumo', 'चक्कर': 'chakkar',
            'डांस': 'dance', 'नाचो': 'dance', 'तापमान': 'temperature',
            'दूरी': 'distance', 'सेंसर': 'sensor', 'गाना': 'gaana',
            'म्यूजिक': 'music', 'फॉलो': 'follow',
        }
        for hindi, eng in _devanagari_map.items():
            if hindi in text:
                text = text + ' ' + eng
        
        response_text: Optional[str] = None

        # ---- Autonomous / Bodyguard / Avoidance mode ----
        if any(p in text for p in ("bodyguard mode", "bodyguard on", "bodyguard start",
                                    "security mode", "guard mode", "protection mode",
                                    "suraksha mode", "rakshaak mode")):
            result = self._call_tool("start_avoidance_drive")
            # Also try to get sensor fusion risk status
            sf = self._call_tool("get_risk_assessment")
            response_text = (result or "Bodyguard mode initiated.") + " Sensor fusion monitoring active."

        elif any(p in text for p in ("bodyguard off", "bodyguard stop", "stop guard",
                                      "security mode off", "guard stop")):
            response_text = self._call_tool("stop_avoidance_drive") or "Bodyguard mode deactivated."

        elif any(p in text for p in ("avoidance start", "avoidance on", "start avoidance",
                                      "obstacle avoidance on", "autonomous drive",
                                      "khud chalna shuru", "khud chalo")):
            response_text = self._call_tool("start_avoidance_drive") or "Avoidance drive started."

        elif any(p in text for p in ("avoidance stop", "avoidance off", "stop avoidance",
                                      "obstacle avoidance off")):
            response_text = self._call_tool("stop_avoidance_drive") or "Avoidance drive stopped."

        elif any(p in text for p in ("avoidance status", "avoidance check")):
            response_text = self._call_tool("get_avoidance_status") or "Avoidance driver idle."

        elif any(p in text for p in ("risk status", "risk check", "risk summary",
                                      "khatara batao", "risk batao", "threat check",
                                      "sensor fusion status", "fusion status")):
            response_text = self._call_tool("get_risk_assessment") or "No active risks detected."

        elif any(p in text for p in ("expo demo", "demo mode", "demo start", "start demo",
                                      "demo shuru kro", "demo shuru karo", "showcase",
                                      "full demo", "jarvis demo")):
            response_text = self._call_tool("start_expo_demo") or "Expo demo mode started!"

        elif any(p in text for p in (
            "start companion mode", "smart auto on", "smart mode on", "automation mode on",
            "auto pilot on", "autonomous mode on", "guardian mode on", "smart patrol on"
        )):
            response_text = self._call_tool("start_companion_mode") or "Smart Companion mode started, Sir."

        elif any(p in text for p in (
            "stop companion mode", "smart auto off", "smart mode off", "automation mode off",
            "auto pilot off", "autonomous mode off", "guardian mode off", "smart patrol off"
        )):
            response_text = self._call_tool("stop_companion_mode") or "Smart Companion mode stopped, Sir."

        elif any(p in text for p in (
            "companion status", "smart auto status", "smart mode status", "automation status", "guardian status"
            , "smart auto check", "smart auto batao", "smart report"
        )):
            response_text = self._call_tool("get_companion_mode_status") or "Companion mode status unavailable, Sir."

        elif any(p in text for p in (
            "escort mode on", "escort on", "saath chalo mode on", "mere saath raho", "escort karo"
        )):
            companion_text = self._call_tool("start_companion_mode") or "Smart Companion mode started, Sir."
            follow_text = self._call_tool("start_reactive_follow_mode") or "Following you, Sir."
            response_text = f"Escort mode activated, Sir. {follow_text}" if follow_text else companion_text

        elif any(p in text for p in (
            "escort mode off", "escort off", "saath chalo mode off", "ruk jao mere saath", "escort band"
        )):
            self._call_tool("stop_reactive_follow_mode")
            response_text = self._call_tool("stop_companion_mode") or "Escort mode stopped, Sir."

        elif any(p in text for p in (
            "escort status", "escort mode status", "escort report"
        )):
            companion_status = self._call_tool("get_companion_mode_status") or "Smart Companion status unavailable."
            follow_status = self._call_tool("get_reactive_follow_status") or "Reactive Follow status unavailable."
            response_text = f"{companion_status} {follow_status}".strip()

        elif any(p in text for p in (
            "reactive follow on", "reactive follow mode on", "sensor follow on", "follow mode on"
        )):
            response_text = self._call_tool("start_reactive_follow_mode") or "Reactive Follow mode started."

        elif any(p in text for p in (
            "reactive follow off", "reactive follow mode off", "sensor follow off", "follow mode off"
        )):
            response_text = self._call_tool("stop_reactive_follow_mode") or "Reactive Follow mode stopped."

        elif any(p in text for p in (
            "reactive follow status", "sensor follow status", "follow mode status"
            , "follow status", "following status", "follow report"
        )):
            response_text = self._call_tool("get_reactive_follow_status") or "Reactive Follow status unavailable."

        elif any(p in text for p in (
            "type mode on", "text mode on", "silent mode on", "mute reply", "dont speak", "don't speak"
        )):
            response_text = self._call_tool("set_reply_voice_mode", "type") or "Type mode enabled, Sir."

        elif any(p in text for p in (
            "voice mode on", "speak mode on", "audio mode on", "unmute reply", "speak replies"
        )):
            response_text = self._call_tool("set_reply_voice_mode", "voice") or "Voice mode enabled, Sir."

        elif any(p in text for p in (
            "reply mode status", "voice mode status", "type mode status", "response mode"
        )):
            response_text = self._call_tool("get_reply_voice_mode") or "Reply mode status unavailable, Sir."

        elif any(p in text for p in ("stop demo", "demo stop", "demo band kro")):
            response_text = self._call_tool("stop_expo_demo") or "Demo stopped."

        # ---- Environment & sensors ----
        elif any(keyword in text for keyword in ("temperature", "humidity", "weather", "temp",
                                                   "garmi", "thand", "tapman", "nami", "kitna garmi",
                                                   "temp check", "temp batao", "temperature batao",
                                                   "kitna temperature", "humidity batao")):
            response_text = self._call_tool("get_environment_readings")
        elif any(keyword in text for keyword in ("alcohol", "alchol", "mq3", "mq-3", "ethanol",
                                                   "drinking", "drink detection", "sharab",
                                                   "peena", "nasha", "alcohol detect",
                                                   "alcohol check kro", "alcohol batao")):
            response_text = self._call_tool("check_alcohol")
        elif any(p in text for p in ("distance", "ultrasonic", "how far", "obstacle",
                                      "kitni door", "door kitna", "distance check",
                                      "distance batao", "kitna farak", "paas hai kya")):
            response_text = self._call_tool("check_distance")
        elif any(p in text for p in ("motion", "movement", "pir", "koi aaya",
                                      "koi hai", "koi movement", "motion detect",
                                      "koi aa rha", "intruder", "darwaja")):
            response_text = self._call_tool("check_pir_motion")
        elif any(p in text for p in ("all sensor", "sensor reading", "sensor status",
                                      "check sensors", "sabhi sensor", "sensor check kro",
                                      "sensor check karo", "sensor report", "full sensor",
                                      "sensor check", "check all", "sensor data")):
            response_text = self._call_tool("get_all_sensor_readings")
        elif "scan" in text and "last" not in text:
            response_text = self._call_tool("scan_environment")
        elif "last scan" in text:
            response_text = self._call_tool("get_last_scan")

        # ---- Distance-based movement (e.g. "20cm aage jao", "50cm piche aao") ----
        elif re.search(r'\d+\s*(?:cm|meter|metre|m|feet)\b', text):
            dist_result = self._try_distance_move(text)
            if dist_result:
                response_text = dist_result

        # ---- Rotation commands (e.g. "90 degree left", "peeche ghumo", "room ghoom") ----
        elif re.search(r'\d+\s*(?:degree|deg|°)\b', text) or any(p in text for p in ("ghumo", "rotate", "spin", "chakkar")):
            rot_result = self._try_rotation(text)
            if rot_result:
                response_text = rot_result

        # ---- Web UI combo/visitor shortcuts ----
        elif text.startswith("perform combo "):
            combo_name = text.replace("perform combo ", "", 1).strip()
            if combo_name:
                response_text = self._call_tool("perform_combo", combo_name) or f"Combo '{combo_name}' executed."
            else:
                response_text = "Please provide combo name, Sir."
        elif any(p in text for p in ("greet visitor", "visitor greet", "welcome visitor")):
            self._call_tool("perform_combo", "namaste")
            response_text = "Hello! Welcome."
        elif any(p in text for p in ("showcase sensors", "sensor showcase")):
            response_text = self._call_tool("showcase_sensors") or "Sensor showcase started."

        # ---- Room explore / patrol ----
        elif any(p in text for p in ("room explore", "room ghoom", "room dekh",
                                      "patrol", "pure room", "room m ghoom", "explore room",
                                      "charo taraf", "idhar udhar ghoom", "room scan karo",
                                      "explore karo", "patrol karo", "patrol kro")):
            response_text = self._call_tool("explore_room") or "Room explore started — scanning surroundings!"

        # ---- Follow me / stop follow ----
        elif any(p in text for p in ("follow me", "mere saath chalo", "follow karo", "follow kro",
                                      "mere peeche aao", "saath chalo", "come with me",
                                      "follow start", "chalo mere saath")):
            response_text = (
                self._call_tool("start_reactive_follow_mode")
                or self._call_tool("follow_me")
                or "Follow mode started!"
            )
        elif any(p in text for p in ("stop follow", "follow stop", "follow band", "mat aao",
                                      "follow ruko", "ruk jao follow", "stop following")):
            response_text = (
                self._call_tool("stop_reactive_follow_mode")
                or self._call_tool("stop_following")
                or "Follow mode stopped."
            )

        # ---- Music / sound playback ----
        elif any(p in text for p in ("play music", "music chala", "gaana chala", "gaana baja",
                                      "song play", "music play", "gana sun", "music sun",
                                      "play song", "music on", "sangeet", "music baja",
                                      "gaana laga", "gana laga")):
            response_text = self._play_music(text)

        # ---- Self-description (how JARVIS works) ----
        elif any(p in text for p in ("how do you work", "kaise kaam", "kaise karta", "how you work",
                                      "tum kaise kaam", "kaise bana", "how were you made",
                                      "how are you made", "explain yourself", "about yourself",
                                      "apne baare mein batao", "khud ke baare", "how it works",
                                      "kya sensors hai", "kya modules", "technical detail",
                                      "hardware kya", "sensors kaun", "components kya")):
            response_text = self._self_description()
        
        # Motor movement commands (English + Hindi/Hinglish)
        elif any(p in text for p in ("move forward", "aage chalo", "aage bado", "aage jao",
                                      "agge jao", "aage aao", "agge aao",
                                      "seedha chalo", "seedha jao", "forward chalo",
                                      "go forward", "forward move")) or (
                "forward" in text and len(text.split()) <= 4
                and "avoid" not in text and "life" not in text
                and "career" not in text and "email" not in text):
            response_text = self._call_tool("move_forward")
        elif any(p in text for p in ("move backward", "peeche chalo", "peeche jao", "peeche aao",
                                      "pichhe jao", "pichhe aao", "peeche aoo",
                                      "ulta chalo", "backward chalo", "back chalo",
                                      "go backward", "go back")) or (
                "backward" in text and len(text.split()) <= 4 and "avoid" not in text):
            response_text = self._call_tool("move_backward")
        elif any(p in text for p in ("turn left", "left mud", "baaye mudo", "baaye jao",
                                      "left turn kro", "left ghum", "baayein mudo")):
            response_text = self._call_tool("turn_left")
        elif any(p in text for p in ("turn right", "right mud", "daaye mudo", "daaye jao",
                                      "right turn kro", "right ghum", "daahine mudo")):
            response_text = self._call_tool("turn_right")
        elif any(p in text for p in ("stop moving", "ruk jao", "ruk", "ruko", "stop kro",
                                      "stop karo", "band kro", "rukao", "motor stop",
                                      "chalna band", "movement stop")) or text == "stop":
            response_text = self._call_tool("stop_moving")
        
        # Display commands
        elif "display" in text:
            display_payload = None
            match = re.search(r"(?:say|display|show)\s+(.+?)\s+(?:on|to|onto)\s+display", user_input, re.IGNORECASE)
            if match:
                display_payload = match.group(1).strip().strip('"\'')
            elif "display" in text:
                # Fallback: remove leading verbs like "display" or "show"
                stripped = re.sub(r"^(?:say|display|show)\s+", "", user_input, flags=re.IGNORECASE)
                display_payload = stripped.strip()
            if display_payload:
                response_text = self._call_tool("display_text", display_payload)
            else:
                response_text = "Display command detected but no message found to show."
        
        # Time & date
        elif any(p in text for p in ("time", "what time", "clock", "samay", "kitna baj",
                                      "time batao", "abhi kya time", "time kya hai")):
            response_text = self._call_tool("get_current_system_time")
        elif any(p in text for p in ("date", "today", "what day", "aaj", "tarikh",
                                      "aaj ka din", "tarikh batao", "date batao")):
            response_text = self._call_tool("get_current_system_time")

        # Birthday wishes with better wording + components
        elif any(p in text for p in ("happy birthday", "birthday wish", "birthday wish karo", "birthday wish kro")):
            target = self._extract_birthday_target(text)
            combo_result = self._call_tool("perform_combo", "celebrate")
            if not combo_result:
                self._call_tool("perform_gesture", "celebrate")
            self._call_tool("display_text", f"Happy Birthday {target}"[:16])
            if target.lower() == "sir":
                response_text = "Aapko janmdin ki hardik shubhkamnayein. Aapka din khushiyon se bhara rahe."
            else:
                response_text = f"{target}, aapko janmdin ki hardik shubhkamnayein. Aapka din khushiyon se bhara rahe."
        
        # Greetings & basic conversation (English + Hindi/Hinglish)
        elif (
            any(text.startswith(g) for g in ("hello", "hi", "hey", "greetings",
                                             "namaste", "namaskar", "jai hind",
                                             "salam", "adaab", "hola"))
            and not any(p in text for p in (
                "kro", "karo", "kar", "greet", "welcome", "swagat",
                "salute", "wave", "dance", "uthao", "raise"
            ))
        ):
            response_text = "Hello! How may I assist you today?"
        elif "good morning" in text or "subah" in text:
            response_text = "Good morning, Sir! JARVIS ready to serve."
        elif "good night" in text or "goodnight" in text or "raat ko" in text:
            response_text = "Good night! Sleep well, Sir."
        elif any(p in text for p in ("how are you", "how r u", "kaisa hai", "theek ho",
                                      "kaise ho", "kya haal", "kya chal rha",
                                      "sab theek", "all good")):
            response_text = "All systems optimal! I'm functioning at 100%, Sir. How can I help?"
        elif any(p in text for p in ("thank you", "thanks", "shukriya", "dhanyawad",
                                      "thank karo", "thanks jarvis", "bahut acha")):
            response_text = "You're welcome, Sir! Always at your service."
        elif any(p in text for p in ("your name", "what are you", "kaun ho tum",
                                      "tera naam", "aap kaun", "jarvis kaun hai",
                                      "introduce yourself", "apna parichay do")):
            response_text = ("I am JARVIS — Just A Rather Very Intelligent System. "
                             "Your personal AI assistant and robot companion, Sir.")
        elif any(p in text for p in ("what can you do", "kya kar sakte", "capabilities",
                                      "help me", "madad karo", "help kro",
                                      "commands kya", "kya kya kar sakta")):
            response_text = ("I can: monitor sensors (temperature, alcohol, distance, motion), "
                             "control motors, perform gestures, run bodyguard mode with obstacle avoidance, "
                             "scan the environment, and display messages. Just ask me!")

        # Hindi greeting commands
        elif any(p in text for p in ("greet kro", "greet karo", "welcome kro",
                                      "swagat kro", "swagat karo", "welcome karo",
                                      "ko greet", "ko welcome", "ko swagat")):
            target = self._extract_greet_target(text)
            tool_result = self._call_tool("greet_user", target)
            if tool_result and "error executing" in tool_result.lower():
                response_text = tool_result
            elif target.lower() == "sir":
                response_text = "Namaste Sir, greeting complete."
            else:
                response_text = f"{target} ko greet kar diya, Sir."
        elif any(p in text for p in ("namaste kro", "namaste karo", "namaskar kro",
                                      "नमस्ते", "नमस्कार")):
            target = self._extract_greet_target(text)
            tool_result = self._call_tool("greet_user", target)
            if tool_result and "error executing" in tool_result.lower():
                response_text = tool_result
            elif target.lower() == "sir":
                response_text = "Namaste Sir."
            else:
                response_text = f"Namaste {target}, greeting complete."
        elif any(p in text for p in ("salute kro", "salute karo", "salute kar",
                                      "सैल्यूट", "सेल्यूट", "सलूट")):
            response_text = self._salute_with_components()
        
        # Hindi gesture commands
        elif any(p in text for p in ("wave kro", "wave karo", "hath hilao", "haath hilao",
                                      "haath hila", "hath hila", "wave karo apna haath")):
            response_text = self._call_tool("perform_gesture", "wave_right")
        elif any(p in text for p in ("hath uthao", "haath uthao", "hath utha", "haath utha",
                                      "hand raise", "handup", "hand up", "haathutha", "hathutha",
                                      "haath utha kro", "hath utha kro", "haath upar kro",
                                      "haath upar", "hath upar", "raise your hand",
                                      "haath kholo", "haath upar uthao")):
            response_text = self._call_tool("perform_gesture", "raise_both_hands")

        elif any(p in text for p in ("stunt kro", "stunt karo", "stunt kar", "stunt dikhao",
                                      "jarvis stunt", "kuch stunt karo", "show stunt")):
            response_text = self._call_tool("perform_combo", "stunt") or "Stunt mode activated, Sir."
        
        # Additional gesture commands (Hindi/English)
        elif any(p in text for p in ("dance kro", "dance karo", "naach", "nachke dikha",
                                      "dance kar", "nacho", "dance", "डांस", "नाचो")):
            response_text = self._call_tool("perform_combo", "dance") or self._call_tool("perform_gesture", "dance_sync")
            if response_text:
                response_text = "Naachte hain Sir! " + response_text
        elif any(p in text for p in ("celebrate kro", "celebrate karo", "khushi mana",
                                      "celebrate", "party karo", "jeet ka jashn")):
            response_text = self._call_tool("perform_gesture", "celebrate")
            if response_text:
                response_text = "Celebration time! " + response_text
        elif any(p in text for p in ("alert kro", "alert gesture", "alert ho jao",
                                      "savdhan", "attention", "alert mode")):
            response_text = self._call_tool("perform_gesture", "alert")
        elif any(p in text for p in ("bow kro", "bow karo", "jhuk", "jhuko",
                                      "bow", "bow down", "sir jhukao")):
            response_text = self._call_tool("perform_gesture", "bow_deep")
        elif any(p in text for p in ("excited", "excited ho jao", "josh dikha",
                                      "excitement", "excited kro")):
            response_text = self._call_tool("perform_gesture", "excited")
        elif any(p in text for p in ("agree kro", "haan bol", "agree", "agree gesture")):
            response_text = self._call_tool("perform_gesture", "agree")
        elif any(p in text for p in ("disagree", "nahi bol", "disagree kro", "mana karo")):
            response_text = self._call_tool("perform_gesture", "disagree")

        # System information
        elif any(p in text for p in ("battery", "power", "charge", "battery kitna",
                                      "kitna charge", "battery level")):
            response_text = self._call_tool("get_battery_status")
        elif any(p in text for p in ("network", "wifi", "internet", "connection",
                                      "connected", "online hai kya")):
            response_text = self._call_tool("get_network_status")
        elif any(p in text for p in ("system info", "system status", "cpu", "memory",
                                      "ram", "processor", "system check")):
            response_text = self._call_tool("get_system_info")
        
        # Robot neck control
        elif any(p in text for p in ("look left", "dekho left", "baayein dekho",
                                      "neck left", "sar baayein")):
            response_text = self._call_tool("execute_robot_command", "NECK_LEFT")
        elif any(p in text for p in ("look right", "dekho right", "daayein dekho",
                                      "neck right", "sar daayein")):
            response_text = self._call_tool("execute_robot_command", "NECK_RIGHT")
        elif any(p in text for p in ("look up", "upar dekho", "upward", "sar upar")):
            response_text = self._call_tool("execute_robot_command", "NECK_CENTER")
        elif any(p in text for p in ("look down", "neeche dekho", "downward", "sar neeche")):
            response_text = self._call_tool("execute_robot_command", "NECK_CENTER")
        elif any(p in text for p in ("look forward", "seedha dekho", "saamne dekho",
                                      "center", "neutral", "reset position", "reset kro",
                                      "normal position", "position reset")):
            response_text = self._call_tool("execute_robot_command", "NECK_CENTER")

        # Neck rotate commands (English + Hindi + common typo variants)
        elif any(p in text for p in (
            "neck rotate", "neck rortate", "neck rotete", "rotate neck", "rotate the neck",
            "neck ghuma", "gardan ghuma", "sar ghumao", "neck turn", "gardan turn"
        )):
            if any(p in text for p in ("right", "daaye", "right side", "daahine")):
                response_text = self._call_tool("execute_robot_command", "NECK_RIGHT")
                if response_text:
                    response_text = f"Neck right side move kar raha hoon Sir. {response_text}"
            elif any(p in text for p in ("left", "baaye", "left side", "baayen")):
                response_text = self._call_tool("execute_robot_command", "NECK_LEFT")
                if response_text:
                    response_text = f"Neck left side move kar raha hoon Sir. {response_text}"
            else:
                response_text = self._call_tool("execute_robot_command", "NECK_CENTER")
                if response_text:
                    response_text = f"Neck center pe set kar diya Sir. {response_text}"
        elif any(p in text for p in ("left hand up", "left arm up", "baaya hath uthao", "baaya haath uthao")):
            response_text = self._call_tool("execute_robot_command", "ARM_LEFT_UP")
        elif any(p in text for p in ("left hand down", "left arm down", "baaya hath neeche", "baaya haath neeche")):
            response_text = self._call_tool("execute_robot_command", "ARM_LEFT_DOWN")
        elif any(p in text for p in ("right hand up", "right arm up", "daaya hath uthao", "daaya haath uthao")):
            response_text = self._call_tool("execute_robot_command", "ARM_RIGHT_UP")
        elif any(p in text for p in ("right hand down", "right arm down", "daaya hath neeche", "daaya haath neeche")):
            response_text = self._call_tool("execute_robot_command", "ARM_RIGHT_DOWN")
        elif any(p in text for p in ("both hands up", "both arms up", "dono hath uthao", "dono haath uthao")):
            response_text = self._call_tool("execute_robot_command", "BOTH_HANDS_UP")
        elif any(p in text for p in ("both hands down", "dono hath neeche", "dono haath neeche", "reset posture")):
            response_text = self._call_tool("execute_robot_command", "RESET_POSTURE")
        
        # Gesture commands (English)
        elif "namaste" in text or "namaskar" in text:
            response_text = self._call_tool("perform_gesture", "namaste")
            if response_text:
                response_text = "Namaste! " + response_text
        elif ("raise" in text or "up" in text) and ("hand" in text or "hands" in text):
            response_text = self._call_tool("perform_gesture", "raise_both_hands")
        elif "wave" in text:
            if "left" in text:
                response_text = self._call_tool("perform_gesture", "wave_left")
            else:
                response_text = self._call_tool("perform_gesture", "wave_right")
        elif "salute" in text:
            response_text = self._salute_with_components()
        elif "nod" in text or ("agree" in text and "gesture" in text):
            response_text = self._call_tool("perform_gesture", "nod")
        elif "shake head" in text or ("disagree" in text and "gesture" in text):
            response_text = self._call_tool("perform_gesture", "shake_head")
        elif "think" in text or "soch" in text or "thinking" in text:
            response_text = self._call_tool("perform_gesture", "think")
        
        # Motion detection with action
        elif ("check" in text or "detect" in text or "monitor" in text) and ("motion" in text or "movement" in text):
            # Check for motion first
            motion_result = self._call_tool("check_pir_motion", "")
            if motion_result and ("detected" in motion_result.lower() or "yes" in motion_result.lower()):
                # Motion detected! Check if user wants a gesture
                if "raise hand" in text or "raise your hand" in text:
                    gesture_result = self._call_tool("perform_gesture", "raise_hand")
                    response_text = f"{motion_result}. Raising hand as requested. {gesture_result}"
                elif "wave" in text:
                    gesture_result = self._call_tool("perform_gesture", "wave_right")
                    response_text = f"{motion_result}. Waving as requested. {gesture_result}"
                elif "namaste" in text:
                    gesture_result = self._call_tool("perform_gesture", "namaste")
                    response_text = f"{motion_result}. Performing Namaste. {gesture_result}"
                else:
                    response_text = motion_result
            else:
                response_text = motion_result if motion_result else "No motion detected."
        
        # Greeting with introduction
        elif ("introduce" in text or "meet" in text or "say" in text) and ("namaste" in text or "hi" in text or "hello" in text):
            # Someone wants to be greeted
            if "sir" in text or "naitik" in text:
                gesture_result = self._call_tool("perform_gesture", "namaste")
                response_text = f"Namaste, Sir! It's an honor. {gesture_result}"
            else:
                gesture_result = self._call_tool("perform_gesture", "greeting_wave")
                response_text = f"Hello! Nice to meet you. {gesture_result}"
        
        # Math operations
        elif "what is" in text or "calculate" in text or "compute" in text:
            # Simple math extraction
            math_match = re.search(r'(\d+)\s*([+\-*/])\s*(\d+)', text)
            if math_match:
                a, op, b = int(math_match.group(1)), math_match.group(2), int(math_match.group(3))
                result = {'+': a+b, '-': a-b, '*': a*b, '/': a/b if b != 0 else "undefined"}
                response_text = f"{a} {op} {b} = {result.get(op, 'error')}"

        if not response_text:
            # Smart conversational fallback — sound like JARVIS, not an error page
            smart_fallbacks = [
                f"At your service, Sir. I can run sensor checks, drive the motors, perform gestures, "
                f"or activate bodyguard mode. What would you like me to do?",
                f"I'm here and ready, Sir. Try asking me to check the temperature, scan for obstacles, "
                f"or perform a gesture like namaste.",
                f"All systems are standing by. I can monitor the environment, control movement, "
                f"or run a full sensor sweep. Just say the word, Sir.",
                f"JARVIS online and fully operational. Would you like a sensor report, "
                f"or shall I demonstrate my capabilities?",
                f"Ready for action, Sir. I can check distance, temperature, motion, gas levels, "
                f"control the motors, or show off some gestures.",
            ]
            response_text = random.choice(smart_fallbacks)

        # Generic action-response fusion: for action-style commands, also update
        # actuator/display components so interaction feels embodied, not chat-only.
        action_keywords = (
            "move", "forward", "backward", "left", "right", "stop", "turn",
            "gesture", "salute", "wave", "namaste", "dance", "celebrate",
            "sensor", "scan", "distance", "temperature", "humidity", "alcohol",
            "follow", "bodyguard", "avoidance", "neck", "servo", "rotate",
            "companion mode", "smart auto", "explore",
        )
        is_action = any(k in text for k in action_keywords)
        if is_action and response_text and "error executing" not in response_text.lower():
            self._call_tool("show_face", "happy")
            preview = response_text.split(".")[0].strip()[:16] or "Command Done"
            self._call_tool("display_text", preview)

        # Don't show "no internet" or "reason" messages - work silently
        # if reason and "fallback" not in reason.lower():
        #     response_text = f"{reason}\n{response_text}"

        return {
            "text": response_text,
            "provider": "Offline",
            "fallback_used": True,
            "raw": {"mode": "offline"},
        }

    # ------------------------------------------------------------------
    # Helper methods for complex commands
    # ------------------------------------------------------------------

    def _get_neck_targets(self) -> Dict[str, int]:
        """Neck center/left/right mapping from env for quick remapping without code edits."""
        def _read_int(key: str, default: int) -> int:
            try:
                value = int(os.getenv(key, str(default)))
            except Exception:
                value = default
            return max(0, min(180, value))

        return {
            "center": _read_int("SERVO_CENTER_NECK", 100),
            "left": _read_int("SERVO_LEFT_NECK", 140),
            "right": _read_int("SERVO_RIGHT_NECK", 30),
        }

    def _try_distance_move(self, text: str) -> Optional[str]:
        """Parse distance-based movement: '20cm aage', '50cm peeche', '1 meter forward'."""
        # Match patterns like "20cm aage", "50 cm forward", "1 meter peeche"
        m = re.search(r'(\d+(?:\.\d+)?)\s*(?:cm|centimeter|सेमी)\s*(?:aage|forward|seedha|आगे)', text)
        if m:
            return self._call_tool("move_distance", f"forward,{m.group(1)}")
        m = re.search(r'(\d+(?:\.\d+)?)\s*(?:cm|centimeter|सेमी)\s*(?:peeche|piche|backward|back|पीछे)', text)
        if m:
            return self._call_tool("move_distance", f"backward,{m.group(1)}")
        # Match "aage 20cm" pattern
        m = re.search(r'(?:aage|forward|seedha|आगे)\s*(\d+(?:\.\d+)?)\s*(?:cm|centimeter|सेमी)?', text)
        if m:
            return self._call_tool("move_distance", f"forward,{m.group(1)}")
        m = re.search(r'(?:peeche|piche|backward|back|पीछे)\s*(\d+(?:\.\d+)?)\s*(?:cm|centimeter|सेमी)?', text)
        if m:
            return self._call_tool("move_distance", f"backward,{m.group(1)}")
        # Match meter patterns
        m = re.search(r'(\d+(?:\.\d+)?)\s*(?:meter|metre|m|मीटर)\s*(?:aage|forward|seedha|आगे)', text)
        if m:
            cm = float(m.group(1)) * 100
            return self._call_tool("move_distance", f"forward,{cm}")
        m = re.search(r'(\d+(?:\.\d+)?)\s*(?:meter|metre|m|मीटर)\s*(?:peeche|piche|backward|पीछे)', text)
        if m:
            cm = float(m.group(1)) * 100
            return self._call_tool("move_distance", f"backward,{cm}")
        return None

    def _try_rotation(self, text: str) -> Optional[str]:
        """Parse rotation: '90 degree left', 'peeche ghumo', 'room ghoom'."""
        # Degree-based rotation
        m = re.search(r'(\d+)\s*(?:degree|deg|°|digree)\s*(?:left|baaye|बाएं)', text)
        if m:
            return self._call_tool("rotate_robot", f"left,{m.group(1)}")
        m = re.search(r'(\d+)\s*(?:degree|deg|°|digree)\s*(?:right|daaye|दाएं)', text)
        if m:
            return self._call_tool("rotate_robot", f"right,{m.group(1)}")
        # Generic rotation
        m = re.search(r'(?:left|baaye|बाएं)\s*(\d+)\s*(?:degree|deg|°)?', text)
        if m:
            return self._call_tool("rotate_robot", f"left,{m.group(1)}")
        m = re.search(r'(?:right|daaye|दाएं)\s*(\d+)\s*(?:degree|deg|°)?', text)
        if m:
            return self._call_tool("rotate_robot", f"right,{m.group(1)}")
        # "peeche ghumo" = 180 degree turn
        if any(p in text for p in ("peeche ghumo", "piche ghumo", "ulta ghumo", "turn around",
                                    "peeche mudo", "180 degree", "ulta mudo")):
            return self._call_tool("rotate_robot", "left,180")
        # "ghumo" alone = 360 turn
        if any(p in text for p in ("ghumo", "rotate karo", "rotate kro", "spin karo", "spin kro",
                                    "ghoom jao", "chakkar laga")):
            return self._call_tool("rotate_robot", "left,360")
        return None

    def _play_music(self, text: str) -> str:
        """Play music/sound using system audio."""
        try:
            import subprocess
            import shutil
            # Check if any music files exist
            music_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "music")
            os.makedirs(music_dir, exist_ok=True)
            
            music_files = []
            for ext in ('*.mp3', '*.wav', '*.ogg'):
                import glob
                music_files.extend(glob.glob(os.path.join(music_dir, ext)))
            
            if music_files:
                chosen = random.choice(music_files)
                fname = os.path.basename(chosen)
                # Play in background
                for player in ['mpg123', 'ffplay', 'aplay']:
                    if shutil.which(player):
                        if player == 'ffplay':
                            subprocess.Popen([player, '-nodisp', '-autoexit', '-loglevel', 'quiet', chosen],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        elif player == 'mpg123':
                            subprocess.Popen([player, '--quiet', chosen],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        else:
                            subprocess.Popen([player, chosen],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return f"Playing: {fname}! 🎵"
                return "Music player not found."
            else:
                # No music files — use TTS to sing or play a beep
                return "Sir, abhi mere paas koi music file nahi hai. data/music/ folder mein MP3 files rakh dijiye, phir bajaaunga!"
        except Exception as e:
            return f"Music playback error: {e}"

    def _self_description(self) -> str:
        """Return detailed self-description (saved offline to prevent API credit usage)."""
        return (
            "Sir, main JARVIS hoon — Just A Rather Very Intelligent System! "
            "Mere andar ye sab hai:\n\n"
            "🧠 Brain: Raspberry Pi 4 (4GB RAM) + Python 3.13\n"
            "🤖 AI: Google Gemini + NVIDIA LLaMA 70B (LangChain Agent)\n"
            "🎤 Voice: Google TTS speaker + VOSK offline speech recognition\n"
            "👀 Vision: IP Webcam + Gemini Vision (object/weapon detection)\n\n"
            "📡 Sensors (5 active):\n"
            "  - PIR: Motion detection (koi aaye toh pata chalta hai)\n"
            "  - Ultrasonic HC-SR04: Distance measurement (2-400cm)\n"
            "  - DHT11: Temperature & humidity\n"
            "  - MQ-3: Alcohol/gas detection\n"
            "  - IR: Obstacle detection\n\n"
            "⚙️ Actuators:\n"
            "  - 2 DC Motors: Forward, backward, left, right, distance control\n"
            "  - 3 Servos: Neck (look around), Left arm, Right arm\n"
            "  - 16x2 LCD Display: Status & emoji faces\n\n"
            "🎭 Gestures: Salute, Namaste, Wave, Dance, Celebrate, Think, Nod, Bow + more\n"
            "🛡️ Modes: Bodyguard, Follow Me, Room Explore, Expo Demo\n"
            "🌐 Web UI: Phone se control (https port 5443)\n\n"
            "Naitik Sir ne mujhe apne haathon se banaya hai — hardware se lekar software tak!"
        )
