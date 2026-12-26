import os
import json
import time
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
HISTORY_FILE = "alerted_tokens.txt"
WATCHLIST_FILE = "watchlist_state.json"

NTFY_BASE = "https://ntfy.sh"
DEX_API = "https://dexscreener.com"
RUG_API = "https://rugcheck.xyz"
GP_API = "https://gopluslabs.io"

EVM_CHAINS = {"ethereum": "1", "bsc": "56", "polygon": "137", "base": "8453"}
SUPPORTED_CHAINS = {"solana", "ethereum", "bsc", "polygon", "base"}
BURN_ADDRESSES = {
    "",
    "0x0000000000000000000000000000000000000000",
    "0x000000000000000000000000000000000000dead",
    "0x0000000000000000000000000000000000000001",
}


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
    session.headers.update({"User-Agent": "CryptoScanner/2.0"})
    return session


HTTP = build_session()


def load_completed():
    if not os.path.exists(HISTORY_FILE):
        return set()
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}


def mark_completed(token_key):
    completed = load_completed()
    if token_key not in completed:
        with open(HISTORY_FILE, "a", encoding="utf-8") as f:
            f.write(token_key + "\n")


def load_watchlist():
    if not os.path.exists(WATCHLIST_FILE):
        return {}
    try:
        with open(WATCHLIST_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_watchlist(watchlist):
    with open(WATCHLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(watchlist, f, indent=2, sort_keys=True)


def get_audit_url(chain_id, token_addr):
    if chain_id == "solana":
        return f"https://rugcheck.xyz{token_addr}"
    chain_num = EVM_CHAINS.get(chain_id, "1")
    return f"https://gopluslabs.io{chain_num}/{token_addr}"


def send_push_alert(title, message, dex_url, audit_url, priority="high", tags="rotating_light,coin"):
    safe_title = title.encode("ascii", "ignore").decode("ascii").strip()
    actions = f"view, DEX Screener, {dex_url}; view, Security Audit, {audit_url}"
    try:
        HTTP.post(
            f"{NTFY_BASE}/{NTFY_TOPIC}",
            data=message.encode("utf-8"),
            headers={
                "Title": safe_title,
                "Priority": priority,
                "Click": dex_url,
                "Tags": tags,
                "Actions": actions,
            },
            timeout=15,
        )
    except Exception as e:
        print(f"ntfy delivery failed for {safe_title}: {e}")
def evaluate_phase1_security(chain_id, token_address):
    """
    Returns: (status, top10_pct, lp_locked_pct, notes)
    status: "PASS", "FAIL", or "RETRY" (when upstream API times out/has no data yet)
    """
    notes = []
    try:
        if chain_id == "solana":
            resp = HTTP.get(f"{RUG_API}/{token_address}/report", timeout=15)
            if resp.status_code != 200:
                return "RETRY", 0.0, 0.0, [f"RugCheck HTTP {resp.status_code}"]
            res = resp.json()
            if not res or "error" in res:
                return "RETRY", 0.0, 0.0, ["DATA_UNAVAILABLE"]

            if res.get("mintAuthority") is not None or res.get("freezeAuthority") is not None:
                return "FAIL", 0.0, 0.0, ["Active mint or freeze authority"]
            notes.append("Mint & Freeze nullified")

            for r in (res.get("risks") or []):
                r_name = (r.get("name") or "").lower()
                if (r.get("level") or "").lower() in ("danger", "error") and any(
                    k in r_name for k in ("bundle", "insider", "copycat", "honeypot", "mutable")
                ):
                    return "FAIL", 0.0, 0.0, [f"RugCheck risk: {r.get('name')}"]

            holders = [
                h for h in (res.get("topHolders") or [])
                if not h.get("insider") and "burn" not in (h.get("owner") or "").lower()
            ][:10]
            if not holders:
                return "RETRY", 0.0, 0.0, ["No holder data yet"]

            total_pct = sum(float(h.get("pct", 0)) for h in holders)
            if total_pct >= 30.0:
                return "FAIL", round(total_pct, 2), 0.0, [f"Top-10 {total_pct:.1f}% >= 30%"]
            notes.append(f"Top-10 holders: {total_pct:.1f}%")

            markets = res.get("markets") or []
            if not markets:
                return "RETRY", round(total_pct, 2), 0.0, ["No liquidity markets indexed"]

            lp_locked = max(float((m.get("lp") or {}).get("lpLockedPct", 0)) for m in markets)
            if lp_locked < 80.0:
                return "FAIL", round(total_pct, 2), round(lp_locked, 2), [f"LP locked {lp_locked:.1f}% < 80%"]
            notes.append(f"LP locked: {lp_locked:.1f}%")
            return "PASS", round(total_pct, 2), round(lp_locked, 2), notes

        elif chain_id in EVM_CHAINS:
            resp = HTTP.get(
                f"{GP_API}/{EVM_CHAINS[chain_id]}?contract_addresses={token_address}", timeout=15
            )
            if resp.status_code != 200:
                return "RETRY", 0.0, 0.0, [f"GoPlus HTTP {resp.status_code}"]
            res = resp.json()
            data = (res.get("result") or {}).get(token_address.lower(), {})
            if not data:
                return "RETRY", 0.0, 0.0, ["DATA_UNAVAILABLE"]

            if (
                str(data.get("is_honeypot")) == "1"
                or str(data.get("cannot_sell_all")) == "1"
                or str(data.get("is_mintable")) == "1"
                or str(data.get("transfer_pausable")) == "1"
            ):
                return "FAIL", 0.0, 0.0, ["Honeypot/mint/pause flag active"]

            if str(data.get("is_open_source")) != "1":
                return "FAIL", 0.0, 0.0, ["Unverified source code"]

            b_tax, s_tax = float(data.get("buy_tax") or 0), float(data.get("sell_tax") or 0)
            if b_tax > 0.10 or s_tax > 0.10:
                return "FAIL", 0.0, 0.0, [f"High tax {b_tax*100:.1f}%/{s_tax*100:.1f}%"]
            notes.append(f"Clean contract (Tax {b_tax*100:.1f}%/{s_tax*100:.1f}%)")

            owner = (data.get("owner_address") or "").lower()
            renounced = owner in BURN_ADDRESSES
            if str(data.get("is_proxy")) == "1" and not renounced:
                return "FAIL", 0.0, 0.0, ["Unrenounced proxy"]
            notes.append("Owner renounced" if renounced else "Non-proxy verified")

            holders = [
                h for h in (data.get("holders") or [])
                if str(h.get("is_contract")) != "1"
                and str(h.get("is_locked")) != "1"
                and (h.get("address") or "").lower() not in BURN_ADDRESSES
            ][:10]
            if not holders:
                return "RETRY", 0.0, 0.0, ["No holder data yet"]

            total_pct = sum(float(h.get("percent", 0)) * 100 for h in holders)
            if total_pct >= 30.0:
                return "FAIL", round(total_pct, 2), 0.0, [f"Top-10 {total_pct:.1f}% >= 30%"]
            notes.append(f"Top-10 holders: {total_pct:.1f}%")

            lp_locked = sum(
                float(lp.get("percent", 0)) * 100
                for lp in (data.get("lp_holders") or [])
                if str(lp.get("is_locked")) == "1"
                or (lp.get("address") or "").lower() in BURN_ADDRESSES
            )
            if lp_locked < 80.0:
                return "FAIL", round(total_pct, 2), round(lp_locked, 2), [f"LP locked/burned {lp_locked:.1f}% < 80%"]
            notes.append(f"LP locked/burned: {lp_locked:.1f}%")
            return "PASS", round(total_pct, 2), round(lp_locked, 2), notes

    except Exception as e:
        return "RETRY", 0.0, 0.0, [f"Temporary API error: {e}"]

    return "FAIL", 0.0, 0.0, ["Unsupported chain"]


def evaluate_phase2_and_social(pair, profile_item):
    liq = float((pair.get("liquidity") or {}).get("usd", 0))
    vol_24h = float((pair.get("volume") or {}).get("h24", 0))
    txns = (pair.get("txns") or {}).get("h24") or {}
    buys, sells = int(txns.get("buys", 0)), int(txns.get("sells", 0))
    chg_1h = float((pair.get("priceChange") or {}).get("h1", 0))

    passed = []
    vl_ratio = (vol_24h / liq) if liq > 0 else 0
    if 0.5 <= vl_ratio <= 8.0:
        passed.append(f"Vol/Liq {vl_ratio:.2f}x")
    elif vl_ratio > 15.0:
        return False, ["Wash trading: Vol/Liq > 15x"]

    if (buys + sells) >= 40 and sells > 0:
        bs_ratio = buys / sells
        if bs_ratio > 6.0:
            return False, ["Sell suppression anomaly"]
        if 0.98 <= bs_ratio <= 1.02 and vl_ratio > 6.0:
            return False, ["Wallet churn anomaly"]
        passed.append(f"Organic flow ({buys}B/{sells}S)")

    if chg_1h > -25.0:
        passed.append(f"1h intact ({chg_1h:+.1f}%)")

    links = (pair.get("info") or {}).get("socials") or profile_item.get("links") or []
    socials = {str(s.get("type", "")).lower() for s in links if s.get("url")}
    if not socials.intersection({"twitter", "x", "telegram"}):
        return False, ["No X/Telegram link"]

    if len(passed) < 2:
        return False, ["Failed Phase 2 (<2/3)"]

    passed.append(f"Socials ({','.join(sorted(socials))})")
    return True, passed


def get_primary_pair(token_addr, expected_chain=None):
    try:
        resp = HTTP.get(f"{DEX_API}/latest/dex/tokens/{token_addr}", timeout=15)
        if resp.status_code != 200:
            return None
        pairs = resp.json().get("pairs") or []
        if expected_chain:
            pairs = [p for p in pairs if (p.get("chainId") or "").lower() == expected_chain]
        return max(pairs, key=lambda p: float((p.get("liquidity") or {}).get("usd", 0))) if pairs else None
    except Exception:
        return None
def fetch_candidate_tokens():
    seen = {}
    endpoints = [
        f"{DEX_API}/token-profiles/latest/v1",
        f"{DEX_API}/token-boosts/latest/v1",
    ]
    for url in endpoints:
        try:
            resp = HTTP.get(url, timeout=15)
            if resp.status_code == 200 and isinstance(resp.json(), list):
                for item in resp.json():
                    chain_id = (item.get("chainId") or "").lower()
                    token_addr = item.get("tokenAddress")
                    if chain_id in SUPPORTED_CHAINS and token_addr:
                        key = f"{chain_id}:{token_addr}"
                        if key not in seen:
                            seen[key] = item
        except Exception as e:
            print(f"Candidate fetch error ({url}): {e}")
    return list(seen.values())


def process_watchlist(watchlist, now_ms):
    updated = {}
    for key, entry in watchlist.items():
        chain_id, token_addr, symbol = entry["chain_id"], entry["token_addr"], entry["symbol"]
        pair = get_primary_pair(token_addr, expected_chain=chain_id)
        if not pair:
            updated[key] = entry
            continue

        age_h = round((now_ms - (pair.get("pairCreatedAt") or entry["created_at"])) / 3600000, 1)
        liq = float((pair.get("liquidity") or {}).get("usd", 0))
        vol_24h = float((pair.get("volume") or {}).get("h24", 0))
        mcap = float(pair.get("marketCap") or pair.get("fdv") or 0)
        dex_url = pair.get("url") or f"https://dexscreener.com{chain_id}/{token_addr}"
        audit_url = get_audit_url(chain_id, token_addr)

        peak_liq = max(entry.get("peak_liq", liq), liq)
        entry["peak_liq"] = peak_liq

        sec_status, top10, lp_lock, sec_notes = evaluate_phase1_security(chain_id, token_addr)
        time.sleep(0.25)

        if sec_status == "RETRY":
            if age_h <= 72.0:
                updated[key] = entry
            else:
                mark_completed(key)
            continue

        cancel = None
        if liq < 40_000:
            cancel = f"Liq < $40k (${liq:,.0f})"
        elif top10 > 35.0:
            cancel = f"Top-10 > 35% ({top10:.1f}%)"
        elif sec_status == "FAIL":
            cancel = f"Security fail ({'; '.join(sec_notes)})"
        elif liq < peak_liq * 0.70:
            cancel = f"Pool drain >30% (${liq:,.0f} vs peak ${peak_liq:,.0f})"

        if cancel:
            send_push_alert(
                f"WATCH CANCELLED: {symbol} ({chain_id.upper()})",
                f"STATUS: CANCELLED (Age {age_h}h)\n"
                f"TOKEN: {symbol} | MINT: {token_addr}\n"
                f"REASON: {cancel}",
                dex_url,
                audit_url,
                priority="default",
                tags="x,warning",
            )
            mark_completed(key)
            continue

        ret_pct = (liq / peak_liq * 100) if peak_liq > 0 else 0
        vl_ratio = (vol_24h / liq) if liq > 0 else 0

        if age_h >= 24.0 and liq >= 50_000 and top10 <= 30.0 and ret_pct >= 80.0 and 0.5 <= vl_ratio <= 8.0:
            send_push_alert(
                f"BUY NOW [24H CONFIRMED]: {symbol} ({chain_id.upper()})",
                f"STATUS: BUY NOW (Age {age_h}h)\n"
                f"TOKEN: {symbol} | MINT: {token_addr}\n"
                f"Liq: ${liq:,.0f} ({ret_pct:.0f}% of peak) | MCap: ${mcap:,.0f}\n"
                f"24h Vol: ${vol_24h:,.0f} ({vl_ratio:.2f}x) | Top-10: {top10:.1f}% | LP Lock: {lp_lock:.0f}%\n"
                f"Action: Verify slippage & chart on DEX Screener before entering.",
                dex_url,
                audit_url,
                priority="urgent",
                tags="white_check_mark,rocket",
            )
            mark_completed(key)
        elif age_h <= 72.0:
            updated[key] = entry
        else:
            mark_completed(key)

    return updated


def scan_market():
    completed = load_completed()
    now_ms = time.time() * 1000
    watchlist = process_watchlist(load_watchlist(), now_ms)

    candidates = fetch_candidate_tokens()
    if not candidates:
        save_watchlist(watchlist)
        return

    for item in candidates:
        chain_id = (item.get("chainId") or "").lower()
        token_addr = item.get("tokenAddress")
        key = f"{chain_id}:{token_addr}"

        if chain_id not in SUPPORTED_CHAINS or not token_addr or key in completed or key in watchlist:
            continue

        pair = get_primary_pair(token_addr, expected_chain=chain_id)
        time.sleep(0.2)
        if not pair or not pair.get("pairCreatedAt"):
            continue

        age_ms = now_ms - pair["pairCreatedAt"]
        if not (2 * 3600000 <= age_ms <= 48 * 3600000):
            continue

        liq = float((pair.get("liquidity") or {}).get("usd", 0))
        vol_24h = float((pair.get("volume") or {}).get("h24", 0))
        mcap = float(pair.get("marketCap") or pair.get("fdv") or 0)
        if liq < 50_000 or vol_24h < 25_000:
            continue

        sec_status, top10, lp_lock, sec_notes = evaluate_phase1_security(chain_id, token_addr)
        time.sleep(0.25)
        if sec_status != "PASS":
            continue

        passed_behav, behav_notes = evaluate_phase2_and_social(pair, item)
        if not passed_behav:
            continue

        symbol = pair.get("baseToken", {}).get("symbol", "UNKNOWN")
        age_h = round(age_ms / 3600000, 1)
        dex_url = pair.get("url") or f"https://dexscreener.com{chain_id}/{token_addr}"
        audit_url = get_audit_url(chain_id, token_addr)
        reasons = "\n".join(f"- {n}" for n in (sec_notes + behav_notes))

        if age_h >= 24.0:
            send_push_alert(
                f"BUY NOW [DIRECT 24H+]: {symbol} ({chain_id.upper()})",
                f"STATUS: BUY NOW (Age {age_h}h)\n"
                f"TOKEN: {symbol} | MINT: {token_addr}\n"
                f"REASONING:\n{reasons}\n"
                f"Liq: ${liq:,.0f} | MCap: ${mcap:,.0f} | 24h Vol: ${vol_24h:,.0f}\n"
                f"Action: Verify slippage & chart on DEX Screener before entering.",
                dex_url,
                audit_url,
                priority="urgent",
                tags="white_check_mark,rocket",
            )
            mark_completed(key)
        else:
            watchlist[key] = {
                "chain_id": chain_id,
                "token_addr": token_addr,
                "symbol": symbol,
                "created_at": pair["pairCreatedAt"],
                "peak_liq": liq,
            }
            send_push_alert(
                f"WATCH [STAGE 1]: {symbol} ({chain_id.upper()})",
                f"STATUS: WATCH (Re-screen at 24h | Rem: {round(24.0 - age_h, 1)}h)\n"
                f"TOKEN: {symbol} | MINT: {token_addr}\n"
                f"REASONING:\n{reasons}\n"
                f"Liq: ${liq:,.0f} | MCap: ${mcap:,.0f} | 24h Vol: ${vol_24h:,.0f}\n"
                f"BUY TRIGGER: Liq >=$50k (>=80% peak), Top-10 <=30%, 24h survival\n"
                f"CANCEL TRIGGER: Liq <$40k, Top-10 >35%, or >30% drain",
                dex_url,
                audit_url,
                priority="high",
                tags="eyes,bell",
            )

    save_watchlist(watchlist)


if __name__ == "__main__":
    scan_market()
    print("Multi-chain two-stage scan v2 completed.")
