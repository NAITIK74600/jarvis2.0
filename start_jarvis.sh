#!/bin/bash
# JARVIS Optimized Startup Script with Pre-checks
cd "$(dirname "$0")"

echo "========================================================================"
echo "🤖 JARVIS - Optimized Startup"
echo "========================================================================"
echo ""

# Step 1: Start pigpiod for servo control
echo "[1/4] Checking Servo Control (pigpio daemon)..."
if pgrep -x "pigpiod" > /dev/null; then
    echo "✅ pigpio daemon already running"
else
    echo "  → Starting pigpio daemon..."
    sudo pigpiod 2>/dev/null
    sleep 1
    if pgrep -x "pigpiod" > /dev/null; then
        echo "✅ pigpio daemon started successfully"
    else
        echo "❌ Failed to start pigpio daemon - Servos will not work"
    fi
fi

# Step 2: Check I2C display
echo ""
echo "[2/4] Checking I2C Display..."
if command -v i2cdetect &> /dev/null; then
    I2C_CHECK=$(sudo i2cdetect -y 1 2>/dev/null | grep -E "27|3f" | wc -l)
    if [ "$I2C_CHECK" -gt 0 ]; then
        echo "✅ I2C display detected"
    else
        echo "⚠️  I2C display NOT detected"
        echo "   Display will run in simulation mode"
        echo "   Check: SDA=GPIO2(Pin3), SCL=GPIO3(Pin5), VCC=5V, GND=GND"
    fi
else
    echo "⚠️  i2c-tools not installed"
fi

# Step 3: Configure Bluetooth microphone
echo ""
echo "[3/4] Configuring Bluetooth microphone..."
if [ -f "./fix_bluetooth_mic.sh" ]; then
    ./fix_bluetooth_mic.sh 2>/dev/null
fi

# Step 4: Start JARVIS
echo ""
echo "[4/4] Launching JARVIS..."
echo "========================================================================"
echo ""

# Activate the virtual environment
source .venv/bin/activate

# Enable all sensors
export MQ3_ENABLED=true
export MQ3_DIGITAL_PIN=26

# Run JARVIS Web UI with sudo for GPIO access, preserving environment
sudo -E DISPLAY=:0 PYTHONUNBUFFERED=1 .venv/bin/python web_ui.py

echo ""
echo "========================================================================"
echo "JARVIS Shutdown Complete"
echo "========================================================================"
