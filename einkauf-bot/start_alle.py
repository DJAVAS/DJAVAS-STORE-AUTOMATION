"""Startet alle Einkaufs-Bots, für die in der .env ein Token steht, und startet sie bei Absturz neu.

Bot 1: TELEGRAM_TOKEN_EINKAUF   + suchliste.txt
Bot 2: TELEGRAM_TOKEN_EINKAUF_2 + suchliste_2.txt   … bis Bot 5
Stoppen mit Ctrl+C (beendet alle).
"""
import logging
import os
import signal
import subprocess
import sys
import time

from dotenv import load_dotenv

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
load_dotenv()
HERE = os.path.dirname(os.path.abspath(__file__))
BOTS = [str(n) for n in range(1, 6)
        if os.getenv("TELEGRAM_TOKEN_EINKAUF" + ("" if n == 1 else f"_{n}"))]

if __name__ == "__main__":
    if not BOTS:
        sys.exit("Kein Token gefunden (TELEGRAM_TOKEN_EINKAUF, _2 … _5 in der .env).")
    logging.info("Starte Bot(s): %s", ", ".join(BOTS))
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    procs, started = {}, {}
    try:
        while True:
            for nr in BOTS:
                p = procs.get(nr)
                if p is None or p.poll() is not None:
                    if p is not None:
                        logging.warning("Bot %s beendet (Code %s) – starte neu", nr, p.returncode)
                        if time.time() - started[nr] < 30:
                            time.sleep(30)  # Absturzschleife bremsen
                    procs[nr] = subprocess.Popen([sys.executable, "-u", os.path.join(HERE, "bot.py"), nr], cwd=HERE)
                    started[nr] = time.time()
                    time.sleep(5)  # Bots versetzt starten, damit sie nicht gleichzeitig abfragen
            time.sleep(5)
    except KeyboardInterrupt:
        for p in procs.values():
            p.terminate()
