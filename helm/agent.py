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
from .stats import (atr_pct, daily_prices, intraday_max_drawdown_pct,
                    max_drawdown_pct, median, volatility_annualised_pct,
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
            f"{self.days}d history ({self.cg.tier} tier) ...")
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

        # Intraday truth from OHLC candles (4h at days=30): the worst
        # peak-to-trough a holder sat through, plus ATR as a second
        # volatility read. Best effort — absence never blocks the report.
        candles = []
        try:
            candles = self.cg.ohlc(coin["id"], days=min(self.days, 30))
        except CoinGeckoError as exc:
            log(f"[execute] ohlc unavailable: {exc}")
        dd_intra = intraday_max_drawdown_pct(candles)
        stats["drawdown_intraday_pct"] = (round(dd_intra, 2)
                                          if dd_intra is not None else None)
        atr = atr_pct(candles)
        stats["atr_pct"] = round(atr, 2) if atr is not None else None
        stats["ohlc_candles"] = len(candles)

        # Liquidity from exchange tickers: median bid-ask spread across
        # live (non-stale, non-anomalous) markets, market count, and how
        # concentrated volume is in the single biggest market.
        liquidity = {}
        try:
            tickers = self.cg.tickers(coin["id"])
        except CoinGeckoError as exc:
            tickers = []
            log(f"[execute] tickers unavailable: {exc}")
        live = [t for t in tickers
                if not t.get("is_stale") and not t.get("is_anomaly")]
        spreads = [t["bid_ask_spread_percentage"] for t in live
                   if t.get("bid_ask_spread_percentage") is not None]
        vols = [((t.get("converted_volume") or {}).get("usd") or 0)
                for t in live]
        if spreads:
            liquidity["median_spread_pct"] = round(median(spreads), 4)
        liquidity["markets"] = len(live)
        if vols and sum(vols) > 0:
            liquidity["top_market_volume_share_pct"] = round(
                max(vols) / sum(vols) * 100, 1)
            top = live[vols.index(max(vols))]
            liquidity["top_market"] = (top.get("market") or {}).get("name")
        stats.update(liquidity)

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
              "drawdown_30d_pct": stats["max_drawdown_pct"],
              "drawdown_intraday_pct": stats.get("drawdown_intraday_pct"),
              "median_spread_pct": stats.get("median_spread_pct"),
              "cg_tier": self.cg.tier}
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
            # One batched call on Pro/Analyst; the client falls back to
            # one mint per call on public/demo (error 10012 limit).
            try:
                prices = self.cg.token_prices_solana(mints)
            except CoinGeckoError as exc:
                log(f"[execute] price fetch failed: {exc}")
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
