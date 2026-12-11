"""Test mit simulierten Kursen: python test_bot.py"""
import math
import os
import random
import tempfile

from bot import DB, Config, PaperBot


def simulate(days=14, seed=1):
    os.environ.pop("DATABASE_URL", None)
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    bot = PaperBot(DB(path), Config())
    rnd = random.Random(seed)
    prices = {"BTC": 80000.0, "ETH": 3000.0}
    t0, step = 1_700_000_000, 300
    for i in range(int(days * 86400 / step)):
        for a in prices:  # Zufallsweg mit gelegentlichen Einbrüchen
            shock = -0.04 if rnd.random() < 0.0005 else 0
            prices[a] *= math.exp(rnd.gauss(0.00001, 0.003) + shock)
        bot.tick(now=t0 + i * step, prices=dict(prices))
        assert bot.db.get("cash") >= -1e-9, "Guthaben darf nie negativ werden"
    return bot


if __name__ == "__main__":
    for seed in range(1, 6):
        bot = simulate(seed=seed)
        s = bot.snapshot()
        buys = sum(t["side"] == "KAUF" for t in s["trades"])
        sells = sum(t["side"] == "VERKAUF" for t in s["trades"])
        assert buys - sells == len(s["positions"]), "Jeder Kauf ist entweder verkauft oder offen"
        # Kontostand = Guthaben + Wert der offenen Positionen
        assert abs(s["equity"] - (s["cash"] + sum(p["value_eur"] for p in s["positions"]))) < 1e-6
        realized = sum(t["pnl_eur"] for t in s["trades"] if t["pnl_eur"] is not None)
        open_cost = sum(p["cost_eur"] for p in s["positions"])
        assert abs(s["cash"] - (s["start_capital"] + realized - open_cost)) < 1e-6, "Buchhaltung stimmt nicht"
        print(f"Seed {seed}: {s['stats']['trades']:3d} Trades, Bot {s['equity']:7.2f} €, "
              f"einfach halten {s['benchmark']:7.2f} €, Notbremse: {bool(s['halted'])}")
    print("Alle Prüfungen bestanden.")
