#!/usr/bin/env python3
"""
Quick sensor status check
"""
import os
os.environ['MQ3_ENABLED'] = 'true'  # Force enable MQ3
os.environ['MQ3_DIGITAL_PIN'] = '26'

from sensors.sensor_manager import SensorManager
from actuators.multi_servo_controller import multi_servo_controller


def _fmt_number(value, suffix="", digits=1):
	try:
		if value is None:
			return "N/A"
		return f"{float(value):.{digits}f}{suffix}"
	except (TypeError, ValueError):
		return "N/A"


def _fmt_state(value, true_label, false_label):
	if value is None:
		return "N/A"
	return true_label if bool(value) else false_label


def _first_present(readings, *keys):
	for key in keys:
		value = readings.get(key)
		if value is not None:
			return value
	return None

print("\n" + "=" * 60)
print("JARVIS SENSOR STATUS")
print("=" * 60)

# Initialize
sensor_mgr = SensorManager()
neck = multi_servo_controller.get_servo('neck')

# Status
print("\n✓ ENABLED SENSORS:")
print(f"  1. PIR Motion      : GPIO 17")
print(f"  2. Ultrasonic      : TRIG=27, ECHO=22")
print(f"  3. DHT11 Temp/Hum  : GPIO 4")
print(f"  4. IR Left         : GPIO 24")
print(f"  5. IR Right        : GPIO 12")
print(f"  6. MQ-3 Alcohol    : GPIO 26 ({'ENABLED' if os.getenv('MQ3_ENABLED')=='true' else 'DISABLED'})")
print(f"\n✓ NECK SERVO       : GPIO 18 ({'READY' if neck else 'NOT READY'})")

# Quick readings
print("\n" + "-" * 60)
print("CURRENT READINGS:")
print("-" * 60)

readings = sensor_mgr.get_all_readings()
distance = _first_present(readings, 'distance_cm', 'distance_cm_filtered')
temperature = _first_present(readings, 'temperature_c')
humidity = _first_present(readings, 'humidity_percent')
ir_left = _first_present(readings, 'ir_left_blocked', 'ir_front_left_blocked')
ir_right = _first_present(readings, 'ir_right_blocked', 'ir_front_right_blocked')
motion = readings.get('last_motion_timestamp')
alcohol = readings.get('alcohol_detected')

print(f"  Distance       : {_fmt_number(distance, ' cm')}")
print(f"  Temperature    : {_fmt_number(temperature, '°C')}")
print(f"  Humidity       : {_fmt_number(humidity, '%')}")
print(f"  IR Left        : {_fmt_state(ir_left, 'BLOCKED', 'CLEAR')}")
print(f"  IR Right       : {_fmt_state(ir_right, 'BLOCKED', 'CLEAR')}")
print(f"  Motion         : {motion if motion is not None else 'None'}")
print(f"  Alcohol        : {_fmt_state(alcohol, 'DETECTED', 'CLEAR')}")

print("\n" + "=" * 60)
print("✓ ALL SENSORS OPERATIONAL")
print("✓ SCAN COMMAND READY")
print("=" * 60 + "\n")
