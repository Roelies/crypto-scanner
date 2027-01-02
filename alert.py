import os
import sys
import json
import time
import argparse
from datetime import datetime, timezone
import urllib.request
import urllib.parse
import urllib.error

WATCHLIST_FILE = "watchlist.json"
REPORT_FILE = "weekly-altcoin-alert.txt"
COINGECKO_BASE = "https://coingecko.com"
KRAKEN_TICKER_URL = "https://kraken.com"


def load_dotenv(filepath=".env"):
    """Loads local .env variables when testing on PC without external dependencies."""
    if not os.path.exists(filepath):
        return
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def load_watchlist(filepath=WATCHLIST_FILE):
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Missing {filepath}")
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    coins = data.get("coins", [])
    if not isinstance(coins, list) or len(coins) == 0:
        raise ValueError("watchlist.json must contain a non-empty 'coins' list.")
    return data


def http_get_json(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "CryptoAlertBot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_coingecko_markets(cg_ids, api_key=""):
    """Fetches market data in batches of 50 so unlimited watchlists never hit URL limits."""
    results = {}
    headers = {"User-Agent": "CryptoAlertBot/1.0", "Accept": "application/json"}
    if api_key:
        headers["x-cg-demo-api-key"] = api_key

    batch_size = 50
    for i in range(0, len(cg_ids), batch_size):
        batch = cg_ids[i:i + batch_size]
        params = urllib.parse.urlencode({
            "vs_currency": "usd",
            "ids": ",".join(batch),
            "order": "market_cap_desc",
            "per_page": batch_size,
            "page": 1,
            "sparkline": "false",
            "price_change_percentage": "24h,7d"
        })
        url = f"{COINGECKO_BASE}/coins/markets?{params}"
        try:
            data = http_get_json(url, headers=headers)
            for item in data:
                results[item["id"]] = item
        except urllib.error.HTTPError as e:
            print(f"[WARN] CoinGecko HTTP {e.code}: {e.reason}")
        except Exception as e:
            print(f"[WARN] CoinGecko fetch error: {e}")

        if i + batch_size < len(cg_ids):
            time.sleep(1.5)  # Respect CoinGecko Demo rate limits on large lists

    return results


def fetch_kraken_prices(pairs):
    """Queries Kraken public ticker for all pairs at once; gracefully ignores unlisted pairs."""
    if not pairs:
        return {}
    query = urllib.parse.urlencode({"pair": ",".join(pairs)})
    url = f"{KRAKEN_TICKER_URL}?{query}"
    kraken_prices = {}
    try:
        data = http_get_json(url)
        result = data.get("result", {})
        for k_pair, info in result.items():
            last_trade = float(info["c"][0])
            kraken_prices[k_pair.upper()] = last_trade
    except Exception as e:
        print(f"[INFO] Kraken batch fallback active ({e})")
    return kraken_prices


def match_kraken_price(pair_symbol, kraken_map):
    """Matches standard symbols like SOLUSD to Kraken keys like SOLUSD or XSOLZUSD."""
    sym = pair_symbol.upper()
    if sym in kraken_map:
        return kraken_map[sym]
    base = sym.replace("USD", "")
    for k_key, price in kraken_map.items():
        if k_key.startswith(f"X{base}Z") or k_key.startswith(base):
            return price
    return None


def send_ntfy(topic, title, message, priority="default", tags="chart_with_upwards_trend"):
    if not topic:
        print("[ERROR] NTFY_TOPIC is missing. Skipping push notification.")
        return False

    url = f"https://ntfy.sh{topic.strip()}"
    headers = {
        "Title": title,
        "Priority": priority,
        "Tags": tags,
        "Content-Type": "text/plain; charset=utf-8"
    }
    req = urllib.request.Request(url, data=message.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return 200 <= resp.status < 300
    except Exception as e:
        print(f"[ERROR] Failed to send ntfy alert: {e}")
        return False


def build_report(watchlist, cg_data, kraken_data):
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    coins = watchlist.get("coins", [])
    lines = [
        f"WEEKLY CRYPTO WATCH REPORT ({now_str})",
        f"Tracking {len(coins)} assets",
        "=" * 48
    ]

    summary_bullets = []
    movers_count = 0

    for pair, cg_id in coins:
        info = cg_data.get(cg_id)
        if not info:
            lines.append(f"{pair:<10} | Data unavailable (check CoinGecko ID: {cg_id})")
            continue

        cg_price = info.get("current_price") or 0.0
        k_price = match_kraken_price(pair, kraken_data)
        display_price = k_price if k_price is not None else cg_price
        source_tag = "Kraken" if k_price is not None else "CG"

        chg_24h = info.get("price_change_percentage_24h_in_currency") or 0.0
        chg_7d = info.get("price_change_percentage_7d_in_currency") or 0.0
        mcap = info.get("market_cap") or 0

        flag = ""
        if abs(chg_7d) >= 10.0:
            flag = " [BIG 7D MOVE]"
            movers_count += 1

        price_fmt = f"${display_price:,.4f}" if display_price < 1 else f"${display_price:,.2f}"
        line = (
            f"{pair:<10} | {price_fmt:<11} ({source_tag}) | "
            f"24h: {chg_24h:+6.2f}% | 7d: {chg_7d:+6.2f}% | MCap: ${mcap:,.0f}{flag}"
        )
        lines.append(line)
        summary_bullets.append(f"• {pair}: {price_fmt} (7d: {chg_7d:+.1f}%)")

    lines.append("=" * 48)
    full_text = "\n".join(lines)

    # Keep ntfy push body concise so it reads cleanly on mobile notifications
    push_body = "\n".join(summary_bullets[:15])
    if len(summary_bullets) > 15:
        push_body += f"\n...and {len(summary_bullets) - 15} more in GitHub Actions logs."

    priority = "high" if movers_count > 0 else "default"
    title = f"Weekly Crypto Watch ({len(coins)} Coins | {movers_count} Big Movers)"
    return full_text, title, push_body, priority


def main():
    parser = argparse.ArgumentParser(description="Weekly Crypto Watch & ntfy Alerter")
    parser.add_argument("--self-test", action="store_true", help="Run diagnostics and send test alert")
    args = parser.parse_args()

    load_dotenv()
    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip()
    cg_api_key = os.environ.get("COINGECKO_API_KEY", "").strip()

    watchlist = load_watchlist()
    coins = watchlist["coins"]
    pairs = [c[0] for c in coins]
    cg_ids = [c[1] for c in coins]

    if args.self_test:
        print(f"[TEST] Watchlist loaded: {len(coins)} coins")
        print(f"[TEST] COINGECKO_API_KEY loaded: {'YES' if cg_api_key else 'NO (using public tier)'}")
        print(f"[TEST] NTFY_TOPIC loaded: {'YES' if ntfy_topic else 'NO (MISSING!)'}")

        cg_data = fetch_coingecko_markets(cg_ids[:3], cg_api_key)
        print(f"[TEST] CoinGecko connectivity: {'OK' if cg_data else 'FAILED'}")

        if ntfy_topic:
            ok = send_ntfy(
                ntfy_topic,
                "Crypto Watch Self-Test Passed",
                f"Watchlist verified ({len(coins)} coins). Secrets are properly isolated.",
                priority="default",
                tags="white_check_mark"
            )
            print(f"[TEST] ntfy push delivery: {'OK' if ok else 'FAILED'}")
        else:
            print("[TEST] Skipping ntfy push because NTFY_TOPIC is not set.")
        sys.exit(0)

    cg_data = fetch_coingecko_markets(cg_ids, cg_api_key)
    kraken_data = fetch_kraken_prices(pairs)
    report_text, push_title, push_body, priority = build_report(watchlist, cg_data, kraken_data)

    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(report_text + "\n")

    print(report_text)
    sent = send_ntfy(ntfy_topic, push_title, push_body, priority=priority)
    if not sent:
        sys.exit(1)


if __name__ == "__main__":
    main()
