"""
Motor Controller for Jarvis Robot Chassis.

This module controls a 2-wheel drive chassis using a dual H-bridge motor
driver like the L298N. It provides functions for forward, backward,
left, right, and stop movements.

Assumed Pinout (BCM numbering):
- Left Motor (Motor A on L298N):
    - Enable Pin (ENA): BCM 20
    - Input 1 (IN1): BCM 5
    - Input 2 (IN2): BCM 6
- Right Motor (Motor B on L298N):
    - Enable Pin (ENB): BCM 21
    - Input 1 (IN3): BCM 13
    - Input 2 (IN4): BCM 19

These pins can be overridden with environment variables:
- MOTOR_L_EN, MOTOR_L_IN1, MOTOR_L_IN2
- MOTOR_R_EN, MOTOR_R_IN1, MOTOR_R_IN2
"""

from core.hardware_manager import hardware_manager
import RPi.GPIO as GPIO
import os
import threading
import time

class MotorController:
    def __init__(self):
        self.simulation_mode = hardware_manager.simulation_mode
        self._cleaned_up = False  # Track cleanup state
        self.sensor_manager = None  # Optional reference injected at runtime
        self.active_motion = "stop"
        self.last_safety_reason = None
        self.last_safety_trip_at = 0.0
        self.safety_watchdog_enabled = os.getenv('OBSTACLE_WATCHDOG_ENABLED', 'true').lower() in ('true', '1', 'yes', 'on')
        self.safety_poll_interval = max(0.01, float(os.getenv('OBSTACLE_WATCHDOG_INTERVAL_MS', '25')) / 1000.0)
        self.ultrasonic_stop_cm = max(5.0, float(os.getenv('OBSTACLE_ULTRASONIC_STOP_CM', '18')))
        self.ir_brake_enabled = os.getenv('OBSTACLE_IR_BRAKE_ENABLED', 'true').lower() in ('true', '1', 'yes', 'on')
        self._watchdog_stop = threading.Event()
        self._watchdog_thread = None

        # Get pin numbers from environment variables or use defaults
        self.L_EN = int(os.getenv('MOTOR_L_EN', 20))
        self.L_IN1 = int(os.getenv('MOTOR_L_IN1', 5))
        self.L_IN2 = int(os.getenv('MOTOR_L_IN2', 6))
        self.R_EN = int(os.getenv('MOTOR_R_EN', 21))
        self.R_IN1 = int(os.getenv('MOTOR_R_IN1', 13))
        self.R_IN2 = int(os.getenv('MOTOR_R_IN2', 19))
        self.left_reverse = os.getenv('MOTOR_REVERSE_LEFT', 'false').lower() in ('true', '1', 'yes', 'on')
        self.right_reverse = os.getenv('MOTOR_REVERSE_RIGHT', 'false').lower() in ('true', '1', 'yes', 'on')

        # Power tuning (optimized for loaded chassis; override from .env if needed).
        self.pwm_hz = int(os.getenv('MOTOR_PWM_HZ', 120))
        self.min_drive_duty = float(os.getenv('MOTOR_MIN_DRIVE_DUTY', 35))
        self.power_gain = 1.0
        self.turn_gain = 1.0
        self.forward_gain = 1.0
        self.backward_gain = 1.0
        self.turn_style = os.getenv('MOTOR_TURN_STYLE', 'spin').strip().lower()
        self.spin_360_duration = float(os.getenv('MOTOR_SPIN_360_DURATION', 1.15))
        self.power_profile = os.getenv('MOTOR_POWER_PROFILE', 'power').strip().lower()

        if not self.simulation_mode:
            self._setup_gpio()
        else:
            print("MotorController initialized (Simulation Mode)")

        # Apply initial profile after GPIO/PWM is available.
        self.set_power_profile(self.power_profile)

        # Cliff detection flag — checked before any forward movement
        self._cliff_detection = os.getenv('CLIFF_DETECTION_ENABLED', 'true').lower() in ('true', '1', 'yes')

        if self.safety_watchdog_enabled:
            self._start_safety_watchdog()

    def attach_sensor_manager(self, manager):
        """Attach the shared sensor manager used by the safety watchdog."""
        self.sensor_manager = manager
        return self.sensor_manager

    def _start_safety_watchdog(self):
        if self.simulation_mode or self._watchdog_thread is not None:
            return
        self._watchdog_stop.clear()
        self._watchdog_thread = threading.Thread(target=self._safety_watchdog_loop, daemon=True)
        self._watchdog_thread.start()

    def _should_watch_motion(self) -> bool:
        return self.active_motion in {'forward', 'forward_left', 'forward_right', 'left', 'right'}

    def _mark_motion(self, motion):
        self.active_motion = motion

    def _emergency_stop(self, reason):
        now = time.time()
        if reason == self.last_safety_reason and (now - self.last_safety_trip_at) < 0.2:
            return
        self.last_safety_reason = reason
        self.last_safety_trip_at = now
        self.stop()
        print(f"[SAFETY] Emergency stop: {reason}")

    def _safety_watchdog_loop(self):
        while not self._watchdog_stop.is_set():
            try:
                mgr = self.sensor_manager
                if not self.safety_watchdog_enabled or not mgr or not self._should_watch_motion():
                    self._watchdog_stop.wait(self.safety_poll_interval)
                    continue

                if self._cliff_detection and not mgr.is_cliff_safe():
                    self._emergency_stop('cliff edge detected')
                    self._watchdog_stop.wait(self.safety_poll_interval)
                    continue

                if self.ir_brake_enabled:
                    left_blocked = bool(mgr.ir_front_left.is_blocked()) if getattr(mgr, 'ir_front_left', None) else False
                    right_blocked = bool(mgr.ir_front_right.is_blocked()) if getattr(mgr, 'ir_front_right', None) else False
                    if left_blocked or right_blocked:
                        self._emergency_stop('front IR obstacle detected')
                        self._watchdog_stop.wait(self.safety_poll_interval)
                        continue

                if self.active_motion in {'forward', 'forward_left', 'forward_right'} and getattr(mgr, 'ultrasonic_sensor', None):
                    distance = mgr.get_distance(retries=1)
                    if distance is not None and distance >= 0 and distance < self.ultrasonic_stop_cm:
                        self._emergency_stop(f'ultrasonic obstacle at {distance:.0f} cm')
                        self._watchdog_stop.wait(self.safety_poll_interval)
                        continue
            except Exception as exc:
                print(f"[SAFETY] Watchdog error: {exc}")

            self._watchdog_stop.wait(self.safety_poll_interval)

    def _cliff_check(self) -> bool:
        """Return True if cliff detected (unsafe to move forward).

        Cliff IR sensor points DOWN at the ground:
        - BLOCKED (LOW) = ground present = safe
        - CLEAR (HIGH) = no ground = cliff/edge = DANGER
        """
        if not self._cliff_detection or not self.sensor_manager:
            return False
        cliff = getattr(self.sensor_manager, 'ir_cliff', None)
        if cliff is None:
            return False
        try:
            if not cliff.is_blocked():
                print("[CLIFF] Edge/cliff detected! No ground under sensor — emergency stop!")
                self.stop()
                return True
        except Exception:
            pass
        return False

    def _setup_gpio(self):
        """Sets up GPIO pins for motor control."""
        # Suppress "channel already in use" warning that appears when the
        # process restarts without a full GPIO.cleanup() (systemd restart, etc.)
        GPIO.setwarnings(False)
        # Ensure BCM mode — hardware_manager sets it at import but be explicit
        if GPIO.getmode() is None:
            GPIO.setmode(GPIO.BCM)
        pins = [self.L_EN, self.L_IN1, self.L_IN2, self.R_EN, self.R_IN1, self.R_IN2]
        GPIO.setup(pins, GPIO.OUT)
        
        # Set up PWM for speed control
        self.l_pwm = GPIO.PWM(self.L_EN, self.pwm_hz)
        self.r_pwm = GPIO.PWM(self.R_EN, self.pwm_hz)
        self.l_pwm.start(0)
        self.r_pwm.start(0)
        print("MotorController GPIO initialized.")

    def _compute_speed(self, speed, motion="drive"):
        """Apply power profile, gains and minimum duty floor for loaded body."""
        base = max(0.0, min(100.0, float(speed)))
        gain = self.power_gain
        if motion in ("left", "right"):
            gain *= self.turn_gain
        elif motion == "forward":
            gain *= self.forward_gain
        elif motion == "backward":
            gain *= self.backward_gain

        out = base * gain
        if base > 0 and out < self.min_drive_duty:
            out = self.min_drive_duty
        return max(0.0, min(100.0, out))

    def _set_speed(self, left_speed, right_speed, motion="drive"):
        """Sets the speed of the motors. Speed is a value from 0 to 100."""
        left_speed = self._compute_speed(left_speed, motion)
        right_speed = self._compute_speed(right_speed, motion)
        if self.simulation_mode:
            print(f"[SIM] Setting motor speed: Left={left_speed}, Right={right_speed}")
            return
        
        self.l_pwm.ChangeDutyCycle(left_speed)
        self.r_pwm.ChangeDutyCycle(right_speed)

    def _set_motor_direction(self, left_forward=None, right_forward=None):
        """Set individual motor direction without changing PWM duty."""
        if self.simulation_mode:
            return

        if left_forward is not None and self.left_reverse:
            left_forward = not left_forward
        if right_forward is not None and self.right_reverse:
            right_forward = not right_forward

        if left_forward is None:
            GPIO.output(self.L_IN1, GPIO.LOW)
            GPIO.output(self.L_IN2, GPIO.LOW)
        elif left_forward:
            GPIO.output(self.L_IN1, GPIO.HIGH)
            GPIO.output(self.L_IN2, GPIO.LOW)
        else:
            GPIO.output(self.L_IN1, GPIO.LOW)
            GPIO.output(self.L_IN2, GPIO.HIGH)

        if right_forward is None:
            GPIO.output(self.R_IN1, GPIO.LOW)
            GPIO.output(self.R_IN2, GPIO.LOW)
        elif right_forward:
            GPIO.output(self.R_IN1, GPIO.HIGH)
            GPIO.output(self.R_IN2, GPIO.LOW)
        else:
            GPIO.output(self.R_IN1, GPIO.LOW)
            GPIO.output(self.R_IN2, GPIO.HIGH)

    def _turn(self, side, speed=70, duration=None, spin=False):
        """Turn left/right using pivot by default; spin when explicitly requested."""
        side = (side or "left").strip().lower()
        use_spin = spin or self.turn_style == 'spin'
        self._mark_motion('left' if side == 'left' else 'right')

        if self.simulation_mode:
            mode = 'spin' if use_spin else 'pivot'
            print(f"[SIM] Turning {side} at speed {speed} ({mode})")
        else:
            if side == 'left':
                if use_spin:
                    self._set_motor_direction(left_forward=False, right_forward=True)
                    self._set_speed(speed, speed, motion="left")
                else:
                    self._set_motor_direction(left_forward=None, right_forward=True)
                    self._set_speed(0, speed, motion="left")
            else:
                if use_spin:
                    self._set_motor_direction(left_forward=True, right_forward=False)
                    self._set_speed(speed, speed, motion="right")
                else:
                    self._set_motor_direction(left_forward=True, right_forward=None)
                    self._set_speed(speed, 0, motion="right")

        if self.simulation_mode:
            if side == 'left':
                self._set_speed(speed if use_spin else 0, speed, motion="left")
            else:
                self._set_speed(speed, speed if use_spin else 0, motion="right")

        if duration:
            time.sleep(duration)
            self.stop()

    def forward(self, speed=80, duration=None):
        """Move the robot forward."""
        if self._cliff_check():
            return
        self._mark_motion('forward')
        if self.simulation_mode:
            print(f"[SIM] Moving forward at speed {speed}")
        else:
            self._set_motor_direction(left_forward=True, right_forward=True)
        self._set_speed(speed, speed, motion="forward")
        if duration:
            time.sleep(duration)
            self.stop()

    def backward(self, speed=80, duration=None):
        """Move the robot backward."""
        self._mark_motion('backward')
        if self.simulation_mode:
            print(f"[SIM] Moving backward at speed {speed}")
        else:
            self._set_motor_direction(left_forward=False, right_forward=False)
        self._set_speed(speed, speed, motion="backward")
        if duration:
            time.sleep(duration)
            self.stop()

    def left(self, speed=70, duration=None):
        """Turn the robot left in place: left wheel backward, right wheel forward."""
        self._turn('left', speed=speed, duration=duration, spin=True)

    def right(self, speed=70, duration=None):
        """Turn the robot right in place: left wheel forward, right wheel backward."""
        self._turn('right', speed=speed, duration=duration, spin=True)

    def forward_left(self, speed=75, curve_ratio=0.55, duration=None):
        """Move forward in a left curve by reducing left wheel speed."""
        if self._cliff_check():
            return
        self._mark_motion('forward_left')
        left_speed = max(0, min(100, float(speed) * float(curve_ratio)))
        right_speed = max(0, min(100, float(speed)))
        if self.simulation_mode:
            print(f"[SIM] Curve left forward at speed {speed} (L={left_speed:.1f}, R={right_speed:.1f})")
        else:
            self._set_motor_direction(left_forward=True, right_forward=True)
        self._set_speed(left_speed, right_speed, motion="forward")
        if duration:
            time.sleep(duration)
            self.stop()

    def forward_right(self, speed=75, curve_ratio=0.55, duration=None):
        """Move forward in a right curve by reducing right wheel speed."""
        if self._cliff_check():
            return
        self._mark_motion('forward_right')
        left_speed = max(0, min(100, float(speed)))
        right_speed = max(0, min(100, float(speed) * float(curve_ratio)))
        if self.simulation_mode:
            print(f"[SIM] Curve right forward at speed {speed} (L={left_speed:.1f}, R={right_speed:.1f})")
        else:
            self._set_motor_direction(left_forward=True, right_forward=True)
        self._set_speed(left_speed, right_speed, motion="forward")
        if duration:
            time.sleep(duration)
            self.stop()

    def backward_left(self, speed=75, curve_ratio=0.55, duration=None):
        """Move backward in a left curve by reducing left wheel speed."""
        self._mark_motion('backward_left')
        left_speed = max(0, min(100, float(speed) * float(curve_ratio)))
        right_speed = max(0, min(100, float(speed)))
        if self.simulation_mode:
            print(f"[SIM] Curve left backward at speed {speed} (L={left_speed:.1f}, R={right_speed:.1f})")
        else:
            self._set_motor_direction(left_forward=False, right_forward=False)
        self._set_speed(left_speed, right_speed, motion="backward")
        if duration:
            time.sleep(duration)
            self.stop()

    def backward_right(self, speed=75, curve_ratio=0.55, duration=None):
        """Move backward in a right curve by reducing right wheel speed."""
        self._mark_motion('backward_right')
        left_speed = max(0, min(100, float(speed)))
        right_speed = max(0, min(100, float(speed) * float(curve_ratio)))
        if self.simulation_mode:
            print(f"[SIM] Curve right backward at speed {speed} (L={left_speed:.1f}, R={right_speed:.1f})")
        else:
            self._set_motor_direction(left_forward=False, right_forward=False)
        self._set_speed(left_speed, right_speed, motion="backward")
        if duration:
            time.sleep(duration)
            self.stop()

    def spin_360(self, speed=70, direction="right", duration=None):
        """Perform an in-place 360 spin (duration should be calibrated for your chassis)."""
        duration = self.spin_360_duration if duration is None else duration
        dir_norm = (direction or "right").strip().lower()
        if dir_norm in ("left", "ccw", "anticlockwise", "anti-clockwise"):
            self._turn('left', speed=speed, duration=duration, spin=True)
        else:
            self._turn('right', speed=speed, duration=duration, spin=True)

    def stop(self):
        """Stop all motor movement — set all pins LOW and PWM to 0."""
        self._mark_motion('stop')
        if self.simulation_mode:
            print("[SIM] Stopping motors")
        else:
            self._set_motor_direction(left_forward=None, right_forward=None)
            # Bypass _compute_speed, force PWM duty to 0 directly
            self.l_pwm.ChangeDutyCycle(0)
            self.r_pwm.ChangeDutyCycle(0)

    def cleanup(self):
        """Release motor resources."""
        self._watchdog_stop.set()
        if self._watchdog_thread and self._watchdog_thread.is_alive():
            self._watchdog_thread.join(timeout=1.0)
        self._watchdog_thread = None
        self.stop()

    def set_power_profile(self, profile: str = "normal"):
        """Set built-in power profiles suitable for chassis load conditions."""
        profiles = {
            "eco": {"power_gain": 0.90, "turn_gain": 0.90, "min_drive_duty": 25},
            "normal": {"power_gain": 1.00, "turn_gain": 1.00, "min_drive_duty": 30},
            "power": {"power_gain": 1.18, "turn_gain": 1.15, "min_drive_duty": 38},
            "turbo": {"power_gain": 1.30, "turn_gain": 1.25, "min_drive_duty": 42},
        }
        key = (profile or "normal").strip().lower()
        cfg = profiles.get(key, profiles["normal"])
        self.power_profile = key if key in profiles else "normal"
        self.power_gain = float(cfg["power_gain"])
        self.turn_gain = float(cfg["turn_gain"])
        self.min_drive_duty = float(cfg["min_drive_duty"])
        return self.get_power_config()

    def update_power_config(self, config: dict):
        """Runtime motor tuning from Web UI."""
        if not isinstance(config, dict):
            return self.get_power_config()

        if config.get("profile"):
            self.set_power_profile(str(config.get("profile")))
        if "power_gain" in config:
            self.power_gain = max(0.5, min(2.0, float(config["power_gain"])))
        if "turn_gain" in config:
            self.turn_gain = max(0.5, min(2.0, float(config["turn_gain"])))
        if "min_drive_duty" in config:
            self.min_drive_duty = max(0.0, min(80.0, float(config["min_drive_duty"])))
        if "forward_gain" in config:
            self.forward_gain = max(0.5, min(2.0, float(config["forward_gain"])))
        if "backward_gain" in config:
            self.backward_gain = max(0.5, min(2.0, float(config["backward_gain"])))

        return self.get_power_config()

    def get_power_config(self):
        return {
            "profile": self.power_profile,
            "power_gain": round(self.power_gain, 3),
            "turn_gain": round(self.turn_gain, 3),
            "forward_gain": round(self.forward_gain, 3),
            "backward_gain": round(self.backward_gain, 3),
            "turn_style": self.turn_style,
            "left_reverse": self.left_reverse,
            "right_reverse": self.right_reverse,
            "spin_360_duration": round(self.spin_360_duration, 3),
            "min_drive_duty": round(self.min_drive_duty, 1),
            "pwm_hz": int(self.pwm_hz),
        }

    # Individual motor control methods for testing
    def left_motor_forward(self, speed=80):
        """Run left motor forward only."""
        if self.simulation_mode:
            print(f"[SIM] Left motor forward at speed {speed}")
        else:
            GPIO.output(self.L_IN1, GPIO.HIGH)
            GPIO.output(self.L_IN2, GPIO.LOW)
            self.l_pwm.ChangeDutyCycle(speed)

    def left_motor_backward(self, speed=80):
        """Run left motor backward only."""
        if self.simulation_mode:
            print(f"[SIM] Left motor backward at speed {speed}")
        else:
            GPIO.output(self.L_IN1, GPIO.LOW)
            GPIO.output(self.L_IN2, GPIO.HIGH)
            self.l_pwm.ChangeDutyCycle(speed)

    def right_motor_forward(self, speed=80):
        """Run right motor forward only."""
        if self.simulation_mode:
            print(f"[SIM] Right motor forward at speed {speed}")
        else:
            GPIO.output(self.R_IN1, GPIO.HIGH)
            GPIO.output(self.R_IN2, GPIO.LOW)
            self.r_pwm.ChangeDutyCycle(speed)

    def right_motor_backward(self, speed=80):
        """Run right motor backward only."""
        if self.simulation_mode:
            print(f"[SIM] Right motor backward at speed {speed}")
        else:
            GPIO.output(self.R_IN1, GPIO.LOW)
            GPIO.output(self.R_IN2, GPIO.HIGH)
            self.r_pwm.ChangeDutyCycle(speed)

    def cleanup(self):
        """Clean up GPIO resources."""
        if self._cleaned_up:
            print("MotorController already cleaned up, skipping.")
            return
        
        self._cleaned_up = True
        
        if not self.simulation_mode:
            try:
                self.l_pwm.stop()
                self.r_pwm.stop()
                print("MotorController cleaned up.")
            except Exception as e:
                print(f"Error cleaning up MotorController: {e}")
            # GPIO.cleanup() is handled by HardwareManager

if __name__ == '__main__':
    # Example usage
    motors = MotorController()
    try:
        print("Moving forward for 2 seconds")
        motors.forward(speed=90, duration=2)
        
        print("Moving backward for 2 seconds")
        motors.backward(speed=90, duration=2)

        print("Turning left for 1 second")
        motors.left(duration=1)

        print("Turning right for 1 second")
        motors.right(duration=1)

        print("Test complete.")
    except KeyboardInterrupt:
        print("Stopping...")
    finally:
        motors.cleanup()
        hardware_manager.cleanup()
