"""
JARVIS Expo Demo Suite - Full Showcase for Science/IoT Expo
============================================================
Features:
  - Sensor alert system (PIR, Ultrasonic, MQ-3, DHT, IR)
  - Visitor auto-greeting with gesture + voice + LCD
  - Full expo showcase routine (sensor readings, movement, gestures)
  - Voice + gesture combos (speak while gesturing)
  - Real-time LCD status display
  - Combination reactions to sensor events
"""
from __future__ import annotations

import time
import threading
from typing import Optional, Callable

try:
    from langchain_core.tools import tool
except ImportError:
    try:
        from langchain.tools import tool
    except ImportError:
        def tool(func):
            return func


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_display():
    try:
        from actuators.display import display
        return display
    except Exception:
        return None


def _get_sensor_manager():
    for mod_name in ('main', 'web_ui'):
        try:
            import importlib
            _m = importlib.import_module(mod_name)
            sm = getattr(_m, 'sensor_manager', None)
            if sm is not None:
                return sm
        except Exception:
            pass
    return None


def _get_body_language():
    try:
        from core.body_language import body_language_engine
        return body_language_engine
    except Exception:
        return None


def _get_motors():
    try:
        from tools.motor_tools import motor_controller
        return motor_controller
    except Exception:
        return None


def _get_servo_controller():
    try:
        from actuators.multi_servo_controller import multi_servo_controller
        return multi_servo_controller
    except Exception:
        return None


# Flag to prevent double-speak: set True when a tool speaks during execution,
# checked by web_ui before speaking the LLM response.
_tool_spoke = False

def _speak(text: str, blocking=True):
    """Speak text via the real voice engine (gTTS) or espeak fallback."""
    global _tool_spoke
    _tool_spoke = True
    # Primary: use the global voice_engine from main.py or web_ui.py
    for mod_name in ('main', 'web_ui'):
        try:
            import importlib
            _mod = importlib.import_module(mod_name)
            ve = getattr(_mod, 'voice_engine', None)
            if ve and hasattr(ve, 'speak'):
                if blocking:
                    ve.speak(text)
                else:
                    threading.Thread(target=ve.speak, args=(text,), daemon=True).start()
                return
        except Exception:
            pass
    print(f"[EXPO] No voice engine available for: {text}")


def _lcd_show(line1: str, line2: str = "", face: str = None):
    d = _get_display()
    if not d:
        return
    try:
        d.clear()
        d.write_text(line1[:16], row=0, col=0)
        if line2:
            d.write_text(line2[:16], row=1, col=0)
        if face:
            d.show_face(face)
    except Exception as e:
        print(f"[LCD] {e}")


def _gesture(name: str, parallel=False, blocking=False):
    bl = _get_body_language()
    if not bl:
        return
    try:
        if parallel and hasattr(bl, 'perform_parallel_gesture'):
            bl.perform_parallel_gesture(name, blocking=blocking)
        else:
            bl.perform_gesture(name, blocking=blocking)
    except Exception as e:
        print(f"[GESTURE] {name} error: {e}")


def _gesture_and_speak(gesture: str, text: str, parallel=False):
    """Perform gesture and speak simultaneously."""
    def do_gesture():
        _gesture(gesture, parallel=parallel, blocking=True)

    g_thread = threading.Thread(target=do_gesture, daemon=True)
    g_thread.start()
    _speak(text, blocking=True)
    g_thread.join(timeout=5.0)


def _perform_stunt_show() -> None:
    """Short stunt show: synced dance arms plus a quick chassis spin when motors are available."""
    motors = _get_motors()

    def _gesture_run():
        _gesture("dance_sync", parallel=True, blocking=True)

    gesture_thread = threading.Thread(target=_gesture_run, daemon=True)
    gesture_thread.start()

    if motors:
        try:
            motors.spin_360(speed=72, direction="right", duration=0.95)
            time.sleep(0.08)
            motors.spin_360(speed=68, direction="left", duration=0.55)
            motors.stop()
        except Exception as e:
            print(f"[STUNT] motor stunt error: {e}")

    gesture_thread.join(timeout=4.0)


# ─────────────────────────────────────────────────────────────────────────────
# Visitor Greeting (PIR triggered or manual)
# ─────────────────────────────────────────────────────────────────────────────

def do_visitor_greeting(visitor_number: int = 1):
    """Full visitor greeting: gesture + voice + LCD simultaneously."""
    greetings = [
        ("Namaste! Welcome! Main JARVIS hoon, aapka AI assistant!",
         "namaste_sync"),
        ("Hello! Great to see you! Main aapki madad ke liye hoon!",
         "greeting_wave"),
        ("Welcome, welcome! Main JARVIS hoon. Kuch bhi poocho ya demo dekho!",
         "salute"),
    ]
    text, gesture = greetings[(visitor_number - 1) % len(greetings)]

    _lcd_show("Welcome!", "I am JARVIS", "happy")
    print(f"[EXPO] Greeting visitor #{visitor_number}: {text}")
    _web_log(f"👋 {text}", "info")
    _gesture_and_speak(gesture, text, parallel=True)
    time.sleep(0.3)
    _lcd_show("Ask me anything!", "or say 'demo'", "happy")


# ─────────────────────────────────────────────────────────────────────────────
# Web UI logging helper
# ─────────────────────────────────────────────────────────────────────────────

def _web_log(msg: str, tag: str = "info"):
    """Push a message to the web UI log buffer (if web_ui is running)."""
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


# ─────────────────────────────────────────────────────────────────────────────
# Alert Handlers — Smart Hinglish Proactive Alerts
# ─────────────────────────────────────────────────────────────────────────────

_alert_cooldowns = {}  # alert_type -> last_triggered_time

# Watch mode flags (user can toggle via voice commands)
_watch_config = {
    "human_alert": True,      # Alert on human activity (PIR)
    "gas_alert": True,         # Alert on gas/alcohol detection
    "temp_alert": True,        # Proactive temperature advice
    "obstacle_alert": True,    # Alert on close obstacles
    "security_mode": False,    # Security mode — loud alerts on any motion
}


def _check_cooldown(alert_type: str, cooldown_s: float = 8.0) -> bool:
    """Returns True if alert can fire (cooldown elapsed)."""
    now = time.time()
    if now - _alert_cooldowns.get(alert_type, 0) >= cooldown_s:
        _alert_cooldowns[alert_type] = now
        return True
    return False


def handle_obstacle_alert(distance_cm: float):
    """Called when ultrasonic detects close obstacle."""
    if not _watch_config["obstacle_alert"]:
        return
    if not _check_cooldown("obstacle", 5.0):
        return
    print(f"[ALERT] Obstacle at {distance_cm:.0f}cm!")
    motors = _get_motors()
    if motors:
        try:
            motors.stop()
        except Exception:
            pass
    _lcd_show(f"OBSTACLE!", f"{distance_cm:.0f}cm - STOP", "thinking")
    _web_log(f"⚠️ Obstacle detected at {distance_cm:.0f}cm!", "warning")


def handle_motion_alert(auto_greet: bool = True):
    """Called when PIR detects motion — smart human detection."""
    if not _watch_config["human_alert"]:
        return

    # Security mode — loud alert
    if _watch_config["security_mode"]:
        if not _check_cooldown("security_motion", 8.0):
            return
        _lcd_show("SECURITY!", "MOTION DETECTED", "thinking")
        _web_log("🚨 SECURITY: Human activity detected!", "risk")
        return

    # Normal mode — friendly greeting
    if not _check_cooldown("pir_motion", 10.0):
        return
    print("[ALERT] PIR motion detected!")
    _lcd_show("Motion Detected", "Hello there!", "happy")
    _web_log("👋 Human activity detected — greeting visitor", "info")
    if auto_greet:
        import random
        visitor_num = random.randint(1, 3)
        do_visitor_greeting(visitor_num)


def handle_alcohol_alert(level: str = "detected"):
    """Called when MQ-3 detects alcohol vapor — proactive safety advice."""
    if not _watch_config["gas_alert"]:
        return
    if not _check_cooldown("alcohol", 15.0):
        return
    print(f"[ALERT] Alcohol vapor {level}!")
    _lcd_show("ALCOHOL ALERT!", "Vapor Detected", "thinking")
    _web_log("🔴 Alcohol vapor detected! Please ventilate.", "risk")
    _lcd_show("VENTILATE NOW!", "Open Windows!", "thinking")


def handle_temperature_alert(temp_c: float, humidity: float):
    """Called when DHT reads unusual temperature — proactive advice like a butler."""
    if not _watch_config["temp_alert"]:
        return
    if not _check_cooldown("temperature", 30.0):
        return

    if temp_c > 38:
        msg = (f"Sir! Room temperature bahut zyada hai — {temp_c:.1f} degrees! "
               f"AC ya fan chala lo. Humidity {humidity:.0f} percent hai. Please hydrated raho!")
        _lcd_show(f"TEMP:{temp_c:.0f}C HIGH", f"Hum:{humidity:.0f}% FAN ON", "thinking")
        _web_log(f"🌡️ HIGH TEMP: {temp_c:.1f}°C — advising to cool down", "risk")
    elif temp_c > 33:
        msg = (f"Sir, room temperature thoda high ho raha hai — {temp_c:.1f} degrees. "
               f"Fan chalana chahiye, comfortable nahi lagega.")
        _lcd_show(f"Temp:{temp_c:.0f}C WARM", f"Hum:{humidity:.0f}%", "thinking")
        _web_log(f"🌡️ Warm: {temp_c:.1f}°C — suggesting fan", "warning")
    elif temp_c < 10:
        msg = (f"Sir, temperature bahut kam hai — {temp_c:.1f} degrees! "
               f"Room heater on karo ya warm kapde pehen lo!")
        _lcd_show(f"TEMP:{temp_c:.0f}C LOW!", f"Hum:{humidity:.0f}% COLD", "thinking")
        _web_log(f"🥶 LOW TEMP: {temp_c:.1f}°C — advising to warm up", "risk")
    elif temp_c < 18:
        msg = (f"Sir, thanda ho raha hai — {temp_c:.1f} degrees. "
               f"Agar uncomfortable lage to heater on kar lo.")
        _lcd_show(f"Temp:{temp_c:.0f}C Cool", f"Hum:{humidity:.0f}%", "thinking")
        _web_log(f"❄️ Cool: {temp_c:.1f}°C — suggesting heater", "warning")


def handle_ir_obstacle_alert(side: str):
    """Called when IR sensor detects obstacle on left/right."""
    if not _watch_config["obstacle_alert"]:
        return
    if not _check_cooldown(f"ir_{side}", 3.0):
        return
    motors = _get_motors()
    if motors:
        try:
            motors.stop()
        except Exception:
            pass
    _lcd_show(f"IR: {side.upper()} BLOCK", "Adjusting path", "thinking")
    _web_log(f"⚠️ IR obstacle on {side} side", "warning")
    print(f"[ALERT] IR obstacle on {side}")


# ─────────────────────────────────────────────────────────────────────────────
# Sensor Alert Monitor (background thread)
# ─────────────────────────────────────────────────────────────────────────────

class SensorAlertMonitor:
    def __init__(self):
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._pir_auto_greet = True
        self._visitor_count = 0
        self._active_alert_threads = 0
        self._alert_thread_lock = threading.Lock()

    def start(self, pir_auto_greet: bool = True) -> str:
        if self._running:
            return "Alert monitor already running."
        self._pir_auto_greet = pir_auto_greet
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()
        self._running = True
        print("[EXPO] Sensor alert monitor started.")
        return "Sensor alert monitor active. JARVIS will react to all sensor events."

    def stop(self) -> str:
        if not self._running:
            return "Alert monitor not running."
        self._stop_event.set()
        self._running = False
        print("[EXPO] Sensor alert monitor stopped.")
        return "Alert monitor stopped."

    def is_running(self) -> bool:
        return self._running

    def _monitor_loop(self):
        sensor_mgr = None
        # Wait up to 10s for sensor_manager to be available
        for _ in range(20):
            sensor_mgr = _get_sensor_manager()
            if sensor_mgr:
                break
            time.sleep(0.5)

        if not sensor_mgr:
            print("[EXPO] Alert monitor: sensor_manager not available.")
            self._running = False
            return

        prev_pir = False
        prev_ir_l = False
        prev_ir_r = False

        def _guarded_thread(target, args=()):
            """Spawn alert handler only if fewer than 3 are running."""
            with self._alert_thread_lock:
                if self._active_alert_threads >= 3:
                    return  # Skip — too many alerts in progress
                self._active_alert_threads += 1
            def _wrapper():
                try:
                    target(*args)
                finally:
                    with self._alert_thread_lock:
                        self._active_alert_threads -= 1
            threading.Thread(target=_wrapper, daemon=True).start()

        while not self._stop_event.is_set():
            try:
                r = sensor_mgr.get_all_readings()

                # PIR motion — SensorManager returns last_motion_timestamp
                ts = r.get('last_motion_timestamp')
                pir_now = bool(ts and (time.time() - float(ts)) < 1.5)
                if pir_now and not prev_pir:
                    self._visitor_count += 1
                    _guarded_thread(handle_motion_alert, (self._pir_auto_greet,))
                prev_pir = pir_now

                # Ultrasonic obstacle
                dist = r.get('distance_cm')
                if dist is not None and float(dist) < 20:
                    _guarded_thread(handle_obstacle_alert, (float(dist),))

                # MQ-3 alcohol
                alcohol = r.get('alcohol_detected', False)
                if alcohol:
                    _guarded_thread(handle_alcohol_alert)

                # DHT temperature — proactive alerts for warm/cool/extreme
                temp = r.get('temperature_c')
                hum = r.get('humidity_percent', 50)
                if temp is not None:
                    t = float(temp)
                    if t > 33 or t < 18:
                        _guarded_thread(handle_temperature_alert, (t, float(hum)))

                # IR obstacle
                ir_l = bool(r.get('ir_left_blocked', False))
                ir_r = bool(r.get('ir_right_blocked', False))
                if ir_l and not prev_ir_l:
                    _guarded_thread(handle_ir_obstacle_alert, ("left",))
                if ir_r and not prev_ir_r:
                    _guarded_thread(handle_ir_obstacle_alert, ("right",))
                prev_ir_l = ir_l
                prev_ir_r = ir_r

            except Exception as e:
                print(f"[EXPO] Monitor error: {e}")

            time.sleep(0.5)


# ─────────────────────────────────────────────────────────────────────────────
# Expo Showcase Sequence
# ─────────────────────────────────────────────────────────────────────────────

class ExpoShowcase:
    def __init__(self):
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def is_running(self) -> bool:
        return self._running

    def start(self) -> str:
        if self._running:
            return "Expo demo already running."
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_showcase, daemon=True)
        self._thread.start()
        self._running = True
        return "Expo showcase started! Watch JARVIS demonstrate all features."

    def stop(self) -> str:
        if not self._running:
            return "Demo not running."
        self._stop_event.set()
        self._running = False
        return "Expo demo stopped."

    def _check_stop(self) -> bool:
        return self._stop_event.is_set()

    def _run_showcase(self):
        try:
            sensor_mgr = _get_sensor_manager()
            motors = _get_motors()
            servo_ctrl = _get_servo_controller()

            print("\n" + "=" * 60)
            print("  JARVIS EXPO SHOWCASE DEMO")
            print("=" * 60)

            # ── Step 1: Introduction ──
            _lcd_show("JARVIS EXPO", "AI IoT Robot", "happy")
            _gesture_and_speak("namaste_sync",
                "Namaste! I am JARVIS, an AI-powered IoT robot. Let me show you what I can do!",
                parallel=True)
            if self._check_stop(): return
            time.sleep(0.5)

            # ── Step 2: Sensor Showcase ──
            _lcd_show("SENSOR CHECK", "Reading all...", "thinking")
            _speak("Let me read all my sensors for you.", blocking=True)

            if sensor_mgr and not self._check_stop():
                r = sensor_mgr.get_all_readings()

                # Temperature
                temp = r.get('temperature_c', 'N/A')
                hum = r.get('humidity_percent', 'N/A')
                if temp != 'N/A':
                    _lcd_show(f"Temp: {float(temp):.1f}C", f"Humidity:{float(hum):.0f}%")
                    _speak(f"Current temperature is {float(temp):.1f} degrees Celsius. Humidity is {float(hum):.0f} percent.", blocking=True)
                    if self._check_stop(): return
                    time.sleep(0.3)

                # Ultrasonic distance
                dist = r.get('distance_cm', 'N/A')
                if dist != 'N/A':
                    _lcd_show("Ultrasonic", f"Distance:{float(dist):.0f}cm")
                    _speak(f"My ultrasonic sensor detects the nearest object at {float(dist):.0f} centimetres.", blocking=True)
                    if self._check_stop(): return
                    time.sleep(0.3)

                # PIR
                ts = r.get('last_motion_timestamp')
                pir = bool(ts and (time.time() - float(ts)) < 5)
                _lcd_show("PIR Sensor", "Motion:"  + ("YES!" if pir else "clear"))
                _speak("My PIR motion sensor is active. I can detect when someone enters the room.", blocking=True)
                if self._check_stop(): return
                time.sleep(0.3)

                # MQ-3
                alc = r.get('alcohol_detected', False)
                _lcd_show("MQ-3 Alcohol", "Status: " + ("ALERT!" if alc else "Clean"))
                _speak("My MQ-3 sensor is currently configured for alcohol vapor detection.", blocking=True)
                if self._check_stop(): return
                time.sleep(0.3)

                # IR obstacles
                ir_l = r.get('ir_left_blocked', False)
                ir_r = r.get('ir_right_blocked', False)
                _lcd_show("IR Sensors", f"L:{int(ir_l)} R:{int(ir_r)}")
                _speak("My infrared sensors detect obstacles on both sides to prevent collisions.", blocking=True)
                if self._check_stop(): return
                time.sleep(0.3)

            # ── Step 3: Head Scan ──
            _lcd_show("NECK SCAN", "Looking around...")
            _speak("I can rotate my head to scan the environment.", blocking=True)

            if servo_ctrl and not self._check_stop():
                for angle in [60, 100, 130, 100]:
                    if self._check_stop(): break
                    try:
                        servo_ctrl.set_angle('neck', angle)
                    except Exception:
                        pass
                    _lcd_show(f"Looking:{angle}deg", "Scanning...")
                    time.sleep(0.4)
                    try:
                        servo_ctrl.detach('neck')
                    except Exception:
                        pass

            if self._check_stop(): return

            # ── Step 4: Gesture Display ──
            _lcd_show("GESTURES", "Watch my arms!")
            _speak("I have servo-controlled arms. Watch these gestures!", blocking=True)
            time.sleep(0.3)

            _lcd_show("Namaste!", "Traditional greet")
            _gesture_and_speak("namaste_sync", "Namaste!", parallel=True)
            if self._check_stop(): return
            time.sleep(0.3)

            _lcd_show("Wave Hello!", "Greeting you")
            _gesture_and_speak("greeting_wave", "Hello there, welcome!", parallel=False)
            if self._check_stop(): return
            time.sleep(0.3)

            _lcd_show("Celebrate!", "Party time!")
            _gesture_and_speak("celebrate_sync", "Yes! This is how I celebrate good news!", parallel=True)
            if self._check_stop(): return
            time.sleep(0.3)

            # ── Step 5: Movement Demo ──
            if motors and not self._check_stop():
                _lcd_show("MOTOR DEMO", "Moving forward")
                _speak("I can also move! Watch me go forward.", blocking=True)
                try:
                    motors.forward(speed=60, duration=1.0)
                    time.sleep(0.3)
                    if self._check_stop(): return
                    _lcd_show("Turning right", "Rotation demo")
                    motors.right(speed=60, duration=0.7)
                    time.sleep(0.3)
                    if self._check_stop(): return
                    _lcd_show("Turning back", "Going home")
                    motors.left(speed=60, duration=0.7)
                    time.sleep(0.3)
                    motors.stop()
                except Exception as e:
                    print(f"[EXPO] Motor demo error: {e}")

            if self._check_stop(): return

            # ── Step 6: AI Feature ──
            _lcd_show("AI BRAIN", "Gemini + Vosk")
            _speak("My brain uses Google Gemini AI for intelligence, and Vosk for offline voice recognition. I understand both English and Hindi!", blocking=True)
            _gesture("nod", blocking=True)
            if self._check_stop(): return

            # ── Step 7: Finale ──
            _lcd_show("DEMO COMPLETE!", "Ask me anything!", "happy")
            _gesture_and_speak("celebrate_sync",
                "That concludes my demonstration! I can answer your questions, read sensors, move autonomously, and react to the environment. Feel free to interact with me!",
                parallel=True)

            print("=" * 60)
            print("  JARVIS EXPO SHOWCASE COMPLETE")
            print("=" * 60)

        except Exception as e:
            print(f"[EXPO] Showcase error: {e}")
            import traceback
            traceback.print_exc()
        finally:
            self._running = False
            try:
                _get_motors().stop()
            except Exception:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# AI Pet Behavior Engine
# ─────────────────────────────────────────────────────────────────────────────

class AIPetBehavior:
    """
    Autonomous AI pet behavior engine — like a smart dog butler.
    JARVIS proactively monitors environment and speaks Hinglish:
      - Follows user presence using PIR+ultrasonic (like a dog)
    - Alerts on alcohol vapor detection with safety advice
      - Proactive temperature advice ("AC chala lo", "heater on karo")
      - Security watch mode — alerts on human activity
      - Periodically looks around (neck scan), shows mood on LCD
    """
    IDLE_PHRASES = [
        "All systems nominal, Sir. Sab theek hai.",
        "Standing by, Sir. Environment monitor kar raha hoon.",
        "Ready and alert, Sir. Kuch bhi bolo.",
        "Sensors green, Sir. Sab normal hai.",
        "I'm here if you need me, Sir.",
    ]
    CURIOUS_PHRASES = [
        "Sir, koi aa raha hai! Let me check.",
        "Hmm, kuch mere paas hai. Interesting!",
        "Object detected! Dekhta hoon kya hai.",
    ]
    HAPPY_TEMP_PHRASES = [
        "Temperature comfortable hai Sir, perfect weather!",
        "Nice and cozy! Maza aa raha hai, Sir!",
    ]
    HOT_PHRASES = [
        "Sir, garmi badh rahi hai! Fan ya AC chala lo, comfortable nahi rahega.",
        "Sir, temperature high hai. Cooling on karna chahiye.",
    ]
    COLD_PHRASES = [
        "Sir, thanda ho raha hai! Heater on karo ya warm kapde pehen lo.",
        "Brr! Temperature down hai Sir, heater lagao!",
    ]
    GAS_PHRASES = [
        "Sir, alcohol vapor detect hua hai. Windows kholo aur room ventilate karo.",
        "Alert Sir, MQ-3 ne alcohol vapor pick kiya hai. Please ventilation on karo.",
    ]
    FOLLOW_PHRASES = [
        "Main yahan hoon Sir, aapke saath!",
        "Following you, Sir!",
        "Peeche peeche aa raha hoon!",
    ]

    def __init__(self):
        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_idle_time = 0
        self._last_neck_scan = 0
        self._last_mood_display = 0
        self._last_curious = 0
        self._last_temp_comment = 0
        self._last_gas_comment = 0
        self._last_follow_bark = 0
        self._prev_dist = None

    def start(self):
        if self._running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._running = True
        print("[PET] AI pet behavior engine started.")

    def stop(self):
        self._stop_event.set()
        self._running = False

    def is_running(self):
        return self._running

    def _run(self):
        import random
        sensor_mgr = None
        for _ in range(30):
            sensor_mgr = _get_sensor_manager()
            if sensor_mgr:
                break
            time.sleep(1.0)
        if not sensor_mgr:
            print("[PET] No sensor_manager found. Pet behavior disabled.")
            self._running = False
            return

        print("[PET] Sensor manager found. AI pet is alive!")

        while not self._stop_event.is_set():
            try:
                now = time.time()
                r = sensor_mgr.get_all_readings(quick_mode=True)

                dist = r.get('distance_cm')
                temp = r.get('temperature_c')
                hum = r.get('humidity_percent', 50)
                alc = r.get('alcohol_detected', False)
                ir_l = r.get('ir_left_blocked', False)
                ir_r = r.get('ir_right_blocked', False)
                _pir_ts = r.get('last_motion_timestamp')
                motion_fresh = bool(_pir_ts and (now - float(_pir_ts)) < 2.0)

                bl = _get_body_language()

                # ── 1. Curious — object suddenly close (like a dog noticing)
                if dist is not None:
                    d = float(dist)
                    if d < 25 and (self._prev_dist is None or self._prev_dist >= 25):
                        if now - self._last_curious > 15.0:
                            self._last_curious = now
                            phrase = random.choice(self.CURIOUS_PHRASES)
                            _lcd_show(f"Dist:{d:.0f}cm", "Curious!", "thinking")
                            _web_log(f"🐕 Curious: object at {d:.0f}cm", "info")
                            threading.Thread(
                                target=_speak, args=(phrase, True),
                                daemon=True
                            ).start()
                    self._prev_dist = d

                # ── 2. Periodic neck scan — DISABLED (was causing repetitive servo movement)
                # Neck only moves on explicit user commands now.

                # ── 3. Alcohol proactive alert (every 60s while detected)
                if alc and now - self._last_gas_comment > 60:
                    self._last_gas_comment = now
                    phrase = random.choice(self.GAS_PHRASES)
                    _lcd_show("ALCOHOL!", "Ventilate!", "thinking")
                    _web_log("🔴 Alcohol vapor detected — proactive alert", "risk")
                    threading.Thread(
                        target=_speak, args=(phrase, True),
                        daemon=True
                    ).start()

                # ── 4. Temperature proactive advice (every 5 mins)
                if temp is not None and now - self._last_temp_comment > 300:
                    t = float(temp)
                    h = float(hum)
                    if t > 33:
                        self._last_temp_comment = now
                        phrase = random.choice(self.HOT_PHRASES)
                        _lcd_show(f"HOT {t:.0f}C", f"Hum:{h:.0f}%", "thinking")
                        _web_log(f"🌡️ Hot: {t:.1f}°C — advising cooling", "warning")
                        threading.Thread(
                            target=_speak, args=(phrase, True),
                            daemon=True
                        ).start()
                    elif t < 18:
                        self._last_temp_comment = now
                        phrase = random.choice(self.COLD_PHRASES)
                        _lcd_show(f"COLD {t:.0f}C", f"Hum:{h:.0f}%", "thinking")
                        _web_log(f"❄️ Cold: {t:.1f}°C — advising warmth", "warning")
                        threading.Thread(
                            target=_speak, args=(phrase, True),
                            daemon=True
                        ).start()
                    elif 22 <= t <= 28 and now - self._last_temp_comment > 600:
                        self._last_temp_comment = now
                        _lcd_show(f"T:{t:.1f}C", "Perfect!", "happy")
                        _web_log(f"✅ Comfortable: {t:.1f}°C", "info")

                # ── 5. Follow behavior — when motion + close range
                if motion_fresh and dist is not None and float(dist) < 60:
                    if now - self._last_follow_bark > 15:
                        self._last_follow_bark = now
                        phrase = random.choice(self.FOLLOW_PHRASES)
                        _lcd_show("Following!", f"D:{float(dist):.0f}cm", "happy")
                        threading.Thread(
                            target=_speak, args=(phrase, True), daemon=True
                        ).start()

                # ── 6. Heartbeat mood display (every 10s)
                if now - self._last_mood_display > 10:
                    self._last_mood_display = now
                    if alc:
                        face, mood = "thinking", "Gas Alert!"
                    elif dist is not None and float(dist) < 15:
                        face, mood = "thinking", "Close range!"
                    elif motion_fresh:
                        face, mood = "happy", "Hi there!"
                    elif temp is not None and float(temp) > 33:
                        face, mood = "thinking", "Too hot!"
                    elif temp is not None and float(temp) < 18:
                        face, mood = "thinking", "Too cold!"
                    elif temp is not None and 22 <= float(temp) <= 28:
                        face, mood = "happy", "All good!"
                    else:
                        face, mood = "happy", "Listening..."
                    _lcd_show("JARVIS Pet", mood, face)

                # ── 7. Periodic idle phrase (every 5 mins) — speak only, no servo
                if now - self._last_idle_time > 300:
                    self._last_idle_time = now
                    phrase = random.choice(self.IDLE_PHRASES)
                    threading.Thread(
                        target=_speak, args=(phrase, True), daemon=True
                    ).start()

            except Exception as e:
                print(f"[PET] behavior error: {e}")

            time.sleep(1.0)

    def _do_neck_scan(self):
        """Slowly scan left and right like a curious pet."""
        bl = _get_body_language()
        if bl and bl.is_gesturing:
            return
        sc = _get_servo_controller()
        if not sc:
            return
        try:
            lock = sc.get_lock('neck')
            if lock and not lock.acquire(blocking=False):
                return  # busy, skip
            try:
                _lcd_show("Scanning...", "Looking around", "thinking")
                for angle in [65, 100, 125, 100]:
                    if self._stop_event.is_set():
                        break
                    sc.get_servo('neck').set_angle(angle)
                    time.sleep(0.4)
                    sc.get_servo('neck').detach()
            finally:
                if lock:
                    lock.release()
        except Exception as e:
            print(f"[PET] neck scan error: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Singletons
# ─────────────────────────────────────────────────────────────────────────────

_alert_monitor = SensorAlertMonitor()
_showcase = ExpoShowcase()
_pet_behavior = AIPetBehavior()

# ─────────────────────────────────────────────────────────────────────────────
# LangChain Tool Wrappers
# ─────────────────────────────────────────────────────────────────────────────

@tool
def start_expo_demo(_: str = "") -> str:
    """Start the comprehensive expo showcase demonstrating all JARVIS capabilities including sensors, gestures, movement, and AI."""
    return _showcase.start()


@tool
def stop_expo_demo(_: str = "") -> str:
    """Stop the expo demonstration."""
    return _showcase.stop()


@tool
def get_expo_demo_status(_: str = "") -> str:
    """Check current expo demo and alert monitor status."""
    return (f"Showcase: {'running' if _showcase.is_running() else 'stopped'} | "
            f"Alert monitor: {'active' if _alert_monitor.is_running() else 'inactive'}")


@tool
def start_alert_monitor(_: str = "") -> str:
    """Start the sensor alert monitoring system. JARVIS will automatically react to PIR motion (greet visitors), obstacles, alcohol detection, and temperature extremes."""
    return _alert_monitor.start(pir_auto_greet=True)


@tool
def stop_alert_monitor(_: str = "") -> str:
    """Stop the sensor alert monitoring system."""
    return _alert_monitor.stop()


@tool
def greet_visitor(visitor_number: str = "1") -> str:
    """Greet a visitor with a full namaste gesture, voice welcome, and LCD display. Optionally pass visitor number (1/2/3) for variety."""
    try:
        num = int(visitor_number)
    except Exception:
        num = 1
    threading.Thread(target=do_visitor_greeting, args=(num,), daemon=True).start()
    return f"Greeting visitor #{num} with namaste gesture and welcome message!"


@tool
def showcase_sensors(_: str = "") -> str:
    """Read all sensors and announce each one with voice and LCD display - perfect for expo demonstrations."""
    try:
        sensor_mgr = _get_sensor_manager()
        if not sensor_mgr:
            return "Sensor manager not available."

        r = sensor_mgr.get_all_readings()
        parts = []
        
        temp = r.get('temperature_c')
        hum = r.get('humidity_percent')
        dist = r.get('distance_cm')
        _pir_ts = r.get('last_motion_timestamp')
        pir = bool(_pir_ts and (time.time() - float(_pir_ts)) < 5)
        alc = r.get('alcohol_detected', False)
        ir_l = r.get('ir_left_blocked', False)
        ir_r = r.get('ir_right_blocked', False)

        def _announce():
            if temp is not None:
                _lcd_show(f"Temp:{float(temp):.1f}C",
                          f"Humidity:{float(hum or 0):.0f}%")
                _speak(f"Temperature: {float(temp):.1f} degrees. Humidity: {float(hum or 0):.0f} percent.", blocking=True)
                time.sleep(0.5)
            if dist is not None:
                _lcd_show("Ultrasonic", f"Dist: {float(dist):.0f}cm")
                _speak(f"Ultrasonic distance: {float(dist):.0f} centimetres.", blocking=True)
                time.sleep(0.5)
            _lcd_show("PIR Sensor", "Motion: " + ("YES" if pir else "None"))
            _speak(f"PIR motion sensor: {'Motion detected!' if pir else 'No motion.'}", blocking=True)
            time.sleep(0.4)
            _lcd_show("MQ-3 Gas", "Alcohol: " + ("ALERT" if alc else "Clear"))
            _speak(f"MQ-3 alcohol sensor: {'Alert! Alcohol detected!' if alc else 'Air is clean.'}", blocking=True)
            time.sleep(0.4)
            _lcd_show("IR Sensors", f"L:{int(ir_l)} R:{int(ir_r)}")
            _speak(f"Infrared sensors: Left {'blocked' if ir_l else 'clear'}, Right {'blocked' if ir_r else 'clear'}.", blocking=True)
            _lcd_show("All Sensors OK", "6/6 Operational", "happy")

        threading.Thread(target=_announce, daemon=True).start()

        if temp is not None:
            parts.append(f"Temp: {float(temp):.1f}°C, Hum: {float(hum or 0):.0f}%")
        if dist is not None:
            parts.append(f"Distance: {float(dist):.0f}cm")
        parts.append(f"PIR: {'motion' if pir else 'clear'}")
        parts.append(f"Alcohol: {'ALERT' if alc else 'clear'}")
        parts.append(f"IR L:{int(ir_l)} R:{int(ir_r)}")

        return "Sensor showcase started! " + " | ".join(parts)
    except Exception as e:
        return f"Sensor showcase error: {e}"


@tool
def perform_combo(combo_name: str) -> str:
    """
    Perform a combined voice + gesture + LCD combo routine.
    Available combos: 'namaste', 'celebrate', 'alert', 'bow', 'dance', 'excited', 'introduce', 'stunt'
    """
    combos = {
        "namaste": ("namaste_sync",
                    "Namaste! Welcome!",
                    "Namaste! I am JARVIS, your AI assistant. Welcome!",
                    True),
        "celebrate": ("celebrate_sync",
                      "Woohoo!", "Yes! We did it! Excellent work!",
                      True),
        "alert": ("alert",
                  "ALERT!", "Attention! Alert triggered! Please check the situation!",
                  False),
        "bow": ("bow_deep",
                "Respecting you", "With great respect, I bow before you.",
                False),
        "dance": ("dance_sync",
                  "Dance time!", "Let me show you my dance moves!",
              True),
        "excited": ("excited",
                    "So excited!", "This is amazing! I am so excited to meet you!",
                    False),
        "introduce": ("salute",
                      "I am JARVIS", "I am JARVIS - Just A Rather Very Intelligent System. How can I assist you today?",
                      False),
    }

    key = combo_name.lower().strip()
    if key not in combos:
        return (f"Unknown combo '{combo_name}'. Available: {', '.join(combos.keys())}")

    if key == "stunt":
        def _run_stunt():
            _lcd_show("STUNT MODE", "Watch this!", "happy")
            _speak("Stunt mode activated. Watch this, Sir!", blocking=False)
            _perform_stunt_show()

        threading.Thread(target=_run_stunt, daemon=True).start()
        return "Performing 'stunt' combo: synced dance plus chassis spin!"

    gesture, lcd_text, speech, parallel = combos[key]

    def _run():
        _lcd_show(lcd_text[:16], "", "happy")
        _gesture_and_speak(gesture, speech, parallel=parallel)

    threading.Thread(target=_run, daemon=True).start()
    return f"Performing '{key}' combo: gesture + voice + LCD!"


@tool
def lcd_status_display(_: str = "") -> str:
    """Show live sensor readings on the LCD display continuously for 30 seconds."""
    def _show_live():
        sm = _get_sensor_manager()
        if not sm:
            _lcd_show("No sensors", "Unavailable")
            return
        end = time.time() + 30
        tick = 0
        while time.time() < end:
            try:
                r = sm.get_all_readings()
                temp = r.get('temperature_c')
                dist = r.get('distance_cm')
                _ts = r.get('last_motion_timestamp')
                pir = bool(_ts and (time.time() - float(_ts)) < 5)

                if tick % 3 == 0 and temp is not None:
                    _lcd_show(f"T:{float(temp):.1f}C", f"D:{float(dist or 0):.0f}cm")
                elif tick % 3 == 1:
                    _lcd_show("PIR:" + ("MOTION!" if pir else "clear"),
                              "MQ3:" + ("ALERT" if r.get('alcohol_detected') else "OK"))
                else:
                    _lcd_show("IR L:" + str(int(r.get('ir_left_blocked', 0))),
                              "IR R:" + str(int(r.get('ir_right_blocked', 0))))
                tick += 1
            except Exception:
                pass
            time.sleep(2)
        _lcd_show("JARVIS Ready", "Listening...")

    threading.Thread(target=_show_live, daemon=True).start()
    return "LCD live sensor display started for 30 seconds."


@tool
def start_pet_mode(_: str = "") -> str:
    """Activate JARVIS AI pet mode - autonomous sensor-driven behavior: neck scanning, mood display, proximity curiosity, temperature reactions, idle conversation."""
    _pet_behavior.start()
    return "AI pet mode activated! JARVIS will now behave like an AI pet, reacting to all sensors autonomously."


@tool
def stop_pet_mode(_: str = "") -> str:
    """Deactivate JARVIS AI pet autonomous behavior mode."""
    _pet_behavior.stop()
    return "AI pet mode deactivated."


@tool
def enable_security_mode(_: str = "") -> str:
    """Enable security watch mode. JARVIS will loudly alert on ANY human activity detected by PIR. Use commands like 'jarvis koi human activity ho to alert karna', 'security mode on', 'watch mode on', 'guard mode'."""
    _watch_config["security_mode"] = True
    _watch_config["human_alert"] = True
    _web_log("🔒 Security mode ENABLED — will alert on any human activity", "risk")
    _speak("Security mode activated, Sir. Main kisi bhi human activity pe alert dunga!", blocking=False)
    _lcd_show("SECURITY MODE", "Watching...", "thinking")
    return "Security watch mode activated. JARVIS will alert on any human activity."


@tool
def disable_security_mode(_: str = "") -> str:
    """Disable security watch mode. Use 'security mode off', 'stop watching', 'guard mode off'."""
    _watch_config["security_mode"] = False
    _web_log("🔓 Security mode DISABLED", "info")
    return "Security mode deactivated. Back to normal greeting mode."


@tool
def enable_gas_watch(_: str = "") -> str:
    """Enable MQ-3 alcohol vapor monitoring. Legacy function name kept for compatibility with old commands."""
    _watch_config["gas_alert"] = True
    _web_log("🔴 Alcohol watch ENABLED", "info")
    return "Alcohol vapor monitoring enabled. JARVIS will alert when MQ-3 detects alcohol."


@tool
def enable_temp_watch(_: str = "") -> str:
    """Enable proactive temperature monitoring. JARVIS will advise about fan/AC/heater based on room temperature. Use 'temperature watch on', 'temp monitor on', 'room temperature bata'."""
    _watch_config["temp_alert"] = True
    _web_log("🌡️ Temperature watch ENABLED", "info")
    return "Temperature monitoring enabled. JARVIS will proactively advise: AC/fan when hot, heater when cold."


@tool
def get_watch_status(_: str = "") -> str:
    """Get current watch mode status — which alerts are active."""
    lines = []
    lines.append(f"Security mode: {'🔒 ON' if _watch_config['security_mode'] else '🔓 OFF'}")
    lines.append(f"Human alert: {'✅ ON' if _watch_config['human_alert'] else '❌ OFF'}")
    lines.append(f"Gas/smell alert: {'✅ ON' if _watch_config['gas_alert'] else '❌ OFF'}")
    lines.append(f"Temperature alert: {'✅ ON' if _watch_config['temp_alert'] else '❌ OFF'}")
    lines.append(f"Obstacle alert: {'✅ ON' if _watch_config['obstacle_alert'] else '❌ OFF'}")
    lines.append(f"Alert monitor: {'🟢 Running' if _alert_monitor.is_running() else '🔴 Stopped'}")
    lines.append(f"Pet mode: {'🟢 Running' if _pet_behavior.is_running() else '🔴 Stopped'}")
    return " | ".join(lines)


@tool
def configure_watch(setting: str) -> str:
    """Configure watch settings. Input: 'human on/off', 'gas on/off', 'temp on/off', 'obstacle on/off', 'security on/off', 'all on', 'all off'."""
    parts = setting.strip().lower().split()
    if len(parts) < 2:
        return "Format: 'human on', 'gas off', 'security on', 'all on', etc."

    key = parts[0]
    val = parts[1] in ('on', 'true', '1', 'yes', 'enable')

    mapping = {
        'human': 'human_alert',
        'gas': 'gas_alert',
        'smell': 'gas_alert',
        'temp': 'temp_alert',
        'temperature': 'temp_alert',
        'obstacle': 'obstacle_alert',
        'security': 'security_mode',
        'guard': 'security_mode',
    }

    if key == 'all':
        for k in _watch_config:
            _watch_config[k] = val
        return f"All watch settings set to {'ON' if val else 'OFF'}."

    config_key = mapping.get(key)
    if not config_key:
        return f"Unknown setting '{key}'. Use: human, gas, temp, obstacle, security, or all."
    _watch_config[config_key] = val
    return f"Watch setting '{key}' set to {'ON' if val else 'OFF'}."


# ─────────────────────────────────────────────────────────────────────────────
# Room Exploration — Autonomous room scan with motors + return
# ─────────────────────────────────────────────────────────────────────────────

class RoomExplorer:
    """Autonomous room exploration: move forward, scan, avoid obstacles, and return."""

    def __init__(self):
        self._exploring = False
        self._stop_event = threading.Event()
        self._thread = None
        self._start_heading = 100  # center

    def start(self):
        if self._exploring:
            return
        self._exploring = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._explore, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._exploring = False

    def is_exploring(self):
        return self._exploring

    def _explore(self):
        motors = _get_motors()
        sm = _get_sensor_manager()
        servo_ctrl = _get_servo_controller()
        neck_servo = servo_ctrl.get_servo('neck') if servo_ctrl else None
        neck_lock = servo_ctrl.get_lock('neck') if servo_ctrl else None

        _web_log("🔍 Room exploration shuru! Ghumta hoon aur dekhta hoon...", "info")
        _speak("Sir, room explore kar raha hoon. Ghumta hoon aur dekhta hoon!", blocking=False)
        _lcd_show("EXPLORING", "Room scan...", "thinking")

        move_log = []  # track moves for return: ('fwd', duration) or ('left'/'right', duration)

        try:
            for step in range(8):  # max 8 exploration steps
                if self._stop_event.is_set():
                    break

                # 1. Scan from current position
                scan_summary = ""
                if neck_servo and sm and neck_lock:
                    best_angle = 100
                    best_dist = 0
                    blocked = []
                    for angle in range(30, 145, 20):
                        if self._stop_event.is_set():
                            break
                        if neck_lock.acquire(blocking=True, timeout=2):
                            try:
                                neck_servo.set_angle(angle)
                                time.sleep(0.25)
                                dist = sm.get_ultrasonic_distance()
                                if dist and dist > best_dist:
                                    best_dist = dist
                                    best_angle = angle
                                if dist and dist < 20:
                                    blocked.append(angle)
                            finally:
                                neck_lock.release()

                    # re-center
                    if neck_lock.acquire(blocking=True, timeout=2):
                        try:
                            neck_servo.set_angle(100)
                        finally:
                            neck_lock.release()

                    scan_summary = f"Step {step+1}: best={best_angle}° {best_dist:.0f}cm, blocked={len(blocked)}"
                    _web_log(f"📍 {scan_summary}", "info")

                    # 2. Read sensors
                    readings = {}
                    try:
                        readings = sm.get_all_readings(quick_mode=True)
                    except Exception:
                        pass

                    temp = readings.get('temperature_c')
                    gas = readings.get('alcohol_detected', False)
                    if temp:
                        _web_log(f"🌡️ Yahan temperature: {temp:.1f}°C", "info")
                    if gas:
                        _web_log("⚠️ Gas detect hua yahan!", "risk")

                    # 3. Decide & move
                    if best_dist < 25:
                        # Dead end — turn around
                        _web_log("🚧 Rasta band hai, mud raha hoon", "warning")
                        if motors:
                            motors.left(speed=55, duration=0.8)
                            move_log.append(('right', 0.8))  # reverse is right
                        time.sleep(0.3)
                    else:
                        # Turn toward best angle then move forward
                        if best_angle < 70:
                            if motors:
                                motors.left(speed=50, duration=0.3)
                                move_log.append(('right', 0.3))
                        elif best_angle > 110:
                            if motors:
                                motors.right(speed=50, duration=0.3)
                                move_log.append(('left', 0.3))

                        # Move forward
                        fwd_time = min(0.6, best_dist / 200)
                        if motors:
                            motors.forward(speed=60, duration=fwd_time)
                            move_log.append(('fwd', fwd_time))
                        time.sleep(0.3)

                time.sleep(0.5)

            # 4. Return path (reverse the moves)
            _web_log("↩️ Wapas aa raha hoon Sir!", "info")
            _speak("Exploration done Sir, wapas aa raha hoon!", blocking=False)
            _lcd_show("RETURNING", "Coming back...", "happy")

            if motors:
                for action, dur in reversed(move_log):
                    if self._stop_event.is_set():
                        break
                    if action == 'fwd':
                        motors.backward(speed=55, duration=dur)
                    elif action == 'left':
                        motors.left(speed=50, duration=dur)
                    elif action == 'right':
                        motors.right(speed=50, duration=dur)
                    time.sleep(0.2)
                motors.stop()

            _web_log("✅ Wapas aa gaya Sir! Room explore ho gaya.", "info")
            _speak("Sir, wapas aa gaya! Room explore ho gaya.", blocking=False)
            _lcd_show("BACK HOME", "Explore done!", "happy")

        except Exception as e:
            _web_log(f"Explore error: {e}", "error")
            if motors:
                motors.stop()
        finally:
            self._exploring = False


_room_explorer = RoomExplorer()


@tool
def explore_room(_: str = "") -> str:
    """Autonomously explore the room — move around, scan with sensors, analyze environment, and return to start. Use: 'room explore karo', 'room dekho', 'ghumo', 'room analyze karo', 'explore the room'."""
    if _room_explorer.is_exploring():
        return "Already exploring, Sir. Ruko thoda!"
    _room_explorer.start()
    return "Room explore kar raha hoon Sir! Ghumta hoon, scan karta hoon, aur wapas aata hoon."


@tool
def stop_exploration(_: str = "") -> str:
    """Stop room exploration. Use: 'ruk jao', 'stop exploring', 'wapas aao'."""
    _room_explorer.stop()
    return "Exploration ruk gaya Sir, wapas aa raha hoon."


# ─────────────────────────────────────────────────────────────────────────────
# Vision / Webcam Tools
# ─────────────────────────────────────────────────────────────────────────────

def _get_vision():
    """Get vision agent, handling import errors gracefully."""
    try:
        from core.vision import vision_agent
        return vision_agent
    except Exception:
        return None


@tool
def capture_and_analyze(prompt: str = "Describe what you see in detail. Identify any people, objects, and the environment.") -> str:
    """Capture image from webcam and analyze using AI vision. Use: 'dekho kya hai', 'webcam se dekho', 'photo lo', 'kya dikh rha hai', 'analyze surroundings', 'capture image'."""
    vision = _get_vision()
    if not vision:
        return "Vision module not available Sir. Webcam connect karo pehle."
    try:
        _web_log("📸 Capturing image...", "info")
        _lcd_show("CAPTURING", "Say cheese!", "happy")
        frame = vision.capture_image()
        _web_log("🔍 AI se analyze kar raha hoon...", "info")
        result = vision.analyze_image(frame, prompt)
        _web_log(f"👁️ Vision: {result[:200]}", "info")
        _speak(f"Sir, ye dikh raha hai: {result[:150]}", blocking=False)
        return result
    except Exception as e:
        return f"Vision error: {e}. Webcam check karo Sir."


@tool
def identify_person(_: str = "") -> str:
    """Look through webcam and try to identify/describe any person visible. Use: 'kaun hai saamne', 'person identify karo', 'who is there'."""
    vision = _get_vision()
    if not vision:
        return "Vision not available Sir."
    try:
        frame = vision.capture_image()
        result = vision.analyze_image(frame, 
            "Describe the person you see. What are they wearing? What are they doing? "
            "Estimate their age and gender. If no person is visible, say so clearly.")
        _web_log(f"👤 Person: {result[:200]}", "info")
        return result
    except Exception as e:
        return f"Vision error: {e}"


@tool
def check_environment_visual(_: str = "") -> str:
    """Visually analyze the room/environment through webcam sensors. Use: 'room kaise lag rha hai', 'environment check karo visually', 'kya scene hai'."""
    vision = _get_vision()
    if not vision:
        return "Vision not available Sir."
    try:
        _web_log("👁️ Visually scanning environment...", "info")
        frame = vision.capture_image()
        result = vision.analyze_image(frame,
            "Analyze this room/environment. Describe: "
            "1. What room is this? "
            "2. How many people are visible? "
            "3. Any notable objects? "
            "4. Is it clean or messy? "
            "5. Lighting conditions. "
            "Keep it conversational and brief.")
        _web_log(f"🏠 Environment: {result[:200]}", "info")
        return result
    except Exception as e:
        return f"Vision error: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# Guest / Visitor Interaction Mode
# ─────────────────────────────────────────────────────────────────────────────

_guest_mode = {"active": False, "guest_name": None}


@tool
def guest_introduction(guest_info: str = "") -> str:
    """Introduce JARVIS to a guest/visitor/teacher/friend. Use: 'mere dost aaye hain', 'sir aa rahe hain', 'guest mode on', 'visitor introduction', 'mehman aaye hain'. Guest info optional: 'teacher', 'friend', 'parent'."""
    _guest_mode["active"] = True
    bl = _get_body_language()

    guest_type = guest_info.strip().lower() if guest_info else "visitor"

    if 'teacher' in guest_type or 'sir' in guest_type or 'professor' in guest_type or 'mam' in guest_type:
        intro = ("Namaste! Main J.A.R.V.I.S. hoon — Naitik Sir ka AI assistant. "
                 "Ye ek Raspberry Pi 4 based IoT robot hai jismein 6 sensors, 3 servos, LCD display, "
                 "voice recognition aur AI vision hai. Naitik Sir ne poori coding aur hardware assembly "
                 "khud ki hai. Kuch dekhna chahenge? Main scan, dance, ya gesture kar sakta hoon!")
        _lcd_show("WELCOME SIR", "JARVIS Ready!", "happy")
    elif 'friend' in guest_type or 'dost' in guest_type:
        intro = ("Hey! Main JARVIS hoon, Naitik ka AI assistant! "
                 "Basically main ek robot hoon jo sensors se room monitor karta hoon, "
                 "dance karta hoon, follow karta hoon, aur baat bhi kar sakta hoon! "
                 "Kuch try karna hai? Bolo dance, ya scan, ya just mujhse baat karo!")
        _lcd_show("HI FRIEND!", "Let's play!", "happy")
    else:
        intro = ("Namaste! Main J.A.R.V.I.S. hoon — Just A Rather Very Intelligent System. "
                 "Naitik Sir ne mujhe banaya hai. Main room ko sensors se monitor karta hoon, "
                 "gestures karta hoon, follow karta hoon, aur AI se baat karta hoon. "
                 "Aapka swagat hai! Kuch dekhna ya try karna ho toh bataiye!")
        _lcd_show("WELCOME!", "JARVIS Here!", "happy")

    if bl:
        try:
            bl.perform_gesture('namaste', blocking=False)
        except Exception:
            pass

    _web_log(f"🎉 Guest mode ON ({guest_type})", "info")
    _speak(intro, blocking=False)
    return intro


@tool
def exit_guest_mode(_: str = "") -> str:
    """Exit guest mode. Use: 'mehman chale gaye', 'guest mode off', 'normal mode'."""
    _guest_mode["active"] = False
    _web_log("👋 Guest mode OFF", "info")
    return "Guest mode off. Back to normal operations, Sir."


# ─────────────────────────────────────────────────────────────────────────────
# Smart Sensor Report (human-readable for UI)
# ─────────────────────────────────────────────────────────────────────────────

@tool
def smart_sensor_report(_: str = "") -> str:
    """Get a human-friendly sensor report in Hinglish. Use: 'sensors batao', 'room ka haal batao', 'sab kuch check karo', 'environment report'."""
    sm = _get_sensor_manager()
    if not sm:
        return "Sensors available nahi hain Sir."
    try:
        r = sm.get_all_readings(quick_mode=True)
        lines = []
        temp = r.get('temperature_c')
        hum = r.get('humidity_percent')
        dist = r.get('distance_cm')
        gas = r.get('alcohol_detected', False)
        motion_ts = r.get('last_motion_timestamp')
        ir_l = r.get('ir_left_blocked', False)
        ir_r = r.get('ir_right_blocked', False)

        if temp is not None:
            if temp > 33:
                lines.append(f"🌡️ Temperature: {temp:.1f}°C — Bahut garmi hai Sir, AC/fan chala lo!")
            elif temp < 18:
                lines.append(f"🌡️ Temperature: {temp:.1f}°C — Thand hai Sir, heater on karo!")
            else:
                lines.append(f"🌡️ Temperature: {temp:.1f}°C — Comfortable hai.")
        if hum is not None:
            lines.append(f"💧 Humidity: {hum:.1f}%")
        if dist is not None:
            lines.append(f"📏 Distance: {dist:.1f}cm — {'Koi karib hai!' if dist < 30 else 'Clear hai.'}")
        lines.append(f"💨 Gas/Smell: {'⚠️ DETECTED! Windows kholo!' if gas else '✅ Clear.'}")
        if motion_ts:
            import datetime
            ago = time.time() - motion_ts
            if ago < 60:
                lines.append(f"🚶 Motion: {ago:.0f}s pehle detect hua!")
            else:
                lines.append("🚶 Motion: Recent nahi hai.")
        else:
            lines.append("🚶 Motion: No recent activity.")
        lines.append(f"🔦 IR Left: {'Blocked' if ir_l else 'Clear'} | IR Right: {'Blocked' if ir_r else 'Clear'}")

        report = "\n".join(lines)
        _web_log(f"📊 Sensor Report:\n{report}", "info")
        return report
    except Exception as e:
        return f"Sensor read error: {e}"
