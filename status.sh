#!/usr/bin/env bash
# Comprehensive JARVIS System Health Check

echo "╔══════════════════════════════════════════════════════════════╗"
echo "║          JARVIS System Health Check                          ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""

ERRORS=0
WARNINGS=0

# 1. Check virtual environment
if [ -d ".venv" ]; then
    echo "✅ Virtual environment: Installed"
    source .venv/bin/activate 2>/dev/null
    PYTHON_VER=$(python --version 2>&1 | awk '{print $2}')
    echo "   Python: $PYTHON_VER"
else
    echo "❌ Virtual environment: Missing (run ./setup_env.sh)"
    ERRORS=$((ERRORS + 1))
fi

# 2. Check .env file and API keys
if [ -f ".env" ]; then
    echo "✅ Configuration file: Found"
    
    # Count API keys
    source .env 2>/dev/null
    KEY_COUNT=0
    [ -n "${GOOGLE_API_KEY:-}" ] && KEY_COUNT=$((KEY_COUNT + 1))
    [ -n "${GOOGLE_API_KEY_2:-}" ] && KEY_COUNT=$((KEY_COUNT + 1))
    [ -n "${GOOGLE_API_KEY_3:-}" ] && KEY_COUNT=$((KEY_COUNT + 1))
    [ -n "${GOOGLE_API_KEY_4:-}" ] && KEY_COUNT=$((KEY_COUNT + 1))
    
    if [ $KEY_COUNT -gt 0 ]; then
        echo "✅ API keys configured: $KEY_COUNT key(s)"
    else
        echo "⚠️  API keys: Not configured"
        WARNINGS=$((WARNINGS + 1))
    fi
else
    echo "❌ Configuration file: Missing"
    ERRORS=$((ERRORS + 1))
fi

# 3. Check pigpiod daemon
if pgrep -x "pigpiod" > /dev/null; then
    echo "✅ pigpiod daemon: Running"
elif systemctl is-active --quiet pigpiod 2>/dev/null; then
    echo "✅ pigpiod service: Running"
else
    echo "⚠️  pigpiod: Not running (will auto-start)"
    WARNINGS=$((WARNINGS + 1))
fi

# 4. Check critical Python packages
if [ -d ".venv" ]; then
    echo ""
    echo "Checking critical packages..."
    
    MISSING_PKGS=""
    for pkg in pyaudio vosk gtts pigpio langchain; do
        if python -c "import $pkg" 2>/dev/null; then
            echo "  ✅ $pkg"
        else
            echo "  ❌ $pkg - MISSING"
            MISSING_PKGS="$MISSING_PKGS $pkg"
            ERRORS=$((ERRORS + 1))
        fi
    done
    
    if [ -n "$MISSING_PKGS" ]; then
        echo "   Install: pip install$MISSING_PKGS"
    fi
fi

# 5. Check Bluetooth microphone
echo ""
BT_MIC=$(pactl list sources short 2>/dev/null | grep bluez_input | grep -v monitor | head -n 1)
if [ -n "$BT_MIC" ]; then
    BT_NAME=$(pactl list sources 2>/dev/null | grep -A 5 "Name: $(echo $BT_MIC | awk '{print $2}')" | grep "Description:" | cut -d: -f2- | xargs)
    echo "✅ Bluetooth microphone: $BT_NAME"
    
    # Check if default
    DEFAULT_SOURCE=$(pactl info 2>/dev/null | grep "Default Source" | cut -d: -f2- | xargs)
    if echo "$DEFAULT_SOURCE" | grep -q "bluez_input"; then
        echo "   Set as default ✓"
    else
        echo "⚠️  Not default (run ./fix_bluetooth_mic.sh)"
        WARNINGS=$((WARNINGS + 1))
    fi
else
    echo "⚠️  Bluetooth microphone: Not detected"
    echo "   Connect earbuds and run ./fix_bluetooth_mic.sh"
    WARNINGS=$((WARNINGS + 1))
fi

# 6. Check Vosk speech model
if [ -d "vosk-model-small-en-us-0.15" ]; then
    echo "✅ Vosk model: English (installed)"
else
    echo "❌ Vosk model: Missing"
    ERRORS=$((ERRORS + 1))
fi

# 7. Check for sensors enabled
if grep -q "export MQ3_ENABLED=1" start_jarvis.sh 2>/dev/null; then
    echo "✅ MQ-3 sensor: Enabled"
else
    echo "⚠️  MQ-3 sensor: Disabled"
    WARNINGS=$((WARNINGS + 1))
fi

# 8. Check disk space
DISK_USAGE=$(df -h . 2>/dev/null | tail -1 | awk '{print $5}' | sed 's/%//')
if [ "$DISK_USAGE" -lt 90 ]; then
    echo "✅ Disk space: ${DISK_USAGE}% used"
else
    echo "⚠️  Disk space: ${DISK_USAGE}% used (low!)"
    WARNINGS=$((WARNINGS + 1))
fi

# 9. Check for previous crashes
if [ -f "jarvis_crash.log" ]; then
    CRASH_COUNT=$(grep -c "Crash at" jarvis_crash.log 2>/dev/null || echo "0")
    if [ "$CRASH_COUNT" -gt 0 ]; then
        echo "⚠️  Previous crashes: $CRASH_COUNT found"
        echo "   View: cat jarvis_crash.log"
        echo "   Clear: rm jarvis_crash.log"
        WARNINGS=$((WARNINGS + 1))
    else
        echo "✅ Crash log: Clean"
    fi
fi

# 10. Check API quota status
if [ -f "jarvis_api_quota.json" ]; then
    FAILURES=$(grep -o '"failures": [0-9]*' jarvis_api_quota.json 2>/dev/null | grep -o '[0-9]*')
    if [ -n "$FAILURES" ] && [ "$FAILURES" -gt 2 ]; then
        echo "⚠️  API failures: $FAILURES (run ./reset_api.sh)"
        WARNINGS=$((WARNINGS + 1))
    elif [ -n "$FAILURES" ] && [ "$FAILURES" -gt 0 ]; then
        echo "✅ API status: $FAILURES failure(s)"
    else
        echo "✅ API status: All good"
    fi
fi

echo ""
echo "═══════════════════════════════════════════════════════════════"
echo ""

# Summary
if [ $ERRORS -eq 0 ] && [ $WARNINGS -eq 0 ]; then
    echo "🎉 All Checks Passed! System Ready!"
    echo ""
    echo "Quick Commands:"
    echo "  ./start_jarvis.sh         - Start JARVIS"
    echo "  ./reset_api.sh            - Reset API quota"
    echo "  ./fix_bluetooth_mic.sh    - Configure microphone"
    echo ""
elif [ $ERRORS -eq 0 ]; then
    echo "⚠️  System OK with $WARNINGS warning(s)"
    echo ""
    echo "Start JARVIS: ./start_jarvis.sh"
    echo ""
else
    echo "❌ Found $ERRORS error(s), $WARNINGS warning(s)"
    echo ""
    echo "Fix required:"
    if [ ! -d ".venv" ]; then
        echo "  1. ./setup_env.sh          (Install dependencies)"
    fi
    if [ ! -f ".env" ] || [ $KEY_COUNT -eq 0 ]; then
        echo "  2. Edit .env               (Add API keys)"
    fi
    if [ -n "$MISSING_PKGS" ]; then
        echo "  3. pip install$MISSING_PKGS"
    fi
    echo ""
fi
