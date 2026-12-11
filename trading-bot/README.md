# Spielgeld-Trading-Bot (Paper-Trading)

Ein Bot, der **mit Spielgeld** Krypto „handelt“. Er nutzt **echte Bitpanda-Kurse**,
bewegt aber **kein echtes Geld** und braucht **kein Bitpanda-Konto und keinen API-Schlüssel**.
So lässt sich über mehrere Wochen ohne Risiko testen, ob eine Strategie etwas taugt.

## Was der Bot macht

Alle 5 Minuten:
1. Er holt die aktuellen Euro-Kurse von Bitcoin und Ethereum bei Bitpanda (öffentliche Schnittstelle).
2. **Verkaufen** (mit Spielgeld), wenn eine offene Position
   - **+6 %** im Plus ist (Gewinnziel) **oder**
   - **−5 %** im Minus ist (Stop-Loss) **oder**
   - seit **7 Tagen** gehalten wird.
3. **Kaufen** (mit Spielgeld), wenn ein Coin mindestens **5 % unter seinem Hoch der letzten 24 Stunden** liegt.
   Pro Kauf setzt der Bot höchstens **40 %** des Kontostands ein.
4. **Notbremse:** Fällt der Kontostand insgesamt um **25 %**, verkauft der Bot alles und handelt nicht mehr.

Bei jedem Kauf und Verkauf zieht der Bot **1,5 % Gebühr** ab. Das entspricht ungefähr dem Aufschlag bei Bitpanda.

Zum Vergleich führt der Bot ein **„Einfach halten“-Depot**: Hier wird das Startkapital
beim Start je zur Hälfte in Bitcoin und Ethereum gesteckt und nie verkauft. Der Bot ist nur dann
klug, wenn er **dieses Depot schlägt**.

In den ersten 24 Stunden sammelt der Bot nur Kurse und kauft noch nichts (Aufwärmphase).

## Auf Railway einrichten (ohne eigenen Rechner)

Du nutzt Railway schon für Gibberlink. Der Bot wird dort ein **zweiter, eigener Dienst**.
Gibberlink bleibt davon unberührt.

1. Railway öffnen → dein Projekt (das mit Gibberlink) → **+ New** → **GitHub Repo** → `gibberlink-api` wählen.
2. Den neuen Dienst anklicken → **Settings**:
   - **Source → Root Directory:** `/trading-bot`
   - **Source → Branch:** den Branch, auf dem der Bot liegt (oder `main`, sobald er dort gemergt ist)
3. **Variables** → **New Variable** → **Add Reference** → `DATABASE_URL` von deiner vorhandenen Postgres-Datenbank wählen.
   Der Bot legt eigene Tabellen mit dem Präfix `pt_` an. Die Gibberlink-Wörter werden nicht angefasst.
   (Alternativ: **+ New → Database → PostgreSQL** für eine eigene Datenbank.)
4. **Settings → Networking → Generate Domain**. Dann bekommst du eine Adresse wie
   `trading-bot-production.up.railway.app`. Dort siehst du die Übersichtsseite.
5. Fertig. In den **Deploy Logs** solltest du nach wenigen Minuten Zeilen sehen und auf der Seite den ersten Kurs.

### Eigene Domain (optional)

1. Railway → Dienst → **Settings → Networking → Custom Domain** → z. B. `bot.deinedomain.de` eintragen.
2. Railway zeigt dir einen **CNAME-Eintrag** an. Den trägst du bei deinem Domain-Anbieter in den DNS-Einstellungen ein.
3. Nach einigen Minuten bis Stunden ist die Seite unter deiner Domain erreichbar.

> Die Übersichtsseite zeigt nur Spielgeld-Zahlen und hat keine Knöpfe zum Handeln.
> Wer die Adresse kennt, kann sie trotzdem ansehen. Gib sie also nur weiter, wenn dir das recht ist.

## Regeln anpassen

In Railway unter **Variables**. Nach einer Änderung startet der Dienst neu.

| Variable | Standard | Bedeutung |
|---|---|---|
| `START_CAPITAL` | `100` | Spielgeld in Euro (gilt nur beim allerersten Start) |
| `ASSETS` | `BTC,ETH` | Welche Coins (Kürzel wie bei Bitpanda) |
| `DIP_PCT` | `5` | Kaufen, wenn der Kurs so viele % unter dem Hoch liegt |
| `LOOKBACK_HOURS` | `24` | Zeitfenster für das Hoch |
| `TAKE_PROFIT_PCT` | `6` | Gewinnziel in % (nach Gebühren) |
| `STOP_LOSS_PCT` | `5` | Verlustgrenze in % (nach Gebühren) |
| `MAX_HOLD_HOURS` | `168` | Spätestens nach so vielen Stunden verkaufen |
| `POSITION_PCT` | `40` | Höchstens so viel % des Kontos pro Kauf |
| `MAX_DRAWDOWN_PCT` | `25` | Notbremse bei so viel % Gesamtverlust |
| `FEE_PCT` | `1.5` | Gebühr je Kauf/Verkauf in % |
| `INTERVAL_SECONDS` | `300` | Wie oft Kurse geprüft werden |

**Neu starten mit frischem Spielgeld:** In der Datenbank die Tabellen `pt_state`, `pt_prices`,
`pt_positions`, `pt_trades` und `pt_equity` löschen. Das geht in Railway unter Postgres → **Data**.

## Lokal testen

```bash
pip install -r requirements.txt
python test_bot.py        # Simulation mit Zufallskursen, prüft die Buchhaltung
python app.py             # Übersichtsseite unter http://localhost:8000 (holt echte Kurse)
```

## Wichtig

- Das ist ein **Experiment, keine Anlageberatung**. Ein gutes Ergebnis über ein paar Wochen
  kann reiner Zufall sein.
- Bitpanda bietet inzwischen API-Schlüssel mit dem Recht **„Trading (Write)“** an, also echtes automatisches Handeln.
  **Dieser Bot nutzt das bewusst nicht.** Er braucht keinen Schlüssel und kann kein echtes Geld bewegen.
  Erst wenn der Spielgeld-Test über Wochen überzeugt, wäre ein Echtgeld-Modus ein eigener, getrennter Schritt.
  Dann gilt: nur die nötigen Rechte, kurzes Ablaufdatum, Schlüssel nur als geheime Variable in Railway,
  niemals im Code oder in einem Chat.
