#!/usr/bin/env python3
"""
TOP TEN CRYPTO LIST ALERT - Genius-Level Conviction Rotation System

Features:
  - Conviction scoring (buyback / institutional / unlock / adoption / narrative)
  - Hard-disqualify cap for assets with no value accrual to holders
  - State persistence: ntfy fires ONLY when the top-10 list changes (and saves after delivery)
  - Best-effort live price enrichment with retry backoff (CoinGecko, optional API key)
  - 2027 scenario projections for assets with statistical basis
  - ASCII-safe ntfy headers + interactive CoinGecko action button

Run modes:
  python top10_alert.py            # normal run
  python top10_alert.py --dry-run  # print, never publish, never save
  python top10_alert.py --force    # publish even if list unchanged
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
except ImportError:
    print("FATAL: requests not installed. Run: pip install requests")
    sys.exit(1)

# ─────────────────────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────────────────────
SLASH = chr(47)
DEFAULT_NTFY_TOPIC = "gordo-top10-conviction-8844"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", DEFAULT_NTFY_TOPIC).strip()
NTFY_SERVER = os.environ.get("NTFY_SERVER", "".join(["https://", "ntfy", ".sh"])).strip()
STATE_FILE = Path(os.environ.get("STATE_FILE", "top10_state.json"))
COINGECKO_API = "".join(["https://", "api.", "coingecko", ".com/api/v3"])
CG_KEY = os.environ.get("COINGECKO_DEMO_API_KEY", "").strip()
CG_HEADERS = {"x-cg-demo-api-key": CG_KEY} if CG_KEY else {}
HTTP_TIMEOUT = 20
MAX_HISTORY = 50
TOP_N = 10


def build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.8,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.headers.update({"User-Agent": "Top10ConvictionBot/2.0"})
    return session


HTTP = build_session()

# ─────────────────────────────────────────────────────────────
# UNIVERSE - conviction parameters per asset
# buyback 0-30 | inst 0-20 | unlock 0-20 | adoption 0-15 | narrative 0-15
# disqualify=True caps total score at 20 (no value accrual to holders)
# ─────────────────────────────────────────────────────────────
UNIVERSE = [
    {"sym": "BTC",  "id": "bitcoin",        "buyback": 0,  "inst": 20, "unlock": 20,
     "adoption": 15, "narrative": 15, "disqualify": False,
     "note": "Scarcity-as-buyback. Fixed supply is the value accrual mechanism."},
    {"sym": "HYPE", "id": "hyperliquid",    "buyback": 30, "inst": 8,  "unlock": 8,
     "adoption": 12, "narrative": 10, "disqualify": False,
     "note": "Strongest value accrual in crypto. History <2yr is the flaw."},
    {"sym": "SOL",  "id": "solana",         "buyback": 0,  "inst": 16, "unlock": 14,
     "adoption": 13, "narrative": 12, "disqualify": False,
     "note": "High beta. Right direction, volatility kills."},
    {"sym": "SUI",  "id": "sui",            "buyback": 12, "inst": 12, "unlock": 4,
     "adoption": 11, "narrative": 8,  "disqualify": False,
     "note": "Institutional infra building. Unlocks are the sword."},
    {"sym": "ZEC",  "id": "zcash",          "buyback": 0,  "inst": 8,  "unlock": 3,
     "adoption": 6,  "narrative": 12, "disqualify": False,
     "note": "Supply tax means must attract new capital just to stand still."},
    {"sym": "XRP",  "id": "ripple",         "buyback": 0,  "inst": 10, "unlock": 2,
     "adoption": 8,  "narrative": 6,  "disqualify": True,
     "note": "Good story, bad token. Holders capture nothing."},
    {"sym": "ETH",  "id": "ethereum",       "buyback": 5,  "inst": 18, "unlock": 16,
     "adoption": 14, "narrative": 14, "disqualify": False,
     "note": "L2 value diversion is the flaw. Still the institutional standard."},
    {"sym": "NEAR", "id": "near",           "buyback": 0,  "inst": 5,  "unlock": 10,
     "adoption": 7,  "narrative": 14, "disqualify": False,
     "note": "Lottery ticket. <=2-3% position if at all."},
    {"sym": "LINK", "id": "chainlink",      "buyback": 0,  "inst": 14, "unlock": 12,
     "adoption": 12, "narrative": 10, "disqualify": False,
     "note": "Oracle monopoly. No buyback but real adoption."},
    {"sym": "AVAX", "id": "avalanche-2",    "buyback": 0,  "inst": 10, "unlock": 10,
     "adoption": 8,  "narrative": 8,  "disqualify": False,
     "note": "Subnet thesis. Mid-tier conviction."},
    {"sym": "ARB",  "id": "arbitrum",       "buyback": 0,  "inst": 8,  "unlock": 4,
     "adoption": 10, "narrative": 6,  "disqualify": False,
     "note": "Real usage, terrible token supply schedule."},
    {"sym": "OP",   "id": "optimism",       "buyback": 0,  "inst": 8,  "unlock": 4,
     "adoption": 9,  "narrative": 6,  "disqualify": False,
     "note": "Superchain thesis, unlock pressure."},
    {"sym": "DOGE", "id": "dogecoin",       "buyback": 0,  "inst": 4,  "unlock": 6,
     "adoption": 4,  "narrative": 8,  "disqualify": True,
     "note": "Meme. Not a conviction asset."},
]


# ─────────────────────────────────────────────────────────────
# PROJECTIONS - only assets with statistical / institutional basis
# pct scenarios: multiplier of current price (e.g. 0.34 = +34%)
# absolute: absolute USD targets (e.g. Standard Chartered)
# ─────────────────────────────────────────────────────────────
PROJECTIONS = {
    "BTC": {
        "basis": "Pre-halving years: 2015 +34%, 2019 +92%, 2023 +155%. Avg +93.7%.",
        "pct_scenarios": [
            ("Conservative (2015 repeat)", 0.34),
            ("Base (2019 repeat)", 0.92),
            ("Bull (2023 repeat)", 1.55),
        ],
        "absolute": {},
        "source": "Nasdaq/Motley Fool cycle analysis",
        "caveat": "Cycle may not repeat. 2028 halving is the anchor.",
    },
    "SOL": {
        "basis": "Standard Chartered end-2027 target $400. Tokenization catalyst H2 2027.",
        "pct_scenarios": [],
        "absolute": {"Base (Standard Chartered)": 400},
        "source": "Standard Chartered / Bitwise",
        "caveat": "Tokenized assets only ~4.5% of fees. Adoption != price.",
    },
    "XRP": {
        "basis": "Binary outcome. Bull: 2021 repeat +275%. Bear: RLUSD displacement.",
        "pct_scenarios": [
            ("Bear (RLUSD displacement)", -0.23),
            ("Bull (2021 repeat)", 2.75),
        ],
        "absolute": {},
        "source": "Nasdaq bull/bear scenarios",
        "caveat": "Two-way extreme. A binary bet, not a statistical projection.",
    },
    "ZEC": {
        "basis": "Delphi Digital 2027 positive. Drivers: post-quantum, privacy, FROST.",
        "pct_scenarios": [],
        "absolute": {},
        "source": "Delphi Digital 2027 outlook",
        "caveat": "No numeric target. 39 days of >10% moves in 2026.",
    },
}


# ─────────────────────────────────────────────────────────────
# SCORING ENGINE
# ─────────────────────────────────────────────────────────────
def compute_score(asset: dict) -> float:
    """Weighted conviction score, 0-100. Disqualified assets capped at 20."""
    total = (
        float(asset.get("buyback", 0)) +
        float(asset.get("inst", 0)) +
        float(asset.get("unlock", 0)) +
        float(asset.get("adoption", 0)) +
        float(asset.get("narrative", 0))
    )
    if asset.get("disqualify", False):
        return min(total, 20.0)
    return total


def rank_universe() -> list:
    """Return the full universe sorted by score descending, with rank."""
    scored = []
    for a in UNIVERSE:
        scored.append({
            "sym": a["sym"],
            "id": a["id"],
            "score": round(compute_score(a), 1),
            "disqualify": bool(a.get("disqualify", False)),
            "note": a.get("note", ""),
        })
    scored.sort(key=lambda x: (-x["score"], x["sym"]))
    for i, item in enumerate(scored, start=1):
        item["rank"] = i
    return scored


# ─────────────────────────────────────────────────────────────
# PRICE ENRICHMENT (best-effort, never fatal)
# ─────────────────────────────────────────────────────────────
def fetch_prices(symbols: list) -> dict:
    """Fetch USD price + 24h change. Returns {} on any failure."""
    if not symbols:
        return {}
    id_by_sym = {a["sym"]: a["id"] for a in UNIVERSE}
    ids = [id_by_sym[s] for s in symbols if s in id_by_sym]
    if not ids:
        return {}
    try:
        r = HTTP.get(
            f"{COINGECKO_API}/simple/price",
            params={
                "ids": ",".join(ids),
                "vs_currencies": "usd",
                "include_24hr_change": "true",
            },
            headers=CG_HEADERS,
            timeout=HTTP_TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        print(f"[warn] price fetch failed: {e}")
        return {}

    out = {}
    for sym, cid in id_by_sym.items():
        if sym in symbols and cid in data:
            entry = data[cid]
            out[sym] = {
                "usd": entry.get("usd"),
                "chg24": entry.get("usd_24h_change"),
            }
    return out


# ─────────────────────────────────────────────────────────────
# STATE MANAGEMENT
# ─────────────────────────────────────────────────────────────
def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("last_top10", [])
                raw.setdefault("last_run", None)
                raw.setdefault("history", [])
                return raw
        except Exception as e:
            print(f"[warn] state file unreadable, starting fresh: {e}")
    return {"last_top10": [], "last_run": None, "history": []}


def save_state(state: dict) -> None:
    try:
        STATE_FILE.write_text(
            json.dumps(state, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as e:
        print(f"[warn] state save failed: {e}")
# ─────────────────────────────────────────────────────────────
# CHANGE DETECTION
# ─────────────────────────────────────────────────────────────
def detect_change(old_syms: list, new_syms: list) -> dict:
    old_set, new_set = set(old_syms), set(new_syms)
    entered = [s for s in new_syms if s not in old_set]
    exited = [s for s in old_syms if s not in new_set]
    reordered = (old_syms != new_syms) and not entered and not exited
    return {
        "changed": bool(entered or exited or reordered),
        "entered": entered,
        "exited": exited,
        "reordered": reordered,
    }


# ─────────────────────────────────────────────────────────────
# NTFY PUBLISHER
# ─────────────────────────────────────────────────────────────
def publish_ntfy(title: str, message: str, priority: int = 4,
                 tags: list = None, coin_id: str = "") -> bool:
    if not NTFY_TOPIC:
        print("[info] NTFY_TOPIC not set - alert suppressed.")
        return False
    topic = NTFY_TOPIC.encode("utf-8")[:64].decode("utf-8", errors="ignore")
    safe_title = (
        title.replace("\u2014", "-")
        .replace("\u2013", "-")
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip()[:120]
    )
    cg_base = "".join(["https://", "www.", "coingecko", ".com/en/coins/"])
    cg_home = "".join(["https://", "www.", "coingecko", ".com"])
    cg_url = f"{cg_base}{coin_id}" if coin_id else cg_home
    headers = {
        "Title": safe_title,
        "Priority": str(priority),
        "Click": cg_url,
        "Actions": f"view, CoinGecko, {cg_url}",
    }
    if tags:
        headers["Tags"] = ",".join(tags)
    try:
        r = HTTP.post(
            f"{NTFY_SERVER.rstrip('/')}/{topic}",
            data=message.encode("utf-8"),
            headers=headers,
            timeout=HTTP_TIMEOUT,
        )
        r.raise_for_status()
        print(f"[ok] ntfy published to {topic}")
        return True
    except Exception as e:
        print(f"[warn] ntfy publish failed: {e}")
        return False


# ─────────────────────────────────────────────────────────────
# FORMATTING
# ─────────────────────────────────────────────────────────────
def fmt_price(px: dict) -> str:
    if not px or px.get("usd") is None:
        return ""
    usd = px["usd"]
    chg = px.get("chg24")
    try:
        usd_str = f"${usd:,.4f}" if usd < 1 else f"${usd:,.2f}"
    except (TypeError, ValueError):
        return ""
    if chg is None:
        return f" {usd_str}"
    try:
        return f" {usd_str} ({chg:+.1f}%)"
    except (TypeError, ValueError):
        return f" {usd_str}"


def format_list(top: list, prices: dict) -> str:
    lines = []
    for item in top:
        flag = " [DQ]" if item.get("disqualify") else ""
        lines.append(
            f"{item['rank']}. {item['sym']}{flag} - score {item['score']}"
            f"{fmt_price(prices.get(item['sym']))}"
        )
    return "\n".join(lines)


def project_price(sym: str, current_price) -> str:
    """Return a formatted projection block for sym. '' if no basis."""
    p = PROJECTIONS.get(sym)
    if not p:
        return ""
    lines = [f"  Basis: {p['basis']}"]
    if current_price is not None:
        for label, pct in p.get("pct_scenarios", []):
            try:
                target = float(current_price) * (1.0 + float(pct))
                lines.append(f"  {label}: ${target:,.2f} ({pct:+.0%})")
            except (TypeError, ValueError):
                lines.append(f"  {label}: (price unavailable)")
    for label, target in (p.get("absolute") or {}).items():
        try:
            lines.append(f"  {label}: ${float(target):,.0f}")
        except (TypeError, ValueError):
            lines.append(f"  {label}: (invalid target)")
    if not lines[1:]:
        lines.append("  (no numeric scenario available)")
    lines.append(f"  Source: {p['source']}")
    lines.append(f"  Caveat: {p['caveat']}")
    return "\n".join(lines)


def build_alert_body(top, prices, change, old_syms) -> str:
    parts = [format_list(top, prices)]
    if change["entered"]:
        parts.append(f"\nENTERED: {', '.join(change['entered'])}")
    if change["exited"]:
        parts.append(f"EXITED: {', '.join(change['exited'])}")
    if change["reordered"]:
        parts.append("\nRANK ORDER CHANGED (same constituents)")

    proj_blocks = []
    for item in top:
        sym = item["sym"]
        if sym in PROJECTIONS:
            px = (prices.get(sym) or {}).get("usd")
            block = project_price(sym, px)
            if block:
                proj_blocks.append(f"\n{sym}:\n{block}")
    if proj_blocks:
        parts.append("\n-- 2027 SCENARIO PROJECTIONS --" + "".join(proj_blocks))

    parts.append(f"\nPrevious: {', '.join(old_syms) if old_syms else '(none)'}")
    parts.append(f"Timestamp: {datetime.now(timezone.utc).isoformat()}")
    parts.append(
        "\nScoring: buyback(30)+inst(20)+unlock(20)+adoption(15)+narrative(15). "
        "DQ caps at 20."
    )
    return "\n".join(parts)


# ─────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────
def main() -> int:
    parser = argparse.ArgumentParser(description="Top 10 Crypto List Alert")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print only; do not publish or save state")
    parser.add_argument("--force", action="store_true",
                        help="Publish even if the list is unchanged")
    args = parser.parse_args()

    print(f"[run] {datetime.now(timezone.utc).isoformat()}")

    ranked = rank_universe()
    top = ranked[:TOP_N]
    new_syms = [x["sym"] for x in top]

    state = load_state()
    old_syms = state.get("last_top10", [])
    if not isinstance(old_syms, list):
        old_syms = []

    change = detect_change(old_syms, new_syms)
    print(f"[state] old={old_syms}")
    print(f"[state] new={new_syms}")
    print(f"[change] {change}")

    prices = fetch_prices(new_syms)
    print(format_list(top, prices))

    should_alert = change["changed"] or args.force
    if not should_alert:
        print("[noop] list unchanged - no alert sent.")
        if not args.dry_run:
            state["last_run"] = datetime.now(timezone.utc).isoformat()
            save_state(state)
        return 0

    if change["entered"]:
        title = f"TOP 10 - ENTERED: {', '.join(change['entered'][:3])}"
        focus_sym = change["entered"][0]
    elif change["exited"]:
        title = f"TOP 10 - EXITED: {', '.join(change['exited'][:3])}"
        focus_sym = change["exited"][0]
    elif change["reordered"]:
        title = "TOP 10 - RANK REORDERED"
        focus_sym = new_syms[0] if new_syms else ""
    else:
        title = "TOP 10 CRYPTO - FORCED"
        focus_sym = new_syms[0] if new_syms else ""

    id_by_sym = {a["sym"]: a["id"] for a in UNIVERSE}
    focus_id = id_by_sym.get(focus_sym, "")

    body = build_alert_body(top, prices, change, old_syms)
    print("[alert]\n" + body)

    prio = 4 if (change["entered"] or change["exited"] or args.force) else 3
    tags = (["chart_with_upwards_trend"] if change["entered"]
            else ["chart_with_downwards_trend"] if change["exited"]
            else ["arrows_counterclockwise"] if change["reordered"]
            else ["robot"])

    if args.dry_run:
        print("[dry-run] alert not published.")
        return 0

    delivered = publish_ntfy(title, body, priority=prio, tags=tags, coin_id=focus_id)
    if delivered:
        state["last_top10"] = new_syms
        state["last_run"] = datetime.now(timezone.utc).isoformat()
        hist = state.get("history", [])
        if not isinstance(hist, list):
            hist = []
        hist.append({
            "ts": state["last_run"],
            "top10": new_syms,
            "change": change,
        })
        state["history"] = hist[-MAX_HISTORY:]
        save_state(state)
    else:
        print("[warn] skipping state update so alert retries on next run.")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("[interrupted]")
        sys.exit(130)
    except Exception as e:
        print(f"[fatal] {type(e).__name__}: {e}")
        sys.exit(1)
