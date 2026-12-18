#!/bin/bash
# Richtet den Einkaufs-Bot als eigenen Dauerdienst ein (getrennt von den Warenwirtschafts-Bots):
# startet beim Login und nach Absturz automatisch neu.
# Aufruf:  bash install_service.sh        Entfernen:  bash install_service.sh remove
set -e
LABEL="de.vintage.einkauf"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/.venv/bin/python3"
DOMAIN="gui/$(id -u)"

if [ "$1" = "remove" ]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"; echo "Dienst entfernt."; exit 0
fi

if [ ! -x "$PY" ]; then
  BASE="$DIR/../.venv/bin/python3"; [ -x "$BASE" ] || BASE="$(command -v python3)"
  "$BASE" -m venv "$DIR/.venv"
fi
"$PY" -m pip install -q --upgrade pip
"$PY" -m pip install -q -r "$DIR/requirements.txt"

[ -f "$DIR/.env" ] || cp "$DIR/.env.example" "$DIR/.env"
if ! grep -q '^ALLOWED_USER_IDS=.\+' "$DIR/.env" && [ -f "$DIR/../.env" ]; then
  IDS="$(grep '^ALLOWED_USER_IDS=' "$DIR/../.env" | head -1 | cut -d= -f2-)"
  [ -n "$IDS" ] && sed -i '' "s/^ALLOWED_USER_IDS=.*/ALLOWED_USER_IDS=$IDS/" "$DIR/.env"
fi
if ! grep -q '^TELEGRAM_TOKEN_EINKAUF=.\+' "$DIR/.env"; then
  read -r -p "Token des neuen Einkaufs-Bots (von @BotFather): " TOK
  [ -n "$TOK" ] || { echo "Kein Token eingegeben – abgebrochen."; exit 1; }
  sed -i '' "s|^TELEGRAM_TOKEN_EINKAUF=.*|TELEGRAM_TOKEN_EINKAUF=$TOK|" "$DIR/.env"
fi
chmod 600 "$DIR/.env"
mkdir -p "$DIR/logs" "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/caffeinate</string><string>-i</string><string>$PY</string><string>-u</string><string>$DIR/start_alle.py</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$DIR/logs/einkauf.log</string>
  <key>StandardErrorPath</key><string>$DIR/logs/einkauf.log</string>
</dict>
</plist>
PLISTEOF

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl kickstart -k "$DOMAIN/$LABEL"
echo "Einkaufs-Bot läuft. Jetzt in Telegram dem neuen Bot /start schicken."
echo "Log:  tail -f $DIR/logs/einkauf.log"
