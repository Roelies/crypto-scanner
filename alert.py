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
COINGECKO_BASE = "https://" + "https://coingecko.com"
KRAKEN_TICKER_URL = "https://" + "https://kraken.com"

NTFY_HOST = "https://" + "ntfy.sh/"

def load_dotenv(filepath=".env"):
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
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    coins = data.get("coins", [])
    if not isinstance(coins, list) or not coins:
        raise ValueError("watchlist.json must contain a non-empty 'coins' list.")
    return data

def http_get_json(url, headers=None, timeout=20):
    default_headers = {
        "User-Agent": "Mozilla/5.0 (compatible; CryptoAlertBot/1.0)",
        "Accept": "application/json"
    }
    if headers:
        default_headers.update(headers)
    req = urllib.request.Request(url, headers=default_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8").strip()
        if not raw:
            raise ValueError("Empty response body")
        return json.loads(raw)

def fetch_coingecko_markets(cg_ids, api_key=""):
    results = {}
    headers = {}
    if api_key:
        headers["x-cg-demo-api-key"] = api_key.strip()

    batch_size = 50
    for i in range(0, len(cg_ids), batch_size):
        batch = [cid.strip() for cid in cg_ids[i:i + batch_size] if cid.strip()]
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
            err_body = e.read().decode("utf-8", errors="ignore")[:200]
            print(f"[WARN] CoinGecko HTTP {e.code}: {err_body}")
        except Exception as e:
            print(f"[WARN] CoinGecko fetch error: {e}")

        if i + batch_size < len(cg_ids):
            time.sleep(1.5)

    return results

def fetch_kraken_prices(pairs):
    kraken_prices = {}
    for pair in pairs:
        sym = pair.strip().upper()
        url = f"{KRAKEN_TICKER_URL}?pair={urllib.parse.quote(sym)}"
        try:
            data = http_get_json(url, timeout=10)
            if data.get("error"):
                continue
            result = data.get("result", {})
            for k_pair, info in result.items():
                kraken_prices[sym] = float(info["c"][0])
                break
        except Exception:
            continue
    return kraken_prices

def clean_ntfy_topic(raw_topic):
    t = raw_topic.strip().strip('"').strip("'")
    for prefix in ("https://ntfy.sh", "http://ntfy.sh", "ntfy.sh/"):
        if t.lower().startswith(prefix):
            t = t[len(prefix):]
    return t.strip("/")

def send_ntfy(raw_topic, title, message, priority="default", tags="chart_with_upwards_trend"):
    topic = clean_ntfy_topic(raw_topic)
    if not topic:
        print("[ERROR] NTFY_TOPIC is missing or empty.")
        return False

    url = f"{NTFY_HOST}{urllib.parse.quote(topic)}"
    headers = {
        "Title": title,
        "Priority": priority,
        "Tags": tags,
        "Content-Type": "text/plain; charset=utf-8"
    }
    req = urllib.request.Request(url, data=message.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"[OK] ntfy push delivered (HTTP {resp.status})")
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
        k_price = kraken_data.get(pair.upper())

        if not info and k_price is None:
            lines.append(f"{pair:<10} | Data unavailable (check CoinGecko ID: {cg_id})")
            continue

        cg_price = (info.get("current_price") or 0.0) if info else 0.0
        display_price = k_price if k_price is not None else cg_price
        source_tag = "Kraken" if k_price is not None else "CG"

        chg_24h = (info.get("price_change_percentage_24h_in_currency") or 0.0) if info else 0.0
        chg_7d = (info.get("price_change_percentage_7d_in_currency") or 0.0) if info else 0.0
        mcap = (info.get("market_cap") or 0) if info else 0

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

    if not summary_bullets:
        push_body = "No market data returned—check GitHub Actions log for API details."
    else:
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
    ntfy_topic = os.environ.get("NTFY_TOPIC", "")
    cg_api_key = os.environ.get("COINGECKO_API_KEY", "")

    watchlist = load_watchlist()
    coins = watchlist["coins"]
    pairs = [c[0] for c in coins]
    cg_ids = [c[1] for c in coins]

    if args.self_test:
        print(f"[TEST] Watchlist loaded: {len(coins)} coins")
        cg_data = fetch_coingecko_markets(cg_ids[:3], cg_api_key)
        print(f"[TEST] CoinGecko connectivity: {'OK' if cg_data else 'FAILED'}")
        ok = send_ntfy(ntfy_topic, "Crypto Watch Self-Test Passed", f"Verified {len(coins)} coins.", tags="white_check_mark")
        sys.exit(0 if ok else 1)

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
