import os
import sys
import threading
import traceback
import time
import platform
import faulthandler


from dotenv import load_dotenv

# Global exception handler to prevent crashes
def global_exception_handler(exc_type, exc_value, exc_traceback):
    """Catch all uncaught exceptions and log them instead of crashing"""
    if issubclass(exc_type, KeyboardInterrupt):
        # Allow Ctrl+C to work normally
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    
    error_msg = ''.join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    print(f"\n{'='*60}")
    print(f"UNCAUGHT EXCEPTION - JARVIS ERROR HANDLER")
    print(f"{'='*60}")
    print(error_msg)
    print(f"{'='*60}\n")
    
    # Try to log to file
    try:
        with open('/home/naitik/JARVIS-IOT/jarvis_crash.log', 'a') as f:
            f.write(f"\n\n{'='*60}\n")
            f.write(f"Crash at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"{'='*60}\n")
            f.write(error_msg)
    except:
        pass

# Install global exception handler
sys.excepthook = global_exception_handler

all_robot_tools = []
try:
    from tools.robot_tools import all_robot_tools
except ImportError as e:
    print(f"Warning: Could not import robot_tools: {e}")

# The old all_sensor_tools import is removed. Tools are now created by a factory.

# Provide a lightweight fallback `tool` decorator so code using `@tool` does not
# crash at import time if LangChain isn't available yet. When LangChain is
# imported later, its `tool` can replace this behavior for full integration.
try:
    from langchain_core.tools import tool
except ImportError:
    try:
        from langchain.tools import tool
    except ImportError:
        # Fallback decorator if langchain not available
        def tool(func):
            return func

# --- Load environment variables from .env file ---
# Use absolute path so it works even when running with sudo
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(SCRIPT_DIR, '.env'))
faulthandler.enable()
# Note: faulthandler.register() for specific signals doesn't work well
# because enable() already handles SIGSEGV. We'll rely on enable() alone
# which writes to stderr by default.

# --- LLM and Tool-related Imports (LangChain) ---
# Deferred: heavy LangChain/transformers imports are done inside init_and_run_jarvis_core
# to avoid blocking startup or importing large ML libraries at module import time.

from navigation.face_tracker import get_face_tracker
from navigation.person_follower import get_person_follower

face_tracker = None
person_follower = None


@tool
def track_face(_: str = "") -> str:
    """Start face tracking mode. JARVIS will use the camera to track and follow faces. Use when asked to 'track face', 'track my face', 'follow my face', or 'look at me'."""
    global face_tracker
    
    # Initialize tracker if needed
    if face_tracker is None:
        face_tracker = get_face_tracker(None)
    
    # Check if already tracking
    if face_tracker.is_tracking():
        return "Already tracking face. Say 'stop tracking' to stop."
    
    # Start tracking
    success = face_tracker.start_tracking()
    if success:
        return "Face tracking started. I will follow your face with my head. Say 'stop tracking' when done."
    else:
        return "Failed to start face tracking. Camera may not be available."


@tool
def follow_me(_: str = "") -> str:
    """Start follow me mode. JARVIS will follow you using sensors and motors. Use when asked to 'follow me', 'come with me', 'mere saath chalo', or 'follow karo'."""
    global person_follower
    
    # Initialize follower if needed
    if person_follower is None:
        from actuators.motor_controller import MotorController
        try:
            motors = MotorController()
        except Exception as e:
            print(f"[MOTORS] Motor controller not available: {e}")
            motors = None
        person_follower = get_person_follower(motors, sensor_manager, None)
    
    # Check if already following
    if person_follower.is_following():
        return "Already following you. Say 'stop following' to stop."
    
    # Start following
    success = person_follower.start_following()
    if success:
        return "Follow me mode activated! I will maintain distance and follow you. Say 'stop following' when done."
    else:
        return "Failed to start follow mode. Motors or sensors may not be available."


@tool
def get_tracking_status(_: str = "") -> str:
    """Check current tracking and following status."""
    global face_tracker, person_follower
    
    status = []
    
    if face_tracker and face_tracker.is_tracking():
        status.append("Face tracking: Active")
    else:
        status.append("Face tracking: Inactive")
    
    if person_follower and person_follower.is_following():
        status.append("Follow me: Active")
    else:
        status.append("Follow me: Inactive")
    
    return " | ".join(status)


@tool
def get_mode_status(_: str = "") -> str:
    """Get current offline/online mode status and API health."""
    try:
        from core.mode_optimizer import get_mode_optimizer
        optimizer = get_mode_optimizer()
        status = optimizer.get_status()
        
        mode_text = "🌐 Online" if status["mode"] == "auto" else "⚡ Offline"
        connectivity = "Connected" if status["online"] else "Disconnected"
        failures = status["api_failures"]
        
        return (f"Mode: {mode_text} | "
                f"Internet: {connectivity} | "
                f"API Failures: {failures} | "
                f"Last Success: {int(status['last_success'])}s ago")
    except Exception as e:
        return f"Mode optimizer not available: {e}"


@tool
def switch_mode(mode: str) -> str:
    """Force switch to offline, online, or auto mode. Use 'offline', 'online', or 'auto'."""
    try:
        from core.mode_optimizer import get_mode_optimizer
        optimizer = get_mode_optimizer()
        
        if mode.lower() not in ["offline", "online", "auto"]:
            return "Invalid mode. Use 'offline', 'online', or 'auto'."
        
        optimizer.force_mode(mode.lower())
        return f"Mode switched to {mode.lower()}. This will take effect on next command."
    except Exception as e:
        return f"Failed to switch mode: {e}"


# --- Sensor Manager ---
# Deferred initialization - will be created inside init_and_run_jarvis_core()
sensor_manager = None

# --- Voice Engine (global for expo/alert tools access) ---
voice_engine = None

# --- J.A.R.V.I.S. Custom Tools ---
# --- Core Voice Engine ---
from core.voice_engine import VoiceEngine, list_audio_devices
# Hardware manager - deferred import to avoid early GPIO initialization
hardware_manager = None
try:
    from core.llm_manager import LLMManager, ProviderUnavailable
except ImportError:
    LLMManager = None
    ProviderUnavailable = Exception
from core.offline_responder import OfflineResponder

# Motor tools - deferred import
try:
    from tools.motor_tools import move_forward, move_backward, turn_left, turn_right, stop_moving
except ImportError as e:
    print(f"[WARNING] Motor tools not available: {e}")
    # Create dummy tools
    @tool
    def move_forward(_: str = "") -> str:
        """Move forward (hardware not available)."""
        return "Motor hardware not available"
    @tool
    def move_backward(_: str = "") -> str:
        """Move backward (hardware not available)."""
        return "Motor hardware not available"
    @tool
    def turn_left(_: str = "") -> str:
        """Turn left (hardware not available)."""
        return "Motor hardware not available"
    @tool
    def turn_right(_: str = "") -> str:
        """Turn right (hardware not available)."""
        return "Motor hardware not available"
    @tool
    def stop_moving(_: str = "") -> str:
        """Stop moving (hardware not available)."""
        return "Motor hardware not available"


@tool
def get_current_system_time() -> str:
    """Returns the current date and time."""
    return time.strftime("%I:%M %p on %A, %B %d, %Y")


def init_and_run_jarvis_core():
    """
    Initializes and runs the main Jarvis logic loop.
    """
    global voice_engine
    jarvis = None
    voice_engine = None
    sensor_fusion_engine = None

    def log(msg, tag=None):
        try:
            if msg:
                clean_msg = msg.replace('\r', '').replace('\x00', '')
                if isinstance(clean_msg, bytes):
                    clean_msg = clean_msg.decode('utf-8', errors='ignore')
                print(clean_msg, end="", flush=True)
        except Exception:
            pass

    def update_status(status):
        pass

    try:
        # --- Initialize Hardware Manager (GPIO) ---
        global hardware_manager
        try:
            from core.hardware_manager import hardware_manager as hw_mgr
            hardware_manager = hw_mgr
            log("Hardware manager initialized.\n", "info")
        except Exception as hw_err:
            log(f"Hardware manager init warning: {hw_err}\n", "warning")
            log("Running without GPIO hardware support.\n", "info")
            hardware_manager = None
        
        # --- Initialize Sensor Manager ---
        global sensor_manager
        all_sensor_tools = []
        try:
            from sensors.sensor_manager import SensorManager
            from tools.sensor_tools import SensorToolsFactory
            
            sensor_manager = SensorManager()
            sensor_manager.start()
            log("Sensor manager initialized.\n", "info")
            
            # Start sensor health monitor to keep sensors active
            try:
                from core.sensor_health import start_health_monitor
                health_monitor = start_health_monitor(sensor_manager, log)
                log("Sensor health monitor started.\n", "info")
            except Exception as health_err:
                log(f"Health monitor warning: {health_err}\n", "warning")
            
            # Use the factory to create sensor tools with the correct manager instance
            sensor_tools_factory = SensorToolsFactory(sensor_manager)
            all_sensor_tools = sensor_tools_factory.get_tools()
            log(f"{len(all_sensor_tools)} sensor tools created via factory.\n", "info")

            # Attach sensor manager to motor tools so safety features can access it
            try:
                from tools import motor_tools
                motor_tools.attach_sensor_manager(sensor_manager)
            except Exception as attach_err:
                log(f"Motor safety integration warning: {attach_err}\n", "warning")
                
        except ImportError as sensor_import_err:
            log(f"Sensor modules not found: {sensor_import_err}\n", "warning")
            log("Running without sensor support.\n", "info")
            sensor_manager = None
        except Exception as sensor_init_err:
            log(f"Sensor init warning: {sensor_init_err}\n", "warning")
            log("Running without sensor support.\n", "info")
            sensor_manager = None
        
        # --- Initialize Display ---
        try:
            from actuators.display import display
            display.clear()
            display.write_text("JARVIS v2.0", row=0, col=3)
            display.write_text("Starting...", row=1, col=3)
            import time
            time.sleep(1)
            log("Display initialized.\n", "info")
        except Exception as disp_err:
            log(f"Display init warning: {disp_err}\n", "warning")
            display = None
        
        # --- Heavy Imports ---
        log("Loading core components...\n")
        from core.jarvis_core import JarvisCore
        from core.memory import JarvisMemory
        from core.persona import persona
        from core.greeting_manager import GreetingManager
        from user_profile import user_profile
        from core.sensor_fusion import SensorFusionEngine
        
        from tools.file_system_tools import list_files, read_file, write_file, delete_file
        from tools.memory_tools import read_from_memory, write_to_memory, delete_from_memory
        from tools.system_tools import get_os_version, get_cpu_usage, get_ram_usage
        from tools.network_tools import get_ip_address, check_internet_connection
        from tools.web_tools import search_web
        from tools.automation_tools import get_installed_apps, launch_app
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
        
        # Try to import IR tools (optional - needs lirc library)
        try:
            from tools.ir_tools import (
                ir_list_remotes,
                ir_list_commands,
                ir_send_command,
                ir_learn_command,
                ir_record_signal,
                ir_send_saved_signal,
                ir_list_saved_signals,
                ir_delete_signal,
            )
            ir_tools_available = True
            log("IR remote control tools loaded.\n", "info")
        except ImportError as ir_err:
            log(f"IR tools not available (lirc not installed): {ir_err}\n", "warning")
            ir_tools_available = False
            # Create dummy tool functions so AgentExecutor still receives Tool instances
            @tool
            def ir_list_remotes(_: str = "") -> str:
                """List available IR remotes when IR support is disabled."""
                return "IR tools not available (lirc library not installed)"

            @tool
            def ir_list_commands(_: str = "") -> str:
                """List commands for an IR remote when IR support is disabled."""
                return "IR tools not available"

            @tool
            def ir_send_command(_: str = "") -> str:
                """Send an IR command placeholder when IR support is disabled."""
                return "IR tools not available"

            @tool
            def ir_learn_command(_: str = "") -> str:
                """Learn an IR command placeholder when IR support is disabled."""
                return "IR tools not available"

            @tool
            def ir_record_signal(_: str = "") -> str:
                """Record IR placeholder when IR support is disabled."""
                return "IR tools not available"

            @tool
            def ir_send_saved_signal(_: str = "") -> str:
                """Send saved IR placeholder when IR support is disabled."""
                return "IR tools not available"

            @tool
            def ir_list_saved_signals(_: str = "") -> str:
                """List saved IR placeholder when IR support is disabled."""
                return "IR tools not available"

            @tool
            def ir_delete_signal(_: str = "") -> str:
                """Delete saved IR placeholder when IR support is disabled."""
                return "IR tools not available"

        log("Components loaded.\n", "info")

        # --- LLM Provider Management ---
        llm_manager = None
        offline_notice = None
        try:
            llm_manager = LLMManager()
            for warning in llm_manager.warnings:
                log(f"[LLM] {warning}\n", "info")
        except ProviderUnavailable as exc:
            offline_notice = str(exc)
            log(f"LLM initialisation failed: {offline_notice}\n", "error")
            log("Continuing in offline command mode.\n", "info")

        # --- User Profile ---
        user_name = user_profile.get("name", "Sir")
        greeting_manager = GreetingManager(
            user_name=user_name,
            location_hint=os.getenv("JARVIS_LOCATION", "control room"),
        )

        # --- Initialize Memory ---
        memory = JarvisMemory()

        # --- Sensor Fusion Engine ---
        if sensor_manager:
            sensor_fusion_engine = SensorFusionEngine(sensor_manager, voice_engine, None)
            sensor_fusion_engine.start()
            log("Sensor Fusion Engine started.\n", "info")

        # --- Expo Alert Monitor (auto-starts: PIR greeting + sensor alerts) ---
        if sensor_manager:
            try:
                from tools.expo_demo_tools import _alert_monitor, _pet_behavior
                _alert_monitor.start(pir_auto_greet=True)
                log("Expo alert monitor started (PIR auto-greet active).\n", "info")
                _pet_behavior.start()
                log("AI pet behavior engine started.\n", "info")
            except Exception as _alert_err:
                log(f"Alert monitor warning: {_alert_err}\n", "warning")

        # --- Tool Aggregation ---

        @tool
        def get_risk_assessment(_: str = "") -> str:
            """
            Analyzes and returns a summary of currently active risks detected by the Sensor Fusion Engine.
            Use this to get a high-level overview of potential hazards.
            """
            if sensor_fusion_engine:
                return sensor_fusion_engine.get_risk_summary()
            return "Sensor Fusion Engine is not active, Sir."

        @tool
        def warm_welcome(_: str = "") -> str:
            """Deliver a friendly greeting sequence with voice and display."""
            script = greeting_manager.build_interactive_greeting()
            combined = script.speech_text()

            log(f"Jarvis {combined}\n", "jarvis")

            if voice_engine:
                for line in script.speech_lines:
                    try:
                        voice_engine.speak(line)
                    except Exception as speak_err:
                        log(f"Warm welcome speech error: {speak_err}\n", "warning")
                        break

            try:
                from actuators.display import display

                display.clear()
                for row, text in enumerate(script.display_lines[:2]):
                    text = text[:16]
                    col = max(0, (16 - len(text)) // 2)
                    display.write_text(text, row=row, col=col)
                try:
                    display.show_face("happy")
                except Exception:
                    pass
            except Exception as disp_err:
                log(f"Warm welcome display warning: {disp_err}\n", "warning")

            update_status(script.status_line)
            return combined or "Hello!"

        all_tools = [
            get_current_system_time, get_os_version, get_cpu_usage, get_ram_usage,
            search_web, get_ip_address, check_internet_connection,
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
            get_tracking_status,
            get_mode_status, switch_mode, get_risk_assessment,
        ]
        all_tools.extend(all_robot_tools)
        all_tools.extend(all_sensor_tools)  # Includes get_environment_readings, get_all_sensor_readings, etc.

        if os.getenv("JARVIS_DEBUG_TOOLS") == "1":
            try:
                from langchain_core.tools import BaseTool
                for tool_obj in all_tools:
                    if not isinstance(tool_obj, BaseTool):
                        log(f"[DEBUG] Non-BaseTool entry detected: {tool_obj}\n", "warning")
            except Exception as debug_exc:
                log(f"[DEBUG] Tool inspection failed: {debug_exc}\n", "warning")

        offline_logger = (lambda msg: log(f"[Offline] {msg}\n", "info")) if llm_manager is None else None
        offline_responder = OfflineResponder(all_tools, logger=offline_logger)


        # --- Interactive Mode State ---
        interactive_mode = False
        def set_interactive_mode(state: bool):
            nonlocal interactive_mode
            interactive_mode = state
            if interactive_mode:
                log("[MODE] Interactive mode ON: All sensors and functions are now active!\n", "info")
                update_status("Interactive mode ON: All sensors and functions active!")
            else:
                log("[MODE] Interactive mode OFF: Normal operation.\n", "info")
                update_status("Interactive mode OFF: Normal operation.")

        # Patch responder to allow toggling interactive mode
        offline_responder.set_interactive_mode = set_interactive_mode
        offline_responder.get_interactive_mode = lambda: interactive_mode

        # --- Initialize Jarvis Core ---
        jarvis = JarvisCore(
            persona=persona,
            memory=memory,
            tools=all_tools,
            user_profile=user_profile,
            ui_mode=False,
            llm_manager=llm_manager,
            offline_responder=offline_responder,
            status_callback=update_status,
        )
        if llm_manager:
            update_status(llm_manager.status_summary())
        else:
            status = "Offline mode ready."
            if offline_notice:
                status += f" ({offline_notice})"
            update_status(status)

        # --- Voice Callback Wrapper ---
        def voice_input_handler(transcript: str):
            """
            Wrapper for voice input that processes AND speaks the response.
            OPTIMIZED: Immediate audio feedback for faster perceived response.
            """
            try:
                log(f"You: {transcript}\n", "user")
                log(f"Processing: '{transcript}'\n", "info")
                update_status("Thinking...")
                
                # Show listening face on display
                try:
                    from tools.display_response import show_listening
                    show_listening()
                except Exception:
                    pass
                
                # Quick acknowledgment for faster perceived response (optional)
                # Uncomment to add instant audio feedback:
                # if voice_engine and len(transcript.split()) > 3:
                #     voice_engine.speak("Processing")
                
                # Get response from JARVIS (this is the slow part - LLM API)
                response_payload = jarvis.process_input(transcript)
                response_text = response_payload.get("text", "")
                provider_name = response_payload.get("provider", "LLM")
                fallback_used = bool(response_payload.get("fallback_used"))

                label = f"[{provider_name}] " if provider_name else ""
                log(f"Jarvis {label}{response_text}\n", "jarvis")
                
                # Don't announce fallback - just work silently
                # if fallback_used:
                #     log("Primary LLM unavailable, switched to fallback provider.\n", "info")

                ready_status = f"Ready. Active model: {provider_name}" if provider_name else "Ready."
                update_status(ready_status)

                # Show response on display while speaking
                try:
                    from tools.display_response import show_speaking, show_response
                    show_speaking()
                    # Display response text in parallel with speech
                    import threading
                    display_thread = threading.Thread(
                        target=lambda: show_response(response_text, duration=8.0, scroll=True),
                        daemon=True
                    )
                    display_thread.start()
                except Exception:
                    pass

                # SPEAK the response (TTS generation happens here)
                if voice_engine and response_text:
                    try:
                        # Don't prefix with provider name in fallback
                        voice_engine.speak(response_text)
                    except Exception as speak_err:
                        log(f"Speech error: {speak_err}\n", "warning")
                    
            except KeyboardInterrupt:
                raise  # Don't catch Ctrl+C
            except Exception as e:
                error_msg = f"Error processing voice input: {e}"
                log(f"{error_msg}\n", "error")
                # Log traceback for debugging
                import traceback
                log(f"Traceback: {traceback.format_exc()}\n", "error")
                try:
                    if voice_engine:
                        voice_engine.speak("Sorry Sir, I encountered an error processing that.")
                except Exception:
                    pass  # Don't crash on error recovery
                update_status("Ready (recovered from error)")

        # --- Voice Engine Initialization ---
        try:
            log("Initializing Voice Engine...\n")
            voice_engine = VoiceEngine(
                wake_word=None,  # Continuous listening mode - no wake word needed
                wake_word_activation_callback=jarvis.activate_listening,
                transcript_callback=voice_input_handler  # Use wrapper that speaks responses
            )
            voice_engine.start()
            log("Voice Engine is running in continuous mode.\n", "info")
            update_status("Ready. Speak directly (no wake word needed).")
        except Exception as e:
            log(f"Error initializing Voice Engine: {e}\n", "error")
            log("Continuing with text-only input.\n", "info")
            update_status("Ready (text-only).")

        # --- Main Execution Loop ---
        startup_script = greeting_manager.build_startup_greeting()
        startup_text = startup_script.speech_text() or "Jarvis is online."
        log(f"Jarvis {startup_text}\n", "jarvis")

        if voice_engine:
            for line in startup_script.speech_lines:
                try:
                    voice_engine.speak(line)
                except Exception as speak_err:
                    log(f"Startup greeting speech error: {speak_err}\n", "warning")
                    break

        try:
            from actuators.display import display
            display.clear()
            for row, text in enumerate(startup_script.display_lines[:2]):
                text = text[:16]
                col = max(0, (16 - len(text)) // 2)
                display.write_text(text, row=row, col=col)
            try:
                display.show_face('happy')
            except Exception:
                pass
            time.sleep(0.5)
            
            # Quick system status on LCD (non-blocking)
            sensor_count = 0
            if sensor_manager:
                for attr in ('pir_sensor', 'ultrasonic_sensor', 'dht_sensor',
                             'ir_left', 'ir_right', 'mq3_sensor'):
                    if getattr(sensor_manager, attr, None):
                        sensor_count += 1

            display.clear()
            display.write_text(
                "JARVIS READY", row=0, col=0)
            display.write_text(
                f"Sensors:{sensor_count}/6",
                row=1, col=0)
            time.sleep(1.0)
            
            try:
                display.show_face('neutral')
            except Exception:
                pass
            if not getattr(display, "simulation_mode", True):
                try:
                    display.start_idle_animation()
                except Exception:
                    pass
        except Exception as disp_err:
            log(f"Startup greeting display warning: {disp_err}\n", "warning")

        update_status(startup_script.status_line)
        
        while True:
            try:
                user_input = input("\nYou: ").strip()
                if not user_input:
                    continue
                if user_input.lower() in ["jarvis interactive mode on", "interactive mode on", "enable interactive mode"]:
                    set_interactive_mode(True)
                    log("Interactive mode enabled.\n", "info")
                    continue
                elif user_input.lower() in ["jarvis interactive mode off", "interactive mode off", "disable interactive mode"]:
                    set_interactive_mode(False)
                    log("Interactive mode disabled.\n", "info")
                    continue
                log(f"Processing: '{user_input}'\n", "info")
                response_payload = jarvis.get_response(user_input)
                response_text = response_payload.get("text", "")
                provider_name = response_payload.get("provider", "LLM")
                label = f"[{provider_name}] " if provider_name else ""
                log(f"Jarvis {label}{response_text}\n", "jarvis")
                if voice_engine and response_text:
                    voice_engine.speak(response_text)
            except KeyboardInterrupt:
                log("Shutdown signal received.\n", "info")
                break
            except EOFError:
                break
            except Exception as e:
                error_info = traceback.format_exc()
                log(f"An unexpected error occurred in the main loop: {e}\n", "error")
                log(f"Traceback:\n{error_info}\n", "error")
                time.sleep(2)

    except Exception as e:
        # Catch errors during the entire initialization phase
        error_info = traceback.format_exc()
        log(f"Failed to initialize J.A.R.V.I.S. core: {e}\n", "error")
        log(f"Traceback:\n{error_info}\n", "error")
        update_status("Fatal Error. Check logs.")

    finally:
        # --- Universal Cleanup ---
        # CRITICAL: Cleanup order matters! Hardware that depends on GPIO
        # must be cleaned BEFORE we tear down the underlying GPIO systems.
        log("J.A.R.V.I.S. is shutting down...\n", "info")
        
        # Step 1: Stop voice engine (audio/speech)
        try:
            if voice_engine:
                voice_engine.stop()
                log("Voice engine stopped.\n", "info")
        except Exception as e:
            log(f"Error stopping voice engine: {e}\n", "error")
        
        # Step 2: Stop Sensor Fusion Engine
        try:
            if sensor_fusion_engine:
                sensor_fusion_engine.stop()
                log("Sensor Fusion Engine stopped.\n", "info")
        except Exception as e:
            log(f"Error stopping Sensor Fusion Engine: {e}\n", "error")

        # Step 3: Cleanup Jarvis core
        try:
            if jarvis:
                jarvis.cleanup()
                log("Jarvis core cleaned up.\n", "info")
        except Exception as e:
            log(f"Error cleaning up Jarvis core: {e}\n", "error")
        
        # Step 3.5: Stop sensor health monitor
        try:
            from core.sensor_health import stop_health_monitor
            stop_health_monitor()
            log("Sensor health monitor stopped.\n", "info")
        except Exception as e:
            log(f"Error stopping health monitor: {e}\n", "error")
        
        # Step 4: Stop sensors (uses GPIO)
        try:
            if sensor_manager:
                sensor_manager.stop()
                log("Sensors stopped.\n", "info")
        except Exception as e:
            log(f"Error stopping sensors: {e}\n", "error")
        
        # Step 5: Cleanup motor controller (uses GPIO/PWM)
        try:
            import sys as _sys
            if 'tools.motor_tools' in _sys.modules:
                _motor_tools = _sys.modules.get('tools.motor_tools')
                if _motor_tools is not None and hasattr(_motor_tools, 'motor_controller'):
                    try:
                        _motor_tools.motor_controller.cleanup()
                        log("Motor controller cleaned up.\n", "info")
                    except Exception as _m_e:
                        log(f"Motor controller cleanup warning: {_m_e}\n", "error")
        except Exception as e:
            log(f"Error cleaning up motor controller: {e}\n", "error")
        
        # Step 5.5: Stop avoidance driver (uses motors)
        try:
            import sys as _sys
            if 'tools.avoidance_tools' in _sys.modules:
                _avoidance = _sys.modules.get('tools.avoidance_tools')
                if _avoidance is not None and hasattr(_avoidance, 'driver'):
                    try:
                        if _avoidance.driver.is_running():
                            _avoidance.driver.stop()
                            log("Avoidance driver stopped.\n", "info")
                    except Exception as _a_e:
                        log(f"Avoidance cleanup warning: {_a_e}\n", "error")
        except Exception as e:
            log(f"Error stopping avoidance driver: {e}\n", "error")
        
        # Step 5.6: Stop expo demo
        try:
            import sys as _sys
            if 'tools.expo_demo_tools' in _sys.modules:
                _demo = _sys.modules.get('tools.expo_demo_tools')
                if _demo is not None and hasattr(_demo, 'demo'):
                    try:
                        if _demo.demo.is_running():
                            _demo.demo.stop()
                            log("Expo demo stopped.\n", "info")
                    except Exception as _d_e:
                        log(f"Expo demo cleanup warning: {_d_e}\n", "error")
        except Exception as e:
            log(f"Error stopping expo demo: {e}\n", "error")
        
        # Step 6: Cleanup display (uses GPIO/I2C)
        try:
            import sys as _sys
            if 'actuators.display' in _sys.modules:
                _display_mod = _sys.modules.get('actuators.display')
                if _display_mod is not None and hasattr(_display_mod, 'display'):
                    try:
                        _display_mod.display.cleanup()
                        log("Display cleaned up.\n", "info")
                    except Exception as _d_e:
                        log(f"Display cleanup warning: {_d_e}\n", "error")
        except Exception as e:
            log(f"Error cleaning up display: {e}\n", "error")
        
        # Step 8: LAST - Cleanup GPIO (after all GPIO-using hardware is done)
        try:
            if hardware_manager:
                hardware_manager.cleanup()
                log("Hardware manager (GPIO) cleaned up.\n", "info")
        except Exception as e:
            log(f"Error cleaning up hardware manager: {e}\n", "error")
        
        log("J.A.R.V.I.S. has shut down.\n", "info")


def main():
    """Main entry point for headless console mode."""
    init_and_run_jarvis_core()

if __name__ == "__main__":
    main()