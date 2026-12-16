"""
crypto_consensus_signal.py
Daily Crypto Cycle & 7-Day Rolling Consensus Intelligence v4.1
"""

import os
import re
import json
import math
import time
from datetime import datetime, timezone, timedelta
from collections import defaultdict
import requests

# ============ CONFIG ============
NTFY_TOPIC = (os.environ.get("NTFY_TOPIC") or "gordo-consensus-signal-8845").strip()
REDDIT_CLIENT_ID = os.environ.get("REDDIT_CLIENT_ID", "")
REDDIT_CLIENT_SECRET = os.environ.get("REDDIT_CLIENT_SECRET", "")
REDDIT_USER_AGENT = "crypto-signal-bot/4.1"
HISTORY_FILE = "consensus_history.json"
ROLLING_DAYS = 7

COINGECKO_BASE = "https://" + "https://coingecko.com" + "/api/v3"
TG_BASE = "https://" + "t.me" + "/s/"
REDDIT_TOKEN_URL = "https://" + "https://reddit.com" + "/api/v1/access_token"
REDDIT_API_BASE = "https://" + "https://reddit.com" + "/r/"
NTFY_BASE = "https://" + "ntfy.sh" + "/"



TELEGRAM_CHANNELS = [
    "cointelegraph", "whale_alert_io", "cryptocom", "binance",
    "ethereum", "bitcoin", "solana", "altcoinbuzz",
]

REDDIT_SUBREDDITS = [
    "CryptoCurrency", "Bitcoin", "ethereum", "solana", "altcoin",
    "CryptoMarkets", "defi", "NFTs",
]

CRYPTO_RSS_FEEDS = [
    ("coindesk", "https://" + "www.coindesk.com" + "/arc/outboundfeeds/rss/"),
    ("cointelegraph", "https://" + "cointelegraph.com" + "/rss"),
    ("decrypt", "https://" + "decrypt.co" + "/feed"),
    ("cryptoslate", "https://" + "cryptoslate.com" + "/feed/"),
    ("bitcoinist", "https://" + "bitcoinist.com" + "/feed/"),
    ("newsbtc", "https://" + "www.newsbtc.com" + "/feed/"),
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


# ============ 7-DAY ROLLING HISTORY ============
def load_history():
    if not os.path.exists(HISTORY_FILE):
        return {}
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"History load warning: {e}")
        return {}


def save_history(history):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=2, sort_keys=True)
    except Exception as e:
        print(f"History save warning: {e}")


def update_rolling_history(today_results):
    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")
    cutoff_date = (now_utc - timedelta(days=ROLLING_DAYS - 1)).strftime("%Y-%m-%d")

    history = load_history()
    # Keep only entries within the 7-day rolling window
    pruned = {d: v for d, v in history.items() if d >= cutoff_date}

    today_snapshot = {}
    for item in today_results:
        today_snapshot[item["ticker"]] = {
            "mentions": item["mentions"],
            "avg_sentiment": item["avg_sentiment"],
            "score": item["score"],
            "source_count": item["source_count"],
        }

    pruned[today_str] = today_snapshot
    save_history(pruned)
    return pruned, today_str


# ============ DATA SCRAPING ============
def fetch_telegram_posts():
    posts = []
    for channel in TELEGRAM_CHANNELS:
        try:
            resp = requests.get(
                TG_BASE + channel,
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
        res = requests.post(
            REDDIT_TOKEN_URL,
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
            resp = requests.get(
                f"{REDDIT_API_BASE}{sub}/hot?limit=25",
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
# ============ SENTIMENT & 7-DAY CONSENSUS ============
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


def analyze_today_posts(posts):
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
        avg_s = d["sentiment_sum"] / d["mentions"] if d["mentions"] else 0.0
        breadth_mult = 1 + (0.08 * min(len(d["sources"]), 6))
        score = d["mentions"] * (1 + avg_s) * breadth_mult
        results.append({
            "ticker": ticker,
            "mentions": d["mentions"],
            "avg_sentiment": round(avg_s, 3),
            "score": round(score, 2),
            "source_count": len(d["sources"]),
        })
    results.sort(key=lambda x: x["score"], reverse=True)
    return results


def build_7d_consensus(history, today_str):
    """
    Aggregates all coins mentioned across the past 7 days (including today)
    and computes persistence, velocity delta, and 7d weighted sentiment.
    """
    agg = defaultdict(lambda: {
        "mentions_7d": 0,
        "days_active": 0,
        "weighted_senti_sum": 0.0,
        "today_mentions": 0,
        "today_sentiment": 0.0,
        "today_sources": 0,
        "prior_days_mentions": 0,
        "prior_days_count": 0,
    })

    for day_key, snapshot in sorted(history.items()):
        for ticker, info in snapshot.items():
            m = info.get("mentions", 0)
            s = info.get("avg_sentiment", 0.0)
            agg[ticker]["mentions_7d"] += m
            agg[ticker]["days_active"] += 1
            agg[ticker]["weighted_senti_sum"] += (s * m)

            if day_key == today_str:
                agg[ticker]["today_mentions"] = m
                agg[ticker]["today_sentiment"] = s
                agg[ticker]["today_sources"] = info.get("source_count", 0)
            else:
                agg[ticker]["prior_days_mentions"] += m
                agg[ticker]["prior_days_count"] += 1

    ranked = []
    for ticker, d in agg.items():
        m7 = d["mentions_7d"]
        senti_7d = (d["weighted_senti_sum"] / m7) if m7 > 0 else 0.0
        prior_avg = (
            d["prior_days_mentions"] / d["prior_days_count"]
            if d["prior_days_count"] > 0 else 0.0
        )
        today_m = d["today_mentions"]

        if d["prior_days_count"] == 0 and today_m > 0:
            velocity_tag = "NEW SPIKE TODAY"
        elif prior_avg > 0 and today_m >= prior_avg * 1.35:
            velocity_tag = "SURGING VS 7D AVG"
        elif d["days_active"] >= 4:
            velocity_tag = "SUSTAINED 7D LEADER"
        elif today_m == 0:
            velocity_tag = "QUIET TODAY (7D CARRY)"
        else:
            velocity_tag = "STEADY 7D FLOW"

        # Composite 7d + today priority score
        persistence_bonus = 1.0 + (0.12 * d["days_active"])
        composite_score = (m7 + today_m * 1.5) * (1.0 + senti_7d) * persistence_bonus

        ranked.append({
            "ticker": ticker,
            "mentions": today_m,
            "avg_sentiment": round(d["today_sentiment"], 3),
            "source_count": d["today_sources"],
            "mentions_7d": m7,
            "days_active": d["days_active"],
            "senti_7d": round(senti_7d, 3),
            "velocity_tag": velocity_tag,
            "composite_score": round(composite_score, 2),
        })

    ranked.sort(key=lambda x: x["composite_score"], reverse=True)
    return ranked


# ============ HISTORICAL & CYCLE ANALYTICS ============
def compute_cycle_metrics(prices, current_price):
    if not prices or len(prices) < 30 or not current_price:
        return {}

    min_365 = min(prices)
    max_365 = max(prices)
    avg_365 = sum(prices) / len(prices)
    span = max_365 - min_365
    range_pos = ((current_price - min_365) / span * 100.0) if span > 0 else 50.0
    dd_from_high = ((current_price - max_365) / max_365 * 100.0) if max_365 > 0 else 0.0

    sma_30 = sum(prices[-30:]) / 30.0
    sma_90 = sum(prices[-90:]) / min(len(prices), 90)
    sma_200 = sum(prices[-200:]) / min(len(prices), 200)

    ret_7d = ((current_price - prices[-7]) / prices[-7] * 100.0) if len(prices) >= 7 and prices[-7] > 0 else 0.0
    ret_30d = ((current_price - prices[-30]) / prices[-30] * 100.0) if prices[-30] > 0 else 0.0

    recent = prices[-60:]
    log_rets = []
    for idx in range(1, len(recent)):
        if recent[idx - 1] > 0 and recent[idx] > 0:
            log_rets.append(math.log(recent[idx] / recent[idx - 1]))
    if len(log_rets) > 2:
        mean_r = sum(log_rets) / len(log_rets)
        var_r = sum((r - mean_r) ** 2 for r in log_rets) / (len(log_rets) - 1)
        ann_vol = math.sqrt(var_r) * math.sqrt(365) * 100.0
    else:
        ann_vol = 0.0

    return {
        "min_365d": round(min_365, 6),
        "max_365d": round(max_365, 6),
        "avg_365d": round(avg_365, 6),
        "range_pos": round(range_pos, 1),
        "dd_from_high": round(dd_from_high, 1),
        "sma_30": round(sma_30, 6),
        "sma_90": round(sma_90, 6),
        "sma_200": round(sma_200, 6),
        "ret_7d": round(ret_7d, 1),
        "ret_30d": round(ret_30d, 1),
        "ann_vol": round(ann_vol, 1),
    }


def evaluate_investment_thesis(coin, md):
    if not md or not md.get("price_stats"):
        return {
            "rating": "INSUFFICIENT DATA",
            "horizon": "Unclassified",
            "thesis": "Missing historical price series; inspect chart manually.",
            "risk_note": "Unverified trend structure.",
        }

    s = md["price_stats"]
    cur = md["current_price"] or 0
    senti_7d = coin["senti_7d"]
    m7 = coin["mentions_7d"]
    days_active = coin["days_active"]
    vol_mcap = md.get("vol_mcap_ratio", 0)

    above_30 = cur > s["sma_30"]
    above_90 = cur > s["sma_90"]
    above_200 = cur > s["sma_200"]
    golden_align = s["sma_30"] > s["sma_90"] > s["sma_200"]
    range_pos = s["range_pos"]
    ret_7d = s["ret_7d"]
    ann_vol = s["ann_vol"]

    if range_pos >= 85 and senti_7d > 0.25 and ret_7d > 20:
        rating = "CROWDED / LATE-STAGE MOMENTUM"
        horizon = "Short-Term Scalp Only (Tight Stop)"
        thesis = (
            f"At {range_pos}% of 52w range (+{ret_7d:.1f}% 7d) with heavy 7d buzz "
            f"({m7} hits over {days_active}/7d). High FOMO pullback risk."
        )
    elif golden_align and above_30 and senti_7d >= 0.05:
        rating = "STRONG CONFLUENCE (UPTREND + 7D BUZZ)"
        horizon = "Short-Term Swing & Long-Term Core"
        thesis = (
            f"Price holds above 30d/90d/200d SMAs in bullish alignment ({range_pos}% of 52w band) "
            f"backed by {days_active}/7d sustained consensus ({senti_7d:+.2f})."
        )
    elif range_pos <= 35 and senti_7d >= 0.0 and m7 >= 3:
        rating = "VALUE ACCUMULATION ZONE"
        horizon = "Long-Term Dollar-Cost Average (DCA)"
        thesis = (
            f"Discounted at {range_pos}% of 52w range ({s['dd_from_high']:.1f}% below 1y peak) "
            f"while 7d attention builds ({m7} mentions across {days_active}/7d)."
        )
    elif not above_200 and senti_7d > 0.20:
        rating = "BEAR-RALLY DIVERGENCE"
        horizon = "Short-Term Tactical Bounce Only"
        thesis = (
            f"7d sentiment is bullish ({senti_7d:+.2f}), but price sits under its 200d SMA "
            f"(${s['sma_200']:,.4f}). Reclaim of 200d SMA needed for long-term entry."
        )
    elif not above_90 and senti_7d < 0:
        rating = "STRUCTURAL DOWNTREND"
        horizon = "Avoid / Wait for Base Formation"
        thesis = (
            f"Negative 7d sentiment ({senti_7d:+.2f}) aligns with breakdown below 90d & 200d SMAs "
            f"({s['ret_30d']:+.1f}% 30d)."
        )
    else:
        rating = "NEUTRAL / CONSOLIDATION"
        horizon = "Watchlist (Await 30d SMA Break)"
        thesis = (
            f"Mixed regime: {range_pos}% of 52w band, {s['ret_30d']:+.1f}% 30d return, "
            f"7d sentiment {senti_7d:+.2f}. Watch 30d SMA (${s['sma_30']:,.4f}) for trigger."
        )

    risk_flags = []
    if ann_vol > 95:
        risk_flags.append(f"High vol ({ann_vol:.0f}% ann.)")
    if 0 < vol_mcap < 1.5:
        risk_flags.append(f"Thin turnover ({vol_mcap:.2f}% MCap)")
    if not risk_flags:
        risk_flags.append(f"Vol {ann_vol:.0f}% ann. | 24h Turnover {vol_mcap:.1f}%")

    return {
        "rating": rating,
        "horizon": horizon,
        "thesis": thesis,
        "risk_note": " | ".join(risk_flags),
    }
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
        mdata = coin.get("market_data", {})
        platforms = coin.get("platforms", {})

        contract_addr = ""
        contract_chain = ""
        for chain, addr in platforms.items():
            if addr and isinstance(addr, str) and addr.strip():
                contract_addr = addr
                contract_chain = chain
                break

        cur_price = mdata.get("current_price", {}).get("usd")
        mcap = mdata.get("market_cap", {}).get("usd") or 0
        vol_24h = mdata.get("total_volume", {}).get("usd") or 0
        chg_24h = mdata.get("price_change_percentage_24h") or 0.0
        vol_mcap_ratio = (vol_24h / mcap * 100.0) if mcap > 0 else 0.0

        time.sleep(6)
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

        price_stats = compute_cycle_metrics(prices, cur_price)

        return {
            "cg_id": cg_id,
            "name": coin.get("name", ""),
            "symbol": coin.get("symbol", "").upper(),
            "current_price": cur_price,
            "chg_24h": round(chg_24h, 2),
            "mcap": mcap,
            "vol_24h": vol_24h,
            "vol_mcap_ratio": round(vol_mcap_ratio, 2),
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


def fmt_usd(val):
    if val is None:
        return "N/A"
    if val < 0.01:
        return f"${val:,.6f}"
    if val < 1:
        return f"${val:,.4f}"
    return f"${val:,.2f}"


# ============ MESSAGE BUILDER ============
def build_message(ranked_7d, market_cache, all_headlines, active_days_stored):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"7D CONSENSUS & CYCLE BRIEF v4.1 | {now}",
        "=" * 46,
        f"PAST 7 DAYS ROLLUP ({active_days_stored}/7d window logged):",
    ]

    # Compact summary of all coins mentioned across the past 7 days (up to top 12)
    rollup_items = [
        f"{c['ticker']}({c['mentions_7d']}h/{c['days_active']}d,{c['senti_7d']:+.2f})"
        for c in ranked_7d[:12]
    ]
    lines.append(" " + " | ".join(rollup_items))
    lines.append("=" * 46)

    for i, coin in enumerate(ranked_7d[:4], 1):
        ticker = coin["ticker"]
        md = market_cache.get(ticker)
        verdict = evaluate_investment_thesis(coin, md)
        senti_emoji = "🟢" if coin["senti_7d"] > 0.2 else ("🔴" if coin["senti_7d"] < -0.2 else "🟡")

        lines.append(f"{i}. {ticker} | {verdict['rating']} {senti_emoji}")
        lines.append(f"   Horizon: {verdict['horizon']}")
        lines.append(
            f"   7D Flow: {coin['mentions_7d']} hits ({coin['days_active']}/7d) | "
            f"7D Senti: {coin['senti_7d']:+.2f} | {coin['velocity_tag']}"
        )
        lines.append(
            f"   Today: {coin['mentions']} hits ({coin['source_count']} feeds) | "
            f"Today Senti: {coin['avg_sentiment']:+.2f}"
        )

        if md:
            lines.append(
                f"   Price: {fmt_usd(md['current_price'])} ({md['chg_24h']:+.1f}% 24h) | "
                f"MCap: ${md['mcap']/1e9:,.2f}B"
            )
            stats = md.get("price_stats", {})
            if stats:
                lines.append(
                    f"   Trend: 7d {stats['ret_7d']:+.1f}% | 30d {stats['ret_30d']:+.1f}% | "
                    f"52w Pos: {stats['range_pos']:.0f}% ({stats['dd_from_high']:.0f}% vs Peak)"
                )
                lines.append(
                    f"   SMAs: 30d {fmt_usd(stats['sma_30'])} | 90d {fmt_usd(stats['sma_90'])} | "
                    f"200d {fmt_usd(stats['sma_200'])}"
                )
                lines.append(
                    f"   52w Band: {fmt_usd(stats['min_365d'])} - {fmt_usd(stats['max_365d'])}"
                )

            lines.append(f"   Thesis: {verdict['thesis']}")
            lines.append(f"   Risk: {verdict['risk_note']}")

            if md["contract_address"]:
                addr_short = md["contract_address"][:16] + "..."
                lines.append(f"   Contract ({md['contract_chain']}): {addr_short}")

            headlines = filter_headlines(all_headlines, ticker, limit=1)
            for h in headlines:
                lines.append(f"   Catalyst: {h[:80]}")

        lines.append("-" * 46)

    lines.append("Note: Automated research only, not financial advice.")
    return "\n".join(lines)


# ============ NTFY PUSH ============
def send_ntfy(message):
    encoded = message.encode("utf-8")[:3950]
    url = NTFY_BASE + NTFY_TOPIC
    resp = requests.post(
        url,
        data=encoded,
        headers={
            "Title": "Crypto 7D Consensus & Cycle Brief v4.1",
            "Priority": "default",
            "Tags": "chart_with_upwards_trend,brain",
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
    today_results = analyze_today_posts(all_posts) if all_posts else []

    history, today_str = update_rolling_history(today_results)
    ranked_7d = build_7d_consensus(history, today_str)
    if not ranked_7d:
        print("No tickers found in 7-day window, exiting")
        return

    print("\nFetching Coingecko market & 365d historical data...")
    market_cache = {}
    for coin in ranked_7d[:4]:
        ticker = coin["ticker"]
        cg_id = TICKER_TO_CG_ID.get(ticker)
        if not cg_id:
            continue
        md = fetch_coingecko_coin_data(cg_id)
        if md:
            market_cache[ticker] = md
        time.sleep(6)

    message = build_message(ranked_7d, market_cache, all_headlines, len(history))
    print("\n" + message)
    send_ntfy(message)


if __name__ == "__main__":
    main()
