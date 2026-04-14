"""
Autonomous obstacle-avoidance driver using Ultrasonic + dual IR sensors.

- Uses ultrasonic distance for forward clearance and speed scaling.
- Uses left/right IR (active LOW) for immediate proximity braking/steer.
- Runs in a background thread; expose start/stop/status as tools.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

try:
    from langchain_core.tools import tool
except ImportError:  # pragma: no cover
    try:
        from langchain.tools import tool
    except ImportError:  # pragma: no cover
        def tool(func):  # type: ignore
            return func

from tools.motor_tools import motor_controller
from controller import RobotMode, get_robot_controller


class AvoidanceDriver:
    def __init__(self):
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._running = False
        self._last_action = "idle"

    def is_running(self) -> bool:
        return self._running

    def start(self, duration: Optional[float] = None) -> str:
        if self._running:
            return "Avoidance is already running."
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(duration,), daemon=True)
        self._thread.start()
        self._running = True
        return "Avoidance drive started."

    def stop(self) -> str:
        if not self._running:
            return "Avoidance is not running."
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        motor_controller.stop()
        self._running = False
        return "Avoidance drive stopped."

    def status(self) -> str:
        return f"running={self._running}, last_action={self._last_action}"

    def _run(self, duration: Optional[float]):
        mgr = getattr(motor_controller, "sensor_manager", None)
        if not mgr:
            self._last_action = "no-sensor-manager"
            self._running = False
            return

        # Control loop
        start_time = time.time()
        try:
            while not self._stop.is_set():
                # Duration timeout
                if duration is not None and (time.time() - start_time) >= duration:
                    break

                # Sample sensors
                dist = mgr.get_distance() if mgr.ultrasonic_sensor else None
                left_blocked = mgr.ir_front_left.is_blocked() if getattr(mgr, 'ir_front_left', None) else False
                right_blocked = mgr.ir_front_right.is_blocked() if getattr(mgr, 'ir_front_right', None) else False

                # Cliff/edge detection — highest priority safety check
                if not mgr.is_cliff_safe():
                    motor_controller.stop()
                    self._last_action = "cliff-edge-stop"
                    # Back away from the edge slowly
                    motor_controller.backward(speed=50, duration=0.4)
                    self._last_action = "cliff-backup"
                    time.sleep(0.1)
                    continue

                # Immediate IR braking (front obstacle sensors)
                if left_blocked and right_blocked:
                    motor_controller.stop()
                    # Back off and pivot right
                    motor_controller.backward(speed=70, duration=0.3)
                    motor_controller.right(speed=70, duration=0.35)
                    self._last_action = "escape-back-right"
                    continue
                elif left_blocked:
                    motor_controller.stop()
                    motor_controller.right(speed=70, duration=0.25)
                    self._last_action = "avoid-left"
                    continue
                elif right_blocked:
                    motor_controller.stop()
                    motor_controller.left(speed=70, duration=0.25)
                    self._last_action = "avoid-right"
                    continue

                # Ultrasonic-based speed banding
                if dist is None or dist < 0:
                    # Unknown distance -> cautious creep
                    motor_controller.forward(speed=50)
                    self._last_action = "creep-unknown"
                else:
                    if dist < 20:
                        motor_controller.stop()
                        # Nudge back a little
                        motor_controller.backward(speed=60, duration=0.2)
                        self._last_action = "stop-too-close"
                    elif dist < 35:
                        motor_controller.forward(speed=55)
                        self._last_action = f"forward-slow({int(dist)}cm)"
                    elif dist < 80:
                        motor_controller.forward(speed=75)
                        self._last_action = f"forward-med({int(dist)}cm)"
                    else:
                        motor_controller.forward(speed=90)
                        self._last_action = f"forward-fast({int(dist)}cm)"

                time.sleep(0.06)
        finally:
            motor_controller.stop()
            self._running = False


driver = AvoidanceDriver()


@tool
def start_avoidance_drive(duration: str = "") -> str:
    """Start autonomous obstacle avoidance using IR+Ultrasonic. Optional duration in seconds."""
    dur = None
    if duration:
        try:
            dur = float(duration)
        except ValueError:
            return "Invalid duration. Provide seconds as a number."
    controller = get_robot_controller()
    controller.set_mode(RobotMode.AVOIDANCE, reason="avoidance_start")
    controller.mark_component("avoidance", True)
    return driver.start(dur)


@tool
def stop_avoidance_drive(_: str = "") -> str:
    """Stop the autonomous obstacle avoidance driver."""
    controller = get_robot_controller()
    controller.mark_component("avoidance", False)
    controller.stop_all_modes(reason="avoidance_stop")
    return driver.stop()


@tool
def get_avoidance_status(_: str = "") -> str:
    """Get current status of the avoidance driver (running and last action)."""
    controller = get_robot_controller().snapshot()
    return f"{driver.status()}, mode={controller.get('mode')}"
