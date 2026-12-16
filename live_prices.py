#!/usr/bin/env python3
"""Publish intraday prices for the symbols the trade journal is holding.

The daily run (`update_nse_data.py` -> `screen_stocks.py` -> `build_site.py`)
fetches the whole NSE universe on daily bars, which takes tens of minutes and is
end-of-day by construction. This is the opposite: a handful of symbols, on
intraday bars, cheap enough to run every few minutes while the market is open.

It asks the journal which symbols it holds rather than keeping a list here, so
the two never drift apart. If the journal cannot be reached, the run writes
nothing and exits 0 — the previous file stays published, and the journal falls
back to the daily close once it goes stale.

Delayed, not real time. Yahoo is roughly fifteen minutes behind NSE and this
runs on a schedule on top of that. Good for watching a position; not a quote to
trade on.
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
import yfinance as yf

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")
OUT = os.path.join(DOCS, "live.json")

WATCHLIST_URL = os.environ.get(
    "WATCHLIST_URL", "https://mooltherapy.com/feed/watchlist.json"
)

IST = timezone(timedelta(hours=5, minutes=30))

MAX_SYMBOLS = 100          # a journal, not a screener: a sane upper bound
BATCH = 50                 # one yf.download call per batch


def watchlist():
    """Symbols the journal holds, or [] if it cannot be asked."""
    try:
        r = requests.get(WATCHLIST_URL, timeout=15)
        r.raise_for_status()
        symbols = r.json().get("symbols", [])
    except Exception as e:                      # noqa: BLE001 - never fail the run
        print(f"could not read the watchlist: {e}", file=sys.stderr)
        return []

    seen, out = set(), []
    for s in symbols:
        s = str(s).strip().upper()
        if s and s not in seen:
            seen.add(s)
            out.append(s)

    return out[:MAX_SYMBOLS]


def prices_for(symbols):
    """Symbol -> latest intraday price. Symbols with no usable price are omitted."""
    prices = {}

    for i in range(0, len(symbols), BATCH):
        batch = symbols[i : i + BATCH]
        tickers = [s + ".NS" for s in batch]

        try:
            df = yf.download(
                tickers,
                period="1d",
                interval="5m",
                group_by="ticker",
                auto_adjust=False,
                actions=False,
                progress=False,
                threads=True,
            )
        except Exception as e:                  # noqa: BLE001
            print(f"batch {i // BATCH + 1} failed: {e}", file=sys.stderr)
            continue

        for symbol, ticker in zip(batch, tickers):
            try:
                # One ticker comes back unkeyed; several come back keyed.
                close = df["Close"] if len(tickers) == 1 else df[ticker]["Close"]
                close = close.dropna()
                if close.empty:
                    continue
                price = float(close.iloc[-1])
            except Exception:                   # noqa: BLE001 - a thin symbol, not a crash
                continue

            # Never publish a zero: the journal reads it as a total loss.
            if price > 0:
                prices[symbol] = round(price, 2)

        if i + BATCH < len(symbols):
            time.sleep(1)

    return prices


def main():
    symbols = watchlist()
    if not symbols:
        print("nothing to price; leaving the published file alone")
        return 0

    prices = prices_for(symbols)
    if not prices:
        # Writing an empty file would tell the journal every position lost its
        # price. Leaving the last one alone lets it go stale honestly instead.
        print("no prices came back; leaving the published file alone", file=sys.stderr)
        return 0

    now = datetime.now(timezone.utc)
    missing = sorted(set(symbols) - set(prices))

    os.makedirs(DOCS, exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(
            {
                "built": now.astimezone(IST).strftime("%d %b %Y, %H:%M IST"),
                "at": int(now.timestamp()),
                "delayed": True,
                "source": "yfinance 5m",
                "count": len(prices),
                "missing": missing,
                "prices": prices,
            },
            fh,
            separators=(",", ":"),
        )

    print(f"wrote {len(prices)} price(s)" + (f"; no data for {', '.join(missing)}" if missing else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
