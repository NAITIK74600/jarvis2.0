import time
from queue import Queue, Empty
from actuators.servo import Servo
import threading

queue = Queue()
servos = {
    "neck": Servo(pin=18, min_angle=40, max_angle=130),
    "arm_l": Servo(pin=25, min_angle=10, max_angle=160),
    "arm_r": Servo(pin=23, min_angle=10, max_angle=160),
}

def worker():
    while True:
        try:
            name, angle, smooth = queue.get(timeout=0.5)
            print(f"Got {name} {angle} smooth={smooth}")
            s = servos[name]
            if smooth:
                s.smooth_move(angle)
            else:
                s.set_angle(angle)
            queue.task_done()
        except Empty:
            pass

threading.Thread(target=worker, daemon=True).start()

print("Testing neck to 90")
queue.put(("neck", 90, False))
time.sleep(1)
print("Testing arm_l to 120 smooth")
queue.put(("arm_l", 120, True))
time.sleep(1)

