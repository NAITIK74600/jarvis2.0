#!/usr/bin/env python3
"""High-level command router for the integrated robot runtime.

This keeps AI/voice output limited to stable command names while existing
multi-servo and gesture systems handle the hardware work.
"""

from __future__ import annotations

from actuators.multi_servo_controller import multi_servo_controller
from core.body_language import body_language_engine


def _center_angle(name: str) -> int:
    config = getattr(multi_servo_controller, "servo_configs", {}).get(name, {})
    return int(config.get("center_angle", 90))


def _min_angle(name: str) -> int:
    config = getattr(multi_servo_controller, "servo_configs", {}).get(name, {})
    return int(config.get("min_angle", 0))


def _max_angle(name: str) -> int:
    config = getattr(multi_servo_controller, "servo_configs", {}).get(name, {})
    return int(config.get("max_angle", 180))


def _is_reversed(name: str) -> bool:
    config = getattr(multi_servo_controller, "servo_configs", {}).get(name, {})
    return bool(config.get("reverse", False))


def _up_angle(name: str) -> int:
    config = getattr(multi_servo_controller, "servo_configs", {}).get(name, {})
    if "up_angle" in config:
        return int(config["up_angle"])
    return _max_angle(name) if _is_reversed(name) else _min_angle(name)


def _down_angle(name: str) -> int:
    return _center_angle(name)


def execute(command: str) -> str:
    normalized = (command or "").strip().upper()

    if normalized == "NECK_LEFT":
        multi_servo_controller.set_angle("neck", _max_angle("neck"))
        multi_servo_controller.detach("neck")
        return "Executed NECK_LEFT"
    if normalized == "NECK_RIGHT":
        multi_servo_controller.set_angle("neck", _min_angle("neck"))
        multi_servo_controller.detach("neck")
        return "Executed NECK_RIGHT"
    if normalized == "NECK_CENTER":
        multi_servo_controller.center("neck")
        multi_servo_controller.detach("neck")
        return "Executed NECK_CENTER"

    if normalized == "ARM_LEFT_UP":
        multi_servo_controller.set_angle("arm_l", _up_angle("arm_l"))
        multi_servo_controller.detach("arm_l")
        return "Executed ARM_LEFT_UP"
    if normalized == "ARM_LEFT_DOWN":
        multi_servo_controller.set_angle("arm_l", _down_angle("arm_l"))
        multi_servo_controller.detach("arm_l")
        return "Executed ARM_LEFT_DOWN"
    if normalized == "ARM_RIGHT_UP":
        multi_servo_controller.set_angle("arm_r", _up_angle("arm_r"))
        multi_servo_controller.detach("arm_r")
        return "Executed ARM_RIGHT_UP"
    if normalized == "ARM_RIGHT_DOWN":
        multi_servo_controller.set_angle("arm_r", _down_angle("arm_r"))
        multi_servo_controller.detach("arm_r")
        return "Executed ARM_RIGHT_DOWN"
    if normalized == "BOTH_HANDS_UP":
        multi_servo_controller.set_angle("arm_l", _up_angle("arm_l"))
        multi_servo_controller.set_angle("arm_r", _up_angle("arm_r"))
        multi_servo_controller.detach("arm_l")
        multi_servo_controller.detach("arm_r")
        return "Executed BOTH_HANDS_UP"
    if normalized in {"BOTH_HANDS_DOWN", "RESET_POSTURE", "RESET_ALL"}:
        body_language_engine.center_all()
        return f"Executed {normalized}"

    if normalized == "GESTURE_WAVE":
        body_language_engine.perform_gesture("wave_right", blocking=True)
        return "Executed GESTURE_WAVE"
    if normalized == "GESTURE_SALUTE":
        body_language_engine.perform_gesture("salute", blocking=True)
        return "Executed GESTURE_SALUTE"
    if normalized == "GESTURE_NAMASTE":
        body_language_engine.perform_parallel_gesture("namaste_sync", blocking=True)
        return "Executed GESTURE_NAMASTE"

    raise ValueError(f"Unknown command: {command}")