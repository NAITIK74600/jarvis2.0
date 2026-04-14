#!/bin/bash
# ============================================================
# JARVIS Bluetooth Microphone Setup
# Auto-detects and configures any connected BT headset/earbuds
# ============================================================

PREFERRED_DEVICES=(
    "08:12:87:52:FF:9D"   # OnePlus Nord Buds 3
    "39:5F:03:1E:F7:09"   # Predator Xo5
    "41:42:EE:28:CC:6D"   # Mini boost 4
)

# Allow override from .env (BT_MIC_MAC=XX:XX:XX:XX:XX:XX)
SCRIPT_DIR="$(dirname "$(realpath "$0")")"
if [ -f "$SCRIPT_DIR/.env" ]; then
    BT_MIC_MAC=$(grep '^BT_MIC_MAC=' "$SCRIPT_DIR/.env" 2>/dev/null | cut -d= -f2 | tr -d '"')
    if [ -n "$BT_MIC_MAC" ]; then
        PREFERRED_DEVICES=("$BT_MIC_MAC" "${PREFERRED_DEVICES[@]}")
    fi
fi

echo "[BT-MIC] Configuring Bluetooth microphone..."

if ! command -v bluetoothctl &>/dev/null; then
    echo "[BT-MIC] bluetoothctl not found"; exit 0
fi

mac_to_card() { echo "$1" | tr ':' '_'; }

for MAC in "${PREFERRED_DEVICES[@]}"; do
    # Try to connect if not already connected
    CONNECTED=$(bluetoothctl info "$MAC" 2>/dev/null | grep "Connected: yes")
    if [ -z "$CONNECTED" ]; then
        echo "[BT-MIC] Connecting $MAC..."
        timeout 5 bluetoothctl connect "$MAC" 2>/dev/null
        sleep 2
        CONNECTED=$(bluetoothctl info "$MAC" 2>/dev/null | grep "Connected: yes")
    fi

    [ -z "$CONNECTED" ] && continue

    DEVICE_NAME=$(bluetoothctl info "$MAC" 2>/dev/null | grep "Alias:" | cut -d' ' -f2-)
    CARD_NAME="bluez_card.$(mac_to_card "$MAC")"
    echo "[BT-MIC] Connected: $DEVICE_NAME"

    # Try headset profile for mic support
    PROFILE_SET=false
    for PROFILE in "headset-head-unit" "headset-head-unit-cvsd"; do
        if pactl set-card-profile "$CARD_NAME" "$PROFILE" 2>/dev/null; then
            echo "[BT-MIC] Headset profile: $PROFILE"
            PROFILE_SET=true; sleep 0.5; break
        fi
    done

    [ "$PROFILE_SET" = false ] && echo "[BT-MIC] $DEVICE_NAME has no mic profile - skipping" && continue

    BT_SOURCE="bluez_input.${MAC}"
    if pactl list sources short 2>/dev/null | grep -q "$BT_SOURCE"; then
        pactl set-default-source "$BT_SOURCE" 2>/dev/null
        pactl set-source-mute "$BT_SOURCE" 0 2>/dev/null
        pactl set-source-volume "$BT_SOURCE" 100% 2>/dev/null

        # BT as speaker too
        BT_SINK="bluez_output.$(mac_to_card "$MAC").1"
        if pactl list sinks short 2>/dev/null | grep -q "$BT_SINK"; then
            pactl set-default-sink "$BT_SINK" 2>/dev/null
            pactl set-sink-volume "$BT_SINK" 80% 2>/dev/null
            echo "[BT-MIC] Speaker: $BT_SINK"
        fi

        echo "[BT-MIC] ✓ Mic ready: $BT_SOURCE"
        echo "[BT-MIC]   Test: arecord -D pulse -d 3 /tmp/test.wav && aplay -D pulse /tmp/test.wav"
        exit 0
    fi
done

# Fallback: any available BT input
BT_SOURCE=$(pactl list sources short 2>/dev/null | grep "bluez_input" | grep -v monitor | awk '{print $2}' | head -1)
if [ -n "$BT_SOURCE" ]; then
    pactl set-default-source "$BT_SOURCE" 2>/dev/null
    pactl set-source-mute "$BT_SOURCE" 0 2>/dev/null
    pactl set-source-volume "$BT_SOURCE" 100% 2>/dev/null
    echo "[BT-MIC] ✓ Using BT mic: $BT_SOURCE"; exit 0
fi

echo "[BT-MIC] ⚠ No BT mic found. Turn on earbuds and reconnect."
exit 1
