import os
import cv2
import google.generativeai as genai
from PIL import Image
import io
import urllib.request

class Vision:
    def __init__(self):
        self.api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY or GOOGLE_API_KEY not set.")
        genai.configure(api_key=self.api_key)
        self.model = genai.GenerativeModel('gemini-2.0-flash')
        self.camera = None
        self._ip_cam_url = None  # set by web_ui

    def set_ip_cam_url(self, url: str):
        """Set IP Webcam base URL (e.g. http://192.168.1.5:8080)"""
        self._ip_cam_url = url

    def _get_ip_cam_url(self):
        """Get IP cam URL from web_ui if not set directly."""
        if self._ip_cam_url:
            return self._ip_cam_url
        try:
            import importlib
            m = importlib.import_module('web_ui')
            return getattr(m, '_cam_base_url', None)
        except Exception:
            return None

    def _initialize_camera(self):
        if self.camera is None:
            self.camera = cv2.VideoCapture(0)
            if not self.camera.isOpened():
                self.camera.release()
                self.camera = None

    def capture_image(self):
        """Capture from local cam or IP Webcam."""
        # Try local camera first
        self._initialize_camera()
        if self.camera:
            ret, frame = self.camera.read()
            if ret:
                return frame

        # Fallback: IP Webcam shot.jpg
        ip_url = self._get_ip_cam_url()
        if ip_url:
            try:
                shot_url = ip_url.rstrip('/') + '/shot.jpg'
                req = urllib.request.Request(shot_url, headers={'User-Agent': 'JARVIS'})
                resp = urllib.request.urlopen(req, timeout=5)
                img_array = bytearray(resp.read())
                import numpy as np
                frame = cv2.imdecode(np.frombuffer(img_array, dtype=np.uint8), cv2.IMREAD_COLOR)
                if frame is not None:
                    return frame
            except Exception as e:
                print(f"[VISION] IP Webcam capture failed: {e}")

        raise IOError("No camera available. Connect USB cam or set IP Webcam URL in Remote tab.")

    def analyze_image(self, frame, prompt):
        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb_frame)
        
        img_byte_arr = io.BytesIO()
        pil_img.save(img_byte_arr, format='JPEG', quality=85)
        
        image_parts = [
            {
                "mime_type": "image/jpeg",
                "data": img_byte_arr.getvalue()
            }
        ]
        
        prompt_parts = [image_parts[0], f"\n{prompt}"]
        
        response = self.model.generate_content(prompt_parts)
        
        if response.parts:
            return response.text
        return "Unable to analyze the image. Response may have been blocked for safety reasons."

    def release_camera(self):
        if self.camera is not None:
            self.camera.release()
            self.camera = None

_vision_agent = None

def get_vision_agent():
    global _vision_agent
    if _vision_agent is None:
        _vision_agent = Vision()
    return _vision_agent
