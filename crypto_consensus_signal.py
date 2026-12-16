"""
crypto_consensus_signal.py
Daily Crypto Consensus Signal v3.5 (Protected URLs)
"""

import os
import re
import time
from datetime import datetime, timezone
from collections import defaultdict
import requests

# ============ CONFIG ============
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "gordo-consensus-signal-8845")
REDDIT_CLIENT_ID = os.environ.get("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.environ.get("REDDIT_CLIENT_SECRET", "")
REDDIT_USER_AGENT = "crypto-signal-bot/3.5"

COINGECKO_BASE = "https://" + "https://coingecko.com"

TELEGRAM_CHANNELS = [
    "cointelegraph", "whale_alert_io", "cryptocom", "binance",
    "ethereum", "bitcoin", "solana", "altcoinbuzz",
]

REDDIT_SUBREDDITS = [
    "CryptoCurrency", "Bitcoin", "ethereum", "solana", "altcoin",
    "CryptoMarkets", "defi", "NFTs",
]

CRYPTO_RSS_FEEDS = [
    ("coindesk", "https://" + "https://coindesk.com"),
    ("cointelegraph", "https://" + "https://cointelegraph.com"),
    ("decrypt", "https://" + "decrypt.co/feed"),
    ("cryptoslate", "https://" + "https://cryptoslate.com"),
    ("bitcoinist", "https://" + "https://bitcoinist.com"),
    ("newsbtc", "https://" + "https://newsbtc.com"),
]

TICKER_TO_CG_ID = {
    "BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana",
    "BNB": "binancecoin", "XRP": "ripple", "ADA": "cardano",
    "DOGE": "dogecoin", "AVAX": "avalanche-2", "DOT": "polkadot",
    "LINK": "chainlink", "MATIC": "polygon-ecosystem-token", "TON": "the-open-network",
    "ARB": "arbitrum", "OP": "optimism", "SUI": "sui",
    "APT": "aptos", "NEAR": "near", "INJ": "injective-protocol",
    "TIA": "celestia", "SEI": "sei-network", "PEPE": "pepe",
    "WIF": "dogwifcoin", "BONK": "bonk", "JUP": "jupiter-exchange-solana",
    "RNDR": "render-token", "FET": "fetch-ai", "TAO": "bittensor",
    "RUNE": "thorchain", "AAVE": "aave", "UNI": "uniswap",
}

KNOWN_TICKERS = {
    "BTC": ["btc", "bitcoin"],
    "ETH": ["eth", "ethereum"],
    "SOL": ["sol", "solana"],
    "BNB": ["bnb", "binance coin"],
    "XRP": ["xrp", "ripple"],
    "ADA": ["ada", "cardano"],
    "DOGE": ["doge", "dogecoin"],
    "AVAX": ["avax", "avalanche"],
    "DOT": ["dot", "polkadot"],
    "LINK": ["link", "chainlink"],
    "MATIC": ["matic", "polygon", "pol"],
    "TON": ["ton", "toncoin"],
    "ARB": ["arb", "arbitrum"],
    "OP": ["op", "optimism"],
    "SUI": ["sui"],
    "APT": ["apt", "aptos"],
    "NEAR": ["near"],
    "INJ": ["inj", "injective"],
    "TIA": ["tia", "celestia"],
    "SEI": ["sei"],
    "PEPE": ["pepe"],
    "WIF": ["wif", "dogwifhat"],
    "BONK": ["bonk"],
    "JUP": ["jup", "jupiter"],
    "RNDR": ["rndr", "render"],
    "FET": ["fet", "fetch"],
    "TAO": ["tao", "bittensor"],
    "RUNE": ["rune", "thorchain"],
    "AAVE": ["aave"],
    "UNI": ["uni", "uniswap"],
}

POSITIVE_WORDS = [
    "bullish", "moon", "pump", "rally", "breakout", "accumulate",
    "buy", "long", "upside", "gem", "undervalued", "adoption",
    "partnership", "upgrade", "launch", "surge", "soar", "gains",
]
NEGATIVE_WORDS = [
    "bearish", "dump", "crash", "sell", "short", "downside",
    "overvalued", "scam", "rug", "hack", "exploit", "ban",
    "regulation", "lawsuit", "delist", "plunge", "drop", "loss",
]

# ============ DATA SCRAPING ============
def fetch_telegram_posts():
    posts = []
    for channel in TELEGRAM_CHANNELS:
        try:
            tg_url = "https://" + "t.me/s/" + channel
            resp = requests.get(
                tg_url,
                timeout=10,
                headers={"User-Agent": "Mozilla/5.0"}
            )
            if resp.status_code != 200:
                continue
            blocks = re.findall(
                r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
                resp.text, re.DOTALL
            )
            for block in blocks:
                clean = re.sub(r'<[^>]+>', ' ', block)
                clean = re.sub(r'\s+', ' ', clean).strip()
                if clean:
                    posts.append({"source": f"telegram/{channel}", "text": clean})
            time.sleep(0.3)
        except Exception as e:
            print(f"Telegram {channel} error: {e}")
    return posts

def fetch_reddit_posts():
    posts = []
    if not REDDIT_CLIENT_ID or not REDDIT_CLIENT_SECRET:
        print("Reddit credentials not set, skipping Reddit.")
        return posts

    auth = requests.auth.HTTPBasicAuth(REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET)
    try:
        token_url = "https://" + "https://reddit.com"
        res = requests.post(
            token_url,
            auth=auth,
            data={"grant_type": "client_credentials"},
            headers={"User-Agent": REDDIT_USER_AGENT},
            timeout=15
        )
        token = res.json().get("access_token")
        if not token:
            return posts
        headers = {"User-Agent": REDDIT_USER_AGENT, "Authorization": f"bearer {token}"}
    except Exception:
        return posts

    for sub in REDDIT_SUBREDDITS:
        try:
            sub_url = "https://" + "https://reddit.com" + sub + "/hot?limit=25"
            resp = requests.get(
                sub_url,
                headers=headers, timeout=15
            )
            if resp.status_code != 200:
                continue
            for child in resp.json().get("data", {}).get("children", []):
                p = child.get("data", {})
                text = f"{p.get('title', '')} {p.get('selftext', '')[:500]}"
                if text.strip():
                    posts.append({"source": f"reddit/{sub}", "text": text})
            time.sleep(1)
        except Exception:
            pass
    return posts

def fetch_rss_posts():
    posts = []
    headlines = []
    for name, url in CRYPTO_RSS_FEEDS:
        try:
            r = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                continue
            items = re.findall(r'<item>.*?</item>', r.text, re.DOTALL)
            for item in items[:25]:
                title_m = re.search(r'<title><!\[CDATA\[(.*?)\]\]></title>', item, re.DOTALL)
                if not title_m:
                    title_m = re.search(r'<title>(.*?)</title>', item, re.DOTALL)
                if title_m:
                    clean_title = re.sub(r'<[^>]+>', ' ', title_m.group(1)).strip()
                    if clean_title:
                        posts.append({"source": f"rss/{name}", "text": clean_title})
                        headlines.append(clean_title)
        except Exception as e:
            print(f"RSS {name} error: {e}")
    return posts, headlines


# ============ SENTIMENT ANALYSIS ============
def extract_tickers(text):
    text_lower = text.lower()
    found = set()
    for ticker, aliases in KNOWN_TICKERS.items():
        for alias in aliases:
            if re.search(r'\b' + re.escape(alias) + r'\b', text_lower):
                found.add(ticker)
                break
    for t in re.findall(r'\$([A-Z]{2,10})\b', text):
        if t in KNOWN_TICKERS:
            found.add(t)
    return found

def score_sentiment(text):
    text_lower = text.lower()
    pos = sum(1 for w in POSITIVE_WORDS if w in text_lower)
    neg = sum(1 for w in NEGATIVE_WORDS if w in text_lower)
    total = pos + neg
    return 0.0 if total == 0 else (pos - neg) / total

def analyze_posts(posts):
    data = defaultdict(lambda: {"mentions": 0, "sentiment_sum": 0.0, "sources": set()})
    for post in posts:
        tickers = extract_tickers(post["text"])
        senti = score_sentiment(post["text"])
        for t in tickers:
            data[t]["mentions"] += 1
            data[t]["sentiment_sum"] += senti
            data[t]["sources"].add(post["source"])

    results = []
    for ticker, d in data.items():
        avg_s = d["sentiment_sum"] / d["mentions"] if d["mentions"] else 0
        score = d["mentions"] * (1 + avg_s)
        results.append({
            "ticker": ticker,
            "mentions": d["mentions"],
            "avg_sentiment": round(avg_s, 3),
            "score": round(score, 2),
            "source_count": len(d["sources"]),
        })
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:10]

# ============ COINGECKO DATA ============
def fetch_coingecko_coin_data(cg_id):
    try:
        r = requests.get(
            f"{COINGECKO_BASE}/coins/{cg_id}",
            params={
                "localization": "false",
                "tickers": "false",
                "market_data": "true",
                "community_data": "false",
                "developer_data": "false",
            },
            timeout=20
        )
        if r.status_code == 429:
            print(f"Coingecko 429 for {cg_id}, waiting 65s...")
            time.sleep(65)
            return fetch_coingecko_coin_data(cg_id)
        if r.status_code != 200:
            return None

        coin = r.json()
        platforms = coin.get("platforms", {})

        contract_addr = ""
        contract_chain = ""
        for chain, addr in platforms.items():
            if addr and isinstance(addr, str) and addr.strip():
                contract_addr = addr
                contract_chain = chain
                break

        time.sleep(5)
        r2 = requests.get(
            f"{COINGECKO_BASE}/coins/{cg_id}/market_chart",
            params={"vs_currency": "usd", "days": "365", "interval": "daily"},
            timeout=20
        )
        prices = []
        if r2.status_code == 200:
            prices = [p[1] for p in r2.json().get("prices", [])]
        elif r2.status_code == 429:
            time.sleep(65)
            r2 = requests.get(
                f"{COINGECKO_BASE}/coins/{cg_id}/market_chart",
                params={"vs_currency": "usd", "days": "365", "interval": "daily"},
                timeout=20
            )
            if r2.status_code == 200:
                prices = [p[1] for p in r2.json().get("prices", [])]

        price_stats = {}
        if prices:
            price_stats = {
                "min_365d": round(min(prices), 6),
                "max_365d": round(max(prices), 6),
                "avg_365d": round(sum(prices) / len(prices), 6),
            }

        return {
            "cg_id": cg_id,
            "name": coin.get("name", ""),
            "symbol": coin.get("symbol", "").upper(),
            "current_price": coin.get("market_data", {}).get("current_price", {}).get("usd"),
            "contract_address": contract_addr,
            "contract_chain": contract_chain,
            "price_stats": price_stats,
        }
    except Exception as e:
        print(f"Coingecko {cg_id} error: {e}")
        return None

def filter_headlines(all_headlines, ticker, limit=1):
    matches = []
    aliases = KNOWN_TICKERS.get(ticker, [ticker.lower()])
    for title in all_headlines:
        t_low = title.lower()
        if any(re.search(r'\b' + re.escape(a) + r'\b', t_low) for a in aliases):
            matches.append(title)
        if len(matches) >= limit:
            break
    return matches

# ============ MESSAGE BUILDER ============
def build_message(top_coins, market_cache, all_headlines):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"Consensus Signal v3.5 | {now}",
        "=" * 42,
    ]

    for i, coin in enumerate(top_coins, 1):
        ticker = coin["ticker"]
        md = market_cache.get(ticker)
        senti_emoji = "🟢" if coin["avg_sentiment"] > 0.2 else ("🔴" if coin["avg_sentiment"] < -0.2 else "🟡")
        lines.append(f"{i}. {ticker} | Mentions: {coin['mentions']} | Senti: {coin['avg_sentiment']:+.2f} {senti_emoji}")

        if md:
            cur = md["current_price"]
            fmt = f"${cur:,.6f}" if (cur and cur < 1) else (f"${cur:,.2f}" if cur else "N/A")
            lines.append(f"   Price: {fmt} ({md['name']})")

            if md["contract_address"]:
                addr_short = md["contract_address"][:18] + "..."
                lines.append(f"   Contract: {addr_short} ({md['contract_chain']})")

            stats = md.get("price_stats", {})
            if stats:
                lines.append(
                    f"   365d: ${stats['min_365d']:,.4f} – ${stats['max_365d']:,.4f} (Avg ${stats['avg_365d']:,.4f})"
                )

            headlines = filter_headlines(all_headlines, ticker, limit=1)
            for h in headlines:
                lines.append(f"   News: {h[:80]}")

        lines.append("")

    lines.append("⚠️ Sentiment heat != financial advice.")
    return "\n".join(lines)

# ============ NTFY PUSH ============
def send_ntfy(message):
    encoded = message.encode("utf-8")[:3900]
    url = "https://" + "ntfy.sh/" + NTFY_TOPIC
    resp = requests.post(
        url,
        data=encoded,
        headers={
            "Title": "Crypto Daily Consensus Signal",
            "Priority": "default",
            "Tags": "chart_with_upwards_trend",
        },
        timeout=15,
    )
    print(f"ntfy status: {resp.status_code}")
    return resp.status_code == 200

# ============ MAIN ============
def main():
    print("Fetching Telegram posts...")
    tg = fetch_telegram_posts()
    print(f"  Got {len(tg)} Telegram posts")

    print("Fetching Reddit posts...")
    rd = fetch_reddit_posts()
    print(f"  Got {len(rd)} Reddit posts")

    print("Fetching Crypto RSS feeds...")
    rss_posts, all_headlines = fetch_rss_posts()
    print(f"  Got {len(rss_posts)} RSS headlines")

    all_posts = tg + rd + rss_posts
    if not all_posts:
        print("No data collected, exiting")
        return

    top_coins = analyze_posts(all_posts)
    if not top_coins:
        print("No tickers found, exiting")
        return

    print("\nFetching Coingecko market data...")
    market_cache = {}
    for coin in top_coins:
        ticker = coin["ticker"]
        cg_id = TICKER_TO_CG_ID.get(ticker)
        if not cg_id:
            continue
        md = fetch_coingecko_coin_data(cg_id)
        if md:
            market_cache[ticker] = md
        time.sleep(5)

    message = build_message(top_coins, market_cache, all_headlines)
    print("\n" + message)
    send_ntfy(message)

if __name__ == "__main__":
    main()
