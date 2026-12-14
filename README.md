# Automated Crypto & Macro Intelligence Stack

24/7 cloud-automated multi-chain crypto scanners, conviction rotation tracking, and institutional macro event alerts powered by **GitHub Actions** and pushed in real time via **ntfy.sh**.

---

## Active Alert Systems

| System | Script | `ntfy.sh` Topic | State File(s) | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **Crypto Launch Scanner (v2)** | `crypto_scanner.py` | `gordo-crypto-alerts-8841` | `watchlist_state.json`<br>`alerted_tokens.txt` | Two-stage (`WATCH` -> `BUY NOW` / `CANCELLED`) early-launch filter across Solana, Ethereum, BSC, Polygon, and Base. |
| **Institutional Macro Alpha Bot (v2)** | `macro_alert_github.py` | `gordo_macro_alpha_8842` | `macro_alert_state.json`<br>`seen_announcements.json` | Monitors Fed, SEC, and institutional crypto RSS feeds with regex + Gemini 2.5 Flash classification and a 30-day anti-chasing filter. |
| **Multi-Chain Breakout Screener (v3)** | `breakout_scanner.py` | `gordo-crypto-alerts-8843` | `breakout_state_v2.json` | 4H candle resistance breakout + follow-through confirmation across 7 chains with DeFiLlama TVL/revenue verification. |
| **Top 10 Conviction Rotation (v2)** | `top10_alert.py` | `gordo-top10-conviction-8844` | `top10_state.json` | Weighted conviction scoring (`buyback`, `institutional`, `unlocks`, `adoption`, `narrative`) with 2027 scenario projections. |

---

## Key Safety & Quality Gates

* **Early-Launch Scanner (`crypto_scanner.py`)**:
  * **Age**: 2h–48h initial discovery; re-screened at 24h (`>= 80%` peak liquidity retention required for `BUY NOW`).
  * **Security**: RugCheck (Solana) & GoPlus (EVM) checks for mint/freeze authority, honeypots, source verification, `<= 10%` tax, `< 30%` top-10 holders, and `>= 80%` locked/burned LP.
  * **Behavior**: Anti-wash-trading `Vol/Liq` bounds (`0.5x–8.0x`), buy/sell ratio balance, and verified X/Telegram links.
* **4H Breakout Screener (`breakout_scanner.py`)**:
  * **Maturity & Size**: Age `>= 7 days`, Liquidity `>= $75k`, 24h Volume `>= $100k`, FDV `$250k–$50M`.
  * **Structure**: Closed 4H candle breaking 7-day resistance in top 30% of candle range, `>= 1.8x` 7-day average volume, `EMA20 > EMA50`, rising OBV, and confirmation follow-through within 12 hours.
  * **Strict Security**: `< 18%` top-10 holders, `< 5%` single wallet, `>= 90%` locked/burned LP, `<= 5%` tax, and `< 6%` simulated `$1,000` slippage.

---

## Mobile & Desktop `ntfy` Setup

1. Subscribe to all four topics in the **ntfy** mobile app and web dashboard (`ntfy.sh/app`).
2. On mobile, open each topic's **Subscription settings** and keep **Instant delivery** turned **ON** (and disable battery optimization for the `ntfy` app).
3. Every notification includes one-tap **Action Buttons** (**DEX Screener**, **Security Audit**, **Read Article**, or **CoinGecko**).

---

## Maintenance & Manual Commands

* **Force a Top 10 Conviction Snapshot**:
  ```bash
  python top10_alert.py --force
  ```
* **Dry-Run Top 10 Conviction (No Alert / No State Save)**:
  ```bash
  python top10_alert.py --dry-run
  ```
* **Reset Any Scanner's History**: Replace the contents of its `.json` state file with `{}` (or clear `alerted_tokens.txt`) and commit changes on GitHub.
