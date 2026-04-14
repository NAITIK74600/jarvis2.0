#!/usr/bin/env python3
"""
Neck Servo Control Script
Simple interactive script to control the neck servo by entering angle values.
"""
from actuators.multi_servo_controller import multi_servo_controller
import time

def main():
    print("="*60)
    print("NECK SERVO CONTROL")
    print("="*60)
    
    # Get neck servo
    neck = multi_servo_controller.get_servo('neck')
    
    if not neck:
        print("ERROR: Neck servo not found!")
        return
    
    print(f"Neck Servo: GPIO 18 (BCM)")
    print(f"Valid Range: 30° to 140°")
    print(f"Current Position: {neck.current_angle if neck.current_angle else 'Unknown'}°")
    print()
    print("Commands:")
    print("  - Enter angle (30-140) to move neck")
    print("  - Type 'center' or 'c' for 100° (front)")
    print("  - Type 'left' or 'l' for 140°")
    print("  - Type 'right' or 'r' for 30°")
    print("  - Type 'quit' or 'q' to exit")
    print("="*60)
    print()
    
    while True:
        try:
            user_input = input("Enter angle or command: ").strip().lower()
            
            # Check for quit command
            if user_input in ['quit', 'q', 'exit']:
                print("\nExiting...")
                break
            
            # Check for preset commands
            if user_input in ['center', 'c']:
                angle = 100
                print(f"Moving to CENTER (100°)...")
            elif user_input in ['left', 'l']:
                angle = 140
                print(f"Moving to FULL LEFT (140°)...")
            elif user_input in ['right', 'r']:
                angle = 30
                print(f"Moving to FULL RIGHT (30°)...")
            else:
                # Try to parse as number
                try:
                    angle = int(user_input)
                except ValueError:
                    print("❌ Invalid input. Please enter a number between 30-140 or a valid command.")
                    continue
            
            # Validate angle range
            if angle < 30 or angle > 140:
                print(f"❌ Angle {angle}° is out of range. Must be between 30° and 140°.")
                continue
            
            # Move servo
            neck.set_angle(angle)
            time.sleep(0.5)  # Give servo time to move
            
            print(f"✓ Neck moved to {neck.current_angle}°")
            print()
            
        except KeyboardInterrupt:
            print("\n\nInterrupted by user.")
            break
        except Exception as e:
            print(f"❌ Error: {e}")
            continue
    
    # Return to center before exit
    print("\nReturning to center position...")
    neck.set_angle(100)
    time.sleep(0.5)
    print("✓ Done!")
    print("="*60)

if __name__ == '__main__':
    main()
