import os
import time
import threading
import json
import queue
import shutil
import subprocess
import tempfile
import traceback
from dotenv import load_dotenv
from vosk import Model, KaldiRecognizer
import pyaudio
from gtts import gTTS
from playsound import playsound
import re
import uuid
from indic_transliteration import sanscript
from indic_transliteration.sanscript import transliterate

load_dotenv()

def fix_bluetooth_microphone():
    """
    Automatically fix Bluetooth microphone configuration.
    Ensures the Predator Xo5 Bluetooth headset is set to headset profile with mic enabled.
    """
    try:
        # Set Bluetooth card profile to headset-head-unit (enables microphone)
        result = subprocess.run(
            ['pactl', 'set-card-profile', 'bluez_card.39_5F_03_1E_F7_09', 'headset-head-unit'],
            capture_output=True,
            text=True,
            timeout=3
        )
        
        if result.returncode == 0:
            print("[VOICE] ✓ Bluetooth microphone profile fixed")
            time.sleep(0.5)  # Wait for profile to activate
            
            # Set as default source
            subprocess.run(['pactl', 'set-default-source', 'bluez_input.39:5F:03:1E:F7:09'],
                         capture_output=True, timeout=2)
            subprocess.run(['pactl', 'set-source-mute', 'bluez_input.39:5F:03:1E:F7:09', '0'],
                         capture_output=True, timeout=2)
            subprocess.run(['pactl', 'set-source-volume', 'bluez_input.39:5F:03:1E:F7:09', '100%'],
                         capture_output=True, timeout=2)
            return True
        else:
            print(f"[VOICE] ✗ Failed to fix Bluetooth profile: {result.stderr}")
            return False
    except Exception as e:
        print(f"[VOICE] Could not auto-fix Bluetooth microphone: {e}")
        return False

class VoiceEngine:
    def __init__(self, wake_word=None, wake_word_activation_callback=None, transcript_callback=None):
        self.wake_word = wake_word.lower() if wake_word else None  # None = no wake word needed
        self.wake_word_activation_callback = wake_word_activation_callback
        self.transcript_callback = transcript_callback
        self.tts_backend = None  # 'piper' or 'gtts'
        self.piper_model_path = None
        self.piper_config_path = None
        self.piper_speaker_id = None
        self.tts_engine = self._init_tts()

        # Speech synchronization
        self._speech_lock = threading.Lock()
        self._is_speaking = False
        self._speaking_since = 0  # timestamp when speaking started
        self._MAX_SPEAK_SECS = 90  # auto-reset speaking flag after this many seconds
        self._ignore_mic_until = 0.0
        # Keep only the latest pending speech to avoid stale, delayed playback.
        # High-priority messages (assistant replies) are preferred over normal alerts.
        self._pending_lock = threading.Lock()
        self._pending_high = None  # tuple(text, lang, ts)
        self._pending_normal = None  # tuple(text, lang, ts)
        self._pending_stale_secs = 20
        
        # Continuous listening mode (no wake word required)
        self.continuous_mode = (wake_word is None)
        self._last_transcript = ""
        self._last_transcript_at = 0.0

        # --- Audio & Recognition defaults ---
        self.audio_interface = None
        self.stream = None
        self.CHUNK = 2048  # Optimized for real-time recognition
        self.FORMAT = pyaudio.paInt16
        self.CHANNELS = 1
        self.RATE = 16000
        self.voice_available = False
        
                # Microphone gain/sensitivity settings - DYNAMIC
        self.INPUT_GAIN = 3.5  # A strong but safe boost
        self.NOISE_THRESHOLD = 120 # A baseline for the dynamic gate
        self.SILENCE_LIMIT = 1.2  # Seconds of silence before considering speech ended
        self.MIN_PHRASE_LENGTH = 0.2  # Minimum duration of speech to process
        
        # --- Vosk Initialization ---
        self.microphone_index = None

        # Use English model for better Hinglish/English recognition
        vosk_model_name = os.getenv("VOSK_MODEL", "vosk-model-small-en-us-0.15")
        print(f"[VOICE] Loading voice model: {vosk_model_name}")
        self.vosk_model = self._load_vosk_model(vosk_model_name)
        
        if not self.vosk_model:
            print(f"English model '{vosk_model_name}' not found, trying Hindi model...")
            self.vosk_model = self._load_vosk_model("vosk-model-small-hi-0.22")
        
        if not self.vosk_model:
            print("Error: No Vosk model found. Voice input is disabled.")
        else:
            try:
                self.audio_interface = pyaudio.PyAudio()
                self.microphone_index = self._resolve_microphone_index(self.audio_interface)
                if self.microphone_index is None:
                    print("No microphone input device detected. Voice input is disabled.")
                else:
                    print(f"Using microphone index {self.microphone_index} for wake word detection.")
                self.voice_available = self.microphone_index is not None
            except Exception as e:
                print(f"Failed to initialise audio interface: {e}")
                self.audio_interface = None
                self.voice_available = False

        # --- Threading and State ---
        self._stop_listening = threading.Event()
        self.voice_thread = None
        self.is_awake = False
        self.command_timeout_thread = None
        # --- UI/Widget Integration ---
        self.ui_update_callback = None
        self.temp_audio_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "temp_audio")
        
        # Audio cache for common phrases (instant playback)
        self.audio_cache_dir = os.path.join(self.temp_audio_dir, "cache")
        os.makedirs(self.audio_cache_dir, exist_ok=True)
        os.makedirs(self.temp_audio_dir, exist_ok=True)

    def _load_vosk_model(self, model_name: str):
        """Loads a Vosk model from the project directory."""
        model_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), model_name)
        if not os.path.exists(model_path):
            print(f"Model path does not exist: {model_path}")
            return None
        try:
            return Model(model_path)
        except Exception as e:
            print(f"Failed to load Vosk model {model_name}: {e}")
            return None

    @property
    def is_speaking(self):
        """Check if speaking, with auto-reset after timeout (safety valve for stuck TTS)."""
        if self._is_speaking:
            if self._speaking_since and (time.time() - self._speaking_since > self._MAX_SPEAK_SECS):
                print(f"[VOICE] ⚠ Speaking flag stuck for {self._MAX_SPEAK_SECS}s - auto-resetting")
                self._is_speaking = False
                self._speaking_since = 0
                return False
            return True
        return False

    def _resolve_microphone_index(self, audio_interface: pyaudio.PyAudio):
        """
        Microphone detection.
        Priority:
          1. MICROPHONE_INDEX env var (explicit override)
          2. Bluetooth mic by name  ('bluez', 'bluetooth', 'mini boost', or BT_MIC_NAME env)
          3. PulseAudio/PipeWire device named 'pulse' or 'default' (routes through BT default source)
          4. Any ALSA input device (wired USB mic)
          5. Force index 0 as last resort
        """
        env_index = os.getenv("MICROPHONE_INDEX")
        if env_index is not None and env_index.strip():
            try:
                candidate = int(env_index)
                info = audio_interface.get_device_info_by_index(candidate)
                print(f"[VOICE] ✓ Using MICROPHONE_INDEX from .env: [{candidate}] {info.get('name')}")
                return candidate
            except Exception as e:
                print(f"[VOICE] MICROPHONE_INDEX in .env is invalid: {e}")

        try:
            device_count = audio_interface.get_device_count()
            print(f"[VOICE] Scanning {device_count} audio devices for microphone...")

            all_devices = []
            for i in range(device_count):
                try:
                    info = audio_interface.get_device_info_by_index(i)
                    if info.get('maxInputChannels', 0) > 0:
                        all_devices.append((i, info.get('name', '').lower(), info))
                except Exception:
                    continue

            if not all_devices:
                print("[VOICE] No input devices found.")
            else:
                for idx, name, info in all_devices:
                    print(f"[VOICE]   input [{idx}] {info.get('name')}")

            bt_name = os.getenv('BT_MIC_NAME', '').lower()

            # Pass 1: named Bluetooth device (if BT_MIC_NAME set in .env)
            if bt_name:
                for idx, name, info in all_devices:
                    if bt_name in name:
                        print(f"[VOICE] 🎤 BT_MIC_NAME match: [{idx}] {info.get('name')}")
                        return idx

            # Pass 2: any device with 'bluez' or 'bluetooth' in name (direct BT device)
            for idx, name, info in all_devices:
                if 'bluez' in name or 'bluetooth' in name:
                    print(f"[VOICE] 🎤 Bluetooth mic: [{idx}] {info.get('name')}")
                    return idx

            # Pass 3: PulseAudio/PipeWire 'pulse' device — routes to BT default source
            for idx, name, info in all_devices:
                if name == 'pulse':
                    print(f"[VOICE] 🎤 PulseAudio mic: [{idx}] {info.get('name')} (uses BT default source)")
                    return idx

            # Pass 4: PipeWire 'default' device
            for idx, name, info in all_devices:
                if name == 'default':
                    print(f"[VOICE] 🎤 Default audio mic: [{idx}] {info.get('name')}")
                    return idx

            # Pass 5: first available input device (wired USB mic, etc.)
            if all_devices:
                idx, _, info = all_devices[0]
                print(f"[VOICE] 🎤 Using first input device: [{idx}] {info.get('name')}")
                return idx

        except Exception as e:
            print(f"[VOICE] Error scanning devices: {e}")

        print("[VOICE] ✗ No microphone found! Connect BT earbuds or set MICROPHONE_INDEX in .env")
        return None

    def _init_tts(self):
        """Initializes Google TTS (gTTS) — the only speech backend."""
        try:
            from gtts import gTTS
            self.tts_backend = 'gtts'
            print('[VOICE] Google TTS enabled.')
            return 'gtts'
        except Exception as e:
            print(f"[VOICE] gTTS not available: {e}")
        
        self.tts_backend = None
        print("[VOICE] No TTS backend available - speech disabled")
        return None

    def speak(self, text: str, lang: str = 'en', priority: str = 'normal'):
        """
        Public interface to speak text with specified language.
        Thread-safe via _speech_lock to avoid overlapping audio.
        OPTIMIZED: Cached phrases > Fast local TTS > Google TTS
        """
        priority = (priority or 'normal').strip().lower()
        if priority not in ('normal', 'high'):
            priority = 'normal'

        item = (text, lang, priority, time.time())
        while item:
            acquired = self._speech_lock.acquire(blocking=False)
            if not acquired:
                self._store_pending(item)
                return

            text, lang, _, _ = item
            self._is_speaking = True
            self._speaking_since = time.time()
            try:
                if not text:
                    pass
                else:
                    # Truncate very long text to keep TTS fast (gTTS is slow for 500+ chars)
                    if len(text) > 400:
                        text = text[:400].rsplit(' ', 1)[0] + '...'
                    
                    text_lower = text.lower().strip()
                    
                    # 1. Check cache for common phrases (INSTANT playback)
                    cache_file = self._get_cached_audio(text_lower)
                    if cache_file and os.path.exists(cache_file):
                        print(f"[VOICE] Using CACHED audio for: {text[:50]}")
                        played = False
                        for player in (['mpg123', '--quiet', cache_file],
                                       ['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet', cache_file],
                                       ['mplayer', '-ao', 'alsa', '-really-quiet', cache_file]):
                            if shutil.which(player[0]):
                                try:
                                    r = subprocess.run(player, timeout=10, check=False,
                                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                                    if r.returncode == 0:
                                        played = True
                                        print(f"[VOICE] ✓ Cached audio played instantly")
                                        break
                                except Exception:
                                    pass
                        if played:
                            # If anything is pending, play that next (latest-first policy)
                            item = self._pop_pending()
                            continue
                    
                    # 2. Always use Google TTS for natural voice quality
                    # pyttsx3/espeak sounds robotic — skip it entirely
                    self._speak_gtts(text, lang)
                    
                    # Cache this response if short enough for future instant playback
                    if len(text.split()) <= 5:
                        self._cache_audio(text_lower, lang)
                    
            except Exception as e:
                print(f"[VOICE] Speech error: {e}")
                traceback.print_exc()
            finally:
                self._is_speaking = False
                self._speaking_since = 0
                # Ignore mic briefly after speech to avoid room echo triggering STT.
                self._ignore_mic_until = time.time() + 0.8  # Reduced from 1.2s
                self._speech_lock.release()

            # Drain one pending item at a time (latest high-priority first).
            item = self._pop_pending()

    def _store_pending(self, item):
        """Store only the latest pending speech; high priority overrides normal."""
        text, lang, priority, ts = item
        with self._pending_lock:
            if priority == 'high':
                self._pending_high = (text, lang, ts)
            else:
                # Keep only latest normal item; never replace a queued high item.
                self._pending_normal = (text, lang, ts)

    def _pop_pending(self):
        """Get freshest pending speech, preferring high priority; drop stale items."""
        now = time.time()
        with self._pending_lock:
            high = self._pending_high
            normal = self._pending_normal
            self._pending_high = None
            self._pending_normal = None

        if high and (now - high[2] <= self._pending_stale_secs):
            return (high[0], high[1], 'high', high[2])
        if normal and (now - normal[2] <= self._pending_stale_secs):
            return (normal[0], normal[1], 'normal', normal[2])
        return None
    
    def _detect_language(self, text: str) -> str:
        """
        Detect if text is English, Hindi, or Hinglish.
        Returns 'en' for English, 'hi' for Hindi.
        """
        # Check for Devanagari characters (Hindi script)
        has_devanagari = any('\u0900' <= c <= '\u097F' for c in text)
        
        # Check for non-ASCII characters (could be Hindi in Roman script or other)
        has_non_ascii = not all(ord(c) < 128 for c in text)
        
        if has_devanagari:
            return 'hi'
        elif has_non_ascii or self._is_hinglish(text):
            return 'hi'  # Treat Hinglish as Hindi for better TTS
        else:
            return 'en'
    
    def _is_hinglish(self, text: str) -> bool:
        """
        Detect if text contains Hinglish patterns.
        Uses distinctive Hindi words only - avoids common English words like 'to', 'me', 'do'
        that appear in both languages.
        """
        import re
        text_lower = text.lower()
        
        # Only match unambiguously Hindi words (3+ letters, not valid English words)
        hinglish_patterns = [
            # Distinctive Hindi words NOT present in English
            r'\b(kya|kyun|kyuki|kyunki|nahi|nhi|accha|achha|theek|thik|bahut|bohot|abhi|'  
            r'batao|btao|dikha|dikhao|bolo|kaise|kaun|kab|kaha|karo|kro|karna|'  
            r'mujhe|tumhe|aap|yeh|woh|iska|uska|inka|unka|'  
            r'yaar|dost|dekho|dekh|suno|samjhe|samjha|thoda|thodi|'  
            r'sabhi|kisi|aise|waise|matlab|lekin|mein|hoon|hain|'  
            r'chalo|chal|ruko|rakh|rakho|aao|jao|lao)\b',
            # Distinctive Hindi verb forms (not possible English words)
            r'\b(karta|karti|karte|kiye|kiya|'  
            r'hota|hoti|hote|hua|hui|hue|'  
            r'jata|jati|jate|gaya|gayi|gaye|'  
            r'aata|aati|aate|aaya|aayi|aaye|'  
            r'deta|deti|dete|diya|diye|'  
            r'leta|leti|lete|liya|liye)\b',
        ]
        
        match_count = 0
        for pattern in hinglish_patterns:
            matches = re.findall(pattern, text_lower)
            match_count += len(matches)
            if match_count >= 2:  # Require at least 2 matches to be confident
                return True
        
        return False

    def _detect_emotion(self, text: str) -> str:
        """Detect emotion from text for voice modulation."""
        t = text.lower()
        if '?' in text or any(w in t for w in ('let me explain', 'here is', 'in simple words', 'short answer')):
            return 'thoughtful'
        # Excited / celebration
        if any(w in t for w in ('!', 'woohoo', 'amazing', 'awesome', 'great', 'excellent',
                                 'fantastic', 'celebrate', 'maza', 'zabardast', 'kamaal',
                                 'bahut acha', 'bohot acha', 'congratulations', 'hurray')):
            return 'excited'
        # Alert / warning / danger
        if any(w in t for w in ('warning', 'danger', 'alert', 'emergency', 'careful',
                                 'khatre', 'savdhan', 'hatiye', 'rokiye', 'collision',
                                 'detected', 'weapon', 'threat', 'risk')):
            return 'alert'
        # Calm / gentle / reassuring
        if any(w in t for w in ('welcome', 'namaste', 'good morning', 'good night',
                                 'thank', 'shukriya', 'dhanyawad', 'take care',
                                 'at your service', 'aapki seva', 'no worries')):
            return 'warm'
        # Thinking / processing
        if any(w in t for w in ('analyzing', 'processing', 'scanning', 'checking',
                                 'calculating', 'let me', 'dekhta', 'sochta')):
            return 'thoughtful'
        # Confident / assertive (JARVIS default)
        return 'confident'

    def _get_sox_effects(self, emotion: str) -> list:
        """Return sox effects chain for the given emotion."""
        # Keep pace natural for conversational Q&A while preserving character.
        base_tempo = 'tempo'
        effects = {
            'confident': [base_tempo, '1.06', 'bass', '+1', 'treble', '-1'],
            'excited':   [base_tempo, '1.12', 'bass', '+1', 'treble', '+2', 'pitch', '45'],
            'alert':     [base_tempo, '1.07', 'bass', '+3', 'treble', '+1', 'gain', '+1'],
            'warm':      [base_tempo, '1.02', 'bass', '+1', 'treble', '-2'],
            'thoughtful':[base_tempo, '1.01', 'bass', '+1', 'treble', '-1'],
        }
        return effects.get(emotion, effects['confident'])

    def _speak_gtts(self, text: str, lang: str):
        """
        Handles speaking with Google Text-to-Speech via PulseAudio (supports Bluetooth).
        Provides natural, human-like voice quality for both English and Hinglish.
        ULTRA-OPTIMIZED for fastest response.
        """
        try:
            print(f"[VOICE] TTS start - {len(text)} chars")
            
            # Auto-detect language for best TTS output
            has_devanagari = any('\u0900' <= c <= '\u097F' for c in text)
            is_hinglish = self._is_hinglish(text)
            
            if has_devanagari:
                tts_lang = 'hi'
                tts_tld = 'co.in'
            elif is_hinglish:
                tts_lang = 'en'
                tts_tld = 'co.in'
                print(f"[VOICE] Hinglish mode")
            else:
                tts_lang = lang
                tts_tld = 'co.in'
            
            # Create TTS — timeout=3 for faster failure on bad network
            tts = gTTS(
                text=text, 
                lang=tts_lang, 
                slow=False,
                tld=tts_tld,
                timeout=3
            )
            
            temp_file = os.path.join(self.temp_audio_dir, f"gtts_{uuid.uuid4()}.mp3")
            
            # Wrap .save() in a thread with total timeout to avoid indefinite hangs
            save_error = [None]
            def _do_save():
                try:
                    tts.save(temp_file)
                except Exception as e:
                    save_error[0] = e
            
            save_thread = threading.Thread(target=_do_save, daemon=True)
            save_thread.start()
            save_thread.join(timeout=15)  # 15s total timeout for gTTS download
            
            if save_thread.is_alive():
                print(f"[VOICE] ✗ gTTS save timed out after 15s for {len(text)} chars")
                return
            if save_error[0]:
                raise save_error[0]
            
            print(f"[VOICE] TTS generated - {os.path.getsize(temp_file)} bytes")
            
            # Detect emotion for voice modulation
            emotion = self._detect_emotion(text)
            
            # Apply sox effects: tempo + emotion-based voice personality
            speedup_file = temp_file
            try:
                speedup_file = os.path.join(self.temp_audio_dir, f"fast_{uuid.uuid4()}.mp3")
                # Build sox effects chain based on emotion
                sox_effects = self._get_sox_effects(emotion)
                sox_cmd = ['sox', temp_file, speedup_file] + sox_effects
                sox_result = subprocess.run(
                    sox_cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=False,
                    timeout=2.5
                )
                if sox_result.returncode == 0:
                    print(f"[VOICE] ✓ Voice style: {emotion}")
                    os.remove(temp_file)
                else:
                    speedup_file = temp_file
                    try:
                        if os.path.exists(speedup_file) and speedup_file != temp_file:
                            os.remove(speedup_file)
                    except:
                        pass
                    speedup_file = temp_file
            except subprocess.TimeoutExpired:
                print(f"[VOICE] Sox timeout")
                speedup_file = temp_file
            except (FileNotFoundError, Exception):
                speedup_file = temp_file
            
            # Play audio - try multiple players in order until one works
            play_process = None
            played = False
            alsa_card = os.getenv('ALSA_CARD', '0')

            # Build list of available players
            # For each player, prefer ALSA output (works as root without PulseAudio)
            players_to_try = []
            if shutil.which('mpg123'):
                # Default device (set by /etc/asound.conf), then explicit card as fallback
                players_to_try.append(['mpg123', '--quiet', '-b', '256', speedup_file])
                players_to_try.append(['mpg123', '--quiet', '-b', '256', '-a', f'plughw:{alsa_card},0', speedup_file])
            if shutil.which('ffplay'):
                players_to_try.append(['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet', speedup_file])
                players_to_try.append(['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet',
                                        '-ao', 'alsa', speedup_file])
            if shutil.which('mplayer'):
                players_to_try.append(['mplayer', '-ao', 'alsa', '-really-quiet', speedup_file])
            # Convert to wav and use aplay / paplay as last resort
            wav_fallback = speedup_file.replace('.mp3', '_fb.wav')
            if shutil.which('ffmpeg'):
                players_to_try.append(['_ffmpeg_aplay', speedup_file, wav_fallback])

            for player_cmd in players_to_try:
                try:
                    if player_cmd[0] == '_ffmpeg_aplay':
                        # Convert mp3 → wav then play
                        conv = subprocess.run(
                            ['ffmpeg', '-y', '-loglevel', 'quiet', '-i', player_cmd[1], player_cmd[2]],
                            timeout=5, check=False
                        )
                        if conv.returncode == 0:
                            for wav_player in (['aplay', player_cmd[2]],
                                               ['aplay', '-D', f'plughw:{alsa_card},0', player_cmd[2]],
                                               ['paplay', player_cmd[2]]):
                                if shutil.which(wav_player[0]):
                                    r = subprocess.run(wav_player, timeout=15, check=False,
                                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                                    if r.returncode == 0:
                                        played = True
                                        print(f"[VOICE] ✓ Played via {wav_player[0]}")
                                        break
                        try:
                            os.remove(player_cmd[2])
                        except Exception:
                            pass
                        if played:
                            break
                        continue

                    play_process = subprocess.Popen(
                        player_cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    play_process.wait(timeout=15)
                    if play_process.returncode == 0:
                        played = True
                        print(f"[VOICE] ✓ Played via {player_cmd[0]}")
                        break
                    else:
                        print(f"[VOICE] {player_cmd[0]} failed (code {play_process.returncode}), trying next...")
                except subprocess.TimeoutExpired:
                    if play_process:
                        play_process.kill()
                        play_process.wait()
                    print(f"[VOICE] {player_cmd[0]} timeout, trying next...")
                except FileNotFoundError:
                    pass
                except Exception as pe:
                    print(f"[VOICE] {player_cmd[0]} error: {pe}")

            if not played:
                print(f"[VOICE] ✗ Playback failed, skipping speech")
            
            # Fast cleanup
            try:
                if os.path.exists(speedup_file):
                    os.remove(speedup_file)
                if speedup_file != temp_file and os.path.exists(temp_file):
                    os.remove(temp_file)
            except:
                pass
                
        except subprocess.TimeoutExpired:
            # Timeout occurred - ensure process is killed before fallback
            print(f"[VOICE] ✗ Google TTS timeout")
            # Cleanup files before fallback
            try:
                if 'speedup_file' in locals() and os.path.exists(speedup_file):
                    os.remove(speedup_file)
                if 'temp_file' in locals() and speedup_file != temp_file and os.path.exists(temp_file):
                    os.remove(temp_file)
            except:
                pass
            print(f"[VOICE] No fallback available. Text: {text}")
                
        except Exception as e:
            print(f"[VOICE] ✗ Google TTS error: {e}")
            print(f"[VOICE] Falling back to offline TTS...")
            # Cleanup files before fallback
            try:
                if 'speedup_file' in locals() and os.path.exists(speedup_file):
                    os.remove(speedup_file)
                if 'temp_file' in locals() and speedup_file != temp_file and os.path.exists(temp_file):
                    os.remove(temp_file)
            except:
                pass
            # Fallback to espeak if gTTS fails (network issue, etc.)
            if hasattr(self, '_speak_espeak'):
                self._speak_espeak(text, lang)
            else:
                print(f"[VOICE] No fallback available. Text: {text}")
    
    def _get_cached_audio(self, text: str) -> str:
        """Get cached audio file path if it exists"""
        import hashlib
        # Create hash of text for filename
        text_hash = hashlib.md5(text.encode()).hexdigest()[:16]
        cache_file = os.path.join(self.audio_cache_dir, f"{text_hash}.mp3")
        if os.path.exists(cache_file):
            return cache_file
        return None
    
    def _cache_audio(self, text: str, lang: str):
        """Cache audio for short common phrases (async to not slow down response)"""
        try:
            import hashlib
            text_hash = hashlib.md5(text.encode()).hexdigest()[:16]
            cache_file = os.path.join(self.audio_cache_dir, f"{text_hash}.mp3")
            
            # Only cache if not already cached
            if not os.path.exists(cache_file):
                # Generate and save to cache in background
                threading.Thread(target=self._generate_cache, args=(text, lang, cache_file), daemon=True).start()
        except Exception as e:
            # Caching is optional, don't break if it fails
            pass
    
    def _generate_cache(self, text: str, lang: str, cache_file: str):
        """Generate cached audio file in background"""
        try:
            from gtts import gTTS
            tts = gTTS(text=text, lang=lang, slow=False, timeout=3)
            tts.save(cache_file)
        except:
            pass  # Silent fail for background caching

    def _should_ignore_transcript(self, transcript: str) -> bool:
        """Filter noisy, repeated, or low-value speech recognition results."""
        text = (transcript or "").strip().lower()
        if not text:
            return True

        filler_only = {
            'hmm', 'han', 'haan', 'hello', 'hi', 'ok', 'okay', 'acha', 'accha'
        }
        if text in filler_only:
            return True

        if len(text) <= 2:
            return True

        now = time.time()
        if text == self._last_transcript and (now - self._last_transcript_at) < 4.0:
            return True

        self._last_transcript = text
        self._last_transcript_at = now
        return False

    def set_ui_update_callback(self, callback):
        """Sets the callback function to update the UI/widget."""
        self.ui_update_callback = callback

    def _listening_loop(self):
        """
        The core loop that continuously listens to the microphone stream.
        Optimized for Bluetooth microphone (Mini Boost 4) via PulseAudio.
        """
        if not self.audio_interface:
            print("[VOICE] Audio interface unavailable; listening loop aborted.")
            return
        
        try:
            # Configure stream for Bluetooth microphone compatibility
            open_kwargs = dict(
                format=self.FORMAT,
                channels=self.CHANNELS,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK,
                stream_callback=None,  # Use blocking mode for reliability
            )
            
            if self.microphone_index is not None:
                open_kwargs['input_device_index'] = self.microphone_index
                device_info = self.audio_interface.get_device_info_by_index(self.microphone_index)
                print(f"[VOICE] Opening microphone: {device_info.get('name')}")
                print(f"[VOICE] Settings: {self.RATE}Hz, {self.CHANNELS}ch, chunk={self.CHUNK}")

            self.stream = self.audio_interface.open(**open_kwargs)
            print("[VOICE] ✓ Microphone stream opened successfully via PulseAudio")
            
        except Exception as e:
            print(f"[VOICE] ✗ Failed to open microphone stream: {e}")
            
            # Try to auto-fix Bluetooth microphone configuration
            print("[VOICE] Attempting to fix Bluetooth microphone configuration...")
            if fix_bluetooth_microphone():
                # Retry opening the stream after fix
                try:
                    time.sleep(1)  # Wait for audio system to stabilize
                    self.stream = self.audio_interface.open(**open_kwargs)
                    print("[VOICE] ✓ Microphone stream opened after fix!")
                except Exception as retry_error:
                    print(f"[VOICE] ✗ Still failed after fix: {retry_error}")
                    print(f"[VOICE] Trying to list available devices...")
                    list_audio_devices()
                    return
            else:
                print(f"[VOICE] Trying to list available devices...")
                list_audio_devices()
                return

        recognizer = KaldiRecognizer(self.vosk_model, self.RATE)
        recognizer.SetWords(True)  # Enable word-level timing for better accuracy
        
        # Import numpy for audio processing
        import numpy as np
        
        # --- Dynamic Noise Gate ---
        self.dynamic_noise_threshold = self.NOISE_THRESHOLD  # Start with the baseline
        self.last_noise_check = time.time()
        
        # Track audio levels for debugging
        last_status_time = time.time()
        speech_detected_count = 0
        
        if self.continuous_mode:
            print(f"🎤 Continuous listening mode - Speak directly (no wake word needed)")
            print(f"🎤 Microphone gain: {self.INPUT_GAIN}x | Initial Noise Threshold: {self.dynamic_noise_threshold}")
            print(f"🎤 Listening... (speak clearly and close to mic)")
            self.is_awake = True  # Always awake in continuous mode
        else:
            print(f"🎤 Listening for wake word: '{self.wake_word}'...")
        
        # --- Ambient Noise Calibration (uses gain so threshold matches live audio) ---
        print("[VOICE] Calibrating for ambient noise...")
        noise_levels = []
        calibration_end_time = time.time() + 1.5  # Calibrate for 1.5 seconds
        while time.time() < calibration_end_time:
            try:
                data = self.stream.read(self.CHUNK, exception_on_overflow=False)
                audio_raw = np.frombuffer(data, dtype=np.int16)
                # Apply same gain as main loop so threshold is consistent
                audio_boosted = np.clip(audio_raw * self.INPUT_GAIN, -32768, 32767).astype(np.int16)
                noise_levels.append(np.abs(audio_boosted).mean())
            except (IOError, OSError):
                pass # Ignore overflows during calibration
        
        if noise_levels:
            avg_noise = np.mean(noise_levels)
            # Set threshold to 2.5x average noise (with floor=150 for BT mic, ceiling=500)
            self.dynamic_noise_threshold = max(150, min(500, avg_noise * 2.5))
            print(f"[VOICE] ✓ Calibration complete. Dynamic Noise Threshold set to: {int(self.dynamic_noise_threshold)}")
        else:
            print("[VOICE] ✗ Calibration failed. Using default threshold.")

        while not self._stop_listening.is_set():
            try:
                data = self.stream.read(self.CHUNK, exception_on_overflow=False)

                # Skip processing while JARVIS is speaking (prevents mic echo loop)
                if self.is_speaking or time.time() < self._ignore_mic_until:
                    continue
                
                # Apply noise cancellation and gain boost
                # Convert bytes to numpy array for processing
                audio_data = np.frombuffer(data, dtype=np.int16)
                
                # Apply input gain (boost microphone volume)
                audio_data = np.clip(audio_data * self.INPUT_GAIN, -32768, 32767).astype(np.int16)
                
                # Simple noise gate - only process if audio level is above the DYNAMIC threshold
                audio_level = np.abs(audio_data).mean()
                
                # Show audio level every 3 seconds for debugging
                if time.time() - last_status_time > 3:
                    print(f"[MIC] Audio level: {int(audio_level)} | Threshold: {int(self.dynamic_noise_threshold)} | Detected: {speech_detected_count}")
                    last_status_time = time.time()
                    speech_detected_count = 0
                
                if audio_level < self.dynamic_noise_threshold:
                    # Too quiet - likely background noise, skip processing
                    continue
                
                # Audio is loud enough, increment counter
                speech_detected_count += 1
                
                # Convert back to bytes
                data = audio_data.tobytes()
                
                if recognizer.AcceptWaveform(data):
                    result_json = json.loads(recognizer.Result())
                    text = result_json.get('text', '').strip()
                    
                    if not text:
                        continue  # Skip empty results
                    
                    # Clean and format the recognized text
                    # Remove any control characters or invalid UTF-8
                    text = text.replace('\r', '').replace('\x00', '')
                    text = ''.join(char for char in text if ord(char) >= 32 or char == '\n')
                    recognized_text = text.lower().strip()
                    
                    if not recognized_text:
                        continue  # Skip if nothing left after cleaning

                    if self._should_ignore_transcript(recognized_text):
                        continue
                    
                    print(f"🎤 Recognized: {recognized_text}")
                    
                    if self.continuous_mode:
                        # Continuous mode - process every recognized speech
                        if recognized_text and self.transcript_callback:
                            # Send the recognized text for processing
                            print(f"[VOICE] Processing: '{recognized_text}'")
                            try:
                                # Call callback in a separate thread to avoid blocking
                                callback_thread = threading.Thread(
                                    target=self.transcript_callback,
                                    args=(recognized_text,),
                                    daemon=True
                                )
                                callback_thread.start()
                                print(f"[VOICE] ✓ Processing started, continuing to listen...")
                            except Exception as callback_err:
                                print(f"[VOICE] ✗ Callback error: {callback_err}")
                                import traceback
                                traceback.print_exc()
                                
                    elif self.is_awake:
                        # Wake word mode - process command after wake word
                        if recognized_text and self.transcript_callback:
                            print(f"🎤 Command recognized: {recognized_text}")
                            self.transcript_callback(recognized_text)
                            self.go_to_sleep()
                    elif self.wake_word and self.wake_word in recognized_text:
                        # Wake word detected
                        print(f"✓ Wake word '{self.wake_word}' detected!")
                        self.activate_listening()
                else:
                    # Check partial results for faster wake word detection (only if wake word mode)
                    if not self.continuous_mode:
                        partial_result_json = json.loads(recognizer.PartialResult())
                        partial_text = partial_result_json.get('partial', '').lower().strip()
                        if not self.is_awake and self.wake_word and self.wake_word in partial_text:
                            print(f"✓ Wake word '{self.wake_word}' detected (partial)!")
                            self.activate_listening()

            except Exception as e:
                print(f"Error in listening loop: {e}")
                break

        if self.stream:
            self.stream.stop_stream()
            self.stream.close()
        print("Microphone stream closed.")

    def activate_listening(self):
        """Called when the wake word is detected or when manually activated."""
        if self.is_awake:
            return # Already awake
            
        self.is_awake = True
        print("🎤 J.A.R.V.I.S. activated! Listening for command...")
        
        # Provide audio feedback (brief beep or acknowledgment)
        if self.wake_word_activation_callback:
            self.wake_word_activation_callback()

        if self.ui_update_callback:
            self.ui_update_callback("listening")

        # Show listening face on display
        try:
            from actuators.display import display
            display.show_face('listening')
        except Exception as e:
            print(f"[Display] Could not show listening face: {e}")

        # Cancel any existing timeout thread
        if self.command_timeout_thread and self.command_timeout_thread.is_alive():
            self.command_timeout_thread.cancel()

        # Set a timeout to go back to sleep if no command is heard
        self.command_timeout_thread = threading.Timer(10.0, self.go_to_sleep)  # Increased to 10s
        self.command_timeout_thread.start()

    def go_to_sleep(self):
        """Puts Jarvis back into standby (wake-word-only) mode."""
        if not self.is_awake:
            return
            
        self.is_awake = False
        print("💤 Returning to wake word detection mode...")
        if self.ui_update_callback:
            self.ui_update_callback("idle")
        # Optionally, provide feedback to the user.
        # self.speak("Going back to sleep.")

    def start(self):
        """Starts the voice engine in a background thread."""
        if not self.voice_available:
            print("Voice engine unavailable; start() ignored.")
            return
        if self.voice_thread is None or not self.voice_thread.is_alive():
            self._stop_listening.clear()
            self.voice_thread = threading.Thread(target=self._listening_loop, daemon=True)
            self.voice_thread.start()
            print("Vosk Voice Engine started.")

    def stop(self):
        """Stops the voice engine."""
        self._stop_listening.set()
        if self.command_timeout_thread:
            self.command_timeout_thread.cancel()
        if self.voice_thread and self.voice_thread.is_alive():
            self.voice_thread.join(timeout=2)
        if self.stream:
            try:
                self.stream.stop_stream()
                self.stream.close()
            except Exception:
                pass
            finally:
                self.stream = None
        if self.audio_interface:
            try:
                self.audio_interface.terminate()
            except Exception:
                pass
            finally:
                self.audio_interface = None
        print("Vosk Voice Engine stopped.")

def list_audio_devices():
    """Prints all available audio input devices to the console."""
    print("="*30)
    print("Available Microphone Devices (for reference, not used by Vosk directly):")
    try:
        p = pyaudio.PyAudio()
        for i in range(p.get_device_count()):
            dev = p.get_device_info_by_index(i)
            if dev['maxInputChannels'] > 0:
                print(f'Device Index {i}: "{dev["name"]}"')
        p.terminate()
    except Exception as e:
        print(f"Could not list microphones: {e}")
    print("="*30)
    print("To use a specific microphone, set MICROPHONE_INDEX in your .env file.")
    print("="*30)

if __name__ == '__main__':
    # A simple test to demonstrate the VoiceEngine
    list_audio_devices()
    
if __name__ == "__main__":
    print("Testing VoiceEngine with enhanced features...")
    print("Press Ctrl+C to stop.\n")
    
    def on_speech(text):
        print(f"\n🎤 Heard: '{text}'")
        if "exit" in text.lower() or "stop" in text.lower():
            print("Exit command detected!")
            engine.stop()
    
    # Initialize engine with continuous listening (no wake word)
    engine = VoiceEngine(wake_word=None, transcript_callback=on_speech)
    
    # Test speaking
    engine.speak("Voice engine test. Enhanced microphone and faster speech active.")
    
    # Start listening
    print("\n🎤 Listening... (say 'exit' or 'stop' to quit)")
    engine.start()
    
    try:
        # Keep running
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n\nStopping...")
    finally:
        engine.stop()
        print("Voice engine stopped.")
        print("Test finished.")

