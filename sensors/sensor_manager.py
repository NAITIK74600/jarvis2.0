"""
Sensor Manager
Initializes and manages all connected sensors.
Provides a single point of access to sensor data.
"""
import time
import threading
import os
from sensors.dht import DHT
from sensors.mq2 import MQ2
from sensors.mq3 import MQ3
from sensors.pir import PIR
from sensors.ultrasonic import Ultrasonic
from sensors.ir_obstacle import IRObstacleSensor

class SensorManager:
    def __init__(self, motion_callback=None):
        print("Initializing Sensor Manager...")
        self.motion_callback = motion_callback
        self.sensor_status = {}
        self.sensor_types = {
            "pir": {"type": "PIR", "signal": "digital", "purpose": "human_motion"},
            "ultrasonic": {"type": "HC-SR04", "signal": "distance", "purpose": "range_obstacle"},
            "mq2": {"type": "MQ-2", "signal": "digital", "purpose": "smoke_gas"},
            "mq3": {"type": "MQ-3", "signal": "digital", "purpose": "alcohol_gas"},
            "dht": {"type": "DHT", "signal": "temp_humidity", "purpose": "environment"},
            "ir_front_left": {"type": "E18-D80NK", "signal": "digital", "purpose": "obstacle_front_left"},
            "ir_front_right": {"type": "E18-D80NK", "signal": "digital", "purpose": "obstacle_front_right"},
            "ir_cliff": {"type": "IR obstacle", "signal": "digital", "purpose": "cliff_edge_detection"},
        }
        self._mq3_raw_state = None
        self._mq3_raw_state_only = None  # Simplified: direct read, no streak logic
        
        # PIR motion sensor (defaults to BCM 17)
        pir_pin = int(os.getenv('PIR_PIN', '17'))
        try:
            print(f"Configuring PIR sensor on BCM {pir_pin}")
            self.pir_sensor = PIR(pin=pir_pin, on_motion_callback=self._pir_motion_wrapper)
            self.sensor_status['pir'] = True
            print("✓ PIR sensor initialized")
        except Exception as e:
            print(f"✗ PIR sensor failed: {e} (Pin: {pir_pin})")
            self.pir_sensor = None
            self.sensor_status['pir'] = False

        # Ultrasonic sensor (updated pins: 27=TRIG, 22=ECHO to avoid servo conflict)
        trig_pin = int(os.getenv('ULTRASONIC_TRIGGER_PIN', '27'))
        echo_pin = int(os.getenv('ULTRASONIC_ECHO_PIN', '22'))
        try:
            print(f"Configuring ultrasonic sensor (TRIG={trig_pin}, ECHO={echo_pin})")
            self.ultrasonic_sensor = Ultrasonic(trigger_pin=trig_pin, echo_pin=echo_pin)
            self.sensor_status['ultrasonic'] = True
            print("✓ Ultrasonic sensor initialized")
        except Exception as e:
            print(f"✗ Ultrasonic sensor failed: {e} (TRIG={trig_pin}, ECHO={echo_pin})")
            self.ultrasonic_sensor = None
            self.sensor_status['ultrasonic'] = False

        # MQ-2 smoke/gas sensor (digital D0)
        mq2_enabled = os.getenv('MQ2_ENABLED', 'false').lower() in ('true', '1', 'yes')
        mq2_pin = int(os.getenv('MQ2_DIGITAL_PIN', '7'))
        if mq2_enabled:
            try:
                print(f"Configuring MQ-2 sensor (digital D0 on GPIO {mq2_pin})")
                self.mq2_sensor = MQ2(digital_pin=mq2_pin)
                self.sensor_status['mq2'] = True
                print(f"✓ MQ-2 sensor initialized (digital D0 on GPIO {mq2_pin})")
            except Exception as e:
                print(f"✗ MQ-2 sensor failed: {e} (Pin: {mq2_pin})")
                self.mq2_sensor = None
                self.sensor_status['mq2'] = False
        else:
            print(f"⊗ MQ-2 sensor disabled (set MQ2_ENABLED=true, Pin: {mq2_pin})")
            self.mq2_sensor = None
            self.sensor_status['mq2'] = False

        # MQ-3 alcohol sensor (digital D0)
        mq3_enabled = os.getenv('MQ3_ENABLED', 'false').lower() in ('true', '1', 'yes')
        digital_pin = int(os.getenv('MQ3_DIGITAL_PIN', '26'))
        if mq3_enabled:
            try:
                print(f"Configuring MQ-3 sensor (digital D0 on GPIO {digital_pin})")
                self.mq3_sensor = MQ3(digital_pin=digital_pin)
                self.sensor_status['mq3'] = True
                print(f"✓ MQ-3 sensor initialized (digital D0 on GPIO {digital_pin})")
            except Exception as e:
                print(f"✗ MQ-3 sensor failed: {e} (Pin: {digital_pin})")
                self.mq3_sensor = None
                self.sensor_status['mq3'] = False
        else:
            print(f"⊗ MQ-3 sensor disabled (set MQ3_ENABLED=true to enable digital D0 mode, Pin: {digital_pin})")
            self.mq3_sensor = None
            self.sensor_status['mq3'] = False

        # DHT sensor (single clean block)
        dht_pin = int(os.getenv('DHT_PIN', '4'))
        raw_type = os.getenv('DHT_TYPE', '11')
        digits_only = ''.join(ch for ch in raw_type if ch.isdigit())
        dht_type = digits_only if digits_only in ('11', '22') else '11'
        try:
            print(f"Configuring DHT sensor on BCM {dht_pin} (type DHT{dht_type})")
            self.dht_sensor = DHT(pin=dht_pin, sensor_type=f'DHT{dht_type}')
            self.sensor_status['dht'] = True
            print(f"✓ DHT sensor initialized (type DHT{dht_type}, Pin: {dht_pin}) - reads deferred to runtime")
        except Exception as e:
            print(f"✗ DHT sensor failed: {e} (Pin: {dht_pin}, Type: DHT{dht_type})")
            self.dht_sensor = None
            self.sensor_status['dht'] = False

        self.last_motion_time = None
        self.is_monitoring = False
        self.monitoring_thread = None
        self._closed = False

        # Front IR obstacle sensors (E18-D80NK)
        self.ir_front_left = None
        self.ir_front_right = None
        ir_fl_pin = int(os.getenv('IR_FRONT_LEFT_PIN', '16'))
        ir_fr_pin = int(os.getenv('IR_FRONT_RIGHT_PIN', '12'))
        try:
            self.ir_front_left = IRObstacleSensor(ir_fl_pin, 'front_left')
            self.sensor_status['ir_front_left'] = True
            print(f"✓ IR front-left sensor initialized (GPIO {ir_fl_pin})")
        except Exception as e:
            print(f"⊗ IR front-left sensor failed init: {e}")
            self.sensor_status['ir_front_left'] = False
        try:
            self.ir_front_right = IRObstacleSensor(ir_fr_pin, 'front_right')
            self.sensor_status['ir_front_right'] = True
            print(f"✓ IR front-right sensor initialized (GPIO {ir_fr_pin})")
        except Exception as e:
            print(f"⊗ IR front-right sensor failed init: {e}")
            self.sensor_status['ir_front_right'] = False

        # Cliff/edge detection IR sensor (existing IR moved to underside, facing down)
        # BLOCKED = ground present (safe), CLEAR = no ground (cliff → stop!)
        self.ir_cliff = None
        self.cliff_enabled = os.getenv('CLIFF_DETECTION_ENABLED', 'true').lower() in ('true', '1', 'yes')
        ir_cliff_pin = int(os.getenv('IR_CLIFF_PIN', '24'))
        try:
            self.ir_cliff = IRObstacleSensor(ir_cliff_pin, 'cliff')
            self.sensor_status['ir_cliff'] = True
            print(f"✓ IR cliff sensor initialized (GPIO {ir_cliff_pin})")
        except Exception as e:
            print(f"⊗ IR cliff sensor failed init: {e}")
            self.sensor_status['ir_cliff'] = False

        # Legacy aliases for backward compatibility
        self.ir_left = self.ir_front_left
        self.ir_right = self.ir_front_right
        
        # Print summary
        working = sum(self.sensor_status.values())
        total = len(self.sensor_status)
        print(f"Sensor Manager ready: {working}/{total} sensors operational")

    # --- Motion Handling ---
    def _pir_motion_wrapper(self):
        self.last_motion_time = time.time()
        if self.motion_callback:
            try:
                self.motion_callback()
            except Exception as e:
                print(f"Motion callback error: {e}")

    def set_motion_callback(self, callback):
        """Assign or replace the motion callback at runtime."""
        self.motion_callback = callback

    def start(self):
        """
        Starts all continuous monitoring sensors.
        """
        print("Starting continuous sensor monitoring...")
        if self.pir_sensor:
            self.pir_sensor.start_monitoring()
        self.is_monitoring = True
        print("Sensor Manager started.")

    def stop(self):
        """
        Stops all continuous monitoring sensors.
        """
        if self.is_monitoring:
            print("Stopping sensor monitoring...")
            if self.pir_sensor:
                self.pir_sensor.stop_monitoring()
            self.is_monitoring = False
            print("Sensor Manager stopped.")
        self._close_passive_sensors()

    def _close_passive_sensors(self):
        if self._closed:
            return
        if self.mq2_sensor and hasattr(self.mq2_sensor, "close"):
            self.mq2_sensor.close()
        if self.mq3_sensor and hasattr(self.mq3_sensor, "close"):
            self.mq3_sensor.close()
        if self.dht_sensor and hasattr(self.dht_sensor, "close"):
            self.dht_sensor.close()
        self._closed = True

    def get_distance(self, retries=2):
        """Return median distance in cm from ultrasonic, or None on failure."""
        if not self.ultrasonic_sensor:
            return None
        try:
            d = self.ultrasonic_sensor.measure_distance(samples=3, retries=retries)
            if d is not None and d >= 0:
                return d
        except Exception as e:
            print(f"[ULTRASONIC] get_distance error: {e}")
        return None

    def get_smoke_level(self):
        """Return True/False whether smoke/gas is confirmed detected by MQ-2."""
        if not self.mq2_sensor:
            return None
        try:
            return bool(self.mq2_sensor.read_smoke_detected())
        except Exception as e:
            print(f"Error reading MQ-2: {e}")
            return None

    def get_alcohol_level(self):
        """Return True/False whether alcohol is confirmed detected by MQ-3.

        The MQ3 class already applies multi-sample confirmation internally,
        so no additional streak counting is needed here.
        """
        if not self.mq3_sensor:
            return None
        try:
            return bool(self.mq3_sensor.read_alcohol_detected())
        except Exception as e:
            print(f"Error reading MQ-3: {e}")
            return None
    
    def get_temperature(self, retries=2):
        """
        Returns the temperature from the DHT sensor in Celsius.
        Reduced retries (2) for faster polling; callers can pass more if needed.
        """
        if not self.dht_sensor:
            return None
        
        for attempt in range(retries):
            try:
                temp = self.dht_sensor.read_temperature()
                if temp is not None and -40 < temp < 80:  # Valid DHT11 range
                    return temp
            except Exception as e:
                if attempt == retries - 1:
                    print(f"[DHT] Temperature failed after {retries} attempts: {e}")
            time.sleep(0.1 if attempt < 2 else 0.5)  # Longer delay after 2 attempts
        return None

    def get_humidity(self, retries=2):
        """
        Returns the humidity from the DHT sensor as a percentage.
        Reduced retries (2) for faster polling; callers can pass more if needed.
        """
        if not self.dht_sensor:
            return None
        
        for attempt in range(retries):
            try:
                humidity = self.dht_sensor.read_humidity()
                if humidity is not None and 0 <= humidity <= 100:  # Valid range
                    return humidity
            except Exception as e:
                if attempt == retries - 1:
                    print(f"[DHT] Humidity failed after {retries} attempts: {e}")
            time.sleep(0.1 if attempt < 2 else 0.5)  # Longer delay after 2 attempts
        return None

    def is_cliff_safe(self) -> bool:
        """Check if it's safe to move (no cliff/edge detected).

        The cliff IR sensor points DOWN at the ground.
        - BLOCKED (LOW) = ground present = safe → return True
        - CLEAR (HIGH) = no ground = cliff/edge = DANGER → return False

        Returns True if cliff detection is disabled or sensor unavailable.
        """
        if not self.cliff_enabled or not self.ir_cliff:
            return True
        return self.ir_cliff.is_blocked()

    def get_all_readings(self, quick_mode=False):
        """
        Returns a dictionary of all current sensor readings.
        Optimized for expo: Uses retry logic for reliable readings.
        Set quick_mode=True for faster but less reliable readings.
        """
        retries = 1 if quick_mode else 3
        
        readings = {
            "distance_cm": self.get_distance(retries=retries),
            "smoke_detected": self.get_smoke_level(),
            "alcohol_detected": self.get_alcohol_level(),
            "temperature_c": self.get_temperature(retries=retries),
            "humidity_percent": self.get_humidity(retries=retries),
            "last_motion_timestamp": self.pir_sensor.last_motion_time if self.pir_sensor else None,
            "ir_front_left_blocked": self.ir_front_left.is_blocked() if self.ir_front_left else None,
            "ir_front_right_blocked": self.ir_front_right.is_blocked() if self.ir_front_right else None,
            "ir_cliff_blocked": self.ir_cliff.is_blocked() if self.ir_cliff else None,
            "cliff_safe": self.is_cliff_safe(),
            # Legacy keys for backward compat
            "ir_left_blocked": self.ir_front_left.is_blocked() if self.ir_front_left else None,
            "ir_right_blocked": self.ir_front_right.is_blocked() if self.ir_front_right else None,
            "sensor_types": dict(self.sensor_types),
        }
        return readings

    def close(self):
        self.stop()

def default_motion_callback():
    """
    A default callback function for motion detection.
    """
    print(f"MOTION DETECTED at {time.ctime()}")

if __name__ == '__main__':
    # Example of how to use the SensorManager
    manager = SensorManager(motion_callback=default_motion_callback)
    manager.start()

    print("Sensor manager is running. Getting readings every 2 seconds for 30 seconds.")
    try:
        for i in range(15):
            readings = manager.get_all_readings()
            print(f"--- Readings at second {i*2} ---")
            print(f"  Distance: {readings.get('distance_cm', 'N/A'):.1f} cm")
            print(f"  Alcohol: {readings.get('alcohol_level_mg_l', 'N/A'):.2f} mg/L")
            print(f"  Temp: {readings.get('temperature_c', 'N/A'):.1f}°C")
            print(f"  Humidity: {readings.get('humidity_percent', 'N/A'):.1f}%")
            time.sleep(2)
    except KeyboardInterrupt:
        print("Interrupted by user.")
    finally:
        manager.stop()
        # The HardwareManager will handle the final GPIO.cleanup()
        print("Cleanup complete.")
