from core.hardware_manager import hardware_manager
import random
import time
import os

try:
    import RPi.GPIO as GPIO
except Exception:
    GPIO = None


class MQ2:
    """MQ-2 smoke/gas sensor — digital D0 output.

    Hardware note:
    Most MQ-2 breakout boards invert the D0 signal:
        D0 LOW  → gas/smoke concentration ABOVE threshold (DETECTED)
        D0 HIGH → concentration below threshold (CLEAR)
    This is set by ACTIVE_LOW=true (default).
    If your board drives D0 HIGH on detect, set MQ2_ACTIVE_LOW=false in .env.

    Confirmation debounce:
    A single read is unreliable.  We sample N times and require a majority
    before reporting a detection.  This prevents false alarms from noise.
    """

    def __init__(self, digital_pin=7):
        self.digital_pin = digital_pin
        self.simulation_mode = hardware_manager.simulation_mode or GPIO is None
        # Most breakout boards: LOW = gas detected
        self._active_low = os.getenv('MQ2_ACTIVE_LOW', 'true').lower() in ('true', '1', 'yes')
        # Confirmation: require this many matching reads out of _confirm_total
        self._confirm_reads = max(1, int(os.getenv('MQ2_CONFIRM_READS', '5')))
        self._confirm_total = max(self._confirm_reads, int(os.getenv('MQ2_CONFIRM_TOTAL', '7')))

        if not self.simulation_mode:
            GPIO.setup(self.digital_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
            print(f"MQ-2 initialized on GPIO {self.digital_pin} "
                  f"(active_low={self._active_low}, confirm {self._confirm_reads}/{self._confirm_total})")
        else:
            print("MQ-2 initialized (simulation mode)")

    def _read_raw_pin(self) -> bool:
        """Read D0 pin and apply active-low inversion."""
        if GPIO is None or self.simulation_mode:
            return random.random() < 0.03  # 3% simulation trigger rate
        pin_high = GPIO.input(self.digital_pin) == GPIO.HIGH
        return (not pin_high) if self._active_low else pin_high

    def read_smoke_detected(self) -> bool:
        """Returns True if smoke/gas is confirmed detected.

        Samples _confirm_total times and requires at least _confirm_reads
        positive reads for a confirmation (majority vote).
        """
        if self.simulation_mode:
            return random.random() < 0.03

        positives = 0
        for _ in range(self._confirm_total):
            if self._read_raw_pin():
                positives += 1
            time.sleep(0.005)  # 5 ms between samples
        return positives >= self._confirm_reads

    def calibrate(self):
        """Let sensor heater reach operating temperature."""
        print("MQ-2: warming up heater (20 seconds)...")
        if not self.simulation_mode:
            for i in range(20, 0, -1):
                print(f"  {i}s remaining...", end='\r', flush=True)
                time.sleep(1)
        print("\nMQ-2: warm-up complete.")

    def close(self):
        pass
