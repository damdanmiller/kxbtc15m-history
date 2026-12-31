import csv
import time
import requests

BASE = "https://external-api-read.kalshi.com/trade-api/v2"
SERIES = "KXBTC15M"
HIT_THRESHOLD = 96      # cents
STOP_THRESHOLD = 88     # change to your theoretical stop level (cents)
OUT_CSV = "kxbtc15m_96_flips.csv"


def get_json(url, params=None):
    for attempt in range(5):
        r = requests.get(url, params=params, timeout=20)
        if r.status_code == 429:
            time.sleep(2 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"Rate limited on {url}")


def fetch_settled_markets(date_prefix):
    """Pull settled markets from live and historical endpoints, deduplicated by ticker."""
    by_ticker = {}

    for path in ("/markets", "/historical/markets"):
        cursor = None
        while True:
            params = {"series_ticker": SERIES, "status": "settled", "limit": 100}
            if cursor:
                params["cursor"] = cursor
            data = get_json(f"{BASE}{path}", params=params)
            markets = data.get("markets") or []
            for m in markets:
                ticker = m.get("ticker", "")
                if date_prefix in ticker:
                    by_ticker[ticker] = (m, path.startswith("/historical"))
            cursor = data.get("cursor")
            if not cursor or not markets:
                break
            time.sleep(0.25)

    return by_ticker


def fetch_candles(ticker, is_hist, start_ts, end_ts):
    if is_hist:
        url = f"{BASE}/historical/markets/{ticker}/candlesticks"
    else:
        url = f"{BASE}/series/{SERIES}/markets/{ticker}/candlesticks"
    data = get_json(url, params={"start_ts": start_ts, "end_ts": end_ts, "period_interval": 1})
    return data.get("candlesticks") or []


def run(date_prefix="26DEC30"):
    markets = fetch_settled_markets(date_prefix)
    flips = 0
    stop_outs = 0
    rows = []

    for ticker, (m, is_hist) in sorted(markets.items()):
        result = (m.get("result") or "").lower()  # "yes" or "no"
        close_ts = int(m.get("close_time_ts") or m.get("expiration_ts") or 0)
        start_ts = max(0, close_ts - 20 * 60)
        if not close_ts:
            continue

        candles = fetch_candles(ticker, is_hist, start_ts, close_ts)
        time.sleep(0.25)

        # Extract 1-min highs/lows (handles either cents or dollar-formatted fields)
        yes_highs, yes_lows = [], []
        for c in candles:
            price = c.get("price") or c
            hi = price.get("high") if price.get("high") is not None else price.get("high_dollars")
            lo = price.get("low") if price.get("low") is not None else price.get("low_dollars")
            if hi is not None:
                hi = float(hi) * 100 if float(hi) <= 1.0 else float(hi)
                yes_highs.append(hi)
            if lo is not None:
                lo = float(lo) * 100 if float(lo) <= 1.0 else float(lo)
                yes_lows.append(lo)

        if not yes_highs:
            continue

        max_yes = max(yes_highs)
        min_yes = min(yes_lows) if yes_lows else max_yes
        max_no = 100.0 - min_yes
        min_no = 100.0 - max_yes

        hit_side = None
        flipped = False
        stopped = False

        if max_yes >= HIT_THRESHOLD:
            hit_side = "yes"
            flipped = (result == "no")
            stopped = (min_yes <= STOP_THRESHOLD)
        elif max_no >= HIT_THRESHOLD:
            hit_side = "no"
            flipped = (result == "yes")
            stopped = (min_no <= STOP_THRESHOLD)

        if hit_side:
            flips += int(flipped)
            stop_outs += int(stopped)
            rows.append({
                "date": date_prefix,
                "ticker": ticker,
                "hit_side": hit_side,
                "result": result,
                "flipped": flipped,
                "stopped": stopped,
            })

    write_header = False
    try:
        with open(OUT_CSV, "r", newline="") as f:
            write_header = not bool(f.read(1))
    except FileNotFoundError:
        write_header = True

    with open(OUT_CSV, "a", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["date", "ticker", "hit_side", "result", "flipped", "stopped"]
        )
        if write_header:
            writer.writeheader()
        writer.writerows(rows)

    print(f"Date={date_prefix} | 96c windows={len(rows)} | flips={flips} | theoretical_stop_outs={stop_outs}")


if __name__ == "__main__":
    run("26DEC30")
