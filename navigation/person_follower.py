"""
Follow Me Module for JARVIS
Makes the robot follow a person using sensors (PIR, Ultrasonic, IR).
Combines sensor data with motor control for autonomous following.
"""

import time
import threading
from typing import Optional
import random


class PersonFollower:
    def __init__(self, motor_controller=None, sensor_manager=None):
        """
        Initialize person follower.

        Args:
            motor_controller: Motor controller for robot movement
            sensor_manager: Sensor manager for distance/motion detection
        """
        self.motors = motor_controller
        self.sensors = sensor_manager

        self.following = False
        self._follow_thread = None
        self._stop_event = threading.Event()

        # Following parameters
        self.target_distance = 50   # Target distance in cm
        self.min_distance = 30      # Stop if closer than 30cm
        self.max_distance = 150     # Lost person if farther than 150cm
        self.search_timeout = 10    # Seconds before giving up search

        # Movement parameters
        self.forward_speed = 60
        self.turn_speed = 50
        self.backward_speed = 50

        print("PersonFollower initialized")

    def _get_front_distance(self) -> Optional[float]:
        """Get distance reading from front ultrasonic sensor."""
        if not self.sensors:
            return random.uniform(40, 100)  # Simulation
        try:
            distance = self.sensors.get_ultrasonic_distance()
            return distance if distance > 0 else None
        except Exception:
            return None

    def _scan_for_person(self) -> bool:
        """Scan for person by checking front distance and briefly turning."""
        print("[Follow] Scanning for person...")
        try:
            from actuators.display import display
            display.clear()
            display.write_text("Searching...", row=0, col=2)
        except Exception:
            pass

        # Check front
        distance = self._get_front_distance()
        if distance and self.min_distance < distance < self.max_distance:
            return True

        # Try left scan
        if self.motors:
            self.motors.left(speed=40, duration=0.4)
            time.sleep(0.2)
        distance = self._get_front_distance()
        if distance and self.min_distance < distance < self.max_distance:
            return True

        # Try right scan
        if self.motors:
            self.motors.right(speed=40, duration=0.8)
            time.sleep(0.2)
        distance = self._get_front_distance()
        if distance and self.min_distance < distance < self.max_distance:
            return True

        # Return roughly to center
        if self.motors:
            self.motors.left(speed=40, duration=0.4)

        return False

    def _maintain_distance(self, current_distance: float):
        """Adjust robot position to maintain target distance."""
        if not self.motors:
            print(f"[Follow SIM] Distance: {current_distance:.1f}cm")
            return

        distance_error = current_distance - self.target_distance

        if abs(distance_error) < 10:
            self.motors.stop()
            return

        if distance_error > 0:
            move_time = min(0.5, distance_error / 100)
            print(f"[Follow] Moving forward ({current_distance:.1f}cm)")
            self.motors.forward(speed=self.forward_speed, duration=move_time)
        else:
            move_time = min(0.3, abs(distance_error) / 100)
            print(f"[Follow] Backing up ({current_distance:.1f}cm)")
            self.motors.backward(speed=self.backward_speed, duration=move_time)

    def _follow_loop(self):
        """Main following loop running in separate thread."""
        print("Person following started")
        try:
            from actuators.display import display
            display.clear()
            display.write_text("Following You", row=0, col=1)
        except Exception:
            pass

        time.sleep(0.5)

        person_lost_time = None

        while not self._stop_event.is_set():
            distance = self._get_front_distance()

            if distance is None or distance > self.max_distance or distance < 5:
                if person_lost_time is None:
                    person_lost_time = time.time()
                    print("[Follow] Person lost from view")

                if time.time() - person_lost_time > self.search_timeout:
                    print("[Follow] Search timeout, stopping")
                    break

                found = self._scan_for_person()
                if found:
                    person_lost_time = None
                    time.sleep(0.3)
                else:
                    time.sleep(0.5)

            elif distance < self.min_distance:
                person_lost_time = None
                print(f"[Follow] Too close ({distance:.1f}cm), backing up")
                try:
                    from actuators.display import display
                    display.clear()
                    display.write_text("Too Close!", row=0, col=2)
                    display.write_text(f"{distance:.0f}cm", row=1, col=5)
                except Exception:
                    pass
                if self.motors:
                    self.motors.backward(speed=self.backward_speed, duration=0.5)
                time.sleep(0.2)

            else:
                person_lost_time = None
                try:
                    from actuators.display import display
                    display.clear()
                    display.write_text("Following", row=0, col=3)
                    display.write_text(f"{distance:.0f}cm away", row=1, col=1)
                except Exception:
                    pass
                self._maintain_distance(distance)
                time.sleep(0.2)

        if self.motors:
            self.motors.stop()
        print("Person following stopped")

    def start_following(self) -> bool:
        """Start following mode in background thread."""
        if self.following:
            print("Already following")
            return False

        if not self.motors and not self.sensors:
            print("Warning: No motors or sensors available, running in simulation mode")

        self._stop_event.clear()
        self._follow_thread = threading.Thread(target=self._follow_loop, daemon=True)
        self._follow_thread.start()
        self.following = True
        print("Person following activated!")
        return True

    def stop_following(self):
        """Stop following mode."""
        if not self.following:
            return
        print("Stopping person following...")
        self._stop_event.set()
        if self._follow_thread and self._follow_thread.is_alive():
            self._follow_thread.join(timeout=3)
        if self.motors:
            self.motors.stop()
        self.following = False
        try:
            from actuators.display import display
            display.show_face('neutral')
        except Exception:
            pass
        print("Following stopped")

    def is_following(self) -> bool:
        """Check if currently following."""
        return self.following

    def cleanup(self):
        """Cleanup resources."""
        self.stop_following()


# Global instance
_person_follower = None


def get_person_follower(motor_controller=None, sensor_manager=None, servo_controller=None):
    """Get or create global person follower instance (servo_controller ignored)."""
    global _person_follower
    if _person_follower is None:
        _person_follower = PersonFollower(motor_controller, sensor_manager)
    return _person_follower


if __name__ == '__main__':
    print("Testing Person Follower...")
    print("This requires motors and sensors.")
    follower = PersonFollower()
    try:
        print("\nStarting follow mode...")
        follower.start_following()
        print("Following for 30 seconds...")
        time.sleep(30)
    except KeyboardInterrupt:
        print("\nInterrupted by user")
    finally:
        print("\nStopping follower...")
        follower.cleanup()
        print("Done!")
