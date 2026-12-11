"""CoinGecko public API client for HELM (works without a key; optional
Demo/Pro key via COINGECKO_API_KEY).

Every market number HELM reports — prices, volatility, drawdown, backtest
inputs — comes through this module, so each figure is traceable to a live
CoinGecko response. Free public tier only by default; calls are spaced
>=2s apart with exponential backoff on HTTP 429.
"""
import os
import time

import requests

BASE_URL = "https://api.coingecko.com/api/v3"
USER_AGENT = "HELM-Solana-Position-Risk-Agent/1.0 (+https://github.com/BangkitNovendy11)"


class CoinGeckoError(Exception):
    pass


class CoinGeckoClient:
    def __init__(self, api_key=None, min_interval=2.0, timeout=25):
        self.api_key = api_key or os.environ.get("COINGECKO_API_KEY", "")
        self.min_interval = min_interval
        self.timeout = timeout
        self.rate_limited = False
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        if self.api_key:
            header = (
                "x-cg-pro-api-key"
                if self.api_key.startswith("CG-")
                else "x-cg-demo-api-key"
            )
            self.session.headers.update({header: self.api_key})
        self._last_call = 0.0

    def _get(self, path, params=None, retries=3):
        for attempt in range(retries):
            wait = self.min_interval - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                resp = self.session.get(
                    BASE_URL + path, params=params or {}, timeout=self.timeout
                )
            except requests.RequestException as exc:
                if attempt == retries - 1:
                    raise CoinGeckoError(f"network error on {path}: {exc}")
                time.sleep(2 ** attempt)
                continue
            self._last_call = time.time()
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429:
                self.rate_limited = True
            if resp.status_code in (429, 500, 502, 503) and attempt < retries - 1:
                time.sleep(15 * (attempt + 1))
                continue
            if resp.status_code == 404:
                return None
            raise CoinGeckoError(
                f"{path} -> HTTP {resp.status_code}: {resp.text[:200]}"
            )
        raise CoinGeckoError(f"{path} failed after {retries} retries")

    def ping(self):
        return self._get("/ping")

    def search(self, query):
        return self._get("/search", {"query": query}) or {}

    def coin_by_id(self, coin_id):
        return self._get(
            f"/coins/{coin_id}",
            {
                "localization": "false",
                "tickers": "false",
                "market_data": "true",
                "community_data": "false",
                "developer_data": "false",
                "sparkline": "false",
            },
        )

    def coin_by_contract(self, platform, address):
        """Resolve a token contract address to a CoinGecko coin
        (Solana: platform='solana')."""
        return self._get(f"/coins/{platform}/contract/{address}")

    def market_chart(self, coin_id, days=30):
        """Daily prices / market caps / volumes for `days` back.

        days=30 on the free tier returns daily points — the raw input for
        HELM's volatility, drawdown and backtest math.
        """
        return self._get(
            f"/coins/{coin_id}/market_chart",
            {"vs_currency": "usd", "days": days},
        )

    def token_prices_solana(self, mint_addresses):
        """Live USD prices for Solana mints, one call for many tokens.

        Used by wallet mode: price every holding from a single response.
        """
        joined = ",".join(mint_addresses)
        return self._get(
            "/simple/token_price/solana",
            {"contract_addresses": joined, "vs_currencies": "usd",
             "include_24hr_change": "true"},
        ) or {}
