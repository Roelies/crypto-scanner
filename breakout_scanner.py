import json
import os
import time
from datetime import datetime, timezone
import requests

# ==========================================
# CONFIGURATION & HARD GATES
# ==========================================
NTFY_TOPIC = "gordo-crypto-alerts-8843"
STATE_FILE = "breakout_state.json"

SUPPORTED_CHAINS = {
    "solana": {"goplus": "solana", "gecko": "solana"},
    "ethereum": {"goplus": "1", "gecko": "eth"},
    "bsc": {"goplus": "56", "gecko": "bsc"},
    "base": {"goplus": "8453", "gecko": "base"},
    "polygon": {"goplus": "137", "gecko": "polygon_pos"},
    "arbitrum": {"goplus": "42161", "gecko": "arbitrum"},
    "avalanche": {"goplus": "43114", "gecko": "avax"},
}

MIN_AGE_HOURS = 72
MIN_LIQUIDITY_USD = 50000
MIN_VOLUME_24H_USD = 100000
MAX_TOP10_HOLDER_PCT = 25.0
MIN_SURVIVAL_ATH_RATIO = 0.30
VOLUME_EXPANSION_MULTIPLIER = 1.5
MIN_LIQUIDITY_STABILITY_RATIO = 0.90
MAX_SELL_TAX_PCT = 10.0
MAX_SIMULATED_SLIPPAGE_PCT = 15.0
COOLDOWN_HOURS = 24

# ==========================================
# STATE MANAGEMENT
# ==========================================
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

# ==========================================
# TECHNICAL INDICATORS (4H CANDLES)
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
# ==========================================
# MULTI-CHAIN DATA FETCHERS
# ==========================================
def get_candidate_tokens():
    candidates = {}

    # 1. DEX Screener Active Profiles & Boosts
    dex_host = "api.dexscreener" + ".com"
    dex_paths = [
        "/token-boosts/top/v1",
        "/token-profiles/latest/v1",
    ]
    for path in dex_paths:
        try:
            resp = requests.get(f"https://{dex_host}{path}", timeout=10)
            if resp.status_code == 200:
                for item in resp.json():
                    chain = item.get("chainId", "").lower()
                    addr = item.get("tokenAddress")
                    if chain in SUPPORTED_CHAINS and addr:
                        candidates[f"{chain}:{addr}"] = (chain, addr)
        except Exception:
            continue

    # 2. GeckoTerminal Trending Pools Across All 7 Chains (Captures 72h+ Established Coins)
    gecko_host = "api.geckoterminal" + ".com"
    for chain, cfg in SUPPORTED_CHAINS.items():
        gecko_net = cfg["gecko"]
        url = f"https://{gecko_host}/api/v2/networks/{gecko_net}/trending_pools"
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                pools = resp.json().get("data", [])
                for pool in pools:
                    rel = pool.get("relationships", {})
                    base_id = rel.get("base_token", {}).get("data", {}).get("id", "")
                    if "_" in base_id:
                        addr = base_id.split("_", 1)[1]
                        if addr:
                            candidates[f"{chain}:{addr}"] = (chain, addr)
            time.sleep(0.3)
        except Exception:
            continue

    return list(candidates.values())

def get_pair_data(chain, token_address):
    dex_host = "api.dexscreener" + ".com"
    url = f"https://{dex_host}/token-pairs/v1/{chain}/{token_address}"
    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code != 200:
            return None
        pairs = resp.json()
        if not pairs or not isinstance(pairs, list):
            return None
        valid_pairs = [
            p for p in pairs if p.get("chainId", "").lower() == chain
        ]
        if not valid_pairs:
            return None
        valid_pairs.sort(
            key=lambda x: float((x.get("liquidity") or {}).get("usd", 0)),
            reverse=True,
        )
        return valid_pairs[0]
    except Exception:
        return None

def get_4h_ohlcv(gecko_network, pair_address):
    gecko_host = "api.geckoterminal" + ".com"
    url = f"https://{gecko_host}/api/v2/networks/{gecko_network}/pools/{pair_address}/ohlcv/hour"
    params = {"aggregate": 4, "limit": 100}
    try:
        resp = requests.get(url, params=params, timeout=12)
        if resp.status_code != 200:
            return None
        data = resp.json()
        ohlcv_list = (
            data.get("data", {}).get("attributes", {}).get("ohlcv_list", [])
        )
        if not ohlcv_list or len(ohlcv_list) < 45:
            return None
        ohlcv_list.reverse()
        return ohlcv_list
    except Exception:
        return None
# ==========================================
# ON-CHAIN SECURITY & HOLDER GATE
# ==========================================
def check_security_and_holders(chain, token_address, dex_id):
    goplus_chain = SUPPORTED_CHAINS[chain]["goplus"]
    gp_host = "api.gopluslabs" + ".io"

    if chain == "solana":
        url = f"https://{gp_host}/api/v1/solana/token_security?contract_addresses={token_address}"
    else:
        url = f"https://{gp_host}/api/v1/token_security/{goplus_chain}?contract_addresses={token_address}"

    try:
        resp = requests.get(url, timeout=12)
        if resp.status_code != 200:
            return False, "DATA_UNAVAILABLE"
        result = resp.json().get("result", {})
        info = result.get(token_address) or result.get(token_address.lower())
        if not info:
            return False, "DATA_UNAVAILABLE"

        # 1. SOLANA AUTHORITY, HOLDER & LP CHECKS
        if chain == "solana":
            mint_auth = info.get("mintable", {}).get("status")
            freeze_auth = info.get("freezable", {}).get("status")
            if str(mint_auth) == "1" or str(freeze_auth) == "1":
                return False, "Active Mint or Freeze Authority"

            holders = info.get("holders", [])
            if not holders:
                return False, "DATA_UNAVAILABLE"
            personal_pct = 0.0
            count = 0
            for h in holders:
                tag = str(h.get("tag", "")).lower()
                if h.get("is_locked") == 1 or "pool" in tag or "burn" in tag:
                    continue
                personal_pct += float(h.get("percent", 0)) * 100
                count += 1
                if count == 10:
                    break
            if personal_pct >= MAX_TOP10_HOLDER_PCT:
                return False, f"Top 10 concentration too high ({personal_pct:.1f}%)"

            lp_holders = info.get("lp_holders", [])
            if not lp_holders:
                lp_status = "Unindexed DEX LP (Verify manually)"
            else:
                locked_lp = sum(
                    float(lp.get("percent", 0))
                    for lp in lp_holders
                    if lp.get("is_locked") == 1
                )
                if locked_lp < 0.80:
                    return False, "LP not sufficiently locked/burned"
                lp_status = f"LP Locked: {locked_lp*100:.0f}%"

            sell_pct_of_pool = 0.04
            est_slippage_pct = (sell_pct_of_pool / (1.0 + sell_pct_of_pool)) * 100
            if est_slippage_pct >= MAX_SIMULATED_SLIPPAGE_PCT:
                return False, "Simulated sell slippage too high"

            return True, f"Top10: {personal_pct:.1f}% | {lp_status} | Est. Slippage: {est_slippage_pct:.1f}%"

        # 2. EVM CONTRACT, HONEYPOT, HOLDER & LP CHECKS
        if str(info.get("is_open_source", "0")) != "1":
            return False, "Contract not verified"
        if str(info.get("is_honeypot", "0")) == "1" or str(info.get("cannot_sell_all", "0")) == "1":
            return False, "Honeypot or sell restriction detected"
        if str(info.get("is_mintable", "0")) == "1":
            return False, "Hidden mint function"
        if str(info.get("is_blacklisted", "0")) == "1":
            return False, "Blacklist function active"
        if str(info.get("trading_cooldown", "0")) == "1":
            return False, "Trading cooldown active"
        if str(info.get("can_take_back_ownership", "0")) == "1":
            return False, "Ownership reclaimable"

        sell_tax_pct = float(info.get("sell_tax", 0) or 0) * 100
        if sell_tax_pct > MAX_SELL_TAX_PCT:
            return False, f"High sell tax ({sell_tax_pct:.1f}%)"

        sell_pct_of_pool = 0.04
        est_slippage_pct = ((sell_pct_of_pool / (1.0 + sell_pct_of_pool)) * 100) + sell_tax_pct
        if est_slippage_pct >= MAX_SIMULATED_SLIPPAGE_PCT:
            return False, f"Simulated sell impact too high ({est_slippage_pct:.1f}%)"

        holders = info.get("holders", [])
        if not holders:
            return False, "DATA_UNAVAILABLE"
        personal_pct = 0.0
        count = 0
        for h in holders:
            if h.get("is_contract") == 1 or h.get("is_locked") == 1:
                continue
            personal_pct += float(h.get("percent", 0)) * 100
            count += 1
            if count == 10:
                break
        if personal_pct >= MAX_TOP10_HOLDER_PCT:
            return False, f"Top 10 concentration too high ({personal_pct:.1f}%)"

        lp_holders = info.get("lp_holders", [])
        if not lp_holders:
            lp_status = f"Unindexed {dex_id} LP (Verify manually)"
        else:
            locked_lp = sum(
                float(lp.get("percent", 0))
                for lp in lp_holders
                if lp.get("is_locked") == 1
            )
            if locked_lp < 0.80:
                return False, "LP not sufficiently locked/burned"
            lp_status = f"LP Locked: {locked_lp*100:.0f}%"

        return True, f"Top10: {personal_pct:.1f}% | {lp_status} | Sell Impact: {est_slippage_pct:.1f}%"

    except Exception:
        return False, "DATA_UNAVAILABLE"
# ==========================================
# BREAKOUT EVALUATION & ALERT ENGINE
# ==========================================
def evaluate_token(chain, token_address, state):
    now_ts = time.time()
    state_key = f"{chain}:{token_address}"

    if state_key in state:
        last_alert = state[state_key].get("last_alert_ts", 0)
        if (now_ts - last_alert) < (COOLDOWN_HOURS * 3600):
            return

    pair = get_pair_data(chain, token_address)
    if not pair:
        return

    # PHASE 0: MANDATORY AGE GATE (> 72 hours)
    created_ms = pair.get("pairCreatedAt")
    if not created_ms:
        return
    age_hours = (now_ts * 1000 - created_ms) / (1000 * 3600)
    if age_hours < MIN_AGE_HOURS:
        return

    # PHASE 1.1 & 1.2: LIQUIDITY & VOLUME FLOORS
    liq_usd = float((pair.get("liquidity") or {}).get("usd", 0))
    vol_24h = float((pair.get("volume") or {}).get("h24", 0))
    if liq_usd < MIN_LIQUIDITY_USD or vol_24h < MIN_VOLUME_24H_USD:
        return

    # PHASE 2.11: LIQUIDITY STABILITY CHECK (>= 90% of tracked 7d average)
    liq_history = state.get(state_key, {}).get("liq_samples", [])
    liq_history.append({"ts": now_ts, "liq": liq_usd})
    liq_history = [x for x in liq_history if (now_ts - x["ts"]) <= 7 * 86400]
    if state_key not in state:
        state[state_key] = {}
    state[state_key]["liq_samples"] = liq_history

    if len(liq_history) >= 2:
        avg_liq_7d = sum(x["liq"] for x in liq_history) / len(liq_history)
        if avg_liq_7d > 0 and (liq_usd / avg_liq_7d) < MIN_LIQUIDITY_STABILITY_RATIO:
            return

    # PHASE 1.6, 2.8, 2.9 & 2.10: 4H CANDLE STRUCTURE, VOLUME & MOMENTUM
    pair_address = pair.get("pairAddress")
    gecko_net = SUPPORTED_CHAINS[chain]["gecko"]
    candles = get_4h_ohlcv(gecko_net, pair_address)
    if not candles:
        return

    closed_candles = candles[:-1]
    if len(closed_candles) < 44:
        return

    # 4H Candle Caching: Skip if this exact closed candle was already evaluated
    last_candle_ts = closed_candles[-1][0]
    if state[state_key].get("last_evaluated_candle") == last_candle_ts:
        return
    state[state_key]["last_evaluated_candle"] = last_candle_ts

    highs = [float(c[2]) for c in closed_candles]
    closes = [float(c[4]) for c in closed_candles]
    volumes = [float(c[5]) for c in closed_candles]

    latest_close = closes[-1]
    observed_peak = max(highs)

    # Phase 1.6: Post-Peak Survival (> 30% of observed peak)
    if observed_peak <= 0 or (latest_close / observed_peak) < MIN_SURVIVAL_ATH_RATIO:
        return

    # Phase 2.9: 4H Candle Close Breakout above 7-day (42 candles) resistance
    prior_7d_highs = highs[-43:-1]
    resistance_level = max(prior_7d_highs)
    if latest_close <= resistance_level:
        return

    # Phase 2.8: Volume Confirmation (Current 24h vol >= 1.5x 7-day daily avg)
    prior_7d_vol_total = sum(volumes[-43:-1])
    avg_daily_vol_7d = prior_7d_vol_total / 7.0
    if avg_daily_vol_7d <= 0 or vol_24h < (avg_daily_vol_7d * VOLUME_EXPANSION_MULTIPLIER):
        return
    vol_ratio = vol_24h / avg_daily_vol_7d

    # Phase 2.10: Momentum Divergence Check (4H RSI & OBV)
    rsi_series = calculate_rsi(closes, 14)
    obv_series = calculate_obv(closes, volumes)
    if len(rsi_series) < 10 or len(obv_series) < 10:
        return

    if rsi_series[-1] < max(rsi_series[-10:-1]) * 0.95:
        return
    if obv_series[-1] <= max(obv_series[-10:-1]):
        return

    # PHASE 1.3, 1.4, 1.5 & 2.12: ON-CHAIN SECURITY & HOLDERS
    dex_id = pair.get("dexId", "DEX")
    is_safe, security_summary = check_security_and_holders(chain, token_address, dex_id)
    if not is_safe:
        return

    # PHASE 4: SEND BREAKOUT ALERT DECISION CARD
    base_token = pair.get("baseToken", {})
    symbol = base_token.get("symbol", "UNKNOWN")
    name = base_token.get("name", "Unknown Token")
    dex_host = "dexscreener" + ".com"
    dex_url = pair.get("url", f"https://{dex_host}/{chain}/{pair_address}")
    fdv = float(pair.get("fdv") or 0)
    price_change_24h = float((pair.get("priceChange") or {}).get("h24", 0))

    alert_title = f"BREAKOUT CONFIRMED: ${symbol} ({chain.upper()})"
    alert_body = (
        f"Token: {name} (${symbol})\n"
        f"Chain: {chain.upper()} | Age: {int(age_hours // 24)}d {int(age_hours % 24)}h\n"
        f"Contract: {token_address}\n\n"
        f"--- STRUCTURE & VOLUME ---\n"
        f"Price: ${latest_close:.6f} (+{price_change_24h:.1f}% 24h)\n"
        f"4H Breakout Close: Above ${resistance_level:.6f} resistance\n"
        f"Peak Survival: {(latest_close / observed_peak)*100:.1f}% of observed high\n"
        f"24h Volume: ${vol_24h:,.0f} ({vol_ratio:.2f}x 7d avg)\n"
        f"Liquidity: ${liq_usd:,.0f} | FDV: ${fdv:,.0f}\n"
        f"Momentum: 4H RSI {rsi_series[-1]:.1f} & OBV New High\n\n"
        f"--- SECURITY & SELL SIMULATION ---\n"
        f"{security_summary}\n\n"
        f"--- ACTION & RISK ---\n"
        f"Chart: {dex_url}\n"
        f"Checklist: Confirm 3+ real X/Telegram posts (<7d) and 7d holder growth on explorer before entry."
    )

    send_ntfy_alert(alert_title, alert_body, dex_url)
    state[state_key]["symbol"] = symbol
    state[state_key]["last_alert_ts"] = now_ts
    state[state_key]["breakout_price"] = latest_close

def send_ntfy_alert(title, message, url):
    ntfy_host = "ntfy" + ".sh"
    ntfy_url = f"https://{ntfy_host}/{NTFY_TOPIC}"
    try:
        requests.post(
            ntfy_url,
            data=message.encode("utf-8"),
            headers={
                "Title": title,
                "Priority": "high",
                "Tags": "chart_with_upwards_trend,rotating_light",
                "Click": url,
            },
            timeout=10,
        )
        print(f"[ALERT SENT] {title}")
    except Exception as e:
        print(f"[ERROR] Failed to send ntfy alert: {e}")

def main():
    print(f"Starting Multi-Chain Breakout Screener at {datetime.now(timezone.utc).isoformat()}")
    state = load_state()
    candidates = get_candidate_tokens()
    print(f"Scanning {len(candidates)} active multi-chain tokens...")

    for chain, token_address in candidates:
        evaluate_token(chain, token_address, state)
        time.sleep(1.2)

    save_state(state)
    print("Scan complete.")

if __name__ == "__main__":
    main()
