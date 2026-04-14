#!/bin/bash
# JARVIS EXPO QUICK START SCRIPT
# Automatically starts pigpio daemon and runs expo demo

echo "========================================================================"
echo "🎯 JARVIS EXPO - QUICK START"
echo "========================================================================"
echo ""

# Step 1: Start pigpio daemon
echo "[1/3] Starting pigpio daemon for servo control..."
sudo pigpiod 2>/dev/null
sleep 1

if pgrep -x "pigpiod" > /dev/null; then
    echo "✓ pigpio daemon started successfully"
else
    echo "⚠ Warning: pigpio daemon may already be running or failed to start"
fi

# Step 2: Check I2C for display
echo ""
echo "[2/3] Checking I2C display..."
if sudo i2cdetect -y 1 | grep -q "27\|3f"; then
    echo "✓ I2C display detected"
else
    echo "⚠ I2C display not detected (will run in simulation mode)"
fi

# Step 3: Run expo demonstration
echo ""
echo "[3/3] Starting JARVIS Expo Demonstration..."
echo "========================================================================"
echo ""
sleep 1

# Run the demo
/home/naitik/JARVIS-IOT/.venv/bin/python /home/naitik/JARVIS-IOT/demo_expo_presentation.py

echo ""
echo "========================================================================"
echo "Demo Complete!"
echo "========================================================================"
