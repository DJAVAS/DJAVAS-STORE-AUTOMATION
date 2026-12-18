"""Startet Erfassungs-Bot, Verkaufs-Bot und Sync und startet sie bei einem Absturz neu.
Auf dem Mac mini reicht ein einziger launchd-Dienst, der dieses Skript startet."""
import logging
import os
import signal
import subprocess
import sys
import time

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
SCRIPTS = ["bot_neu.py", "bot_verkauf.py"] + (["bot_info.py"] if os.getenv("TELEGRAM_TOKEN_INFO") else []) + (["sync.py"] if os.getenv("SHOPIFY_SHOP") else [])
if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    SCRIPTS = ["bot_neu.py", "bot_verkauf.py"] + (["bot_info.py"] if os.getenv("TELEGRAM_TOKEN_INFO") else []) + (["sync.py"] if os.getenv("SHOPIFY_SHOP") else [])
    here = os.path.dirname(os.path.abspath(__file__))
    procs, started = {}, {}
    # launchd beendet Dienste mit SIGTERM: genauso behandeln wie Strg+C, damit keine Bots als Waisen weiterlaufen
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        while True:
            for s in SCRIPTS:
                p = procs.get(s)
                if p is None or p.poll() is not None:
                    if p is not None:
                        logging.warning("%s beendet (Code %s) – starte neu", s, p.returncode)
                        if time.time() - started[s] < 15:
                            time.sleep(15)  # Absturzschleife bremsen
                    procs[s] = subprocess.Popen([sys.executable, os.path.join(here, s)], cwd=here)
                    started[s] = time.time()
            time.sleep(5)
    except KeyboardInterrupt:
        for p in procs.values():
            p.terminate()
