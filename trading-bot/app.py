"""Webserver + Zeitplaner für den Paper-Trading-Bot.

Startet im Hintergrund eine Schleife, die alle INTERVAL_SECONDS die Kurse prüft,
und zeigt unter "/" eine Übersichtsseite an.
"""
import logging
import os
import threading
import time
import traceback

from flask import Flask, jsonify, send_file

from bot import DB, Config, PaperBot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("app")

app = Flask(__name__)
_lock = threading.Lock()
_bot = None


def get_bot(fresh=False):
    global _bot
    if _bot is None or fresh:
        _bot = PaperBot(DB(), Config())
    return _bot


def run_tick():
    with _lock:
        try:
            get_bot().tick()
        except Exception as e:  # Kursabruf oder Datenbank kurz weg → beim nächsten Mal neu versuchen
            log.error("Durchlauf fehlgeschlagen: %s", e)
            log.debug(traceback.format_exc())
            try:
                get_bot(fresh=True).db.set("last_error", {"ts": time.time(), "message": str(e)})
            except Exception:
                pass


def scheduler():
    interval = Config().interval_sec
    while True:
        started = time.time()
        run_tick()
        time.sleep(max(10, interval - (time.time() - started)))


@app.get("/")
def index():
    return send_file(os.path.join(os.path.dirname(__file__), "dashboard.html"))


@app.get("/api/state")
def state():
    with _lock:
        try:
            return jsonify(get_bot().snapshot())
        except Exception:
            return jsonify(get_bot(fresh=True).snapshot())


@app.get("/health")
def health():
    return {"ok": True}


if os.environ.get("RUN_SCHEDULER", "1") == "1":
    threading.Thread(target=scheduler, daemon=True, name="scheduler").start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
