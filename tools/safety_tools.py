"""Safety tools for obstacle avoidance and emergency stops."""
from __future__ import annotations

import time

try:
    from langchain_core.tools import tool
except ImportError:  # pragma: no cover
    try:
        from langchain.tools import tool
    except ImportError:  # pragma: no cover
        def tool(func):  # type: ignore
            return func

from tools.motor_tools import motor_controller

# thresholds (cm) for obstacle detection
STOP_DISTANCE_CM = 20
SLOW_DISTANCE_CM = 40

@tool
def check_front_obstacle(_: str = "") -> str:
    """Report the current frontal obstacle distance from the ultrasonic sensor."""
    sensor_manager = getattr(motor_controller, "sensor_manager", None)
    if not sensor_manager or not sensor_manager.ultrasonic_sensor:
        return "Ultrasonic sensor not available, Sir."

    distance = sensor_manager.get_distance()
    if distance is None or distance < 0:
        return "Unable to read distance at the moment."

    if distance < STOP_DISTANCE_CM:
        return f"Obstacle very close ({distance:.0f} cm). Please remove it before moving."
    if distance < SLOW_DISTANCE_CM:
        return f"Obstacle detected at {distance:.0f} cm. Proceed with caution."
    return f"Clear path ahead, distance is {distance:.0f} cm."

@tool
def safe_move_forward(duration: str = "2") -> str:
    """Move forward while continuously checking for obstacles and cliff edges. Stops if anything is too close or edge detected."""
    try:
        dur = float(duration) if duration else 2.0
    except ValueError:
        return "Invalid duration. Please provide a number."

    sensor_manager = getattr(motor_controller, "sensor_manager", None)
    if not sensor_manager or not sensor_manager.ultrasonic_sensor:
        return "Ultrasonic sensor not available, Sir."

    start_time = time.time()
    motor_controller.forward(speed=80)
    try:
        while time.time() - start_time < dur:
            # Cliff detection — highest priority
            if sensor_manager and not sensor_manager.is_cliff_safe():
                motor_controller.stop()
                motor_controller.backward(speed=50, duration=0.3)
                return "Emergency stop: cliff/edge detected! No ground under sensor. Backed away."

            distance = sensor_manager.get_distance()
            if distance is None:
                continue
            if distance >= 0 and distance < STOP_DISTANCE_CM:
                motor_controller.stop()
                return f"Emergency stop: obstacle at {distance:.0f} cm."

            # Front IR sensor check
            fl = getattr(sensor_manager, 'ir_front_left', None)
            fr = getattr(sensor_manager, 'ir_front_right', None)
            if (fl and fl.is_blocked()) or (fr and fr.is_blocked()):
                motor_controller.stop()
                return "Emergency stop: front IR obstacle detected."

            time.sleep(0.05)
    finally:
        motor_controller.stop()
    return f"Moved forward safely for {dur} seconds."

@tool
def emergency_stop(_: str = "") -> str:
    """Stop all motors immediately."""
    motor_controller.stop()
    return "Emergency stop activated. Motors are halted."


@tool
def check_cliff_status(_: str = "") -> str:
    """Check if the ground is present under the robot (cliff/edge detection)."""
    sensor_manager = getattr(motor_controller, "sensor_manager", None)
    if not sensor_manager:
        return "Sensor manager not available."
    cliff = getattr(sensor_manager, 'ir_cliff', None)
    if cliff is None:
        return "Cliff sensor not installed."
    if sensor_manager.is_cliff_safe():
        return "Ground detected — safe to move forward."
    return "WARNING: No ground detected! Possible cliff or edge ahead. Do NOT move forward."
