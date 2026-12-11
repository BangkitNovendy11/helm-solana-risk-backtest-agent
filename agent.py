#!/usr/bin/env python3
"""HELM — Solana Position Risk & Backtest Agent (CLI).

Usage:
    python3 agent.py BONK                 # risk report + backtest for a ticker
    python3 agent.py <mint address>       # same, for a Solana mint
    python3 agent.py <wallet address>     # holdings + concentration report
    python3 agent.py --watchlist watchlist.txt   # reports for every line
    python3 agent.py BONK --capital 5000  # size suggestions for a $5,000 portfolio

No keys required (CoinGecko public tier + public Solana RPC).
Set COINGECKO_API_KEY for higher limits, SOLANA_RPC_URL for a custom RPC.
Read-only: HELM never sends a transaction, never touches a wallet,
never asks for a private key.
"""
import argparse
import sys

from helm.agent import AgentError, HelmAgent


def main():
    parser = argparse.ArgumentParser(
        description="HELM — Solana position risk & backtest agent")
    parser.add_argument("query", nargs="?",
                        help="ticker, Solana mint address, or wallet address")
    parser.add_argument("--watchlist",
                        help="file with one ticker/mint/wallet per line")
    parser.add_argument("--out", default="reports",
                        help="output directory for reports")
    parser.add_argument("--capital", type=float, default=1000.0,
                        help="portfolio capital in USD for position sizing "
                             "(default 1000)")
    parser.add_argument("--days", type=int, default=30,
                        help="backtest window in days (default 30)")
    parser.add_argument("--quiet", action="store_true",
                        help="less console output")
    args = parser.parse_args()

    if not args.query and not args.watchlist:
        parser.error("give a ticker/mint/wallet or --watchlist")

    agent = HelmAgent(out_dir=args.out, capital=args.capital, days=args.days)
    queries = []
    if args.watchlist:
        with open(args.watchlist) as f:
            queries = [ln.strip() for ln in f
                       if ln.strip() and not ln.startswith("#")]
    if args.query:
        queries.append(args.query)

    failed = 0
    for q in queries:
        try:
            result, path = agent.run(q, verbose=not args.quiet)
            if isinstance(result, dict) and "risk_verdict" in result:
                print(f"{result['symbol']}: RISK {result['risk_verdict']} "
                      f"{result['risk_score']}/100 -> {path}")
            else:
                n = len(result.get("holdings") or [])
                print(f"wallet {q[:8]}...: {n} token holdings -> {path}")
        except AgentError as exc:
            print(f"{q}: ERROR — {exc}", file=sys.stderr)
            failed += 1
        except Exception as exc:  # keep the batch going; report the failure
            print(f"{q}: ERROR — {type(exc).__name__}: {exc}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
