#!/bin/bash
# Richtet die Bots als Dauerdienst auf dem Mac ein (startet beim Login, startet bei Absturz neu,
# verhindert den Ruhezustand, solange sie laufen).
# Aufruf im Projektordner:  bash install_service.sh        Entfernen:  bash install_service.sh remove
set -e
LABEL="de.vintage.bots"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/.venv/bin/python3"
DOMAIN="gui/$(id -u)"

if [ "$1" = "remove" ]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Dienst entfernt."
  exit 0
fi

[ -x "$PY" ] || { echo "Fehler: $PY fehlt. Erst die virtuelle Umgebung anlegen (python3 -m venv .venv ...)."; exit 1; }
[ -f "$DIR/.env" ] || { echo "Fehler: $DIR/.env fehlt."; exit 1; }
mkdir -p "$DIR/logs" "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-i</string>
    <string>$PY</string>
    <string>-u</string>
    <string>$DIR/run_all.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>StandardOutPath</key><string>$DIR/logs/bots.log</string>
  <key>StandardErrorPath</key><string>$DIR/logs/bots.log</string>
</dict>
</plist>
PLISTEOF

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl kickstart -k "$DOMAIN/$LABEL"
echo "Dienst läuft. Log ansehen:  tail -f $DIR/logs/bots.log"

echo
echo "Jetzt noch einmal (Passwort nötig) den Ruhezustand ausschalten und Neustart nach Stromausfall aktivieren:"
echo "  sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1"
