#!/bin/bash
# JARVIS Sensor Demo - One Command for Expo Judges
# Usage: ./demo_sensors_for_judges.sh

clear
echo "==============================================================================="
echo "         JARVIS SENSOR DEMONSTRATION - STARTING NOW"
echo "==============================================================================="
echo ""
echo "This will run a live sensor status check for the current expo setup..."
echo ""
sleep 2

cd /home/naitik/JARVIS-IOT

# Ensure pigpiod is available for servo status checks
if ! pgrep -x "pigpiod" > /dev/null; then
	echo "Starting pigpiod..."
	sudo pigpiod 2>/dev/null || true
	sleep 1
fi

PYTHON_BIN=".venv/bin/python3"
if [ ! -x "$PYTHON_BIN" ]; then
	PYTHON_BIN="python3"
fi

# Enable MQ3 and run live sensor status
MQ3_ENABLED=true "$PYTHON_BIN" check_sensors.py

echo ""
echo "==============================================================================="
echo "         DEMONSTRATION COMPLETE"
echo "==============================================================================="
echo ""
echo "Quick Commands to Try with JARVIS:"
echo "  → 'jarvis scan the room'        (Ultrasonic 180° scan)"
echo "  → 'jarvis check environment'    (Temp + Humidity + Motion)"
echo "  → 'jarvis check alcohol'        (MQ-3 detection)"
echo "  → 'jarvis analyze environment'  (Full sensor fusion)"
echo ""
echo "To start JARVIS: ./start_jarvis.sh"
echo "==============================================================================="
