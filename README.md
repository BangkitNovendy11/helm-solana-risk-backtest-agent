# HELM — Solana Position Risk & Backtest Agent

> **Give it a token — or a wallet. It tells you how big the position may
> be, and what history says about how to enter it.**

HELM is an autonomous trading-risk agent for Solana. Given a ticker, a mint
address, or a **wallet address**, it plans its own data gathering, pulls
**live market data and 30-day history from the CoinGecko API**, reads mint
facts — or a wallet's whole position list — **directly from Solana RPC**,
scores the risk against a fixed, transparent rule set, sizes the position
with a published formula, and **backtests three entry rules on the same
30-day history**. Every figure links to the data behind it.

Built for the **Long Tail hackathon — Trading & Financial Markets with
CoinGecko Data** (CoinGecko × Superteam Earn), 1–15 Dec 2026. Built entirely
during the hackathon; this is a new project, not a re-skin of anything
existing.

![HELM terminal run](docs/screenshot-terminal.png)
![HELM report](docs/screenshot-report.png)

## What it does

```
$ python3 agent.py BONK
[plan] resolving 'BONK' ...
[plan] -> Bonk (CoinGecko: yes, mint: DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263)
[execute] fetching live CoinGecko market data + 30d history ...
[execute] reading mint account from Solana RPC ...
[iterate] scoring risk + sizing position ...
[iterate] backtesting 3 entry rules over 31 days ...
[done] report -> reports/report-bonk.md
BONK: RISK MODERATE 37.6/100 -> reports/report-bonk.md
```

The report answers the questions that actually lose traders money:

- **How risky is this, in one number?** — risk score 0–100 (LOW / MODERATE /
  HIGH / EXTREME) from volatility, drawdowns (daily closes *and* intraday
  OHLC extremes), liquidity (volume/mcap + median bid-ask spread across
  exchanges), size and the on-chain authorities.
- **How big is too big?** — a suggested max allocation for your capital,
  capped two ways: a risk-score cap and a volatility cap (one average bad
  day may cost at most 2% of the whole portfolio). The formula is printed
  in the report.
- **How should I have entered?** — a 30-day backtest of lump sum vs equal
  DCA vs volatility-scaled DCA on the same $1,000, with final value,
  return, max drawdown and fees for each. No look-ahead, fees stated.
- **Can the supply be inflated / balances frozen?** — mint and freeze
  authority from Solana RPC.
- **Is this wallet over-concentrated?** — wallet mode lists every SPL
  holding priced live, totals the value, and reports the HHI
  concentration index and the top holding's share.

## Quick start

```bash
git clone <repo-url>
cd long-tail-trading
pip install -r requirements.txt

# One token (ticker or mint address) — risk report + backtest
python3 agent.py BONK
python3 agent.py DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263

# A wallet address — holdings + concentration report
python3 agent.py BJE5MMbqXjVwjAF7oxwPYXnTXDyspzZyt4vwenNw5ruG

# Size suggestions for a $5,000 portfolio
python3 agent.py SOL --capital 5000

# A whole list, autonomously
python3 agent.py --watchlist watchlist.txt
```

No API key required. Reports land in `reports/` as Markdown (+ a JSON
summary next to each report).

## How CoinGecko API is used

CoinGecko data is the core of the product — the risk score, the sizing and
the backtest cannot exist without it:

| Call | What it powers |
|---|---|
| `GET /search` | Resolving a ticker to a CoinGecko coin |
| `GET /coins/{id}` | Price, market cap, FDV, volume, 24h/7d/30d changes, ATH, supply, rank |
| `GET /coins/solana/contract/{address}` | Resolving a Solana mint to a coin (and naming wallet holdings) |
| `GET /coins/{id}/market_chart?days=30` | Daily prices: volatility, drawdown, and the backtest input |
| `GET /coins/{id}/ohlc?days=30` | 4-hour candles: true intraday peak-to-trough drawdown + ATR |
| `GET /coins/{id}/tickers` | Per-exchange bid-ask spreads + volume: median spread, market count, volume concentration |
| `GET /simple/token_price/solana` | Live USD prices for every token in a wallet (batched on Pro/Analyst; one mint per call on public/demo) |

Calls are spaced to respect the tier's limits, with exponential backoff
on HTTP 429. An optional `COINGECKO_API_KEY` raises the limits — see
`.env.example`. The tier is detected from the key itself: a Pro/Analyst
key (starts with `CG-`) automatically routes to
`pro-api.coingecko.com` with the `x-cg-pro-api-key` header and unlocks
batched wallet pricing; a Demo key stays on the public host. **Never
commit a real key.**

Data attribution: every figure in a report links to its CoinGecko coin page,
per the [CoinGecko attribution guide](https://brand.coingecko.com).

## How Solana is used

Solana is not a label on this project — the on-chain reads decide both
modes:

- `getAccountInfo` (parsed) on the mint: **decimals, mint authority,
  freeze authority** — the two flags that catch most rugs.
- `getTokenSupply`: on-chain supply, cross-checked against CoinGecko's
  circulating/total supply.
- `getTokenAccountsByOwner` (parsed): **a wallet's full SPL position
  list** — the input to the holdings and concentration report.
- `getBalance`: native SOL balance, priced live via CoinGecko.

Read-only throughout: HELM never sends a transaction, never touches a
wallet, never asks for a private key.

## How the agent operates autonomously

HELM runs a plan → execute → iterate loop with no human in the middle:

1. **Plan.** It resolves the input itself: ticker → CoinGecko search → coin;
   mint address → CoinGecko contract lookup; wallet address → it checks
   whether the address is a mint or owns token accounts, and picks token
   mode or wallet mode accordingly. It picks which sources to consult
   based on what it found.
2. **Execute.** It fetches market data, 30-day history, on-chain mint
   facts or wallet holdings, and prices every holding — cross-checking the
   same fact across sources (e.g. supply from CoinGecko vs Solana RPC).
3. **Iterate.** It scores the risk against the fixed rule set in
   `helm/risk.py`, sizes the position, backtests the three entry rules in
   `helm/backtest.py`, writes the sourced report, and — in `--watchlist`
   mode — moves on to the next input by itself. Anything it could not
   fetch is marked `n/a` or "unavailable", never invented.

## Example reports

Generated live on 12 Dec 2026 (in `reports/`, CoinGecko Pro/Analyst tier):

| Input | Result | Why it matters |
|---|---|---|
| SOL | MODERATE 34.8/100, max $68.68 of $1,000 | 5.2%/day vol, 0.02% median spread; lump sum $711 vs DCA $859 in 30d |
| JUP | MODERATE 39.7/100, max $64.27 of $1,000 | 6.1%/day vol, −37.9% intraday drawdown; vol-scaled DCA best ($874 of $1,000) |
| BONK | MODERATE 40.7/100, max $63.37 of $1,000 | 111%/yr vol, −40.9% intraday drawdown, 0.52% median spread; DCA beat lump sum by ~$212 |
| Wallet `BJE5MMbq…` (USDC mint authority) | 7 holdings, $9.31 priced (USDC), HHI 10,000 | Fully concentrated in one priced holding; 6 holdings unpriced/unlisted |

## Demo video

`demo/helm-demo.mp4` (≤3 min) — a real run: BONK risk report + backtest,
then the wallet report for a public address.

## Project structure

```
agent.py                  CLI entry point
helm/
  agent.py                orchestration: plan -> execute -> iterate
  coingecko.py            CoinGecko client (rate-limit aware)
  solana.py               Solana RPC client (read-only)
  stats.py                volatility / drawdown math (pure functions)
  backtest.py             lump sum vs DCA vs vol-scaled DCA
  risk.py                 risk score + position sizing + HHI
  report.py               report builder (every figure sourced)
reports/                  example reports generated live
tests/test_smoke.py       end-to-end smoke test (live APIs)
watchlist.txt             sample watchlist
demo/                     demo video + frame generator
docs/                     screenshots
```

## Tests

```bash
python3 tests/test_smoke.py   # runs HELM on BONK against the live APIs
```

## License

MIT — see [LICENSE](LICENSE).

---

*HELM is automated research, not financial advice. Verify before putting money in.*
*Market data: [CoinGecko API](https://www.coingecko.com/en/api).*
