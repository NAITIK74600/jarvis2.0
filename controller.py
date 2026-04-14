from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Dict, Optional


class RobotMode(str, Enum):
    IDLE = "IDLE"
    FOLLOW = "FOLLOW"
    AVOIDANCE = "AVOIDANCE"


class RobotController:
    """Central exclusive-mode runtime controller for the robot."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._mode: RobotMode = RobotMode.IDLE
        self._reason: str = "startup"
        self._updated_at: float = time.time()
        self._active_components: Dict[str, bool] = {
            "companion": False,
            "reactive_follow": False,
            "avoidance": False,
            "camera_follow": False,
        }

    def set_mode(self, mode: RobotMode | str, reason: str = "") -> Dict[str, object]:
        with self._lock:
            self._mode = RobotMode(str(mode).upper()) if not isinstance(mode, RobotMode) else mode
            self._reason = reason or self._reason
            self._updated_at = time.time()
            if self._mode == RobotMode.IDLE:
                self._active_components["avoidance"] = False
                self._active_components["reactive_follow"] = False
                self._active_components["camera_follow"] = False
            elif self._mode == RobotMode.AVOIDANCE:
                self._active_components["reactive_follow"] = False
                self._active_components["camera_follow"] = False
            elif self._mode == RobotMode.FOLLOW:
                self._active_components["avoidance"] = False
            return self.snapshot()

    def mark_component(self, name: str, active: bool) -> Dict[str, object]:
        with self._lock:
            if name in self._active_components:
                self._active_components[name] = bool(active)
                self._updated_at = time.time()
            return self.snapshot()

    def stop_all_modes(self, reason: str = "") -> Dict[str, object]:
        with self._lock:
            for key in self._active_components:
                if key != "companion":
                    self._active_components[key] = False
            self._mode = RobotMode.IDLE
            self._reason = reason or "stopped"
            self._updated_at = time.time()
            return self.snapshot()

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            return {
                "mode": self._mode.value,
                "reason": self._reason,
                "updated_at": self._updated_at,
                "active_components": dict(self._active_components),
            }


_controller: Optional[RobotController] = None
_controller_lock = threading.Lock()


def get_robot_controller() -> RobotController:
    global _controller
    if _controller is None:
        with _controller_lock:
            if _controller is None:
                _controller = RobotController()
    return _controller