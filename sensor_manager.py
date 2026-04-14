from __future__ import annotations

from collections import deque
from statistics import median
from typing import Deque, Dict, Optional


class FilteredSensorManager:
    """Facade over the runtime SensorManager with extra filtering and mode-safe snapshots."""

    def __init__(self, runtime_manager=None, window: int = 3) -> None:
        self.runtime_manager = runtime_manager
        self._distance_window: Deque[float] = deque(maxlen=max(1, window))
        self._mq3_window: Deque[bool] = deque(maxlen=3)

    def bind(self, runtime_manager) -> None:
        self.runtime_manager = runtime_manager

    def _mgr(self):
        if self.runtime_manager is None:
            raise RuntimeError("Sensor manager not bound")
        return self.runtime_manager

    def filtered_distance(self) -> Optional[float]:
        mgr = self._mgr()
        distance = mgr.get_distance(retries=1)
        if distance is None or distance < 0:
            return None
        self._distance_window.append(float(distance))
        return float(median(self._distance_window))

    def gas_detected(self) -> Optional[bool]:
        mgr = self._mgr()
        if not getattr(mgr, "mq3_sensor", None):
            return None
        detected = bool(mgr.get_alcohol_level())
        self._mq3_window.append(detected)
        return sum(1 for item in self._mq3_window if item) >= 3

    def snapshot(self) -> Dict[str, object]:
        mgr = self._mgr()
        readings = mgr.get_all_readings(quick_mode=True) or {}
        readings["distance_cm_filtered"] = self.filtered_distance()
        readings["alcohol_confirmed"] = self.gas_detected()
        return readings
