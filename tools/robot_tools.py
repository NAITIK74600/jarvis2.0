"""
This module provides tools for controlling the robot's physical movements and gestures.
"""

from langchain.agents import tool
from core.body_language import body_language_engine as body_language
from actuators.multi_servo_controller import multi_servo_controller
from robot_command_controller import execute as execute_robot_command_impl

# Gesture alias map — maps Hinglish / English synonyms → canonical gesture names
_GESTURE_ALIASES = {
    # English aliases
    "raise_hands":         "raise_both_hands",
    "hands_up":            "raise_both_hands",
    "handup":              "raise_both_hands",
    "hand_up":             "raise_hand",
    "raise_hand":          "raise_hand",
    "raise_left":          "raise_left",
    "raise_right":         "raise_right",
    "left_hand":           "raise_left",
    "right_hand":          "raise_right",
    "wave":                "wave_right",
    "hello":               "greeting_wave",
    "hi":                  "greeting_wave",
    "bow":                 "nod",
    "reset":               "reset_position",
    "center":              "reset_position",
    "yes":                 "agree",
    "no":                  "disagree",
    # Hinglish aliases
    "haath_utha":          "raise_both_hands",
    "haath utha":          "raise_both_hands",
    "haathutha":           "raise_both_hands",
    "hath utha":           "raise_both_hands",
    "hathutha":            "raise_both_hands",
    "namaskaar":           "namaste",
    "pranam":              "namaste",
    "hila":                "wave_right",
    "hilao":               "wave_right",
    "sar hila":            "shake_head",
    "sochna":              "think",
    "socho":               "think",
}


def _resolve_gesture(name: str) -> str:
    """Return canonical gesture name after alias lookup (case-insensitive)."""
    key = name.lower().strip().replace(" ", "_")
    # Direct match in registry
    if key in body_language.gestures:
        return key
    # Alias match
    if key in _GESTURE_ALIASES:
        return _GESTURE_ALIASES[key]
    # Try original casing
    if name in body_language.gestures:
        return name
    return None


@tool
def perform_gesture(gesture_name: str) -> str:
    """
    Performs a pre-programmed body gesture.
    Available gestures: 'nod', 'shake_head', 'wave_right', 'wave_left',
    'raise_hand', 'raise_both_hands', 'agree', 'disagree', 'think',
    'namaste', 'greeting_wave', 'salute', 'reset_position'.
    Also understands Hinglish: 'haath utha', 'hath utha', 'namaskaar', etc.
    """
    resolved = _resolve_gesture(gesture_name)
    if resolved is None:
        available = sorted(list(body_language.gestures.keys()) + list(_GESTURE_ALIASES.keys()))[:20]
        return (f"Gesture '{gesture_name}' not found. "
                f"Available: {', '.join(sorted(body_language.gestures.keys()))}.")
    try:
        body_language.perform_gesture(resolved, blocking=True)
        return f"Gesture '{resolved}' performed successfully."
    except Exception as e:
        return f"Error performing gesture '{resolved}': {e}"

@tool
def set_servo_position(params: str) -> str:
    """
    Sets a single servo to a specific angle.
    Input format: "servo_name,angle" (e.g., "neck,100").
    Servo names: 'neck' (30-140, 100=front), 'arm_l' (0-150, 150=down, 0=up), 'arm_r' (0-150, 150=down, 0=up).
    """
    try:
        servo_name, angle_str = params.split(',')
        angle = int(angle_str)
        multi_servo_controller.set_angle(servo_name.strip(), angle)
        return f"Servo '{servo_name.strip()}' set to {angle} degrees."
    except Exception as e:
        return f"An error occurred: {e}. Use format 'servo_name,angle'."

@tool
def center_all_servos(_: str = "") -> str:
    """Centers all servos to their default rest position (neck=100 front, arm_l=150 down, arm_r=150 down)."""
    try:
        body_language.center_all()
        return "All servos have been centered."
    except Exception as e:
        return f"An error occurred while centering servos: {e}"

@tool
def execute_robot_command(command: str) -> str:
    """Execute a high-level robot command such as NECK_LEFT, ARM_LEFT_UP, BOTH_HANDS_UP, GESTURE_SALUTE, or RESET_POSTURE."""
    try:
        return execute_robot_command_impl(command)
    except Exception as e:
        return f"An error occurred while executing command '{command}': {e}"

all_robot_tools = [
    perform_gesture,
    set_servo_position,
    center_all_servos,
    execute_robot_command,
]
