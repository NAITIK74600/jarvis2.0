"""
Face Tracking Module for JARVIS
Tracks faces using camera.
"""

import cv2
import time
import threading
import os
from typing import Optional, Tuple
import numpy as np

class FaceTracker:
    def __init__(self, camera_index=0):
        """
        Initialize face tracker.
        
        Args:
            camera_index: Camera device index (default 0)
        """
        self.camera_index = camera_index
        self.camera = None
        self.tracking = False
        self._tracking_thread = None
        self._stop_event = threading.Event()
        
        # Face detection cascade
        cascade_path = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
        self.face_cascade = cv2.CascadeClassifier(cascade_path)
        
        if self.face_cascade.empty():
            print("Warning: Face cascade classifier not loaded. Face tracking may not work.")
        
        # Tracking parameters
        self.frame_width = 640
        self.frame_height = 480
        self.center_threshold = 50  # Pixels from center to trigger movement
        self.min_face_size = (50, 50)  # Minimum face size to detect
        
        print("FaceTracker initialized")
    
    def _initialize_camera(self):
        """Initialize camera capture."""
        if self.camera is None or not self.camera.isOpened():
            self.camera = cv2.VideoCapture(self.camera_index)
            if not self.camera.isOpened():
                print("Error: Could not open camera")
                return False
            
            # Set camera resolution
            self.camera.set(cv2.CAP_PROP_FRAME_WIDTH, self.frame_width)
            self.camera.set(cv2.CAP_PROP_FRAME_HEIGHT, self.frame_height)
            print("Camera initialized")
        return True
    
    def _release_camera(self):
        """Release camera resources."""
        if self.camera is not None:
            self.camera.release()
            self.camera = None
            print("Camera released")
    
    def detect_face(self, frame) -> Optional[Tuple[int, int, int, int]]:
        """
        Detect largest face in frame.
        
        Args:
            frame: OpenCV frame (BGR)
        
        Returns:
            Tuple (x, y, w, h) of largest face or None if no face detected
        """
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = self.face_cascade.detectMultiScale(
            gray,
            scaleFactor=1.1,
            minNeighbors=5,
            minSize=self.min_face_size
        )
        
        if len(faces) == 0:
            return None
        
        # Return largest face
        largest_face = max(faces, key=lambda f: f[2] * f[3])  # area = w * h
        return tuple(largest_face)
    
    
    def _tracking_loop(self):
        """Main tracking loop running in separate thread."""
        print("Face tracking started")
        
        # Update display
        try:
            from actuators.display import display
            display.clear()
            display.write_text("Tracking Face", row=0, col=1)
        except:
            pass
        
        if not self._initialize_camera():
            print("Failed to initialize camera for tracking")
            return
        

        face_lost_count = 0
        max_lost_frames = 30  # Return to center after 30 frames without face
        
        while not self._stop_event.is_set():
            ret, frame = self.camera.read()
            if not ret:
                print("Error: Failed to read frame")
                time.sleep(0.1)
                continue
            
            # Detect face
            face = self.detect_face(frame)
            
            if face is not None:
                x, y, w, h = face
                face_lost_count = 0
                
                # Update display with tracking status
                try:
                    from actuators.display import display
                    display.clear()
                    display.write_text("Face Locked", row=0, col=2)
                except:
                    pass
            else:
                face_lost_count += 1
                
                # If face lost for too long, update display
                if face_lost_count >= max_lost_frames:
                    try:
                        from actuators.display import display
                        display.clear()
                        display.write_text("Searching...", row=0, col=2)
                    except:
                        pass
                    
                    face_lost_count = 0
            
            # Small delay to prevent CPU overload
            time.sleep(0.05)  # 20 FPS
        

        self._release_camera()
        print("Face tracking stopped")
    
    def start_tracking(self) -> bool:
        """
        Start face tracking in background thread.
        
        Returns:
            True if tracking started successfully
        """
        if self.tracking:
            print("Face tracking already running")
            return False
        
        self._stop_event.clear()
        self._tracking_thread = threading.Thread(target=self._tracking_loop, daemon=True)
        self._tracking_thread.start()
        self.tracking = True
        
        return True
    
    def stop_tracking(self):
        """Stop face tracking."""
        if not self.tracking:
            return
        
        print("Stopping face tracking...")
        self._stop_event.set()
        
        if self._tracking_thread and self._tracking_thread.is_alive():
            self._tracking_thread.join(timeout=3)
        
        self.tracking = False
        
        # Clear display
        try:
            from actuators.display import display
            display.show_face('neutral')
        except:
            pass
    
    def is_tracking(self) -> bool:
        """Check if currently tracking."""
        return self.tracking
    
    def cleanup(self):
        """Cleanup resources."""
        self.stop_tracking()
        self._release_camera()


# Global instance
_face_tracker = None

def get_face_tracker():
    """Get or create global face tracker instance."""
    global _face_tracker
    if _face_tracker is None:
        _face_tracker = FaceTracker()
    return _face_tracker


if __name__ == '__main__':
    """Test face tracking."""
    print("Testing Face Tracker...")
    print("This requires a camera.")
    
    tracker = FaceTracker()
    
    try:
        print("\nStarting face tracking...")
        tracker.start_tracking()
        
        print("Tracking for 30 seconds (move your face around)...")
        time.sleep(30)
        
    except KeyboardInterrupt:
        print("\nInterrupted by user")
    finally:
        print("\nStopping tracker...")
        tracker.cleanup()
        print("Done!")
