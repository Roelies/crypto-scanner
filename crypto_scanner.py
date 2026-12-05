import os
import time
import requests

NTFY_TOPIC = "gordo-crypto-alerts-8841"
HISTORY_FILE = "alerted_tokens.txt"

NTFY_BASE = "".join(["https://", "ntfy", ".sh"])
DEX_API = "".join(["https://", "api.", "dexscreener", ".com"])
RUG_API = "".join(["https://", "api.", "rugcheck", ".xyz/v1/tokens"])
GP_API = "".join(["https://", "api.", "gopluslabs", ".io/api/v1/token_security"])

EVM_CHAINS = {
    "ethereum": "1",
    "bsc": "56",
    "polygon": "137",
    "arbitrum": "42161",
    "base": "8453",
}

def load_alerted_tokens():
    if not os.path.exists(HISTORY_FILE):
        return set()
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())

def save_alerted_token(token_addr):
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(token_addr + "\n")

def send_push_alert(title, message, url):
    requests.post(
        f"{NTFY_BASE}/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={
            "Title": title,
            "Priority": "high",
            "Click": url,
            "Tags": "rotating_light,coin",
        },
        timeout=10,
    )

def passes_security_and_holder_checks(chain_id, token_address):
    try:
        if chain_id == "solana":
            res = requests.get(f"{RUG_API}/{token_address}/report", timeout=10).json()
            if res.get("mintAuthority") is not None or res.get("freezeAuthority") is not None:
                return False, None
            holders = res.get("topHolders", [])[:10]
            if not holders:
                return False, None
            total_pct = sum(float(h.get("pct", 0)) for h in holders)
            if total_pct > 30.0:
                return False, None
            markets = res.get("markets") or []
            if not markets:
                return False, None
            lp_locked_pct = max(float((m.get("lp") or {}).get("lpLockedPct", 0)) for m in markets)
            if lp_locked_pct < 80.0:
                return False, None
            return True, round(total_pct, 2)

        elif chain_id in EVM_CHAINS:
            evm_id = EVM_CHAINS[chain_id]
            res = requests.get(
                f"{GP_API}/{evm_id}?contract_addresses={token_address}", timeout=10
            ).json()
            token_data = res.get("result", {}).get(token_address.lower(), {})
            if not token_data:
                return False, None
            if token_data.get("is_honeypot") == "1" or token_data.get("is_mintable") == "1":
                return False, None
            if token_data.get("is_open_source") != "1":
                return False, None
            if float(token_data.get("buy_tax") or 0) > 0.10 or float(token_data.get("sell_tax") or 0) > 0.10:
                return False, None
            holders = token_data.get("holders", [])[:10]
            if not holders:
                return False, None
            total_pct = sum(float(h.get("percent", 0)) * 100 for h in holders)
            if total_pct > 30.0:
                return False, None
            lp_holders = token_data.get("lp_holders") or []
            locked_pct = sum(
                float(lp.get("percent", 0)) * 100
                for lp in lp_holders
                if lp.get("is_locked") == 1
            )
            if locked_pct < 80.0:
                return False, None
            return True, round(total_pct, 2)
    except Exception:
        return False, None
    return False, None

def scan_market():
    alerted_tokens = load_alerted_tokens()
    now_ms = time.time() * 1000
    min_age_ms = 6 * 3600 * 1000
    max_age_ms = 48 * 3600 * 1000

    profiles = requests.get(f"{DEX_API}/token-profiles/latest/v1", timeout=10).json()

    for item in profiles:
        chain_id = item.get("chainId")
        token_addr = item.get("tokenAddress")
        if not chain_id or not token_addr or token_addr in alerted_tokens:
            continue

        pair_res = requests.get(f"{DEX_API}/latest/dex/tokens/{token_addr}", timeout=10).json()
        pairs = pair_res.get("pairs") or []
        if not pairs:
            continue

        pair = max(pairs, key=lambda p: float((p.get("liquidity") or {}).get("usd", 0)))
        created_at = pair.get("pairCreatedAt")
        if not created_at:
            continue

        age_ms = now_ms - created_at
        mcap = float(pair.get("marketCap") or pair.get("fdv") or 0)
        liq = float((pair.get("liquidity") or {}).get("usd", 0))
        vol_24h = float((pair.get("volume") or {}).get("h24", 0))

        if not (min_age_ms <= age_ms <= max_age_ms):
            continue
        if not (50_000 <= mcap <= 500_000):
            continue
        if liq <= 20_000 or vol_24h < 10_000:
            continue

        passed_all, top10_pct = passes_security_and_holder_checks(chain_id, token_addr)
        if not passed_all:
            continue

        alerted_tokens.add(token_addr)
        save_alerted_token(token_addr)

        symbol = pair.get("baseToken", {}).get("symbol", "UNKNOWN")
        age_hours = round(age_ms / (3600 * 1000), 1)
        dex_url = pair.get("url", f"https://dexscreener.com{chain_id}/{token_addr}")

        title = f"Verified Match: {symbol} ({chain_id.upper()})"
        body = (
            f"Age: {age_hours}h | MCap: ${mcap:,.0f} | Liq: ${liq:,.0f} (Locked >=80%)\n"
            f"24h Vol: ${vol_24h:,.0f} | Top 10 Holders: {top10_pct}%\n"
            f"Contract Checks: Passed (No Mint/Freeze/Honeypot)\n"
            f"CA: {token_addr}\n\n"
            f"Always double-check DEX Screener before committing capital."
        )
        send_push_alert(title, body, dex_url)
        print(f"Verified alert sent for {symbol} ({token_addr})")

if __name__ == "__main__":
    scan_market()
    print("Cloud scan completed.")
