#!/bin/bash
# Reset JARVIS API failure counter
# Use this if JARVIS gets stuck in offline mode due to API failures

echo "🔄 Resetting JARVIS API failure counter..."

# Reset the quota file
cat > jarvis_api_quota.json << 'EOF'
{
  "daily_limit": 1500,
  "hourly_limit": 60,
  "today_usage": 0,
  "current_hour_usage": 0,
  "last_reset_date": "",
  "last_reset_hour": ""
}
EOF

echo "✅ API quota reset successfully!"
echo ""
echo "💡 The failure counter will also auto-reset after 2 minutes of inactivity."
echo "   You can now restart JARVIS: ./restart_jarvis.sh"
