"""IR Obstacle Avoidance Sensor Module

Supports simple 3‑pin photoelectric IR obstacle sensors (VCC, GND, OUT).
These modules drive the OUT line HIGH (no obstacle) and pull LOW when an
object is detected within the tuned range (potentiometer adjustment).

We treat LOW as "blocked" (True) and HIGH as "clear" (False).

The class is lightweight and stateless except for the configured pin.
It relies on the shared HardwareManager for simulation mode detection.
"""
from __future__ import annotations

import time
import random
from core.hardware_manager import hardware_manager

try:  # Real hardware path
    import RPi.GPIO as GPIO  # type: ignore
except Exception:  # pragma: no cover - simulation/dev machines
    GPIO = None


class IRObstacleSensor:
    def __init__(self, pin: int, name: str = "ir"):
        self.pin = pin
        self.name = name
        self.simulation_mode = hardware_manager.simulation_mode or GPIO is None
        if not self.simulation_mode:
            try:
                GPIO.setup(self.pin, GPIO.IN)  # Module drives output actively
                print(f"[IR] Sensor '{self.name}' initialized on GPIO {self.pin}")
            except Exception as e:
                raise RuntimeError(f"IR sensor init failed on pin {self.pin}: {e}")
        else:
            print(f"[IR] Sensor '{self.name}' initialized on GPIO {self.pin} (Simulation Mode)")

    def is_blocked(self) -> bool:
        """Returns True if obstacle detected (LOW), False otherwise.

        In simulation mode we randomly return True occasionally.
        """
        if self.simulation_mode:
            # 10% chance of obstacle each call
            return random.random() < 0.1
        try:
            val = GPIO.input(self.pin)
            return val == GPIO.LOW
        except Exception as e:
            print(f"[IR] Read error on {self.name}: {e}")
            return False

    def get_state(self) -> str:
        return "BLOCKED" if self.is_blocked() else "CLEAR"

    def close(self):  # For API symmetry; nothing to release
        pass


if __name__ == "__main__":
    LEFT_PIN = 24
    RIGHT_PIN = 12
    left = IRObstacleSensor(LEFT_PIN, "left")
    right = IRObstacleSensor(RIGHT_PIN, "right")
    print("Starting IR obstacle quick test (Ctrl+C to exit)...")
    try:
        for i in range(20):
            print(f"{i:02d}: LEFT={left.get_state()} RIGHT={right.get_state()}")
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("Stopped by user.")