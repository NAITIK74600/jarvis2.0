#!/bin/bash
# Install JARVIS as auto-start service on Raspberry Pi
# Run: sudo bash install_autostart.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVICE_FILE="$SCRIPT_DIR/jarvis.service"
TARGET_SERVICE="/etc/systemd/system/jarvis.service"

echo "╔══════════════════════════════════════╗"
echo "║  JARVIS Auto-Start Installer         ║"
echo "╚══════════════════════════════════════╝"

# Check root
if [ "$EUID" -ne 0 ]; then
    echo "❌ Run as root: sudo bash install_autostart.sh"
    exit 1
fi

if [ ! -f "$SERVICE_FILE" ]; then
    echo "❌ Missing service template: $SERVICE_FILE"
    exit 1
fi

if [ ! -x "$SCRIPT_DIR/.venv/bin/python3" ]; then
    echo "❌ Python runtime not found at $SCRIPT_DIR/.venv/bin/python3"
    echo "   Create venv first (example): ./setup_env.sh"
    exit 1
fi

if [ ! -f "$SCRIPT_DIR/web_ui.py" ]; then
    echo "❌ Missing web UI entrypoint: $SCRIPT_DIR/web_ui.py"
    exit 1
fi

APP_USER="${SUDO_USER:-naitik}"
if ! id "$APP_USER" >/dev/null 2>&1; then
    APP_USER="naitik"
fi
APP_UID="$(id -u "$APP_USER")"
APP_HOME="$(getent passwd "$APP_USER" | cut -d: -f6)"
if [ -z "$APP_HOME" ]; then
    APP_HOME="/home/$APP_USER"
fi

echo "Using runtime user: $APP_USER (uid $APP_UID)"

# Ensure TLS assets are readable by runtime user (if present)
if [ -d "$SCRIPT_DIR/.ssl" ]; then
    chown -R "$APP_USER":"$APP_USER" "$SCRIPT_DIR/.ssl" 2>/dev/null || true
    chmod 700 "$SCRIPT_DIR/.ssl" 2>/dev/null || true
    [ -f "$SCRIPT_DIR/.ssl/key.pem" ] && chmod 600 "$SCRIPT_DIR/.ssl/key.pem" 2>/dev/null || true
    [ -f "$SCRIPT_DIR/.ssl/cert.pem" ] && chmod 644 "$SCRIPT_DIR/.ssl/cert.pem" 2>/dev/null || true
fi

# Ensure pigpiod service exists
if ! systemctl list-unit-files | grep -q pigpiod; then
    echo "Setting up pigpiod service..."
    cat > /etc/systemd/system/pigpiod.service << 'EOF'
[Unit]
Description=pigpio daemon
After=local-fs.target

[Service]
ExecStart=/usr/local/bin/pigpiod -l -t 0
ExecStop=/bin/kill -TERM $MAINPID
Type=forking

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable pigpiod
    systemctl start pigpiod
    echo "✅ pigpiod service installed and enabled"
else
    systemctl enable pigpiod 2>/dev/null || true
    echo "✅ pigpiod service already exists"
fi

# Copy and customize service file
cp "$SERVICE_FILE" "$TARGET_SERVICE"
# Keep User=root for GPIO/pigpio access — only update paths
sed -i "s|^WorkingDirectory=.*|WorkingDirectory=$SCRIPT_DIR|" "$TARGET_SERVICE"
sed -i "s|^Environment=HOME=.*|Environment=HOME=$APP_HOME|" "$TARGET_SERVICE"
sed -i "s|^Environment=PULSE_SERVER=.*|Environment=PULSE_SERVER=unix:/run/user/$APP_UID/pulse/native|" "$TARGET_SERVICE"
sed -i "s|^Environment=PATH=.*|Environment=PATH=$SCRIPT_DIR/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin|" "$TARGET_SERVICE"
sed -i "s|^EnvironmentFile=.*|EnvironmentFile=$SCRIPT_DIR/.env|" "$TARGET_SERVICE"
sed -i "s|^ExecStart=.*|ExecStart=$SCRIPT_DIR/.venv/bin/python3 $SCRIPT_DIR/web_ui.py|" "$TARGET_SERVICE"
systemctl daemon-reload
echo "✅ Service file installed"

# Enable auto-start
systemctl enable --now jarvis.service
echo "✅ JARVIS auto-start enabled"

# Verify service state
if systemctl is-active --quiet jarvis.service; then
    echo "✅ JARVIS started"
else
    echo "⚠️  JARVIS service installed but not active. Check logs:"
    echo "   sudo journalctl -u jarvis -n 80 --no-pager"
fi

# Get IP
IP=$(hostname -I | awk '{print $1}')
echo ""
echo "╔══════════════════════════════════════╗"
echo "║  JARVIS will start on every boot!    ║"
echo "║                                      ║"
echo "  HTTPS: https://${IP}:5443"
echo "  HTTP:  http://${IP}:5000"
echo "║                                      ║"
echo "║  Commands:                           ║"
echo "║  sudo systemctl status jarvis        ║"
echo "║  sudo systemctl restart jarvis       ║"
echo "║  sudo systemctl stop jarvis          ║"
echo "║  sudo journalctl -u jarvis -f        ║"
echo "║                                      ║"
echo "║  To disable auto-start:              ║"
echo "║  sudo systemctl disable jarvis       ║"
echo "╚══════════════════════════════════════╝"
