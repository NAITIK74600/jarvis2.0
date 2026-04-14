#!/bin/bash
# Launch JARVIS Web UI — accessible from phone/laptop
# Open http://<pi-ip>:5000 from any device on same WiFi

cd "$(dirname "$0")"

# Ensure pigpiod is running
if ! pgrep -x pigpiod > /dev/null; then
    echo "Starting pigpiod..."
    sudo pigpiod -t 0
    sleep 0.5
fi

# Export PulseAudio for Bluetooth mic
export PULSE_SERVER=unix:/run/user/$(id -u)/pulse/native

echo "Starting JARVIS Web UI..."
IP=$(hostname -I | awk '{print $1}')
echo "HTTPS: https://${IP}:5443"
echo "HTTP:  http://${IP}:5000  (auto-redirects to HTTPS)"
echo "(Accept the self-signed certificate warning on first visit)"
echo ""

sudo -E .venv/bin/python3 web_ui.py
