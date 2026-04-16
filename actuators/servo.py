import sys
import os
import time
import threading

try:
    import pigpio
except Exception:
    pigpio = None

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# ── Shared pigpio connection ──────────────────────────────────────────────────
# ONE connection per process.  pigpiod supports multiple clients but opening
# many connections from the same process causes segfaults and pin conflicts.
# All Servo instances, diagnostic tools, and scanner scripts must use this.
# Never call pigpio.pi() anywhere else in the project.

_shared_pigpio_instance = None
_pigpio_lock = threading.Lock()


def get_shared_pigpio():
    """Return the process-wide pigpio.pi() instance, (re-)connecting as needed.

    Calling this from multiple threads is safe.  The connection is kept alive
    for the lifetime of the process; call stop_shared_pigpio() at shutdown.
    """
    global _shared_pigpio_instance
    with _pigpio_lock:
        if pigpio is None:
            print("[SERVO] pigpio module not installed. "
                  "Run: pip install pigpio  (then: sudo systemctl enable --now pigpiod)")
            return None

        # Fast path: instance alive and connected.
        if _shared_pigpio_instance is not None:
            try:
                if _shared_pigpio_instance.connected:
                    return _shared_pigpio_instance
            except Exception:
                pass
            # Stale — discard and reconnect.
            try:
                _shared_pigpio_instance.stop()
            except Exception:
                pass
            _shared_pigpio_instance = None

        # Create new connection.
        try:
            inst = pigpio.pi()
            if not inst.connected:
                print("[SERVO] Cannot connect to pigpiod.  "
                      "Start it with: sudo systemctl enable --now pigpiod")
                return None
            _shared_pigpio_instance = inst
            print("[SERVO] pigpio daemon connected.")
            return _shared_pigpio_instance
        except Exception as e:
            print(f"[SERVO] pigpio.pi() failed: {e}")
            return None


def stop_shared_pigpio():
    """Explicitly close the shared pigpio connection.  Call once at app shutdown."""
    global _shared_pigpio_instance
    with _pigpio_lock:
        if _shared_pigpio_instance is not None:
            try:
                _shared_pigpio_instance.stop()
                print("[SERVO] Shared pigpio connection closed.")
            except Exception:
                pass
            _shared_pigpio_instance = None


# ── Backward-compat aliases (old code called _get_shared_pigpio) ─────────────
_get_shared_pigpio = get_shared_pigpio


def _release_shared_pigpio():
    """No-op: lifecycle is now managed by stop_shared_pigpio() at shutdown."""
    pass

class Servo:
    """Pigpio-backed servo abstraction.

    Pulse width formula (standard 50 Hz hobby servo):
        pulse_µs = min_pulse + (physical_angle / 180) * (max_pulse - min_pulse)

    SG90 / MG90S optimal range: 500 – 2500 µs.
    Usable angle range: ~10° – 160° (avoid 0°/180° mechanical hard stops).
    PWM is released (sent 0) after SERVO_AUTO_DETACH_MS to eliminate buzz.
    Never use RPi.GPIO PWM on the same pins — pigpiod uses DMA hardware PWM
    and the two drivers conflict, causing jitter and hang.
    """

    def __init__(self, pin, min_pulse=600, max_pulse=2400, angle_offset=0,
                 min_angle=10, max_angle=160, reverse=False, verbose=None):
        self.pin = pin
        self.min_pulse = min_pulse
        self.max_pulse = max_pulse
        self.angle_offset = angle_offset
        self.min_angle = min_angle
        self.max_angle = max_angle
        self.reverse = reverse
        self.current_angle = None
        self._cleaned_up = False
        self._auto_detach_timer = None
        self._smooth_cancel = threading.Event()
        self._smooth_thread: threading.Thread | None = None
        self.auto_detach_s = max(0.0, float(os.getenv("SERVO_AUTO_DETACH_MS", "350")) / 1000.0)
        # Deadband: ignore moves smaller than this many degrees (stops noise fighting)
        self.deadband = max(0, int(os.getenv("SERVO_DEADBAND_DEG", "2")))

        if verbose is None:
            verbose = os.getenv("SERVO_VERBOSE", "0") == "1"
        self.verbose = verbose

        # Use the process-wide shared connection — never create a second pigpio.pi().
        self.pi = get_shared_pigpio()

        if self.pi is None:
            print(f"[SERVO] pin {self.pin}: pigpio unavailable.  "
                  "Ensure pigpiod is running: sudo systemctl enable --now pigpiod")
        else:
            if self.verbose:
                print(f"[SERVO] pin {self.pin} ready  "
                      f"pulse={self.min_pulse}-{self.max_pulse}µs  "
                      f"angle={self.min_angle}-{self.max_angle}°  "
                      f"reverse={self.reverse}")
            # Silence any stale PWM from previous run.
            try:
                self.pi.set_servo_pulsewidth(self.pin, 0)
            except Exception:
                pass

    # ── internal helpers ─────────────────────────────────────────────────────

    def _ensure_connected(self) -> bool:
        """Re-acquire shared pigpio if the connection was lost."""
        if self.pi is not None:
            try:
                if self.pi.connected:
                    return True
            except Exception:
                pass
        self.pi = get_shared_pigpio()
        return self.pi is not None

    def _cancel_auto_detach(self):
        if self._auto_detach_timer is not None:
            try:
                self._auto_detach_timer.cancel()
            except Exception:
                pass
            self._auto_detach_timer = None

    def _schedule_auto_detach(self):
        """Cancel any pending auto-detach then arm a fresh one."""
        if not self.auto_detach_s or self.auto_detach_s <= 0:
            return
        self._cancel_auto_detach()
        t = threading.Timer(self.auto_detach_s, self.detach)
        t.daemon = True
        t.start()
        self._auto_detach_timer = t

    # ── public API ────────────────────────────────────────────────────────────

    def set_angle(self, angle: int, force: bool = False, auto_detach: bool = True):
        """Move to logical angle (clamped to min_angle – max_angle).

        Skips the move if the change is within deadband (prevents noise jitter),
        unless force=True (used by presets and gestures).
        Set auto_detach=False when called from a queue worker that manages
        detach timing externally.
        """
        if not self._ensure_connected():
            print(f"[SERVO] pin {self.pin}: not connected, angle {angle}° ignored.")
            return

        angle = max(self.min_angle, min(self.max_angle, int(angle)))

        # Deadband check — skip if within noise threshold (not forced)
        if not force and self.current_angle is not None:
            if abs(angle - int(self.current_angle)) <= self.deadband:
                return

        # Apply reverse then offset to get physical angle.
        physical = (180 - angle) if self.reverse else angle
        physical = max(0, min(180, physical + self.angle_offset))

        pulse = int(self.min_pulse + (physical / 180.0) * (self.max_pulse - self.min_pulse))

        try:
            self.pi.set_servo_pulsewidth(self.pin, pulse)
        except Exception as e:
            print(f"[SERVO] pin {self.pin} set_angle({angle}) failed: {e}")
            return

        self.current_angle = angle
        if auto_detach:
            self._schedule_auto_detach()

        if self.verbose:
            print(f"[SERVO] pin {self.pin}: {angle}° → physical {physical}° → {pulse}µs")

    def set_pulse_width(self, microseconds: int):
        """Direct pulse-width control in µs — useful for calibration."""
        if not self._ensure_connected():
            return
        try:
            self.pi.set_servo_pulsewidth(self.pin, int(microseconds))
        except Exception as e:
            print(f"[SERVO] pin {self.pin} set_pulse_width({microseconds}) failed: {e}")

    def get_center_pulse_width(self) -> int:
        """Electrical midpoint pulse (µs) — place horn here for alignment."""
        return int(round((self.min_pulse + self.max_pulse) / 2.0))

    def get_mechanical_center_angle(self) -> int:
        """Logical angle that maps to the electrical midpoint."""
        base = 90 - int(self.angle_offset)
        logical = 180 - base if self.reverse else base
        return max(0, min(180, int(round(logical))))

    def move_to_mechanical_center(self):
        """Drive servo to true midpoint pulse for horn alignment."""
        if not self._ensure_connected():
            return None
        pulse = self.get_center_pulse_width()
        self.set_pulse_width(pulse)
        self.current_angle = self.get_mechanical_center_angle()
        return pulse

    def center(self):
        """Move to 90° (logical center)."""
        self.set_angle(90)

    def sweep(self, delay=0.6, step=30):
        """Sweep full range — useful for functional testing."""
        for a in range(self.min_angle, self.max_angle + 1, step):
            self.set_angle(a)
            time.sleep(delay)
        for a in range(self.max_angle, self.min_angle - 1, -step):
            self.set_angle(a)
            time.sleep(delay)

    def smooth_move(self, target: int, step: int = 3, delay: float = 0.015,
                    blocking: bool = True):
        """Move gradually to target angle — always runs synchronously.

        Prevents jerk, current spikes, and mechanical stress at hard stops.
        Cancels any in-progress smooth_move for this servo before starting.

        Args:
            target: destination angle (clamped to min_angle–max_angle)
            step:   degrees per tick (default 3). Larger = faster, less smooth.
            delay:  seconds between ticks (default 0.015 = 15 ms).
            blocking: kept for API compat — always runs synchronously to
                      prevent thread proliferation from slider/gesture spam.
        """
        if not self._ensure_connected():
            return
        target = max(self.min_angle, min(self.max_angle, int(target)))

        # Cancel previous smooth_move if it somehow exists.
        self._smooth_cancel.set()
        if self._smooth_thread is not None and self._smooth_thread.is_alive():
            self._smooth_thread.join(timeout=0.3)
        self._smooth_cancel.clear()

        start = int(self.current_angle) if self.current_angle is not None else target
        start = max(self.min_angle, min(self.max_angle, start))
        direction = 1 if target > start else -1
        a = start
        while not self._smooth_cancel.is_set():
            a += direction * max(1, step)
            if direction > 0 and a >= target:
                a = target
            elif direction < 0 and a <= target:
                a = target

            physical = (180 - a) if self.reverse else a
            physical = max(0, min(180, physical + self.angle_offset))
            pulse = int(self.min_pulse + (physical / 180.0) * (self.max_pulse - self.min_pulse))
            try:
                if self._ensure_connected():
                    self.pi.set_servo_pulsewidth(self.pin, pulse)
            except Exception:
                break
            self.current_angle = a
            if a == target:
                break
            time.sleep(delay)

        # Do NOT auto-schedule detach here; let the queue worker manage it.

    def detach(self):
        """Stop PWM signal — servo coil de-energises and stops jittering.

        Resets current_angle to None so the NEXT command at the same angle
        always re-energises the coil instead of being silently skipped.
        """
        # Cancel any in-progress smooth_move first.
        self._smooth_cancel.set()
        self._cancel_auto_detach()
        if self.pi:
            try:
                self.pi.set_servo_pulsewidth(self.pin, 0)
            except Exception:
                pass
        # Must clear so next same-angle command is not de-duped.
        self.current_angle = None

    def cleanup(self):
        """Detach servo PWM.  Does NOT close the shared pigpio connection."""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        self.detach()
        if self.verbose:
            print(f"[SERVO] pin {self.pin} cleaned up.")



def test_servo():
    """Smoke-test via the shared pigpio connection.

    Usage:  python3 actuators/servo.py [--pin BCM_PIN] [--min-pulse N] [--max-pulse N]
    """
    import argparse
    parser = argparse.ArgumentParser(description="JARVIS servo smoke-test")
    parser.add_argument('--pin',       type=int, default=18,   help="BCM pin (default: 18 = neck)")
    parser.add_argument('--min-pulse', type=int, default=600,  help="Min pulse µs (default: 600)")
    parser.add_argument('--max-pulse', type=int, default=2300, help="Max pulse µs (default: 2300)")
    args = parser.parse_args()

    s = Servo(args.pin, min_pulse=args.min_pulse, max_pulse=args.max_pulse, verbose=True)
    if s.pi is None:
        print("Cannot connect to pigpiod.  Start it with:  sudo systemctl enable --now pigpiod")
        return

    try:
        print(f"Smoke-test  BCM {args.pin}  pulse {args.min_pulse}\u2013{args.max_pulse}\u00b5s")
        print("Center (90°)"); s.set_angle(90); time.sleep(1.0)
        print("Sweep ...");    s.sweep(step=45, delay=0.7)
        print("Detach");       s.detach();      time.sleep(0.5)
    except KeyboardInterrupt:
        print("Interrupted.")
    finally:
        s.cleanup()
        stop_shared_pigpio()
        print("Done.")


if __name__ == "__main__":
    test_servo()
