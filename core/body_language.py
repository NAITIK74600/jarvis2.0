"""
Body Language and Gesture Engine for Jarvis.

Uses the MultiServoController to orchestrate neck, left arm, and right arm.
Each gesture is a sequence of (servo_name, angle, delay_ms) tuples.

Physical wiring (Raspberry Pi 4):
  - All 3 servos share the SAME V+ and GND rail.
  - Only the DATA (signal) pin differs:
      neck  -> BCM 18
      arm_l -> BCM 25
      arm_r -> BCM 23
  - Because they share power, we NEVER do rapid micro-steps or
    simultaneous PWM changes on all 3 at once (brown-out / stutter).
  - We use simple set_angle() + sleep instead of smooth interpolation.

Angle mapping (current physical build):
  neck  : 30-140 deg, 100 = front/center, 30 = right, 140 = left
  arm_l : 0-150 deg, 150 = down (rest), 0 = fully up (at head)
  arm_r : 0-150 deg, 150 = down (rest), 0 = fully up (at head)

Servo auto-release:
  Each Servo has a built-in timer that stops PWM after ~2 seconds.
  Gestures also force-detach all moved servos in a finally block.
  This guarantees servos NEVER stay locked/hanging.
"""

from actuators.multi_servo_controller import multi_servo_controller
import time
import threading


class BodyLanguage:
    def __init__(self, controller=None):
        self.controller = controller or multi_servo_controller
        self._neck_legacy_min = 30
        self._neck_legacy_center = 100
        self._neck_legacy_max = 140
        self._arm_legacy_min = 0
        self._arm_legacy_max = 150

        # ── Gesture definitions ─────────────────────────────────────────────
        # neck: 100=center, 30=right, 140=left
        # arm_l: 150=down, 0=up    arm_r: 150=down, 0=up  (SAME scale)
        self.gestures = {
            "nod": [
                ("neck", 80, 300),
                ("neck", 120, 300),
                ("neck", 100, 200),
            ],
            "shake_head": [
                ("neck", 65, 350),
                ("neck", 130, 350),
                ("neck", 65, 350),
                ("neck", 130, 350),
                ("neck", 100, 200),
            ],
            "wave_right": [
                ("arm_r", 60, 200),
                ("arm_r", 0, 400),
                ("arm_r", 60, 400),
                ("arm_r", 0, 400),
                ("arm_r", 60, 400),
                ("arm_r", 150, 200),
            ],
            "wave_left": [
                ("arm_l", 60, 200),
                ("arm_l", 0, 400),
                ("arm_l", 60, 400),
                ("arm_l", 0, 400),
                ("arm_l", 60, 400),
                ("arm_l", 150, 200),
            ],
            "agree": [
                ("neck", 100, 200),
                ("neck", 110, 200),
                ("neck", 100, 200),
                ("neck", 110, 200),
                ("neck", 100, 100),
            ],
            "disagree": [
                ("neck", 75, 250),
                ("neck", 125, 250),
                ("neck", 75, 250),
                ("neck", 100, 100),
            ],
            "think": [
                ("neck", 100, 500),
                ("neck", 110, 1000),
                ("neck", 100, 200),
            ],
            "namaste": [
                ("arm_l", 80, 300),
                ("arm_r", 80, 300),
                ("neck", 100, 300),
                ("neck", 100, 500),
                ("arm_l", 80, 800),
                ("arm_r", 80, 800),
                ("arm_l", 150, 300),
                ("arm_r", 150, 300),
            ],
            "greeting_wave": [
                ("arm_r", 60, 200),
                ("arm_r", 40, 300),
                ("arm_r", 60, 300),
                ("arm_r", 40, 300),
                ("arm_r", 150, 200),
            ],
            "raise_hand": [
                ("arm_r", 10, 400),
                ("arm_r", 10, 1000),
                ("arm_r", 150, 300),
            ],
            "raise_left": [
                ("arm_l", 10, 400),
                ("arm_l", 10, 1000),
                ("arm_l", 150, 300),
            ],
            "raise_right": [
                ("arm_r", 10, 400),
                ("arm_r", 10, 1000),
                ("arm_r", 150, 300),
            ],
            "raise_both_hands": [
                ("arm_l", 40, 400),
                ("arm_r", 40, 400),
                ("arm_l", 40, 1000),
                ("arm_r", 40, 1000),
                ("arm_l", 150, 300),
                ("arm_r", 150, 300),
            ],
            "salute": [
                ("arm_r", "salute", 400),
                ("neck", 110, 200),
                ("arm_r", "salute", 1000),
                ("arm_r", "down", 400),
                ("neck", 100, 200),
            ],
            "reset_position": [
                ("neck", 100, 300),
                ("arm_l", 75, 300),
                ("arm_r", 75, 300),
            ],
            "celebrate": [
                ("arm_l", 40, 200), ("arm_r", 40, 200),
                ("neck", 95, 150),
                ("arm_l", 150, 200), ("arm_r", 150, 200),
                ("arm_l", 40, 200), ("arm_r", 40, 200),
                ("neck", 105, 150),
                ("arm_l", 150, 250), ("arm_r", 150, 250),
                ("neck", 100, 150),
            ],
            "excited": [
                ("arm_r", 30, 220), ("arm_r", 150, 220),
                ("arm_l", 30, 220), ("arm_l", 150, 220),
                ("arm_r", 30, 200), ("arm_r", 150, 200),
                ("arm_l", 30, 200), ("arm_l", 150, 200),
            ],
            "bow_deep": [
                ("neck", 55, 500),
                ("arm_l", 80, 350),
                ("arm_r", 80, 350),
                ("neck", 55, 1000),
                ("neck", 100, 500),
                ("arm_l", 150, 350),
                ("arm_r", 150, 350),
            ],
            "alert": [
                ("arm_l", 150, 120),
                ("arm_r", 150, 120),
                ("neck", 100, 120),
                ("neck", 65, 300),
                ("neck", 130, 300),
                ("neck", 100, 200),
            ],
            "dance": [
                ("neck", 75, 220), ("arm_r", 30, 220),
                ("neck", 100, 220), ("arm_l", 30, 220),
                ("neck", 120, 220), ("arm_r", 150, 220),
                ("neck", 100, 220), ("arm_l", 150, 220),
                ("neck", 75, 200), ("arm_r", 30, 200),
                ("neck", 120, 200), ("arm_l", 30, 200),
                ("neck", 100, 220),
                ("arm_l", 150, 250), ("arm_r", 150, 250),
            ],
        }

        # ── Gesture aliases ───────────────────────────────────────────────
        self.gestures["nod_yes"] = self.gestures["nod"]
        self.gestures["nod_no"] = self.gestures["shake_head"]
        self.gestures["wave"] = self.gestures["greeting_wave"]
        self.gestures["raise_both"] = self.gestures["raise_both_hands"]
        self.gestures["bow"] = self.gestures["bow_deep"]
        self.gestures["center_all"] = self.gestures["reset_position"]
        self.gestures["thinking"] = self.gestures["think"]
        self.gestures["look_around"] = [
            ("neck", 50, 400),
            ("neck", 135, 400),
            ("neck", 50, 400),
            ("neck", 100, 300),
        ]
        self.gestures["happy"] = [
            ("arm_l", 40, 250), ("arm_r", 40, 250),
            ("neck", 100, 200), ("neck", 110, 200), ("neck", 100, 200),
            ("arm_l", 150, 300), ("arm_r", 150, 300),
        ]
        self.gestures["sad"] = [
            ("neck", 65, 600),
            ("arm_l", 130, 400), ("arm_r", 130, 400),
            ("neck", 100, 500),
            ("arm_l", 150, 300), ("arm_r", 150, 300),
        ]

        # ── Parallel gestures (simultaneous servo groups) ───────────────────
        self.parallel_gestures = {
            "namaste_sync": [
                [("arm_l", 80, 0), ("arm_r", 80, 500)],
                [("neck", 100, 600)],
                [("arm_l", 80, 0), ("arm_r", 80, 800)],
                [("neck", 100, 350)],
                [("arm_l", 150, 0), ("arm_r", 150, 450)],
            ],
            "raise_both_sync": [
                [("arm_l", 40, 0), ("arm_r", 40, 600)],
                [("arm_l", 40, 0), ("arm_r", 40, 1200)],
                [("arm_l", 150, 0), ("arm_r", 150, 450)],
            ],
            "celebrate_sync": [
                [("arm_l", 40, 0), ("arm_r", 40, 220), ("neck", 95, 0)],
                [("arm_l", 150, 0), ("arm_r", 150, 220), ("neck", 100, 0)],
                [("arm_l", 40, 0), ("arm_r", 40, 220), ("neck", 105, 0)],
                [("arm_l", 150, 0), ("arm_r", 150, 300), ("neck", 100, 0)],
            ],
            "dance_sync": [
                [("arm_l", 35, 0), ("arm_r", 35, 0), ("neck", 80, 220)],
                [("arm_l", 95, 0), ("arm_r", 55, 0), ("neck", 118, 220)],
                [("arm_l", 55, 0), ("arm_r", 95, 0), ("neck", 92, 220)],
                [("arm_l", 35, 0), ("arm_r", 35, 0), ("neck", 110, 200)],
                [("arm_l", 150, 0), ("arm_r", 150, 280), ("neck", 100, 0)],
            ],
        }

    def _configured_angles(self, servo_name: str) -> tuple[int, int, int]:
        servo = self.controller.get_servo(servo_name)
        config = getattr(self.controller, "servo_configs", {}).get(servo_name, {})
        if not servo:
            center = int(config.get("center_angle", 90))
            return 0, center, 180

        min_a = int(getattr(servo, "min_angle", config.get("min_angle", 0)))
        max_a = int(getattr(servo, "max_angle", config.get("max_angle", 180)))
        center = int(config.get("center_angle", round((min_a + max_a) / 2)))
        center = max(min_a, min(max_a, center))
        return min_a, center, max_a

    def _arm_semantic_angles(self, servo_name: str) -> tuple[int, int, int]:
        min_a, center_a, max_a = self._configured_angles(servo_name)
        config = getattr(self.controller, "servo_configs", {}).get(servo_name, {})
        reverse = bool(config.get("reverse", False))
        default_up = max_a if reverse else min_a
        up_a = int(config.get("up_angle", default_up))
        up_a = max(min_a, min(max_a, up_a))
        down_a = center_a
        default_mid = int(round((up_a + down_a) / 2))
        mid_a = int(config.get("mid_angle", default_mid))
        lower = min(up_a, down_a)
        upper = max(up_a, down_a)
        mid_a = max(lower, min(upper, mid_a))
        return up_a, mid_a, down_a

    def _map_arm_angle(self, servo_name: str, angle: int) -> int:
        """Map legacy arm angle (0-150 scale) to configured servo range."""
        if not servo_name.startswith("arm_"):
            return int(angle)

        up_a, mid_a, down_a = self._arm_semantic_angles(servo_name)
        if down_a == up_a:
            return int(angle)

        legacy = max(self._arm_legacy_min, min(self._arm_legacy_max, int(angle)))
        legacy_mid = 75

        if legacy <= legacy_mid:
            span_legacy = legacy_mid - self._arm_legacy_min
            if span_legacy <= 0:
                return int(round(mid_a))
            ratio = (legacy - self._arm_legacy_min) / span_legacy
            mapped = up_a + ratio * (mid_a - up_a)
            return int(round(mapped))

        span_legacy = self._arm_legacy_max - legacy_mid
        if span_legacy <= 0:
            return int(round(down_a))
        ratio = (legacy - legacy_mid) / span_legacy
        mapped = mid_a + ratio * (down_a - mid_a)
        return int(round(mapped))

    def _map_neck_angle(self, angle: int) -> int:
        """Map legacy neck angles (30-100-140) to configured neck range with center preserved."""
        min_a, center_a, max_a = self._configured_angles("neck")
        if max_a <= min_a:
            return int(angle)

        legacy = max(self._neck_legacy_min, min(self._neck_legacy_max, int(angle)))
        if legacy == self._neck_legacy_center:
            return center_a

        if legacy < self._neck_legacy_center:
            span_legacy = self._neck_legacy_center - self._neck_legacy_min
            span_real = center_a - min_a
            if span_legacy <= 0 or span_real <= 0:
                return center_a
            ratio = (legacy - self._neck_legacy_min) / span_legacy
            mapped = min_a + ratio * span_real
            return int(round(mapped))

        span_legacy = self._neck_legacy_max - self._neck_legacy_center
        span_real = max_a - center_a
        if span_legacy <= 0 or span_real <= 0:
            return center_a
        ratio = (legacy - self._neck_legacy_center) / span_legacy
        mapped = center_a + ratio * span_real
        return int(round(mapped))

    def _semantic_gesture_angle(self, servo_name: str, angle: str) -> int:
        key = str(angle).strip().lower()
        if servo_name == "neck":
            min_a, center_a, max_a = self._configured_angles("neck")
            semantic = {
                "right": min_a,
                "center": center_a,
                "front": center_a,
                "left": max_a,
            }
            if key in semantic:
                return int(semantic[key])

        if servo_name.startswith("arm_"):
            up_a, mid_a, down_a = self._arm_semantic_angles(servo_name)
            config = getattr(self.controller, "servo_configs", {}).get(servo_name, {})
            salute_a = int(config.get("salute_angle", up_a))
            semantic = {
                "up": up_a,
                "center": mid_a,
                "mid": mid_a,
                "idle": int(config.get("idle_angle", mid_a)),
                "down": down_a,
                "salute": salute_a,
            }
            if key in semantic:
                return int(semantic[key])

        try:
            return int(float(angle))
        except (TypeError, ValueError):
            return 0

    def _map_gesture_angle(self, servo_name: str, angle: int | str) -> int:
        if isinstance(angle, str):
            return self._semantic_gesture_angle(servo_name, angle)
        if servo_name == "neck":
            return self._map_neck_angle(angle)
        if servo_name.startswith("arm_"):
            return self._map_arm_angle(servo_name, angle)
        return int(angle)

    # ── helpers ──────────────────────────────────────────────────────────────

    def list_gestures(self):
        return list(self.gestures.keys())

    def _force_detach_servos(self, servo_names):
        """Force-detach a set of servos (belt-and-suspenders safety)."""
        for s in servo_names:
            try:
                self.controller.detach(s)
            except Exception:
                pass

    def _return_to_rest_posture(self):
        """Return neck to center and both arms to configured down posture after a gesture."""
        rest_targets = (
            ("neck", self._configured_angles("neck")[1]),
            ("arm_l", self._arm_semantic_angles("arm_l")[2]),
            ("arm_r", self._arm_semantic_angles("arm_r")[2]),
        )
        for servo_name, target_angle in rest_targets:
            try:
                self.controller.set_angle(servo_name, int(target_angle))
                time.sleep(0.08)
            except Exception as exc:
                print(f"Failed to return {servo_name} to rest posture: {exc}")
        time.sleep(0.35)

    # ── sequential gestures ──────────────────────────────────────────────────

    def perform_gesture(self, gesture_name: str, blocking=False):
        if gesture_name not in self.gestures:
            raise ValueError(f"Gesture '{gesture_name}' not found.")
        if blocking:
            self._execute_sequence(gesture_name)
        else:
            threading.Thread(target=self._execute_sequence, args=(gesture_name,),
                             daemon=True).start()

    def _execute_sequence(self, gesture_name: str):
        sequence = self.gestures[gesture_name]
        print(f"Performing gesture: {gesture_name}")
        try:
            for servo_name, angle, delay_ms in sequence:
                try:
                    target_angle = self._map_gesture_angle(servo_name, angle)
                    self.controller.set_angle(servo_name, target_angle)
                except (ValueError, RuntimeError) as e:
                    print(f"  skip step in '{gesture_name}': {e}")
                time.sleep(delay_ms / 1000.0)
        finally:
            self._return_to_rest_posture()
            self.controller.detach_all()
            print(f"Finished gesture: {gesture_name}")

    # ── parallel gestures ────────────────────────────────────────────────────

    def perform_parallel_gesture(self, gesture_name: str, blocking=True):
        if gesture_name not in self.parallel_gestures:
            return self.perform_gesture(gesture_name, blocking=blocking)
        if blocking:
            self._execute_parallel(gesture_name)
        else:
            threading.Thread(target=self._execute_parallel, args=(gesture_name,),
                             daemon=True).start()

    def _execute_parallel(self, gesture_name: str):
        steps = self.parallel_gestures[gesture_name]
        print(f"Performing parallel gesture: {gesture_name}")
        try:
            for group in steps:
                max_hold = 0
                for servo_name, angle, hold_ms in group:
                    try:
                        target_angle = self._map_gesture_angle(servo_name, angle)
                        self.controller.set_angle(servo_name, target_angle)
                    except (ValueError, RuntimeError) as e:
                        print(f"  skip parallel step: {e}")
                    max_hold = max(max_hold, hold_ms)
                    time.sleep(0.015)  # 15 ms stagger
                if max_hold > 0:
                    time.sleep(max_hold / 1000.0)
        except Exception as e:
            print(f"Parallel gesture '{gesture_name}' error: {e}")
        finally:
            self._return_to_rest_posture()
            self.controller.detach_all()
            print(f"Finished parallel gesture: {gesture_name}")

    # ── utility ──────────────────────────────────────────────────────────────

    def center_all(self):
        """Move neck to center and arms to configured idle posture, then detach."""
        for servo_name in ("neck", "arm_l", "arm_r"):
            try:
                if servo_name.startswith("arm_") and hasattr(self.controller, "idle"):
                    self.controller.idle(servo_name)
                else:
                    self.controller.center(servo_name)
                time.sleep(0.3)
            except Exception as exc:
                print(f"Failed to center {servo_name}: {exc}")
        # Give servos a moment to reach rest position, then release
        time.sleep(0.5)
        self.controller.detach_all()


# Singleton instance
body_language_engine = BodyLanguage()

if __name__ == '__main__':
    print("Available gestures:", body_language_engine.list_gestures())
    time.sleep(1)
    try:
        body_language_engine.perform_gesture("nod", blocking=True)
        time.sleep(0.5)
        body_language_engine.perform_gesture("wave_right", blocking=True)
    except KeyboardInterrupt:
        pass
