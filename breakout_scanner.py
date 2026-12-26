import json
import os
import time
from datetime import datetime, timezone
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ==========================================
# CONFIGURATION & HARD GATES
# ==========================================
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
STATE_FILE = "breakout_state_v2.json"

NTFY_BASE = "".join(["https://", "ntfy", ".sh"])
DEX_API = "".join(["https://", "api.", "dexscreener", ".com"])
GECKO_API = "".join(["https://", "api.", "geckoterminal", ".com"])
GP_API = "".join(["https://", "api.", "gopluslabs", ".io"])
RUG_API = "".join(["https://", "api.", "rugcheck", ".xyz/v1/tokens"])
DEFILLAMA_API = "".join(["https://", "api.", "llama", ".fi"])

SUPPORTED_CHAINS = {
    "solana":    {"goplus": "solana", "gecko": "solana"},
    "ethereum":  {"goplus": "1",      "gecko": "eth"},
    "bsc":       {"goplus": "56",     "gecko": "bsc"},
    "base":      {"goplus": "8453",   "gecko": "base"},
    "polygon":   {"goplus": "137",    "gecko": "polygon_pos"},
    "arbitrum":  {"goplus": "42161",  "gecko": "arbitrum"},
    "avalanche": {"goplus": "43114",  "gecko": "avax"},
}

BURN_ADDRESSES = {
    "",
    "0x0000000000000000000000000000000000000000",
    "0x000000000000000000000000000000000000dead",
    "0x0000000000000000000000000000000000000001",
}

# --- Hard quality / safety gates ---
MIN_AGE_HOURS = 168                  # 7 days for breakout system
MIN_LIQUIDITY_USD = 75_000
MIN_LIQUIDITY_CANCEL_USD = 50_000
MIN_VOLUME_24H_USD = 100_000
MIN_FDV_USD = 250_000
MAX_FDV_USD = 50_000_000             # avoid mega caps where 4H breakout is noise
MIN_LIQ_TO_FDV_RATIO = 0.12
MIN_VOL_LIQ_RATIO = 0.5
MAX_VOL_LIQ_RATIO = 8.0
MAX_TOP10_HOLDER_PCT = 18.0
MAX_SINGLE_WALLET_PCT = 5.0
MIN_LP_LOCKED_PCT = 90.0
MIN_LP_LOCK_MONTHS = 6
MAX_BUY_SELL_TAX_PCT = 5.0
MAX_SIMULATED_SLIPPAGE_PCT = 6.0     # for $1,000 reference trade
REFERENCE_TRADE_USD = 1_000
MIN_SURVIVAL_ATH_RATIO = 0.55
VOLUME_EXPANSION_MULTIPLIER = 1.8    # vs 7d daily avg
CONFIRM_VOLUME_MULTIPLIER = 1.2      # confirmation candle vs breakout candle
MIN_LIQUIDITY_STABILITY_RATIO = 0.90
COOLDOWN_HOURS = 48
BREAKOUT_MAX_DISTANCE_FROM_ATH = 0.25  # breakout close must be within 25% of 100-candle high
STRONG_CLOSE_PCT_OF_RANGE = 0.70     # close must be in top 30% of candle range

# --- Confirmation window ---
CONFIRMATION_MAX_HOURS = 12          # allow next 1-3 closed 4H candles
CONFIRM_RSI_MIN = 55.0
CONFIRM_RSI_STRONG = 60.0
CONFIRM_EMA_FAST = 20
CONFIRM_EMA_SLOW = 50
CONFIRM_MIN_HIGHER_LOWS = 2

# --- Value foundation ---
REQUIRE_VALUE_FOUNDATION = True
ALLOW_MEME_MODE = False              # set True to bypass DeFiLlama check (still keeps all safety gates)

# ==========================================
# RESILIENT HTTP SESSION & HELPERS
# ==========================================
def build_session():
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.8,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.headers.update({"User-Agent": "BreakoutScanner/3.0"})
    return session

HTTP = build_session()
_DEFILLAMA_CACHE = None

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)

def get_audit_url(chain, token_address):
    if chain == "solana":
        return "".join(["https://", "rugcheck", ".xyz/tokens/", token_address])
    gp_chain = SUPPORTED_CHAINS.get(chain, {}).get("goplus", "1")
    return "".join(["https://", "gopluslabs", ".io/token-security/", gp_chain, "/", token_address])

def send_ntfy_alert(title, message, dex_url, audit_url, priority="high", tags="chart_with_upwards_trend,rotating_light"):
    safe_title = (
        title.replace("\u2014", "-")
        .replace("\u2013", "-")
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip()
    )
    actions = f"view, DEX Screener, {dex_url}; view, Security Audit, {audit_url}"
    try:
        HTTP.post(
            f"{NTFY_BASE}/{NTFY_TOPIC}",
            data=message.encode("utf-8"),
            headers={
                "Title": safe_title,
                "Priority": priority,
                "Tags": tags,
                "Click": dex_url,
                "Actions": actions,
            },
            timeout=15,
        )
        print(f"[ALERT SENT] {safe_title}")
    except Exception as e:
        print(f"[ERROR] Failed to send ntfy alert: {e}")

# ==========================================
# TECHNICAL INDICATORS
# ==========================================
def calculate_rsi(closes, period=14):
    if len(closes) < period + 1:
        return []
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(abs(min(diff, 0.0)))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    rsi_values = []
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            rsi_values.append(100.0)
        else:
            rs = avg_gain / avg_loss
            rsi_values.append(100.0 - (100.0 / (1.0 + rs)))
    return rsi_values

def calculate_obv(closes, volumes):
    obv = [0.0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            obv.append(obv[-1] + volumes[i])
        elif closes[i] < closes[i - 1]:
            obv.append(obv[-1] - volumes[i])
        else:
            obv.append(obv[-1])
    return obv

def calculate_ema(values, period):
    if len(values) < period:
        return []
    k = 2.0 / (period + 1)
    ema = [sum(values[:period]) / period]
    for v in values[period:]:
        ema.append(v * k + ema[-1] * (1 - k))
    return ema

def count_higher_lows(closes, lookback=6):
    if len(closes) < lookback + 1:
        return 0
    segment = closes[-lookback:]
    count = 0
    for i in range(1, len(segment)):
        if segment[i] > segment[i - 1]:
            count += 1
    return count


# ==========================================
# DATA FETCHERS
# ==========================================
def get_candidate_tokens():
    candidates = {}
    dex_paths = [
        "/token-boosts/top/v1",
        "/token-boosts/latest/v1",
        "/token-profiles/latest/v1",
    ]
    for path in dex_paths:
        try:
            resp = HTTP.get(f"{DEX_API}{path}", timeout=12)
            if resp.status_code == 200 and isinstance(resp.json(), list):
                for item in resp.json():
                    chain = (item.get("chainId") or "").lower()
                    addr = item.get("tokenAddress")
                    if chain in SUPPORTED_CHAINS and addr:
                        candidates[f"{chain}:{addr}"] = (chain, addr)
        except Exception:
            continue

    for chain, cfg in SUPPORTED_CHAINS.items():
        gecko_net = cfg["gecko"]
        url = f"{GECKO_API}/api/v2/networks/{gecko_net}/trending_pools"
        try:
            resp = HTTP.get(url, timeout=12)
            if resp.status_code == 200:
                for pool in resp.json().get("data", []):
                    rel = pool.get("relationships", {})
                    base_id = rel.get("base_token", {}).get("data", {}).get("id", "")
                    if "_" in base_id:
                        addr = base_id.split("_", 1)[1]
                        if addr:
                            candidates[f"{chain}:{addr}"] = (chain, addr)
            time.sleep(0.25)
        except Exception:
            continue
    return list(candidates.values())


def get_pair_data(chain, token_address):
    url = f"{DEX_API}/latest/dex/tokens/{token_address}"
    try:
        resp = HTTP.get(url, timeout=12)
        if resp.status_code != 200:
            return None
        pairs = resp.json().get("pairs") or []
        valid = [p for p in pairs if (p.get("chainId") or "").lower() == chain]
        if not valid:
            return None
        preferred_quotes = {"usdc", "usdt", "usd coin", "tether", "sol", "weth", "eth", "wbnb"}
        def score(p):
            q = ((p.get("quoteToken") or {}).get("symbol") or "").lower()
            liq = float((p.get("liquidity") or {}).get("usd", 0))
            return (1 if q in preferred_quotes else 0, liq)
        valid.sort(key=score, reverse=True)
        return valid[0]
    except Exception:
        return None


def get_4h_ohlcv(gecko_network, pair_address):
    url = f"{GECKO_API}/api/v2/networks/{gecko_network}/pools/{pair_address}/ohlcv/hour"
    try:
        resp = HTTP.get(url, params={"aggregate": 4, "limit": 120}, timeout=15)
        if resp.status_code != 200:
            return None
        ohlcv_list = (
            resp.json()
            .get("data", {})
            .get("attributes", {})
            .get("ohlcv_list", [])
        )
        if not ohlcv_list or len(ohlcv_list) < 55:
            return None
        ohlcv_list.reverse()
        return ohlcv_list
    except Exception:
        return None


# ==========================================
# VALUE FOUNDATION (CACHED ONCE PER RUN)
# ==========================================
def get_defillama_protocols():
    global _DEFILLAMA_CACHE
    if _DEFILLAMA_CACHE is not None:
        return _DEFILLAMA_CACHE
    try:
        r = HTTP.get(f"{DEFILLAMA_API}/protocols", timeout=20)
        if r.status_code == 200 and isinstance(r.json(), list):
            _DEFILLAMA_CACHE = r.json()
            return _DEFILLAMA_CACHE
    except Exception as e:
        print(f"[WARN] DeFiLlama fetch failed: {e}")
    _DEFILLAMA_CACHE = []
    return _DEFILLAMA_CACHE


def has_value_foundation(symbol):
    notes = []
    protocols = get_defillama_protocols()
    sym = (symbol or "").strip().lower()
    if sym and len(sym) >= 2:
        for p in protocols:
            p_sym = (p.get("symbol") or "").strip().lower()
            p_slug = (p.get("slug") or "").strip().lower()
            if sym == p_sym or (len(sym) >= 3 and sym == p_slug):
                tvl = p.get("tvl") or 0
                rev = p.get("revenue")
                if isinstance(rev, dict):
                    rev = rev.get("24h")
                if (tvl and float(tvl) > 0) or (rev and float(rev) > 0):
                    notes.append(f"DeFiLlama: {p.get('name')} TVL=${float(tvl):,.0f}")
                    return True, notes
                notes.append(f"DeFiLlama match {p.get('name')} but no TVL/revenue")
    notes.append("No DeFiLlama revenue/TVL match")
    if ALLOW_MEME_MODE:
        notes.append("MEME MODE: value gate waived")
        return True, notes
    return False, notes
# ==========================================
# SECURITY (RugCheck for Solana, GoPlus for EVM)
# ==========================================
def check_security_and_holders(chain, token_address, liq_usd):
    try:
        if chain == "solana":
            resp = HTTP.get(f"{RUG_API}/{token_address}/report", timeout=15)
            if resp.status_code != 200:
                return False, f"DATA_UNAVAILABLE (RugCheck HTTP {resp.status_code})"
            res = resp.json()
            if not res or "error" in res:
                return False, "DATA_UNAVAILABLE (RugCheck)"
            if res.get("mintAuthority") is not None or res.get("freezeAuthority") is not None:
                return False, "Active mint or freeze authority"
            for r in (res.get("risks") or []):
                r_name = (r.get("name") or "").lower()
                if (r.get("level") or "").lower() in ("danger", "error") and any(
                    k in r_name for k in ("bundle", "insider", "copycat", "honeypot", "rug", "mutable")
                ):
                    return False, f"RugCheck risk: {r.get('name')}"

            holders = [
                h for h in (res.get("topHolders") or [])
                if not h.get("insider") and "burn" not in (h.get("owner") or "").lower()
            ]
            if not holders:
                return False, "No holder data"
            top10 = sum(float(h.get("pct", 0)) for h in holders[:10])
            max_single = max(float(h.get("pct", 0)) for h in holders[:10])
            if top10 >= MAX_TOP10_HOLDER_PCT:
                return False, f"Top-10 {top10:.1f}% >= {MAX_TOP10_HOLDER_PCT}%"
            if max_single >= MAX_SINGLE_WALLET_PCT:
                return False, f"Single wallet {max_single:.1f}% >= {MAX_SINGLE_WALLET_PCT}%"

            markets = res.get("markets") or []
            lp_locked = max((float((m.get("lp") or {}).get("lpLockedPct", 0)) for m in markets), default=0)
            if lp_locked < MIN_LP_LOCKED_PCT:
                return False, f"LP locked {lp_locked:.1f}% < {MIN_LP_LOCKED_PCT}%"

            slippage = (REFERENCE_TRADE_USD / max(liq_usd, 1)) * 100
            if slippage >= MAX_SIMULATED_SLIPPAGE_PCT:
                return False, f"Simulated slippage {slippage:.1f}% too high"

            return True, (
                f"RugCheck clean | Top10: {top10:.1f}% | Max wallet: {max_single:.1f}% | "
                f"LP locked: {lp_locked:.0f}% | Est. slippage(${REFERENCE_TRADE_USD}): {slippage:.1f}%"
            )

        goplus_chain = SUPPORTED_CHAINS[chain]["goplus"]
        url = f"{GP_API}/api/v1/token_security/{goplus_chain}?contract_addresses={token_address}"
        resp = HTTP.get(url, timeout=15)
        if resp.status_code != 200:
            return False, f"DATA_UNAVAILABLE (GoPlus HTTP {resp.status_code})"
        data = (resp.json().get("result") or {}).get(token_address.lower(), {})
        if not data:
            return False, "DATA_UNAVAILABLE (GoPlus)"

        critical = ["is_honeypot", "cannot_sell_all", "is_mintable", "transfer_pausable", "is_blacklisted"]
        for k in critical:
            v = data.get(k)
            if v in (None, "", "unknown", "Unknown"):
                return False, f"Unknown critical field: {k}"
            if str(v) == "1":
                return False, f"Critical flag active: {k}"

        if str(data.get("is_open_source", "0")) != "1":
            return False, "Contract not verified"
        if str(data.get("is_proxy", "0")) == "1":
            owner = (data.get("owner_address") or "").lower()
            if owner not in BURN_ADDRESSES:
                return False, "Unrenounced proxy"
        if str(data.get("trading_cooldown", "0")) == "1":
            return False, "Trading cooldown active"
        if str(data.get("can_take_back_ownership", "0")) == "1":
            return False, "Ownership reclaimable"

        sell_tax_pct = float(data.get("sell_tax") or 0) * 100
        buy_tax_pct = float(data.get("buy_tax") or 0) * 100
        if sell_tax_pct > MAX_BUY_SELL_TAX_PCT or buy_tax_pct > MAX_BUY_SELL_TAX_PCT:
            return False, f"High tax {buy_tax_pct:.1f}%/{sell_tax_pct:.1f}%"

        holders = [
            h for h in (data.get("holders") or [])
            if str(h.get("is_contract")) != "1"
            and str(h.get("is_locked")) != "1"
            and (h.get("address") or "").lower() not in BURN_ADDRESSES
        ]
        if not holders:
            return False, "No holder data"
        top10 = sum(float(h.get("percent", 0)) * 100 for h in holders[:10])
        max_single = max(float(h.get("percent", 0)) * 100 for h in holders[:10])
        if top10 >= MAX_TOP10_HOLDER_PCT:
            return False, f"Top-10 {top10:.1f}% >= {MAX_TOP10_HOLDER_PCT}%"
        if max_single >= MAX_SINGLE_WALLET_PCT:
            return False, f"Single wallet {max_single:.1f}% >= {MAX_SINGLE_WALLET_PCT}%"

        lp_holders = data.get("lp_holders") or []
        if lp_holders:
            lp_locked = sum(
                float(lp.get("percent", 0)) * 100
                for lp in lp_holders
                if str(lp.get("is_locked")) == "1"
                or (lp.get("address") or "").lower() in BURN_ADDRESSES
            )
            if lp_locked < MIN_LP_LOCKED_PCT:
                return False, f"LP locked/burned {lp_locked:.1f}% < {MIN_LP_LOCKED_PCT}%"
            lp_status = f"LP locked/burned: {lp_locked:.0f}%"
        else:
            lp_status = "Unindexed LP (manual verify)"

        slippage = (REFERENCE_TRADE_USD / max(liq_usd, 1)) * 100 + sell_tax_pct
        if slippage >= MAX_SIMULATED_SLIPPAGE_PCT:
            return False, f"Simulated sell impact {slippage:.1f}% too high"

        return True, (
            f"GoPlus clean (tax {buy_tax_pct:.1f}%/{sell_tax_pct:.1f}%) | "
            f"Top10: {top10:.1f}% | Max wallet: {max_single:.1f}% | {lp_status} | "
            f"Est. sell impact: {slippage:.1f}%"
        )
    except Exception as e:
        return False, f"Security error: {e}"
# ==========================================
# BREAKOUT STATE MACHINE
# ==========================================
def evaluate_token(chain, token_address, state, pair=None):
    now_ts = time.time()
    state_key = f"{chain}:{token_address}"
    st = state.get(state_key, {})

    last_confirmed = st.get("last_confirmed_ts", 0)
    if last_confirmed and (now_ts - last_confirmed) < COOLDOWN_HOURS * 3600:
        return

    if pair is None:
        pair = get_pair_data(chain, token_address)
    if not pair:
        return

    created_ms = pair.get("pairCreatedAt")
    if not created_ms:
        return
    age_hours = (now_ts * 1000 - created_ms) / 3600000
    if age_hours < MIN_AGE_HOURS:
        return

    liq_usd = float((pair.get("liquidity") or {}).get("usd", 0))
    vol_24h = float((pair.get("volume") or {}).get("h24", 0))
    fdv = float(pair.get("fdv") or 0)
    dex_url = pair.get("url") or "".join(["https://", "dexscreener", ".com/", chain, "/", token_address])
    audit_url = get_audit_url(chain, token_address)

    # --- Cancel an existing setup if pool drains ---
    if st.get("phase") == "setup_alerted":
        if liq_usd < MIN_LIQUIDITY_CANCEL_USD:
            send_ntfy_alert(
                f"BREAKOUT FAILED - DO NOT ENTER: ${st.get('symbol', '?')} ({chain.upper()})",
                f"Reason: liquidity drained to ${liq_usd:,.0f} (< ${MIN_LIQUIDITY_CANCEL_USD:,.0f}).\n"
                f"Contract: {token_address}",
                dex_url,
                audit_url,
                priority="default",
                tags="x,warning",
            )
            st["phase"] = "failed"
            st["failed_ts"] = now_ts
            state[state_key] = st
            return

    if liq_usd < MIN_LIQUIDITY_USD or vol_24h < MIN_VOLUME_24H_USD:
        return
    if fdv < MIN_FDV_USD or fdv > MAX_FDV_USD:
        return
    if (liq_usd / fdv) < MIN_LIQ_TO_FDV_RATIO:
        return
    vl_ratio = vol_24h / liq_usd if liq_usd > 0 else 0
    if vl_ratio < MIN_VOL_LIQ_RATIO or vl_ratio > MAX_VOL_LIQ_RATIO:
        return

    # Liquidity stability over time
    liq_samples = st.get("liq_samples", [])
    liq_samples.append({"ts": now_ts, "liq": liq_usd})
    liq_samples = [x for x in liq_samples if now_ts - x["ts"] <= 7 * 86400]
    st["liq_samples"] = liq_samples
    if len(liq_samples) >= 3:
        avg_liq = sum(x["liq"] for x in liq_samples) / len(liq_samples)
        if avg_liq > 0 and (liq_usd / avg_liq) < MIN_LIQUIDITY_STABILITY_RATIO:
            state[state_key] = st
            return

    pair_address = pair.get("pairAddress")
    gecko_net = SUPPORTED_CHAINS[chain]["gecko"]
    candles = get_4h_ohlcv(gecko_net, pair_address)
    if not candles:
        state[state_key] = st
        return

    closed = candles[:-1]
    if len(closed) < 55:
        state[state_key] = st
        return

    last_candle_ts = closed[-1][0]
    if st.get("last_evaluated_candle") == last_candle_ts:
        return
    st["last_evaluated_candle"] = last_candle_ts

    highs = [float(c[2]) for c in closed]
    lows = [float(c[3]) for c in closed]
    closes = [float(c[4]) for c in closed]
    volumes = [float(c[5]) for c in closed]

    latest_close = closes[-1]
    latest_high = highs[-1]
    latest_low = lows[-1]
    observed_peak = max(highs)

    # Post-peak survival
    if observed_peak <= 0 or (latest_close / observed_peak) < MIN_SURVIVAL_ATH_RATIO:
        state[state_key] = st
        return
    if latest_close < observed_peak * (1 - BREAKOUT_MAX_DISTANCE_FROM_ATH):
        state[state_key] = st
        return

    # Strong close: top 30% of candle range
    candle_range = latest_high - latest_low
    if candle_range <= 0:
        state[state_key] = st
        return
    close_position = (latest_close - latest_low) / candle_range
    if close_position < STRONG_CLOSE_PCT_OF_RANGE:
        state[state_key] = st
        return

    # 7d resistance breakout
    prior_7d_highs = highs[-43:-1]
    resistance_level = max(prior_7d_highs)
    if latest_close <= resistance_level:
        state[state_key] = st
        return

    # Volume confirmation
    prior_7d_vol = sum(volumes[-43:-1])
    avg_daily_vol_7d = prior_7d_vol / 7.0
    if avg_daily_vol_7d <= 0 or vol_24h < avg_daily_vol_7d * VOLUME_EXPANSION_MULTIPLIER:
        state[state_key] = st
        return
    vol_ratio = vol_24h / avg_daily_vol_7d

    # RSI & OBV
    rsi_series = calculate_rsi(closes, 14)
    obv_series = calculate_obv(closes, volumes)
    if len(rsi_series) < 10 or len(obv_series) < 10:
        state[state_key] = st
        return
    if rsi_series[-1] < max(rsi_series[-10:-1]) * 0.95:
        state[state_key] = st
        return
    if obv_series[-1] <= max(obv_series[-10:-1]):
        state[state_key] = st
        return

    # EMA trend gate
    ema20 = calculate_ema(closes, CONFIRM_EMA_FAST)
    ema50 = calculate_ema(closes, CONFIRM_EMA_SLOW)
    if not ema20 or not ema50:
        state[state_key] = st
        return
    if ema20[-1] <= ema50[-1] or latest_close <= ema20[-1]:
        state[state_key] = st
        return

    # Higher lows count
    higher_lows = count_higher_lows(closes, lookback=6)
    if higher_lows < CONFIRM_MIN_HIGHER_LOWS:
        state[state_key] = st
        return

    # Security
    is_safe, sec_summary = check_security_and_holders(chain, token_address, liq_usd)
    if not is_safe:
        state[state_key] = st
        return

    # Value foundation
    symbol = (pair.get("baseToken") or {}).get("symbol", "UNKNOWN")
    name = (pair.get("baseToken") or {}).get("name", "Unknown")
    value_notes = ["Value gate skipped"]
    if REQUIRE_VALUE_FOUNDATION:
        ok, value_notes = has_value_foundation(symbol)
        if not ok:
            state[state_key] = st
            return
    # ==========================================
    # STATE: setup_alerted -> check confirmation
    # ==========================================
    if st.get("phase") == "setup_alerted":
        setup_ts = st.get("setup_ts", 0)
        elapsed_h = (now_ts - setup_ts) / 3600
        breakout_level = st.get("breakout_level", resistance_level)
        breakout_candle_vol = st.get("breakout_candle_vol", volumes[-1])

        if elapsed_h > CONFIRMATION_MAX_HOURS:
            st["phase"] = "expired"
            state[state_key] = st
            return

        if latest_close <= breakout_level:
            state[state_key] = st
            return
        if rsi_series[-1] < CONFIRM_RSI_MIN:
            state[state_key] = st
            return
        if volumes[-1] < breakout_candle_vol * CONFIRM_VOLUME_MULTIPLIER:
            state[state_key] = st
            return
        if not (closes[-1] > closes[-2] > closes[-3]):
            state[state_key] = st
            return

        strength = "STRONG" if (rsi_series[-1] >= CONFIRM_RSI_STRONG and ema20[-1] > ema50[-1]) else "MODERATE"
        confirm_title = f"BREAKOUT CONFIRMED - {strength} UPTREND: ${symbol} ({chain.upper()})"
        confirm_body = (
            f"STATUS: BUY CANDIDATE (2nd confirmation passed)\n"
            f"Token: {name} (${symbol})\n"
            f"Chain: {chain.upper()} | Age: {int(age_hours // 24)}d {int(age_hours % 24)}h\n"
            f"Contract: {token_address}\n\n"
            f"--- CONFIRMATION DETAILS ---\n"
            f"Breakout level held: ${breakout_level:.6f} -> Close: ${latest_close:.6f}\n"
            f"Confirmation window: {elapsed_h:.1f}h after setup\n"
            f"Trend: EMA20 ${ema20[-1]:.6f} > EMA50 ${ema50[-1]:.6f} | Higher-lows: {higher_lows}/6\n"
            f"Close sequence: ${closes[-3]:.6f} -> ${closes[-2]:.6f} -> ${closes[-1]:.6f}\n"
            f"RSI: {rsi_series[-1]:.1f} (setup was {st.get('setup_rsi', 0):.1f})\n"
            f"OBV: new high confirmed\n"
            f"Confirmation candle vol: {volumes[-1]:,.0f} "
            f"({volumes[-1] / max(breakout_candle_vol, 1):.2f}x breakout candle)\n"
            f"24h Vol: ${vol_24h:,.0f} ({vol_ratio:.2f}x 7d avg)\n"
            f"Liquidity: ${liq_usd:,.0f} | FDV: ${fdv:,.0f}\n\n"
            f"--- SECURITY ---\n{sec_summary}\n"
            f"--- VALUE ---\n{'; '.join(value_notes)}\n\n"
            f"--- ACTION ---\n"
            f"Size for ${REFERENCE_TRADE_USD} reference slippage; verify live price impact before entry."
        )
        send_ntfy_alert(
            confirm_title,
            confirm_body,
            dex_url,
            audit_url,
            priority="urgent",
            tags="white_check_mark,rocket",
        )
        st["phase"] = "confirmed_alerted"
        st["confirmed_ts"] = now_ts
        st["last_confirmed_ts"] = now_ts
        state[state_key] = st
        return

    # ==========================================
    # STATE: fresh setup -> ALERT 1
    # ==========================================
    setup_title = f"BREAKOUT SETUP - AWAITING CONFIRMATION: ${symbol} ({chain.upper()})"
    setup_body = (
        f"STATUS: SETUP ONLY (NOT yet confirmed buy)\n"
        f"Token: {name} (${symbol})\n"
        f"Chain: {chain.upper()} | Age: {int(age_hours // 24)}d {int(age_hours % 24)}h\n"
        f"Contract: {token_address}\n\n"
        f"--- STRUCTURE & VOLUME ---\n"
        f"Price: ${latest_close:.6f}\n"
        f"4H Breakout Close: above ${resistance_level:.6f}\n"
        f"Close position in candle: {close_position * 100:.0f}% (strong close)\n"
        f"Peak survival: {(latest_close / observed_peak) * 100:.1f}% of 100-candle high\n"
        f"24h Volume: ${vol_24h:,.0f} ({vol_ratio:.2f}x 7d avg)\n"
        f"Liquidity: ${liq_usd:,.0f} | FDV: ${fdv:,.0f} | Liq/FDV: {liq_usd / fdv * 100:.1f}%\n"
        f"Momentum: RSI {rsi_series[-1]:.1f} | OBV new high | EMA20>EMA50 | Higher-lows {higher_lows}/6\n\n"
        f"--- SECURITY ---\n{sec_summary}\n"
        f"--- VALUE ---\n{'; '.join(value_notes)}\n\n"
        f"--- WHAT HAPPENS NEXT ---\n"
        f"Waiting up to {CONFIRMATION_MAX_HOURS}h for next closed 4H candle(s) to confirm:\n"
        f"- Close holds above ${resistance_level:.6f}\n"
        f"- RSI >= {CONFIRM_RSI_MIN}\n"
        f"- Volume >= {CONFIRM_VOLUME_MULTIPLIER}x breakout candle\n"
        f"- 3 consecutive rising closes\n"
        f"Do NOT enter on this setup alert alone."
    )
    send_ntfy_alert(
        setup_title,
        setup_body,
        dex_url,
        audit_url,
        priority="high",
        tags="eyes,bell",
    )

    st["phase"] = "setup_alerted"
    st["symbol"] = symbol
    st["setup_ts"] = now_ts
    st["breakout_level"] = resistance_level
    st["breakout_candle_vol"] = volumes[-1]
    st["setup_rsi"] = rsi_series[-1]
    state[state_key] = st

# ==========================================
# MAIN
# ==========================================
def main():
    print(f"Starting Multi-Chain Breakout Screener v3 at {datetime.now(timezone.utc).isoformat()}")
    state = load_state()

    processed_keys = set()
    active_setups = [
        k for k, v in state.items()
        if isinstance(v, dict) and v.get("phase") == "setup_alerted" and ":" in k
    ]
    for state_key in active_setups:
        chain, token_address = state_key.split(":", 1)
        processed_keys.add(state_key)
        evaluate_token(chain, token_address, state)
        time.sleep(0.5)

    candidates = get_candidate_tokens()
    print(f"Scanning {len(candidates)} active multi-chain tokens...")

    seen_symbols = set()
    for chain, token_address in candidates:
        state_key = f"{chain}:{token_address}"
        if state_key in processed_keys:
            continue
        processed_keys.add(state_key)

        pair = get_pair_data(chain, token_address)
        if pair:
            sym = ((pair.get("baseToken") or {}).get("symbol") or "").upper()
            sym_key = f"{chain}:{sym}"
            if sym_key in seen_symbols:
                continue
            seen_symbols.add(sym_key)

        evaluate_token(chain, token_address, state, pair=pair)
        time.sleep(0.6)

    save_state(state)
    print("Breakout scan v3 complete.")

if __name__ == "__main__":
    main()

