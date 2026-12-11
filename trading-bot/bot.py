"""Paper-Trading-Bot: handelt mit Spielgeld, aber mit echten Bitpanda-Kursen.

Es wird KEIN echtes Geld bewegt und kein Bitpanda-Konto benötigt.
Alle Regeln sind über Umgebungsvariablen einstellbar (siehe README.md).
"""
import json
import logging
import os
import sqlite3
import time
import urllib.parse
import urllib.request

log = logging.getLogger("bot")


# ── Einstellungen ─────────────────────────────────────────────────────────────
def _f(name, default):
    return float(os.environ.get(name, default))


class Config:
    def __init__(self):
        self.start_capital = _f("START_CAPITAL", 100)        # Spielgeld in EUR
        self.assets = [a.strip().upper() for a in os.environ.get("ASSETS", "BTC,ETH").split(",") if a.strip()]
        self.fee_pct = _f("FEE_PCT", 1.5)                    # Bitpanda-Aufschlag je Kauf/Verkauf in %
        self.dip_pct = _f("DIP_PCT", 5)                      # Kaufen, wenn Kurs X % unter Hoch des Zeitfensters
        self.lookback_hours = _f("LOOKBACK_HOURS", 24)       # Zeitfenster für das Hoch
        self.take_profit_pct = _f("TAKE_PROFIT_PCT", 6)      # Verkaufen bei +X % (nach Gebühren)
        self.stop_loss_pct = _f("STOP_LOSS_PCT", 5)          # Verkaufen bei −X % (nach Gebühren)
        self.max_hold_hours = _f("MAX_HOLD_HOURS", 168)      # Spätestens nach X Stunden verkaufen
        self.position_pct = _f("POSITION_PCT", 40)           # Max. Anteil des Kontos pro Kauf in %
        self.max_drawdown_pct = _f("MAX_DRAWDOWN_PCT", 25)   # Notbremse: alles stoppen bei −X % gesamt
        self.interval_sec = _f("INTERVAL_SECONDS", 300)      # Wie oft Kurse geprüft werden
        self.min_trade_eur = _f("MIN_TRADE_EUR", 5)

    def as_dict(self):
        return dict(self.__dict__)


# ── Datenbank (PostgreSQL auf Railway, sonst lokale SQLite-Datei) ─────────────
class DB:
    def __init__(self, url=None):
        url = url if url is not None else os.environ.get("DATABASE_URL", "")
        self.pg = url.startswith("postgres")
        if self.pg:
            import pg8000.dbapi
            u = urllib.parse.urlparse(url)
            self.conn = pg8000.dbapi.connect(
                host=u.hostname, port=u.port or 5432, database=u.path.lstrip("/"),
                user=u.username, password=urllib.parse.unquote(u.password or ""),
                ssl_context=os.environ.get("DB_SSL", "1") == "1" or None,
            )
        else:
            path = url or os.environ.get("SQLITE_PATH", "paper_trading.db")
            self.conn = sqlite3.connect(path, check_same_thread=False)
        self._init()

    def q(self, sql, params=(), fetch=False):
        if self.pg:
            sql = sql.replace("?", "%s")
        cur = self.conn.cursor()
        try:
            cur.execute(sql, params)
            rows = cur.fetchall() if fetch else None
            self.conn.commit()
            return rows
        except Exception:
            self.conn.rollback()
            raise
        finally:
            cur.close()

    def _init(self):
        idcol = "SERIAL PRIMARY KEY" if self.pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
        for ddl in [
            "CREATE TABLE IF NOT EXISTS pt_state (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS pt_prices (ts DOUBLE PRECISION NOT NULL, asset TEXT NOT NULL, price DOUBLE PRECISION NOT NULL)",
            "CREATE TABLE IF NOT EXISTS pt_positions (asset TEXT PRIMARY KEY, qty DOUBLE PRECISION NOT NULL, "
            "entry_price DOUBLE PRECISION NOT NULL, cost_eur DOUBLE PRECISION NOT NULL, opened_at DOUBLE PRECISION NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS pt_trades (id {idcol}, ts DOUBLE PRECISION NOT NULL, asset TEXT NOT NULL, "
            "side TEXT NOT NULL, qty DOUBLE PRECISION NOT NULL, price DOUBLE PRECISION NOT NULL, "
            "eur DOUBLE PRECISION NOT NULL, fee_eur DOUBLE PRECISION NOT NULL, pnl_eur DOUBLE PRECISION, reason TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS pt_equity (ts DOUBLE PRECISION NOT NULL, equity DOUBLE PRECISION NOT NULL, "
            "benchmark DOUBLE PRECISION NOT NULL)",
        ]:
            self.q(ddl)

    # Schlüssel/Wert-Speicher für Kontostand & Status
    def get(self, k, default=None):
        rows = self.q("SELECT v FROM pt_state WHERE k = ?", (k,), fetch=True)
        return json.loads(rows[0][0]) if rows else default

    def set(self, k, v):
        self.q("DELETE FROM pt_state WHERE k = ?", (k,))
        self.q("INSERT INTO pt_state (k, v) VALUES (?, ?)", (k, json.dumps(v)))


# ── Kurse von Bitpanda (öffentlich, kein Konto nötig) ─────────────────────────
TICKER_URL = os.environ.get("TICKER_URL", "https://api.bitpanda.com/v1/ticker")


def fetch_bitpanda_prices(assets):
    req = urllib.request.Request(TICKER_URL, headers={"User-Agent": "paper-trading-bot"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    prices = {}
    for a in assets:
        try:
            prices[a] = float(data[a]["EUR"])
        except (KeyError, TypeError, ValueError):
            raise RuntimeError(f"Kein EUR-Kurs für {a} im Bitpanda-Ticker gefunden")
    return prices


# ── Der eigentliche Bot ───────────────────────────────────────────────────────
class PaperBot:
    def __init__(self, db, cfg=None, price_source=fetch_bitpanda_prices):
        self.db, self.cfg, self.price_source = db, cfg or Config(), price_source

    @property
    def fee(self):
        return self.cfg.fee_pct / 100

    def positions(self):
        rows = self.db.q("SELECT asset, qty, entry_price, cost_eur, opened_at FROM pt_positions", fetch=True)
        return {r[0]: dict(asset=r[0], qty=r[1], entry_price=r[2], cost_eur=r[3], opened_at=r[4]) for r in rows}

    def _setup(self, now, prices):
        """Beim allerersten Lauf: Spielgeld anlegen + Vergleichsdepot „einfach halten“."""
        if self.db.get("started_at") is not None:
            return
        c = self.cfg
        self.db.set("cash", c.start_capital)
        self.db.set("start_capital", c.start_capital)
        self.db.set("started_at", now)
        self.db.set("halted", None)
        # Vergleich: Startkapital gleichmäßig auf alle Coins verteilt und nie wieder angefasst
        share = c.start_capital / len(c.assets)
        self.db.set("benchmark_qty", {a: share * (1 - self.fee) / prices[a] for a in c.assets})
        log.info("Spielgeld-Konto mit %.2f EUR angelegt", c.start_capital)

    def _value(self, qty, price):
        return qty * price * (1 - self.fee)   # Wert, wenn man jetzt verkaufen würde (inkl. Gebühr)

    def _buy(self, now, asset, price, eur, reason):
        fee_eur = eur * self.fee
        qty = (eur - fee_eur) / price
        self.db.set("cash", self.db.get("cash") - eur)
        self.db.q("INSERT INTO pt_positions (asset, qty, entry_price, cost_eur, opened_at) VALUES (?, ?, ?, ?, ?)",
                  (asset, qty, price, eur, now))
        self.db.q("INSERT INTO pt_trades (ts, asset, side, qty, price, eur, fee_eur, pnl_eur, reason) "
                  "VALUES (?, ?, 'KAUF', ?, ?, ?, ?, NULL, ?)", (now, asset, qty, price, eur, fee_eur, reason))
        log.info("KAUF %s für %.2f EUR @ %.2f – %s", asset, eur, price, reason)

    def _sell(self, now, pos, price, reason):
        gross = pos["qty"] * price
        fee_eur = gross * self.fee
        eur = gross - fee_eur
        pnl = eur - pos["cost_eur"]
        self.db.set("cash", self.db.get("cash") + eur)
        self.db.q("DELETE FROM pt_positions WHERE asset = ?", (pos["asset"],))
        self.db.q("INSERT INTO pt_trades (ts, asset, side, qty, price, eur, fee_eur, pnl_eur, reason) "
                  "VALUES (?, ?, 'VERKAUF', ?, ?, ?, ?, ?, ?)",
                  (now, pos["asset"], pos["qty"], price, eur, fee_eur, pnl, reason))
        log.info("VERKAUF %s für %.2f EUR (%+.2f EUR) – %s", pos["asset"], eur, pnl, reason)

    def equity(self, prices):
        pos = self.positions()
        return self.db.get("cash") + sum(self._value(p["qty"], prices[a]) for a, p in pos.items() if a in prices)

    def tick(self, now=None, prices=None):
        """Ein Durchlauf: Kurse holen, Regeln prüfen, ggf. (Spielgeld-)Trades ausführen."""
        now = now if now is not None else time.time()
        c = self.cfg
        if prices is None:
            prices = self.price_source(c.assets)
        self._setup(now, prices)

        for a, p in prices.items():
            self.db.q("INSERT INTO pt_prices (ts, asset, price) VALUES (?, ?, ?)", (now, a, p))
        self.db.q("DELETE FROM pt_prices WHERE ts < ?", (now - max(c.lookback_hours, 24) * 3600 * 2,))

        # 1) Offene Positionen: Gewinnziel, Stop-Loss oder maximale Haltedauer?
        for a, pos in self.positions().items():
            if a not in prices:
                continue
            ret = self._value(pos["qty"], prices[a]) / pos["cost_eur"] - 1
            held_h = (now - pos["opened_at"]) / 3600
            if ret >= c.take_profit_pct / 100:
                self._sell(now, pos, prices[a], f"Gewinnziel erreicht ({ret:+.1%})")
            elif ret <= -c.stop_loss_pct / 100:
                self._sell(now, pos, prices[a], f"Stop-Loss ausgelöst ({ret:+.1%})")
            elif held_h >= c.max_hold_hours:
                self._sell(now, pos, prices[a], f"Maximale Haltedauer erreicht ({ret:+.1%})")

        # 2) Notbremse: Gesamtverlust zu groß → alles verkaufen und stoppen
        start = self.db.get("start_capital")
        eq = self.equity(prices)
        if self.db.get("halted") is None and eq <= start * (1 - c.max_drawdown_pct / 100):
            for a, pos in self.positions().items():
                self._sell(now, pos, prices[a], "Notbremse: maximaler Gesamtverlust erreicht")
            self.db.set("halted", {"ts": now, "reason": f"Kontostand unter −{c.max_drawdown_pct:g} % gefallen"})
            log.warning("Notbremse gezogen – Bot handelt nicht mehr")

        # 3) Neue Käufe: Kurs deutlich unter dem Hoch der letzten Stunden?
        if self.db.get("halted") is None:
            held = self.positions()
            window_start = now - c.lookback_hours * 3600
            for a in c.assets:
                if a in held or a not in prices:
                    continue
                rows = self.db.q("SELECT MIN(ts), MAX(price) FROM pt_prices WHERE asset = ? AND ts >= ?",
                                 (a, window_start), fetch=True)
                oldest, high = rows[0]
                # erst handeln, wenn genug Kursverlauf gesammelt wurde
                if oldest is None or now - oldest < c.lookback_hours * 3600 * 0.9:
                    continue
                drop = 1 - prices[a] / high
                if drop < c.dip_pct / 100:
                    continue
                cash = self.db.get("cash")
                eur = min(cash, self.equity(prices) * c.position_pct / 100)
                if eur >= c.min_trade_eur:
                    self._buy(now, a, prices[a], eur,
                              f"Kurs {drop:.1%} unter dem {c.lookback_hours:g}-Std.-Hoch ({high:,.2f} €)")

        # 4) Verlauf speichern
        bq = self.db.get("benchmark_qty")
        bench = sum(self._value(q, prices[a]) for a, q in bq.items() if a in prices)
        self.db.q("INSERT INTO pt_equity (ts, equity, benchmark) VALUES (?, ?, ?)", (now, self.equity(prices), bench))
        self.db.set("last_tick", {"ts": now, "prices": prices})
        self.db.set("last_error", None)

    # ── Für die Übersichtsseite ───────────────────────────────────────────────
    def snapshot(self, max_points=400):
        last = self.db.get("last_tick")
        if last is None:
            return {"ready": False, "config": self.cfg.as_dict(), "last_error": self.db.get("last_error")}
        prices = last["prices"]
        pos = []
        for a, p in self.positions().items():
            val = self._value(p["qty"], prices.get(a, p["entry_price"]))
            pos.append({**p, "price": prices.get(a), "value_eur": val, "pnl_eur": val - p["cost_eur"]})
        eq_rows = self.db.q("SELECT ts, equity, benchmark FROM pt_equity ORDER BY ts", fetch=True)
        step = max(1, len(eq_rows) // max_points)
        series = [list(r) for r in eq_rows[::step]]
        if eq_rows and series[-1][0] != eq_rows[-1][0]:
            series.append(list(eq_rows[-1]))
        trades = self.db.q("SELECT ts, asset, side, qty, price, eur, fee_eur, pnl_eur, reason FROM pt_trades "
                           "ORDER BY ts DESC", fetch=True)
        keys = ["ts", "asset", "side", "qty", "price", "eur", "fee_eur", "pnl_eur", "reason"]
        closed = [t for t in trades if t[2] == "VERKAUF"]
        return {
            "ready": True,
            "start_capital": self.db.get("start_capital"),
            "started_at": self.db.get("started_at"),
            "cash": self.db.get("cash"),
            "equity": series[-1][1] if series else None,
            "benchmark": series[-1][2] if series else None,
            "halted": self.db.get("halted"),
            "last_tick": last,
            "last_error": self.db.get("last_error"),
            "positions": pos,
            "trades": [dict(zip(keys, t)) for t in trades],
            "stats": {
                "trades": len(trades),
                "closed": len(closed),
                "wins": sum(1 for t in closed if t[7] > 0),
                "fees_eur": sum(t[6] for t in trades),
            },
            "series": series,
            "config": self.cfg.as_dict(),
        }
