"""
Sensor Tools Factory

Uses a factory + closure pattern so each tool function captures the real,
initialized SensorManager instance at creation time.  The old approach of
applying @tool to instance methods was broken: @tool converts the method to a
class-level Tool object, so `self` was never passed at call time and
`self.mgr` was always inaccessible.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, List

from langchain_core.tools import tool, BaseTool

if TYPE_CHECKING:
    from sensors.sensor_manager import SensorManager


class SensorToolsFactory:
    """Factory that builds LangChain tools bound to a real SensorManager."""

    def __init__(self, mgr: "SensorManager") -> None:
        self.mgr = mgr

    def get_tools(self) -> List[BaseTool]:
        """Return tool list.  Each function closes over `mgr` directly."""
        mgr = self.mgr  # capture once — available in every closure below

        @tool
        def check_distance(_: str = "") -> str:
            """Return current distance in cm from the ultrasonic sensor."""
            if not mgr:
                return "Sensor manager not available, Sir."
            try:
                d = mgr.get_distance()
                if d is None or d < 0:
                    return "Unable to read distance, Sir. Sensor may be blocked or out of range."
                if d < 10:
                    return f"Very close, Sir. Only {d:.1f} centimetres."
                elif d < 50:
                    return f"Distance is {d:.1f} centimetres, Sir."
                else:
                    return f"Object detected at {d:.1f} centimetres, Sir."
            except Exception as e:
                return f"Distance sensor error, Sir: {e}"

        @tool
        def check_pir_motion(_: str = "") -> str:
            """Report how long ago the last motion was detected by the PIR sensor."""
            if not mgr:
                return "Sensor manager not available, Sir."
            ts = mgr.pir_sensor.last_motion_time if mgr.pir_sensor else None
            if not ts:
                return "No motion detected yet, Sir."
            age = time.time() - ts
            if age < 5:
                return f"Motion detected just {age:.0f} seconds ago, Sir."
            elif age < 60:
                return f"Last motion detected {age:.0f} seconds ago, Sir."
            else:
                return f"Last motion was {age / 60:.1f} minutes ago, Sir."

        @tool
        def check_alcohol(_: str = "") -> str:
            """Check if alcohol is detected by the MQ-3 sensor."""
            if not mgr:
                return "Sensor manager not available, Sir."
            if not mgr.mq3_sensor:
                return "The MQ-3 alcohol sensor is not enabled, Sir."
            try:
                detected = mgr.get_alcohol_level()
                if detected is None:
                    return "Unable to read the alcohol sensor, Sir."
                if detected:
                    return "Alert, Sir. Alcohol vapours detected in the environment."
                return "No alcohol detected, Sir. Air quality is normal."
            except Exception as e:
                return f"Alcohol sensor error, Sir: {e}"

        @tool
        def get_alcohol_status(_: str = "") -> str:
            """Get the current alcohol detection status: detected / clear / disabled / error."""
            if not mgr:
                return "unavailable"
            if not mgr.mq3_sensor:
                return "disabled"
            try:
                detected = mgr.get_alcohol_level()
                if detected is None:
                    return "error"
                return "detected" if detected else "clear"
            except Exception:
                return "error"

        @tool
        def get_environment_readings(_: str = "") -> str:
            """Get temperature and humidity from the DHT11 sensor."""
            if not mgr:
                return "Sensor manager not available, Sir."
            if not mgr.dht_sensor:
                return "DHT11 temperature/humidity sensor not available, Sir."
            try:
                temp = mgr.get_temperature()
                humidity = mgr.get_humidity()
                if temp is None or humidity is None:
                    return "Unable to read environmental data, Sir. Sensor may need a moment."
                return f"Temperature is {temp:.1f}°C with {humidity:.1f}% humidity, Sir."
            except Exception as e:
                return f"Environmental sensor error, Sir: {e}"

        @tool
        def get_all_sensor_readings(_: str = "") -> str:
            """Get readings from all available sensors (temperature, humidity, distance, motion, alcohol, IR)."""
            if not mgr:
                return "Sensor system not initialized, Sir."

            try:
                from actuators.display import display as _disp
                has_display = True
            except Exception:
                has_display = False
                _disp = None

            try:
                if has_display:
                    try:
                        _disp.show_face('thinking')
                        time.sleep(0.2)
                        _disp.clear()
                        _disp.write_text("Reading", row=0, col=4)
                        _disp.write_text("Sensors...", row=1, col=3)
                        time.sleep(0.4)
                    except Exception:
                        pass

                readings = mgr.get_all_readings()
                parts = []

                # Temperature / humidity
                temp = readings.get('temperature_c')
                hum = readings.get('humidity_percent')
                if temp is not None and hum is not None:
                    parts.append(f"Temp: {temp:.1f}°C, Humidity: {hum:.1f}%")
                    if has_display:
                        try:
                            _disp.clear()
                            _disp.write_text(f"Temp:{temp:.1f}C", row=0, col=2)
                            _disp.write_text(f"Hum:{hum:.1f}%", row=1, col=2)
                            time.sleep(0.8)
                        except Exception:
                            pass
                else:
                    parts.append("Temp/Humidity: N/A")

                # Distance
                dist = readings.get('distance_cm')
                if dist is not None and dist >= 0:
                    parts.append(f"Distance: {dist:.1f} cm")
                    if has_display:
                        try:
                            _disp.clear()
                            _disp.write_text("Distance", row=0, col=4)
                            _disp.write_text(f"{dist:.1f} cm", row=1, col=5)
                            time.sleep(0.8)
                        except Exception:
                            pass
                else:
                    parts.append("Distance: N/A")

                # Front IR sensors
                ir_fl = readings.get('ir_front_left_blocked')
                ir_fr = readings.get('ir_front_right_blocked')
                if ir_fl is not None and ir_fr is not None:
                    parts.append(f"IR FL:{'BLOCK' if ir_fl else 'CLEAR'} FR:{'BLOCK' if ir_fr else 'CLEAR'}")
                    if has_display:
                        try:
                            _disp.clear()
                            _disp.write_text("Front IR", row=0, col=4)
                            _disp.write_text(f"FL:{'X' if ir_fl else 'O'} FR:{'X' if ir_fr else 'O'}", row=1, col=3)
                            time.sleep(0.8)
                        except Exception:
                            pass

                # Cliff sensor
                cliff_safe = readings.get('cliff_safe')
                if cliff_safe is not None:
                    parts.append(f"Cliff: {'SAFE' if cliff_safe else 'DANGER'}")
                    if has_display:
                        try:
                            _disp.clear()
                            _disp.write_text("Cliff Sensor", row=0, col=1)
                            _disp.write_text(f"{'SAFE' if cliff_safe else 'EDGE!'}", row=1, col=5)
                            time.sleep(0.8)
                        except Exception:
                            pass

                # Smoke (MQ-2)
                smoke = readings.get('smoke_detected')
                if smoke is not None:
                    parts.append(f"Smoke: {'DETECTED' if smoke else 'Clear'}")
                else:
                    parts.append("Smoke: disabled")

                # Alcohol (MQ-3)
                alcohol = readings.get('alcohol_detected')
                if alcohol is not None:
                    parts.append(f"Alcohol: {'DETECTED' if alcohol else 'Clear'}")
                else:
                    parts.append("Alcohol: disabled")

                # Motion
                motion_ts = readings.get('last_motion_timestamp')
                if motion_ts:
                    age = time.time() - motion_ts
                    parts.append(f"Motion: {age:.0f}s ago")
                else:
                    parts.append("Motion: none")

                if has_display:
                    try:
                        _disp.clear()
                        _disp.write_text("Scan Done", row=0, col=3)
                        _disp.show_face('happy')
                    except Exception:
                        pass

                return "Sensor readings, Sir: " + " | ".join(parts)

            except Exception as e:
                return f"Error reading sensors, Sir: {e}"

        return [
            check_distance,
            check_pir_motion,
            check_alcohol,
            get_alcohol_status,
            get_environment_readings,
            get_all_sensor_readings,
        ]


# Kept for import compatibility — always empty; use SensorToolsFactory instead.
all_sensor_tools: list = []

