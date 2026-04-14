#!/usr/bin/env python3
"""Move each servo to true midpoint one by one for physical center verification."""

import os
import sys
import time

from dotenv import load_dotenv


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(SCRIPT_DIR, '.env'))
sys.path.insert(0, SCRIPT_DIR)

from actuators.multi_servo_controller import multi_servo_controller


SERVOS = ("neck", "arm_l", "arm_r")


def main() -> None:
    hold_s = max(1.0, float(os.getenv("SERVO_CENTER_STEP_HOLD_S", "2.5")))
    settle_s = max(0.2, float(os.getenv("SERVO_CENTER_SETTLE_S", "0.4")))

    print("=" * 64)
    print("SERVO CENTER SEQUENCE")
    print("=" * 64)
    print("Moving each servo one by one to true midpoint (180-scale center).")

    try:
        for name in SERVOS:
            servo = multi_servo_controller.get_servo(name)
            if servo is None:
                print(f"[WARN] {name}: not available")
                continue

            pulse = multi_servo_controller.mechanical_center(name)
            logical = getattr(servo, "current_angle", None)
            print(f"[CENTER] {name}: midpoint pulse {pulse}us, logical angle {logical}deg")
            time.sleep(hold_s)
            time.sleep(settle_s)

        print("[DONE] All servos tested one by one. Detaching all servos now.")
    finally:
        multi_servo_controller.detach_all()


if __name__ == "__main__":
    main()