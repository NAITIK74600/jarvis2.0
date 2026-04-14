"""
Intelligent Mode Optimizer for JARVIS
Decides when to use offline vs online mode based on:
1. Command type (hardware/sensor vs complex queries)
2. API availability
3. Internet connectivity
4. Recent API failures
"""
import re
import time
import requests
from typing import Tuple, Optional

class ModeOptimizer:
    """Optimizes offline/online mode switching"""
    
    def __init__(self):
        # Hardware/sensor related keywords (prefer offline safety execution)
        # NOTE: Keep this list minimal - only for direct hardware control commands
        self.offline_keywords = [
            # Direct sensor commands
            'check sensor', 'read sensor', 'sensor reading', 'scan environment',
            'temperature', 'humidity', 'distance', 'motion', 'alcohol',
            'sensor check', 'sensor status', 'all sensor',
            
            # Direct hardware control
            'move forward', 'move backward', 'turn left', 'turn right', 'stop moving',
            'servo angle', 'motor control',

            # Distance/rotation movement
            'cm forward', 'cm backward', 'cm aage', 'cm peeche',
            'meter forward', 'meter backward', 'degree left', 'degree right',
            'rotate', 'ghumo', 'spin',

            # Gesture commands (English + Devanagari)
            'salute', 'namaste', 'namaskar', 'wave', 'nod', 'shake head',
            'raise hand', 'raise both', 'think', 'celebrate', 'dance',
            'greet', 'bow', 'alert gesture', 'reset position',
            'agree', 'disagree', 'excited',
            # Devanagari (from Hindi speech recognition)
            'सैल्यूट', 'नमस्ते', 'नमस्कार', 'सलाम', 'डांस', 'सेलिब्रेट',
            'आगे', 'पीछे', 'रुको', 'बाएं', 'दाएं', 'घूमो', 'चक्कर',
            'फॉलो', 'म्यूजिक', 'गाना', 'सेंसर', 'तापमान', 'दूरी',

            # Navigation / modes
            'track face', 'follow me', 'stop tracking', 'stop following',
            'explore room', 'room explore', 'patrol',
            'bodyguard', 'avoidance', 'security mode', 'guard mode',

            # Music
            'play music', 'music play', 'gaana', 'song play',

            # Self-description (offline-only, saves credits)
            'how do you work', 'kaise kaam', 'how you work', 'about yourself',
            'sensors kaun', 'hardware kya', 'components kya',

            # Display
            'display', 'show face', 'lcd',

            # Time/date (can do offline)
            'time', 'date', 'samay', 'tarikh',
        ]

        # Hinglish hardware keywords (direct motor/movement + gestures)
        self.hinglish_offline = [
            'aage chalo', 'peeche chalo', 'daaye mudo', 'baaye mudo',
            'aage jao', 'peeche jao', 'aage aao', 'peeche aao',
            'ruk jao', 'ruko', 'motor band', 'motor chalao',
            # Distance/rotation (Hinglish)
            'cm aage', 'cm peeche', 'cm left', 'cm right',
            'peeche ghumo', 'aage ghumo', 'ghumo', 'ghoom',
            'chakkar lagao', 'chakkar laga', 'pure room',
            'charo taraf', 'kamre me ghoom', 'room ghoom',
            # Gesture commands (Hindi/Hinglish)
            'salute karo', 'salute kro', 'salute kar',
            'namaste karo', 'namaste kro', 'namaskar kro',
            'wave karo', 'wave kro', 'hath hilao', 'haath hilao',
            'hath uthao', 'haath uthao', 'haath upar',
            'greet karo', 'greet kro', 'welcome karo', 'welcome kro',
            'nod karo', 'nod kro', 'soch', 'think karo',
            'dance karo', 'dance kro', 'celebrate karo', 'celebrate kro',
            'bow karo', 'bow kro', 'alert karo', 'alert kro',
            'excited', 'agree karo', 'disagree karo',
            # Follow/explore (Hinglish)
            'follow karo', 'follow kro', 'mere peeche aao',
            'follow band', 'explore karo', 'patrol karo',
            # Music (Hinglish)
            'gaana chala', 'gaana bajao', 'gana sun', 'music bajao',
            'music chala', 'gaana laga',
            # Self-description (Hinglish)
            'kaise kaam karta', 'kya kya kar sakta', 'apne baare',
            'sensors kya hai', 'tera hardware', 'tere components',
            'khud ke baare', 'apna intro',
        ]

        # Safety triggers where offline reflexes should engage
        # Note: Keep this list SHORT and specific to actual emergencies
        self.safety_keywords = [
            'collision', 'accident', 'hit the wall', 'hit wall', 'bump',
            'impact', 'crash', 'emergency stop', 'danger'
        ]

        # Online keywords (need cloud AI)
        self.online_keywords = [
            'weather', 'news', 'search', 'wikipedia', 'web',
            'translate', 'calculate', 'explain', 'why', 'how',
            'what is', 'who is', 'when did', 'where is',
            'tell me about', 'describe', 'analyze',
            'mausam', 'khabar', 'khoj', 'batao'
        ]
        
    # API status tracking
        self.api_failures = 0
        self.last_api_success = time.time()
        self.last_connectivity_check = 0
        self.is_online = True
        self.connectivity_cache_duration = 60  # Check every 60 seconds
        self.manual_mode: Optional[str] = None  # 'online', 'offline', or None for auto
        
    def should_use_offline(self, user_input: str) -> Tuple[bool, Optional[str]]:
        """
        Determine if command should use offline mode
        
        Returns:
            (should_use_offline, reason)
        """
        user_input_lower = user_input.lower()
        
        # Devanagari → transliterated keywords for matching
        _dmap = {
            'सैल्यूट': 'salute', 'नमस्ते': 'namaste', 'नमस्कार': 'namaskar',
            'आगे': 'aage', 'पीछे': 'peeche', 'रुको': 'ruko',
            'बाएं': 'baaye', 'दाएं': 'daaye', 'घूमो': 'ghumo',
            'डांस': 'dance', 'नाचो': 'dance', 'तापमान': 'temperature',
            'दूरी': 'distance', 'सेंसर': 'sensor', 'गाना': 'gaana',
            'म्यूजिक': 'music', 'फॉलो': 'follow',
        }
        for hindi, eng in _dmap.items():
            if hindi in user_input_lower:
                user_input_lower = user_input_lower + ' ' + eng
        
        # Manual overrides
        if self.manual_mode == "online":
            return False, "manual online override"
        if self.manual_mode == "offline":
            return True, "manual offline override"

        # 1. Safety-first triggers (physical protection)
        for keyword in self.safety_keywords:
            if keyword in user_input_lower:
                return True, f"safety trigger detected: '{keyword}'"

        # 1b. Conversational questions should prefer online chat unless they
        # clearly ask for a hardware action or live sensor reading.
        question_starters = (
            'what ', 'why ', 'how ', 'who ', 'when ', 'where ', 'which ',
            'can you ', 'could you ', 'would you ', 'tell me ', 'explain ',
            'describe ', 'do you ', 'are you ', 'kya ', 'kaise ', 'kaun ',
            'kab ', 'kaha ', 'kyun ',
        )
        hardware_query_markers = (
            'temperature', 'humidity', 'distance', 'sensor', 'servo', 'motor',
            'neck', 'arm', 'scan environment', 'follow me', 'bodyguard mode on',
            'avoidance', 'salute karo', 'wave karo', 'namaste karo',
        )
        if ('?' in user_input_lower or any(user_input_lower.startswith(prefix) for prefix in question_starters)) and not any(
            marker in user_input_lower for marker in hardware_query_markers
        ):
            return False, 'conversational question detected'

        # 2. Hardware-focused commands stay local for low-latency control
        for keyword in self.offline_keywords + self.hinglish_offline:
            if keyword in user_input_lower:
                return True, f"hardware command detected: '{keyword}'"

        # 2b. Regex: distance commands like "20cm forward", "50 cm peeche"
        if re.search(r'\d+\s*(?:cm|meter|metre|feet|foot)\b', user_input_lower):
            return True, "distance movement command detected"
        # Regex: rotation commands like "90 degree", "180 degree left"
        if re.search(r'\d+\s*(?:degree|deg)\b', user_input_lower):
            return True, "rotation command detected"

        # 3. Check internet connectivity
        if not self._check_connectivity():
            return True, "no internet connection"

        # 4. Check if we have too many recent API failures (auto-reset after 2 minutes)
        if self.api_failures >= 3:
            time_since_last_success = time.time() - self.last_api_success
            if time_since_last_success > 120:  # 2 minutes - reset and try again
                self.api_failures = 0
                # Don't block - let it try again
            else:
                # Temporary offline mode, but don't show error message
                return True, "temporary_offline_retry_soon"

        # 5. Check if command explicitly needs online (weather, news, search)
        for keyword in self.online_keywords:
            if keyword in user_input_lower:
                return False, f"online required for: '{keyword}'"

        # Default preference: online conversations via Gemini
        return False, "online preferred for communication"
    
    def _check_connectivity(self) -> bool:
        """Fast connectivity check (fail-open to avoid blocking command latency)."""
        now = time.time()
        
        # Use cached result if recent
        if now - self.last_connectivity_check < self.connectivity_cache_duration:
            return self.is_online
        
        # Test connectivity with strict timeout. Never block command flow for long.
        try:
            response = requests.get('https://clients3.google.com/generate_204', timeout=0.8)
            self.is_online = response.status_code in (200, 204)
        except Exception:
            # Fail-open: if probe fails, keep previous state to avoid artificial delays.
            # Real API failures are tracked separately by record_api_failure().
            pass
        
        self.last_connectivity_check = now
        return self.is_online
    
    def record_api_success(self):
        """Record successful API call"""
        self.api_failures = 0
        self.last_api_success = time.time()
    
    def record_api_failure(self):
        """Record failed API call"""
        self.api_failures += 1
    
    def get_status(self) -> dict:
        """Get current mode optimizer status"""
        if self.manual_mode:
            mode_state = self.manual_mode
        elif self.api_failures >= 3 or not self.is_online:
            mode_state = "offline"
        else:
            mode_state = "auto"
        return {
            "online": self.is_online,
            "api_failures": self.api_failures,
            "last_success": time.time() - self.last_api_success,
            "mode": mode_state
        }
    
    def force_mode(self, mode: str):
        """Force offline or online mode"""
        mode = mode.lower()
        if mode == "offline":
            self.manual_mode = "offline"
        elif mode == "online":
            self.manual_mode = "online"
            self.api_failures = 0
            self.is_online = True
        elif mode == "auto":
            self.manual_mode = None
            self.api_failures = 0


# Global instance
_mode_optimizer = None

def get_mode_optimizer() -> ModeOptimizer:
    """Get global mode optimizer instance"""
    global _mode_optimizer
    if _mode_optimizer is None:
        _mode_optimizer = ModeOptimizer()
    return _mode_optimizer
