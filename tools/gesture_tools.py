"""
Gesture Tools Factory for Voice/AI control.

Uses closure pattern (like sensor_tools) so each tool captures
the _enqueue_servo function from web_ui at creation time.
"""
from __future__ import annotations

import time
import threading
from typing import List, Callable

from langchain_core.tools import tool, BaseTool


# All available gesture presets (must stay in sync with web_ui.py gesture API)
_GESTURE_PRESETS = {
    "center_all":  [("neck", 90), ("arm_l", 120), ("arm_r", 91)],
    "raise_both":  [("arm_l", 100), ("arm_r", 120)],
    "salute":      [("arm_r", 60)],
    "wave":        [("arm_r", 120), ("arm_r", 60), ("arm_r", 120), ("arm_r", 60), ("arm_r", 91)],
    "namaste":     [("arm_l", 100), ("arm_r", 120)],
    "bow":         [("neck", 130), ("neck", 90)],
    "nod_yes":     [("neck", 110), ("neck", 70), ("neck", 110), ("neck", 90)],
    "nod_no":      [("neck", 130), ("neck", 50), ("neck", 130), ("neck", 90)],
    "look_around": [("neck", 130), ("neck", 50), ("neck", 90)],
    "excited":     [("arm_l", 100), ("arm_r", 120), ("arm_l", 120), ("arm_r", 91),
                    ("arm_l", 100), ("arm_r", 120), ("arm_l", 120), ("arm_r", 91)],
    "thinking":    [("neck", 70), ("arm_r", 60)],
    "alert":       [("neck", 90), ("arm_l", 100), ("arm_r", 120)],
}


class GestureToolsFactory:
    """Factory that builds LangChain gesture tools bound to the servo enqueue function."""

    def __init__(self, enqueue_fn: Callable) -> None:
        self.enqueue = enqueue_fn

    def get_tools(self) -> List[BaseTool]:
        enqueue = self.enqueue

        @tool
        def perform_gesture(gesture_name: str) -> str:
            """
            Make JARVIS perform a physical gesture or body language action.
            Available gestures: wave, namaste, salute, bow, nod_yes, nod_no,
            raise_both, look_around, excited, thinking, alert, center_all.
            Use this when the user asks JARVIS to wave, greet physically,
            nod, salute, look around, show excitement, or any body movement.
            - gesture_name: one of the available gesture names
            """
            name = gesture_name.strip().lower().replace(" ", "_")
            # Aliases for natural language
            aliases = {
                "yes": "nod_yes", "no": "nod_no",
                "hands_up": "raise_both", "raise_hands": "raise_both",
                "look": "look_around", "scan": "look_around",
                "happy": "excited", "celebrate": "excited",
                "think": "thinking",
                "center": "center_all", "reset": "center_all",
                "hi": "wave", "hello": "wave",
                "pranam": "namaste", "namaskar": "namaste",
            }
            name = aliases.get(name, name)

            steps = _GESTURE_PRESETS.get(name)
            if not steps:
                available = ", ".join(sorted(_GESTURE_PRESETS.keys()))
                return f"Unknown gesture '{gesture_name}'. Available: {available}"

            def _run():
                for sname, angle in steps:
                    enqueue(sname, angle, priority=3, smooth=True, source="AI-Gesture")
                    time.sleep(0.35)

            threading.Thread(target=_run, daemon=True).start()
            return f"Performing {name} gesture now, Sir."

        @tool
        def list_gestures(_: str = "") -> str:
            """
            List all available physical gestures JARVIS can perform.
            Use this when the user asks what gestures or body movements are available.
            """
            names = sorted(_GESTURE_PRESETS.keys())
            return "Available gestures: " + ", ".join(names)

        return [perform_gesture, list_gestures]
