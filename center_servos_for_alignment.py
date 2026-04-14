#!/usr/bin/env python3
"""Hold all servos at their true midpoint so horns can be aligned mechanically."""

import os
import sys
import time

from dotenv import load_dotenv


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(SCRIPT_DIR, '.env'))
sys.path.insert(0, SCRIPT_DIR)

from actuators.multi_servo_controller import multi_servo_controller


def main():
    print("=" * 64)
    print("SERVO MECHANICAL CENTER ALIGNMENT")
    print("=" * 64)
    print("Moving neck and both arms to true midpoint...")

    pulses = multi_servo_controller.mechanical_center_all()
    for name in ('neck', 'arm_l', 'arm_r'):
        servo = multi_servo_controller.get_servo(name)
        if servo is None:
            print(f"[WARN] {name}: not available")
            continue
        pulse = pulses.get(name)
        logical = getattr(servo, 'current_angle', None)
        print(f"[OK] {name}: holding midpoint at {pulse}us (logical {logical}deg)")

    print()
    print("Servos are now holding their real center position.")
    print("Align the servo horns physically now.")
    print("Press Ctrl+C when alignment is complete. Pulses will then detach.")

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\nDetaching servos...")
        multi_servo_controller.detach_all()
        print("Alignment session finished.")


if __name__ == '__main__':
    main()