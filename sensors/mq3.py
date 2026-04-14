from core.hardware_manager import hardware_manager
import random
import time
import os

try:
    import RPi.GPIO as GPIO
except Exception:
    GPIO = None


class MQ3:
    """MQ-3 alcohol gas sensor — digital D0 output.

    Hardware note:
    Most MQ-3 breakout boards invert the D0 signal:
        D0 LOW  → gas/alcohol concentration ABOVE threshold (DETECTED)
        D0 HIGH → concentration below threshold (CLEAR)
    This is set by ACTIVE_LOW=true (default).
    If your board drives D0 HIGH on detect, set MQ3_ACTIVE_LOW=false in .env.

    Confirmation debounce:
    A single read is unreliable.  We sample N times and require a majority
    before reporting a detection.  This prevents false alarms from noise.
    """

    def __init__(self, digital_pin=26):
        self.digital_pin = digital_pin
        self.simulation_mode = hardware_manager.simulation_mode or GPIO is None
        # Most breakout boards: LOW = gas detected
        self._active_low = os.getenv('MQ3_ACTIVE_LOW', 'true').lower() in ('true', '1', 'yes')
        # Confirmation: require this many matching reads out of _confirm_total
        self._confirm_reads = max(1, int(os.getenv('MQ3_CONFIRM_READS', '5')))
        self._confirm_total = max(self._confirm_reads, int(os.getenv('MQ3_CONFIRM_TOTAL', '7')))

        if not self.simulation_mode:
            # Use pull-up, since most modules drive D0 LOW when triggered
            GPIO.setup(self.digital_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
            print(f"MQ-3 initialized on GPIO {self.digital_pin} "
                  f"(active_low={self._active_low}, confirm {self._confirm_reads}/{self._confirm_total})")
        else:
            print("MQ-3 initialized (simulation mode)")

    def _read_raw_pin(self) -> bool:
        """Read D0 pin and apply active-low inversion."""
        if GPIO is None or self.simulation_mode:
            return random.random() < 0.05  # 5% simulation trigger rate
        pin_high = GPIO.input(self.digital_pin) == GPIO.HIGH
        # active_low: pin LOW means DETECTED → return True when pin is LOW
        return (not pin_high) if self._active_low else pin_high

    def read_alcohol_detected(self) -> bool:
        """Returns True if alcohol is confirmed detected.

        Samples _confirm_total times and requires at least _confirm_reads
        positive reads for a confirmation (majority vote).
        """
        if self.simulation_mode:
            return random.random() < 0.05

        positives = 0
        for _ in range(self._confirm_total):
            if self._read_raw_pin():
                positives += 1
            time.sleep(0.005)  # 5 ms between samples
        return positives >= self._confirm_reads

    def calibrate(self):
        """Let sensor heater reach operating temperature."""
        print("MQ-3: warming up heater (20 seconds)...")
        if not self.simulation_mode:
            for i in range(20, 0, -1):
                print(f"  {i}s remaining...", end='\r', flush=True)
                time.sleep(1)
        print("\nMQ-3: warm-up complete.")

    def close(self):
        pass


if __name__ == '__main__':
    import RPi.GPIO as GPIO
    DIGITAL_PIN = int(os.getenv('MQ3_DIGITAL_PIN', '26'))
    print(f"--- MQ-3 Test on GPIO {DIGITAL_PIN} ---")
    GPIO.setmode(GPIO.BCM)
    GPIO.setup(DIGITAL_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    try:
        while True:
            raw = GPIO.input(DIGITAL_PIN)
            detected = (raw == GPIO.LOW)  # active LOW
            print(f"PIN={raw} → {'ALCOHOL DETECTED' if detected else 'Clear'}")
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        GPIO.cleanup()


if __name__ == '__main__':
    # This block is for direct execution and testing only.
    # It is self-contained and does not use the MQ3 class above to avoid import errors.
    import RPi.GPIO as GPIO
    import time

    # --- Standalone Test Configuration ---
    DIGITAL_PIN = 26  # The GPIO pin connected to the MQ-3's D0 output
    # -------------------------------------

    print("--- Standalone MQ-3 Digital Sensor Test ---")
    print(f"Reading from GPIO pin: {DIGITAL_PIN}")
    print("Press CTRL+C to exit.")

    try:
        # Setup GPIO
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(DIGITAL_PIN, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)

        print("\nSensor warming up... Please wait about 20 seconds.")
        # The sensor needs time for the heater to reach operating temperature.
        # We'll print dots to show progress.
        for i in range(20):
            print(".", end='', flush=True)
            time.sleep(1)
        print("\nWarm-up complete. Starting readings.\n")

        while True:
            # The D0 pin goes HIGH when the alcohol concentration exceeds the threshold
            # set by the onboard potentiometer.
            if GPIO.input(DIGITAL_PIN) == GPIO.HIGH:
                print("Alcohol DETECTED!")
            else:
                print("No alcohol detected.")
            time.sleep(1)

    except KeyboardInterrupt:
        print("\nExiting test.")
    except Exception as e:
        print(f"\nAn error occurred: {e}")
    finally:
        # Clean up GPIO settings on exit
        GPIO.cleanup()
        print("GPIO cleaned up.")
