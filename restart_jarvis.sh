#!/bin/bash
# Quick restart script for Jarvis

echo "🔄 Restarting Jarvis..."

# Kill any existing Jarvis processes
sudo pkill -f "python.*main.py" 2>/dev/null
sudo pkill -f "python.*web_ui.py" 2>/dev/null
sleep 1

# Free Web UI ports if any stale process is still bound.
if command -v fuser >/dev/null 2>&1; then
    sudo fuser -k 5000/tcp 2>/dev/null || true
    sudo fuser -k 5443/tcp 2>/dev/null || true
fi

# Start pigpiod if not running
if ! pgrep -x "pigpiod" > /dev/null; then
    echo "🔧 Starting pigpio daemon..."
    sudo pigpiod
    if [ $? -ne 0 ]; then
        echo "❌ Failed to start pigpiod. Servos may not work."
    else
        echo "✅ pigpiod started."
    fi
    sleep 1
fi

# Start Jarvis
cd "$(dirname "$0")"
./start_jarvis.sh

echo "✅ Jarvis started!"
