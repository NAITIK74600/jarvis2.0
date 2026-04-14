"""
Sensor Fusion Engine for Urban Risk Management

This module contains the core logic for the "Sensor Fusion" feature, designed
to win the Project Expo. It runs in a background thread, continuously analyzing
data from multiple sensors to identify complex risk scenarios.
"""
from __future__ import annotations
import threading
import time
from typing import TYPE_CHECKING, Optional, Dict, Any

if TYPE_CHECKING:
    from sensors.sensor_manager import SensorManager
    from core.voice_engine import VoiceEngine
    import queue

class SensorFusionEngine:
    """
    Analyzes sensor data to detect and report on predefined risk scenarios.
    """
    def __init__(
        self,
        sensor_manager: SensorManager,
        voice_engine: Optional[VoiceEngine] = None,
        ui_queue: Optional[queue.Queue] = None,
    ):
        self.sensor_manager = sensor_manager
        self.voice_engine = voice_engine
        self.ui_queue = ui_queue
        
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._data_lock = threading.Lock()  # Protects active_risks & last_report_time
        
        # State tracking for scenarios
        self.active_risks: Dict[str, Any] = {}
        self.last_report_time: Dict[str, float] = {}
        self.report_cooldown = 30  # seconds between reports for the same risk

        # State for "Suspicious Object" scenario
        self._suspicious_object_state = {
            "detected_time": None,
            "last_position": None,
        }

        # State for approach speed detection
        self._distance_history = []  # [(timestamp, distance_cm), ...]
        self._max_distance_history = 10

        # State for temperature trend
        self._temp_history = []  # [(timestamp, temp_c), ...]
        self._max_temp_history = 20

    def start(self):
        """Starts the sensor fusion monitoring thread."""
        if self._thread is not None:
            return  # Already running
        
        self._log("Sensor Fusion Engine starting...", "info")
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        """Stops the sensor fusion monitoring thread."""
        if self._thread is None:
            return
            
        self._log("Sensor Fusion Engine stopping...", "info")
        self._stop_event.set()
        self._thread.join(timeout=5)
        self._thread = None

    def get_risk_summary(self) -> str:
        """Returns a human-readable summary of currently active risks."""
        with self._data_lock:
            if not self.active_risks:
                return "All clear, Sir. No immediate risks detected by the fusion engine."
            
            summaries = []
            for risk_name, details in self.active_risks.items():
                summaries.append(f"- {risk_name}: {details['description']}")
                
        return "Active risk assessment, Sir:\n" + "\n".join(summaries)

    def _run(self):
        """The main loop for the background thread."""
        while not self._stop_event.is_set():
            try:
                # Get a fresh snapshot of all sensor readings
                readings = self.sensor_manager.get_all_readings(quick_mode=True)
                if not readings:
                    self._stop_event.wait(timeout=5)
                    continue

                # Track distance and temperature history for trend analysis
                now = time.time()
                dist = readings.get("distance_cm")
                if dist is not None and dist >= 0:
                    self._distance_history.append((now, dist))
                    if len(self._distance_history) > self._max_distance_history:
                        self._distance_history = self._distance_history[-self._max_distance_history:]

                temp = readings.get("temperature_c")
                if temp is not None:
                    self._temp_history.append((now, temp))
                    if len(self._temp_history) > self._max_temp_history:
                        self._temp_history = self._temp_history[-self._max_temp_history:]

                # Run all scenario checks
                self._check_environmental_hazards(readings)
                self._check_intrusion_and_objects(readings)
                self._check_congestion_and_safety(readings)
                self._check_cliff_safety(readings)
                self._check_front_obstacle(readings)
                self._check_approach_speed(readings)
                self._check_temperature_trend(readings)

            except Exception as e:
                self._log(f"Error in fusion engine loop: {e}", "error")
            
            self._stop_event.wait(timeout=1.5)  # Check every 1.5 seconds (was 2)

    def _report_risk(self, name: str, description: str, level: str = "warning", speak: bool = False):
        """Logs, reports, and optionally speaks about a detected risk."""
        current_time = time.time()
        
        with self._data_lock:
            # Avoid spamming reports for the same risk
            if current_time - self.last_report_time.get(name, 0) < self.report_cooldown:
                return
                
            self.active_risks[name] = {"description": description, "level": level, "timestamp": current_time}
            self.last_report_time[name] = current_time
        
        report_msg = f"[RISK DETECTED: {name.upper()}] {description}\n"
        self._log(report_msg, "risk") # Custom tag for UI
        
        if speak and self.voice_engine:
            # Make the spoken alert dramatic and urgent for expo demonstration
            spoken_alert = f"Alert, Sir! {description}"
            try:
                self.voice_engine.speak(spoken_alert)
            except Exception as e:
                self._log(f"Failed to speak risk alert: {e}", "error")

    def _clear_risk(self, name: str):
        """Removes a risk from the active list if it's no longer detected."""
        with self._data_lock:
            if name in self.active_risks:
                del self.active_risks[name]
                self._log(f"[RISK CLEARED: {name.upper()}]\n", "info")

    def _log(self, msg: str, tag: Optional[str] = None):
        """Puts a message on the UI queue if it exists."""
        if self.ui_queue:
            self.ui_queue.put(("log", {"msg": msg, "tag": tag}))
        else:
            print(f"[{tag or 'FusionEngine'}] {msg.strip()}")

    # --- SCENARIO IMPLEMENTATIONS ---

    def _check_environmental_hazards(self, readings: Dict[str, Any]):
        """Scenario 1: Urban Environmental Hazard Alert (Fire, Smoke & Flood)"""
        temp = readings.get("temperature_c")
        humidity = readings.get("humidity_percent")
        distance = readings.get("distance_cm")
        smoke = readings.get("smoke_detected")

        # Smoke Detection (MQ-2) — highest fire priority
        if smoke:
            level = "critical" if (temp is not None and temp > 35) else "high"
            extra = f" Temperature: {temp}°C." if temp is not None else ""
            self._report_risk(
                "Smoke Detected",
                f"Smoke or combustible gas detected by MQ-2 sensor!{extra} Evacuate area immediately!",
                level=level,
                speak=True
            )
        else:
            self._clear_risk("Smoke Detected")

        # Fire Hazard Logic (heat + humidity, enhanced with smoke)
        if temp is not None and humidity is not None:
            if (temp > 38 and humidity > 70) or (smoke and temp > 35):
                level = "critical" if temp > 45 else "warning"
                self._report_risk(
                    "Fire Hazard",
                    f"{'Critical fire' if temp > 45 else 'Fire'} risk! Heat at {temp}°C with {humidity}% humidity. Immediate action required!",
                    level=level,
                    speak=True
                )
            else:
                self._clear_risk("Fire Hazard")

        # Flood Hazard Logic (assumes ultrasonic sensor monitors water level / proximity)
        if distance is not None:
            if distance < 25 and humidity is not None and humidity > 80:
                self._report_risk(
                    "Urban Flood Alert",
                    f"Emergency! Flood risk detected. Object at {distance:.0f} centimeters with {humidity}% humidity!",
                    level="critical",
                    speak=True
                )
            else:
                self._clear_risk("Urban Flood Alert")

    def _check_intrusion_and_objects(self, readings: Dict[str, Any]):
        """Scenario 2: Intelligent Intrusion & Suspicious Object Detection"""
        motion_age = time.time() - readings.get("last_motion_timestamp", 0) if readings.get("last_motion_timestamp") else 999
        distance = readings.get("distance_cm")
        
        # For this demo, we'll simulate the IR sensor logic based on motion and distance.
        # In a real setup, you'd get a direct reading from the IR sensor.
        ir_line_broken = motion_age < 5 and distance is not None and distance < 200

        # Suspicious Object Logic
        if ir_line_broken and distance is not None and 10 < distance < 150:
            # An object is present in the monitored zone
            if self._suspicious_object_state["detected_time"] is None:
                # First time seeing this object
                self._suspicious_object_state["detected_time"] = time.time()
                self._suspicious_object_state["last_position"] = distance
            else:
                # Object was already there, check if it has been left unattended
                time_stationary = time.time() - self._suspicious_object_state["detected_time"]
                
                # Check if position is roughly the same
                is_stationary = abs(distance - self._suspicious_object_state.get("last_position", distance)) < 10

                if time_stationary > 60 and is_stationary: # More than 60 seconds
                    self._report_risk(
                        "Suspicious Unattended Object",
                        f"Warning! Unidentified object has remained stationary for over one minute at {distance:.0f} centimeters. Security protocol initiated!",
                        level="high",
                        speak=True
                    )
        else:
            # No object detected, clear the state and the risk
            self._suspicious_object_state["detected_time"] = None
            self._suspicious_object_state["last_position"] = None
            self._clear_risk("Suspicious Unattended Object")

    def _check_congestion_and_safety(self, readings: Dict[str, Any]):
        """Scenario 3: High-Traffic Congestion & Pedestrian Safety Alert"""
        # This is a simplified simulation. A real implementation would need more robust counting.
        motion_age = time.time() - readings.get("last_motion_timestamp", 0) if readings.get("last_motion_timestamp") else 999
        distance = readings.get("distance_cm")

        # High Congestion Logic
        # We simulate "high traffic" if motion is constant and average distance is low.
        if motion_age < 3 and distance is not None and distance < 50:
             self._report_risk(
                "High Congestion",
                f"Attention! High traffic density detected. Average clearance is critically low at {distance:.0f} centimeters!",
                level="medium",
                speak=True  # Enable voice alerts for expo
            )
        else:
            self._clear_risk("High Congestion")
            
        # Pedestrian Safety Logic
        # This is harder to simulate without object velocity, but we can try.
        # IF motion is detected near a 'road' (e.g. PIR is aimed at a sidewalk)
        # AND ultrasonic detects a fast-approaching object (we can't measure speed directly, so this is a placeholder)
        # For the demo, we'll trigger it if motion is recent and distance is close.
        if motion_age < 5 and distance is not None and distance < 100:
            self._report_risk(
                "Pedestrian Safety Hazard",
                f"Caution! Pedestrian activity detected near close obstacle at {distance:.0f} centimeters. Safety protocols active!",
                level="high",
                speak=True  # Enable voice alerts for expo
            )
        else:
            self._clear_risk("Pedestrian Safety Hazard")

    def _check_cliff_safety(self, readings: Dict[str, Any]):
        """Scenario 4: Cliff/Edge Detection Safety Alert"""
        cliff_safe = readings.get("cliff_safe")
        if cliff_safe is None:
            return  # Cliff sensor not available

        if not cliff_safe:
            self._report_risk(
                "Cliff Edge Detected",
                "Danger! Edge or cliff detected beneath the robot. Movement halted for safety!",
                level="critical",
                speak=True
            )
        else:
            self._clear_risk("Cliff Edge Detected")

    def _check_front_obstacle(self, readings: Dict[str, Any]):
        """Scenario 5: Front Obstacle Detection combining IR + Ultrasonic"""
        ir_fl = readings.get("ir_front_left_blocked", False)
        ir_fr = readings.get("ir_front_right_blocked", False)
        distance = readings.get("distance_cm")

        both_blocked = ir_fl and ir_fr
        one_blocked = ir_fl or ir_fr

        if both_blocked and distance is not None and distance < 30:
            self._report_risk(
                "Front Path Blocked",
                f"Path completely blocked! Both front IR sensors triggered, obstacle at {distance:.0f} cm. Evasive action recommended!",
                level="critical",
                speak=True
            )
        elif both_blocked:
            self._report_risk(
                "Front Path Blocked",
                "Wide obstacle detected by both front IR sensors. Recommending full stop or reverse!",
                level="high",
                speak=False
            )
        elif one_blocked and distance is not None and distance < 50:
            side = "left" if ir_fl else "right"
            self._report_risk(
                "Front Path Blocked",
                f"Obstacle detected on {side} side at close range ({distance:.0f} cm). Steering away recommended!",
                level="medium",
                speak=False
            )
        else:
            self._clear_risk("Front Path Blocked")

    def _check_approach_speed(self, readings: Dict[str, Any]):
        """Scenario 6: Fast Approaching Object Detection using distance history"""
        if len(self._distance_history) < 3:
            return  # Not enough data

        # Compare recent readings to detect rapid approach
        recent = self._distance_history[-3:]
        t0, d0 = recent[0]
        t2, d2 = recent[-1]
        dt = t2 - t0
        if dt < 0.5:
            return  # Too close in time, unreliable

        speed_cm_per_sec = (d0 - d2) / dt  # Positive = approaching

        if speed_cm_per_sec > 50 and d2 < 100:
            self._report_risk(
                "Fast Approaching Object",
                f"Object approaching rapidly at {speed_cm_per_sec:.0f} cm/s, now {d2:.0f} cm away! Collision imminent!",
                level="critical",
                speak=True
            )
        elif speed_cm_per_sec > 20 and d2 < 150:
            self._report_risk(
                "Fast Approaching Object",
                f"Object approaching at {speed_cm_per_sec:.0f} cm/s, currently {d2:.0f} cm away. Monitoring closely.",
                level="medium",
                speak=False
            )
        else:
            self._clear_risk("Fast Approaching Object")

    def _check_temperature_trend(self, readings: Dict[str, Any]):
        """Scenario 7: Rapid Temperature Rise Detection (thermal runaway/fire precursor)"""
        if len(self._temp_history) < 5:
            return  # Need at least 5 readings for trend

        recent = self._temp_history[-5:]
        t0, temp0 = recent[0]
        t4, temp4 = recent[-1]
        dt = t4 - t0
        if dt < 5:
            return  # Need at least 5 seconds of data

        rise_per_min = ((temp4 - temp0) / dt) * 60  # °C per minute

        if rise_per_min > 5:
            self._report_risk(
                "Rapid Temperature Rise",
                f"Warning! Temperature rising at {rise_per_min:.1f}°C/min (from {temp0:.1f}°C to {temp4:.1f}°C). Possible thermal event!",
                level="high",
                speak=True
            )
        elif rise_per_min > 2:
            self._report_risk(
                "Rapid Temperature Rise",
                f"Temperature trending upward at {rise_per_min:.1f}°C/min. Currently {temp4:.1f}°C. Monitoring.",
                level="medium",
                speak=False
            )
        else:
            self._clear_risk("Rapid Temperature Rise")
