"""HELM — Solana Position Risk & Backtest Agent.

Autonomous loop per input:
  plan    -> resolve the input: wallet address, mint address, or ticker
  execute -> fetch live CoinGecko market data + 30d history, Solana
             on-chain facts (mint authority / freeze / supply, or the
             wallet's token accounts), then compute stats
  iterate -> risk score + position size + backtest, write the report,
             move to the next input on its own (watchlist mode)

Modes:
  token mode  -> risk report + 30-day backtest for one token
  wallet mode -> holdings + concentration report for one wallet
The agent decides which mode from the input itself: if the address owns
token accounts, it is a wallet; if it is a token mint, it is a token.
"""
import json
import os
import re
from datetime import datetime, timezone

from .backtest import backtest
from .coingecko import CoinGeckoClient, CoinGeckoError
from .report import build_token_report, build_wallet_report
from .risk import portfolio_concentration, score_position, suggest_position_size
from .solana import SolanaClient
from .stats import (daily_prices, max_drawdown_pct, volatility_annualised_pct,
                    volatility_daily_pct)

BASE58_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
WALLET_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"


class AgentError(Exception):
    pass


class HelmAgent:
    def __init__(self, coingecko=None, solana=None, out_dir="reports",
                 capital=1000.0, days=30):
        self.cg = coingecko or CoinGeckoClient()
        self.sol = solana or SolanaClient()
        self.out_dir = out_dir
        self.capital = capital
        self.days = days
        os.makedirs(out_dir, exist_ok=True)

    # --- planning: resolve input ---
    def resolve_token(self, query):
        """Returns (coin_data_or_None, mint_or_None, display_name)."""
        query = query.strip()
        if BASE58_RE.match(query):
            coin = None
            try:
                coin = self.cg.coin_by_contract("solana", query)
            except CoinGeckoError:
                coin = None
            if coin:
                return coin, query, coin.get("name") or query
            return None, query, query
        results = self.cg.search(query)
        coins = results.get("coins", []) if results else []
        if not coins:
            raise AgentError(
                f"No CoinGecko match for '{query}' and it is not a mint address.")
        q = query.lower()
        pick = next((c for c in coins if c.get("symbol", "").lower() == q), coins[0])
        coin = self.cg.coin_by_id(pick["id"])
        if not coin:
            raise AgentError(f"CoinGecko coin '{pick['id']}' could not be loaded.")
        mint = (coin.get("platforms") or {}).get("solana")
        return coin, mint, coin.get("name") or pick.get("name")

    # --- execution: token mode ---
    def run_token(self, query, verbose=True):
        def log(msg):
            if verbose:
                print(msg)

        log(f"[plan] resolving '{query}' ...")
        coin, mint, name = self.resolve_token(query)
        log(f"[plan] -> {name} (CoinGecko: {'yes' if coin else 'no'}, "
            f"mint: {mint or 'n/a'})")
        if not coin:
            raise AgentError(f"'{query}' is not listed on CoinGecko — "
                             "HELM needs CoinGecko history to backtest.")

        log("[execute] fetching live CoinGecko market data + "
            f"{self.days}d history ...")
        chart = None
        try:
            chart = self.cg.market_chart(coin["id"], days=self.days)
        except CoinGeckoError as exc:
            log(f"[execute] market_chart failed: {exc}")
        prices = daily_prices((chart or {}).get("prices"))
        stats = {
            "vol_daily_pct": (round(volatility_daily_pct(prices), 2)
                              if len(prices) >= 2 and volatility_daily_pct(prices) is not None else None),
            "vol_annual_pct": (round(volatility_annualised_pct(prices), 1)
                               if len(prices) >= 2 and volatility_annualised_pct(prices) is not None else None),
            "max_drawdown_pct": (round(max_drawdown_pct(prices), 2)
                                 if prices else None),
        }

        onchain = None
        onchain_supply = None
        if mint:
            log("[execute] reading mint account from Solana RPC ...")
            try:
                onchain = self.sol.mint_info(mint)
            except Exception as exc:
                log(f"[execute] mint_info unavailable: {exc}")
            try:
                onchain_supply = self.sol.token_supply(mint)
            except Exception:
                pass

        ev = {"coingecko": coin, "mint": mint, "name": name,
              "symbol": coin.get("symbol"), "onchain": onchain,
              "onchain_supply": onchain_supply, "stats": stats,
              "vol_daily_pct": stats["vol_daily_pct"],
              "vol_annual_pct": stats["vol_annual_pct"],
              "drawdown_30d_pct": stats["max_drawdown_pct"]}
        log("[iterate] scoring risk + sizing position ...")
        score, verdict, components, flags = score_position(ev)
        ev.update({"risk_score": score, "risk_verdict": verdict,
                   "risk_components": components, "risk_flags": flags})
        ev["sizing"] = suggest_position_size(score, stats["vol_daily_pct"],
                                             self.capital)

        log(f"[iterate] backtesting 3 entry rules over {len(prices)} days ...")
        bt = None
        try:
            bt = backtest((chart or {}).get("prices"), budget=1000.0)
        except Exception as exc:
            log(f"[iterate] backtest unavailable: {exc}")
        ev["backtest"] = bt

        path, summary = build_token_report(ev, self.out_dir)
        log(f"[done] report -> {path}")
        return summary, path

    # --- execution: wallet mode ---
    def run_wallet(self, owner, verbose=True):
        def log(msg):
            if verbose:
                print(msg)

        log(f"[plan] wallet mode for {owner[:8]}... — reading token accounts ...")
        holdings_raw = self.sol.token_accounts_by_owner(owner)
        sol_bal = None
        try:
            sol_bal = self.sol.sol_balance(owner)
        except Exception:
            pass
        log(f"[execute] found {len(holdings_raw)} non-empty token accounts")
        mints = [h["mint"] for h in holdings_raw if h.get("mint")]
        prices = {}
        if mints:
            # CoinGecko free tier allows ONE contract address per
            # /simple/token_price call (error 10012 otherwise) — query
            # each mint separately; the client spaces calls >=2s apart.
            for mint in mints:
                try:
                    prices.update(self.cg.token_prices_solana([mint]))
                except CoinGeckoError as exc:
                    log(f"[execute] price fetch failed for {mint[:8]}: {exc}")
        # Resolve symbols for priced holdings via contract lookup (best effort).
        holdings = []
        for h in holdings_raw:
            p = prices.get(h["mint"]) or {}
            price = p.get("usd")
            holdings.append({
                "mint": h["mint"], "ui_amount": h["ui_amount"],
                "decimals": h["decimals"],
                "symbol": h["mint"][:8] + "...",  # replaced below when known
                "price_usd": price,
                "change_24h_pct": p.get("usd_24h_change"),
                "value_usd": (h["ui_amount"] * price) if price else None,
            })
        # Symbol lookup: one contract call per priced mint, spaced by the
        # client's rate limiter; unpriced mints keep the truncated address.
        for h in holdings:
            if h["price_usd"] is None:
                continue
            try:
                coin = self.cg.coin_by_contract("solana", h["mint"])
                if coin:
                    h["symbol"] = (coin.get("symbol") or h["symbol"]).upper()
            except CoinGeckoError:
                pass
        priced = [h for h in holdings if h.get("value_usd")]
        conc = portfolio_concentration(priced)
        sol_price = None
        if sol_bal:
            try:
                sol_price = (self.cg.coin_by_id("solana") or {}).get(
                    "market_data", {}).get("current_price", {}).get("usd")
            except CoinGeckoError:
                pass
        ev = {"owner": owner, "holdings": holdings,
              "concentration": conc, "sol_balance": sol_bal,
              "sol_price_usd": sol_price}
        path = build_wallet_report(ev, self.out_dir)
        log(f"[done] wallet report -> {path}")
        return ev, path

    # --- top-level dispatch: wallet or token? ---
    def run(self, query, verbose=True):
        query = query.strip()
        if BASE58_RE.match(query):
            # A base58 address is a wallet if it owns token accounts, a
            # token if it is a mint. Check mint first (cheap, decisive
            # when it is one); otherwise treat as wallet.
            try:
                if self.sol.mint_info(query):
                    return self.run_token(query, verbose=verbose)
            except Exception:
                pass
            try:
                accounts = self.sol.token_accounts_by_owner(query)
            except Exception:
                accounts = []
            if accounts:
                return self.run_wallet(query, verbose=verbose)
            # Neither a mint nor a wallet with holdings: still try the
            # token path so the error message names the real problem.
            return self.run_token(query, verbose=verbose)
        return self.run_token(query, verbose=verbose)
