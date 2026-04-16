from core.hardware_manager import hardware_manager
import threading
import time
import random
import os

# Use pigpio for ultrasonic to avoid RPi.GPIO/pigpio conflict.
# Both servo.py (pigpio) and sensors run in the same process — RPi.GPIO
# on the same process can cause GPIO mode conflicts and init failures.
try:
    import pigpio as _pigpio_module
    from actuators.servo import get_shared_pigpio
    _use_pigpio = True
except ImportError:
    _pigpio_module = None
    _use_pigpio = False

# Fallback: RPi.GPIO only if pigpio unavailable
try:
    import RPi.GPIO as GPIO
except Exception:
    GPIO = None


class Ultrasonic:
    """HC-SR04 ultrasonic distance sensor.

    Uses pigpio callback-based timing (µs precision in C daemon) for
    reliable echo measurement.  Falls back to RPi.GPIO if pigpio unavailable.

    Design notes:
    - Trigger pulse: 10 µs HIGH
    - Echo measured via pigpio EITHER_EDGE callback (µs precision)
    - Multi-sample median filter eliminates random spikes
    - Minimum 60 ms between pulses (sensor spec: ≥60 ms inter-pulse)
    """

    _TRIGGER_PULSE_S = 0.000010   # 10 µs trigger pulse
    _ECHO_TIMEOUT_S = 0.030       # 30 ms = ~510 cm max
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
        self._use_pigpio = False
        self._pi = None
        self._cb = None           # pigpio callback handle
        self._rise_tick = None    # rising edge tick (µs)
        self._fall_tick = None    # falling edge tick (µs)
        self._echo_event = threading.Event()

        if self.simulation_mode:
            print("Ultrasonic: simulation mode")
            return

        # Try pigpio first (shared with servo — no conflict)
        if _use_pigpio:
            pi = get_shared_pigpio()
            if pi is not None:
                self._pi = pi
                self._use_pigpio = True
                pi.set_mode(self.trigger_pin, _pigpio_module.OUTPUT)
                pi.write(self.trigger_pin, 0)
                pi.set_mode(self.echo_pin, _pigpio_module.INPUT)
                pi.set_pull_up_down(self.echo_pin, _pigpio_module.PUD_DOWN)
                # Register callback for both edges — runs in C daemon with µs precision
                self._cb = pi.callback(self.echo_pin, _pigpio_module.EITHER_EDGE, self._echo_callback)
                time.sleep(0.05)
                # Quick test pulse at init to check hardware
                test_result = self._single_pulse_pigpio()
                if test_result is not None:
                    print(f"Ultrasonic: pigpio callback  TRIGGER=BCM{self.trigger_pin}, ECHO=BCM{self.echo_pin} (init test: {test_result:.1f}cm)")
                else:
                    print(f"Ultrasonic: pigpio callback  TRIGGER=BCM{self.trigger_pin}, ECHO=BCM{self.echo_pin} (WARNING: no echo at init — check wiring/5V power)")
                return

        # Fallback to RPi.GPIO
        if GPIO is not None:
            GPIO.setwarnings(False)
            GPIO.setup(self.trigger_pin, GPIO.OUT)
            GPIO.output(self.trigger_pin, False)
            try:
                GPIO.setup(self.echo_pin, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)
            except TypeError:
                GPIO.setup(self.echo_pin, GPIO.IN)
            time.sleep(0.05)
            print(f"Ultrasonic: RPi.GPIO  TRIGGER=BCM{self.trigger_pin}, ECHO=BCM{self.echo_pin}")
        else:
            raise RuntimeError("No GPIO library available (pigpio and RPi.GPIO both failed)")

    def _echo_callback(self, gpio, level, tick):
        """Called by pigpio C daemon on echo pin edge changes (µs precision)."""
        if level == 1:        # Rising edge — echo start
            self._rise_tick = tick
        elif level == 0:      # Falling edge — echo end
            self._fall_tick = tick
            self._echo_event.set()
        # level == 2 means watchdog timeout — ignore

    def _single_pulse(self):
        """Fire one pulse and return raw distance cm, or None on timeout/error."""
        # Enforce minimum inter-pulse gap
        elapsed = time.time() - self._last_pulse_time
        if elapsed < self._INTER_PULSE_S:
            time.sleep(self._INTER_PULSE_S - elapsed)

        if self._use_pigpio:
            return self._single_pulse_pigpio()
        else:
            return self._single_pulse_gpio()

    def _single_pulse_pigpio(self):
        """Pulse using pigpio callback — µs precision from C daemon."""
        pi = self._pi
        if pi is None:
            return None

        # Reset edge timestamps
        self._rise_tick = None
        self._fall_tick = None
        self._echo_event.clear()

        # Ensure trigger LOW
        pi.write(self.trigger_pin, 0)
        time.sleep(0.000005)

        # Fire 10 µs trigger
        pi.write(self.trigger_pin, 1)
        time.sleep(self._TRIGGER_PULSE_S)
        pi.write(self.trigger_pin, 0)
        self._last_pulse_time = time.time()

        # Wait for callback to capture both edges (with timeout)
        if not self._echo_event.wait(timeout=self._ECHO_TIMEOUT_S + 0.01):
            return None

        rise = self._rise_tick
        fall = self._fall_tick
        if rise is None or fall is None:
            return None

        # pigpio tick wraps at 2^32 µs (~71 min). Handle wrap-around.
        diff = fall - rise
        if diff < 0:
            diff += (1 << 32)

        # diff is in microseconds
        cm = diff * self._SPEED_OF_SOUND_CMS / 2_000_000.0
        if self._VALID_MIN_CM <= cm <= self._VALID_MAX_CM:
            return cm
        return None

    def _single_pulse_gpio(self):
        """Pulse using RPi.GPIO — fallback path."""
        # Ensure trigger LOW
        GPIO.output(self.trigger_pin, False)
        time.sleep(0.000002)

        # Fire 10 µs trigger
        GPIO.output(self.trigger_pin, True)
        time.sleep(self._TRIGGER_PULSE_S)
        GPIO.output(self.trigger_pin, False)
        self._last_pulse_time = time.time()

        # Wait for echo HIGH
        deadline = time.time() + self._ECHO_TIMEOUT_S
        while GPIO.input(self.echo_pin) == 0:
            if time.time() > deadline:
                return None
        echo_start = time.time()

        # Wait for echo LOW
        deadline = echo_start + self._ECHO_TIMEOUT_S
        while GPIO.input(self.echo_pin) == 1:
            if time.time() > deadline:
                return None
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
                if not hasattr(self, '_fail_count'):
                    self._fail_count = 0
                self._fail_count += 1
                # Log first failure and then every 30th to avoid spam
                if self._fail_count <= 1 or self._fail_count % 30 == 0:
                    print(f"[ULTRASONIC] No valid echo after {attempts} attempts (fail #{self._fail_count})")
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
        if GPIO:
            try:
                GPIO.cleanup()
            except Exception:
                pass
