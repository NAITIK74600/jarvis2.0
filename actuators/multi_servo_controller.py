"""
Multi-Servo Controller for Jarvis Robot.

This module manages multiple servo motors, such as those for the neck,
arms, or other articulated parts. It uses the pigpio library for precise
pulse-width modulation (PWM) control.

Each servo is identified by a name (e.g., 'neck', 'arm_l', 'arm_r') and
is an instance of the single Servo class.

Default Pinout (BCM numbering):
- Neck Servo: BCM 18 (head rotation)
- Left Hand Servo: BCM 25
- Right Hand Servo: BCM 23

These can be overridden with environment variables:
- SERVO_PIN_NECK
- SERVO_PIN_ARM_L (left hand)
- SERVO_PIN_ARM_R (right hand)
"""

from __future__ import annotations

from actuators.servo import Servo
import os
import threading
import time


def _env_bool(name: str, default: str = 'false') -> bool:
    return os.getenv(name, default).lower() in ('true', '1', 'yes', 'on')

class MultiServoController:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            with cls._lock:
                if not cls._instance:
                    cls._instance = super(MultiServoController, cls).__new__(cls)
        return cls._instance

    def __init__(self):
        # Prevent re-initialization
        if hasattr(self, 'initialized') and self.initialized:
            return
            
        self.servos = {}
        self.servo_locks = {}
        self.servo_configs = {}
        self._cleaned_up = False  # Track cleanup state to prevent double cleanup
        self.startup_hold_s = max(0.15, float(os.getenv('SERVO_STARTUP_HOLD_MS', '700')) / 1000.0)
        self.startup_move_enabled = _env_bool('SERVO_STARTUP_MOVE', 'false')
        
        # --- Define servo configurations ---
        # neck/arms defaults mirror the final .env profile for stable startup.
        servo_configs = {
            'neck': {
                'pin': int(os.getenv('SERVO_PIN_NECK', 18)),
                'min_pulse': int(os.getenv('SERVO_MIN_PULSE_NECK', 600)),
                'max_pulse': int(os.getenv('SERVO_MAX_PULSE_NECK', 2300)),
                'angle_offset': int(os.getenv('SERVO_OFFSET_NECK', 0)),
                'min_angle': int(os.getenv('SERVO_MIN_ANGLE_NECK', 40)),
                'max_angle': int(os.getenv('SERVO_MAX_ANGLE_NECK', 130)),
                'center_angle': int(os.getenv('SERVO_CENTER_NECK', 90)),
                'reverse': _env_bool('SERVO_REVERSE_NECK', 'false'),
                'startup_angle': int(os.getenv('SERVO_CENTER_NECK', 90)),
            },
            'arm_l': {
                'pin': int(os.getenv('SERVO_PIN_ARM_L', 25)),
                'min_pulse': int(os.getenv('SERVO_MIN_PULSE_ARM_L', 600)),
                'max_pulse': int(os.getenv('SERVO_MAX_PULSE_ARM_L', 2300)),
                'angle_offset': int(os.getenv('SERVO_OFFSET_ARM_L', 0)),
                'min_angle': int(os.getenv('SERVO_MIN_ANGLE_ARM_L', 0)),
                'max_angle': int(os.getenv('SERVO_MAX_ANGLE_ARM_L', 180)),
                'up_angle': int(os.getenv('SERVO_UP_ANGLE_ARM_L', 100)),
                'mid_angle': int(os.getenv('SERVO_MID_ANGLE_ARM_L', 110)),
                'idle_angle': int(os.getenv('SERVO_IDLE_ANGLE_ARM_L', os.getenv('SERVO_MID_ANGLE_ARM_L', 120))),
                'center_angle': int(os.getenv('SERVO_CENTER_ARM_L', 120)),
                'reverse': _env_bool('SERVO_REVERSE_ARM_L', 'false'),
                'startup_angle': int(os.getenv('SERVO_IDLE_ANGLE_ARM_L', os.getenv('SERVO_MID_ANGLE_ARM_L', 120))),
            },
            'arm_r': {
                'pin': int(os.getenv('SERVO_PIN_ARM_R', 23)),
                'min_pulse': int(os.getenv('SERVO_MIN_PULSE_ARM_R', 600)),
                'max_pulse': int(os.getenv('SERVO_MAX_PULSE_ARM_R', 2300)),
                'angle_offset': int(os.getenv('SERVO_OFFSET_ARM_R', 0)),
                'min_angle': int(os.getenv('SERVO_MIN_ANGLE_ARM_R', 0)),
                'max_angle': int(os.getenv('SERVO_MAX_ANGLE_ARM_R', 180)),
                'up_angle': int(os.getenv('SERVO_UP_ANGLE_ARM_R', 120)),
                'salute_angle': int(os.getenv('SERVO_SALUTE_ANGLE_ARM_R', 60)),
                'mid_angle': int(os.getenv('SERVO_MID_ANGLE_ARM_R', 106)),
                'idle_angle': int(os.getenv('SERVO_IDLE_ANGLE_ARM_R', os.getenv('SERVO_MID_ANGLE_ARM_R', 91))),
                'center_angle': int(os.getenv('SERVO_CENTER_ARM_R', 91)),
                'reverse': _env_bool('SERVO_REVERSE_ARM_R', 'false'),
                'startup_angle': int(os.getenv('SERVO_IDLE_ANGLE_ARM_R', os.getenv('SERVO_MID_ANGLE_ARM_R', 91))),
            },
        }

        self.servo_configs = servo_configs

        for name, config in servo_configs.items():
            try:
                servo = Servo(
                    pin=config['pin'], 
                    min_pulse=config['min_pulse'], 
                    max_pulse=config['max_pulse'],
                    angle_offset=config.get('angle_offset', 0),
                    min_angle=config.get('min_angle', 0),
                    max_angle=config.get('max_angle', 180),
                    reverse=config.get('reverse', False)
                )
                # Only add the servo if pigpio was successfully initialized
                if servo.pi is None:
                    raise RuntimeError("pigpio not available or daemon not running.")
                
                self.servos[name] = servo
                self.servo_locks[name] = threading.Lock()
                offset_info = f" (offset: {config.get('angle_offset', 0)}°)" if config.get('angle_offset', 0) != 0 else ""
                reverse_info = " [REVERSED]" if config.get('reverse', False) else ""
                limit_info = f" [safe: {config.get('min_angle', 0)}°-{config.get('max_angle', 180)}°]"
                print(f"Initialized servo '{name}' on BCM pin {config['pin']}{offset_info}{reverse_info}{limit_info}")
                # Clear stale PWM from prior runs so servos do not keep moving after restart.
                try:
                    servo.detach()
                    time.sleep(0.03)
                except Exception:
                    pass
                # Optional startup positioning. Disabled by default to avoid boot-time jitter/looping.
                if self.startup_move_enabled and 'startup_angle' in config:
                    try:
                        servo.set_angle(config['startup_angle'])
                        time.sleep(self.startup_hold_s)
                        servo.detach()
                    except Exception:
                        pass
            except Exception as e:
                print(f"Warning: Could not initialize servo '{name}' on pin {config['pin']}: {e}")
        
        self.initialized = True

    def get_servo(self, name: str) -> Servo | None:
        """Returns the Servo instance for the given name."""
        return self.servos.get(name)

    def get_lock(self, name: str) -> threading.Lock | None:
        """Returns the lock for the given servo name."""
        return self.servo_locks.get(name)

    def set_angle(self, name: str, angle: int):
        """Sets the angle of a specific servo. Skips if angle unchanged."""
        servo = self.get_servo(name)
        if not servo:
            raise ValueError(f"Servo '{name}' not found.")

        with self.get_lock(name):
            if servo.current_angle is not None and servo.current_angle == int(angle):
                return  # already at this angle — skip redundant PWM write
            servo.set_angle(angle)

    def detach(self, name: str):
        """Stops PWM for a servo so it relaxes and draws no power."""
        servo = self.get_servo(name)
        if servo:
            servo.detach()

    def detach_all(self):
        """Stops PWM for every servo immediately."""
        for name in list(self.servos.keys()):
            self.detach(name)

    def center(self, name: str):
        """Centers a specific servo."""
        config = self.servo_configs.get(name, {})
        center_angle = int(config.get('center_angle', 90))
        self.set_angle(name, center_angle)

    def mechanical_center(self, name: str):
        """Move a specific servo to its true midpoint for horn alignment."""
        servo = self.get_servo(name)
        if not servo:
            raise ValueError(f"Servo '{name}' not found.")

        with self.get_lock(name):
            return servo.move_to_mechanical_center()

    def mechanical_center_all(self):
        """Move all initialized servos to their true midpoint for alignment."""
        pulses = {}
        for name in list(self.servos.keys()):
            pulses[name] = self.mechanical_center(name)
            time.sleep(0.1)
        return pulses

    def idle(self, name: str):
        """Moves a specific servo to its configured idle angle."""
        config = self.servo_configs.get(name, {})
        idle_angle = int(config.get('idle_angle', config.get('center_angle', 90)))
        self.set_angle(name, idle_angle)

    def cleanup(self):
        """Cleans up all servo resources."""
        if self._cleaned_up:
            print("[MultiServoController] Already cleaned up, skipping.")
            return
        
        self._cleaned_up = True
        for name, servo in self.servos.items():
            try:
                servo.cleanup()
                print(f"Cleaned up servo '{name}'.")
            except Exception as e:
                print(f"Error cleaning up servo '{name}': {e}")

# Create a singleton instance for the application to use
multi_servo_controller = MultiServoController()
