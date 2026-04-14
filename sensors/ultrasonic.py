from core.hardware_manager import hardware_manager
import RPi.GPIO as GPIO
import threading
import time
import random
import os


class Ultrasonic:
    """HC-SR04 ultrasonic distance sensor.

    Design notes:
    - Trigger pulse: 10 µs HIGH
    - Echo timeout: 30 ms (covers max range 400 cm at 340 m/s)
    - Multi-sample median filter eliminates random spikes
    - Minimum 60 ms between pulses (sensor spec: ≥60 ms inter-pulse)
    """

    _TRIGGER_PULSE_S = 0.000010   # 10 µs trigger pulse
    _ECHO_TIMEOUT_S = 0.030       # 30 ms = ~510 cm max — abort early for stability
    _INTER_PULSE_S = 0.065        # 65 ms between pulses (spec: 60 ms min)
    _SPEED_OF_SOUND_CMS = 34300   # cm/s at ~20 °C
    _VALID_MIN_CM = 2.0
    _VALID_MAX_CM = 400.0

    def __init__(self, trigger_pin, echo_pin):
        self.trigger_pin = trigger_pin
        self.echo_pin = echo_pin
        self.simulation_mode = hardware_manager.simulation_mode
        self._last_pulse_time = 0.0
        self._lock = threading.Lock()  # Prevent concurrent GPIO access

        if not self.simulation_mode:
            GPIO.setup(self.trigger_pin, GPIO.OUT)
            GPIO.output(self.trigger_pin, False)
            try:
                GPIO.setup(self.echo_pin, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)
            except TypeError:
                GPIO.setup(self.echo_pin, GPIO.IN)
            # Let pin settle
            time.sleep(0.05)
            print(f"Ultrasonic: TRIGGER=BCM{self.trigger_pin}, ECHO=BCM{self.echo_pin}")
        else:
            print("Ultrasonic: simulation mode")

    def _single_pulse(self):
        """Fire one pulse and return raw distance cm, or None on timeout/error."""
        # Enforce minimum inter-pulse gap
        elapsed = time.time() - self._last_pulse_time
        if elapsed < self._INTER_PULSE_S:
            time.sleep(self._INTER_PULSE_S - elapsed)

        # Ensure trigger is LOW before pulse
        GPIO.output(self.trigger_pin, False)
        time.sleep(0.000002)

        # Fire 10 µs trigger pulse
        GPIO.output(self.trigger_pin, True)
        time.sleep(self._TRIGGER_PULSE_S)
        GPIO.output(self.trigger_pin, False)
        self._last_pulse_time = time.time()

        # Wait for echo rising edge
        deadline = time.time() + self._ECHO_TIMEOUT_S
        while GPIO.input(self.echo_pin) == 0:
            if time.time() > deadline:
                return None   # No echo rising edge
        echo_start = time.time()

        # Wait for echo falling edge
        deadline = echo_start + self._ECHO_TIMEOUT_S
        while GPIO.input(self.echo_pin) == 1:
            if time.time() > deadline:
                return None   # Echo too long (object too close / stuck HIGH)
        echo_end = time.time()

        cm = (echo_end - echo_start) * self._SPEED_OF_SOUND_CMS / 2.0
        if self._VALID_MIN_CM <= cm <= self._VALID_MAX_CM:
            return cm
        return None

    def measure_distance(self, samples=3, retries=2):
        """Return stable distance using median of `samples` readings.

        Args:
            samples: Number of good readings to collect (odd preferred).
            retries: Total retry rounds if not enough good readings.

        Returns:
            Median distance in cm, or -1 on failure.
        """
        if self.simulation_mode:
            return round(random.uniform(5, 200), 1)

        with self._lock:
            good = []
            attempts = 0
            max_attempts = samples * (retries + 1)

            while len(good) < samples and attempts < max_attempts:
                cm = self._single_pulse()
                attempts += 1
                if cm is not None:
                    good.append(cm)

            if not good:
                print(f"[ULTRASONIC] No valid echo after {attempts} attempts")
                return -1

            good.sort()
            median = good[len(good) // 2]
            return round(median, 1)


if __name__ == '__main__':
    trigger = int(os.getenv('ULTRASONIC_TRIGGER_PIN', '27'))
    echo = int(os.getenv('ULTRASONIC_ECHO_PIN', '22'))
    sensor = Ultrasonic(trigger_pin=trigger, echo_pin=echo)
    print(f"Testing TRIGGER={trigger}, ECHO={echo}. Ctrl+C to exit.")
    try:
        while True:
            d = sensor.measure_distance()
            print(f"Distance: {d} cm" if d >= 0 else "No reading")
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        GPIO.cleanup()


if __name__ == '__main__':
    # This block allows testing this file directly
    # It is not used when imported by SensorManager
    print("--- Ultrasonic Sensor Direct Test ---")
    # NOTE: This test uses BCM pins 23/24 by default.
    # The main app uses 27/22. We will use the main app's pins for this test.
    trigger = int(os.getenv('ULTRASONIC_TRIGGER_PIN', '27'))
    echo = int(os.getenv('ULTRASONIC_ECHO_PIN', '22'))
    
    ultrasonic_sensor = Ultrasonic(trigger_pin=trigger, echo_pin=echo)
    
    print(f"Testing with TRIGGER={trigger}, ECHO={echo}. Press Ctrl+C to exit.")
    
    try:
        while True:
            dist = ultrasonic_sensor.measure_distance()
            if dist == -1:
                # Timeout error already printed
                pass
            elif dist == -2:
                print("Measurement out of range.")
            else:
                print(f"Measured Distance = {dist:.1f} cm")
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nMeasurement stopped by User.")
    finally:
        GPIO.cleanup()
        print("GPIO cleanup complete.")
