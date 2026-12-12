"""CoinGecko API client for HELM.

Works on three tiers, picked automatically from the key you give it:

  no key        public tier  -> api.coingecko.com, calls spaced >=2s
  Demo key      free key     -> api.coingecko.com + x-cg-demo-api-key
  Pro/Analyst   paid key     -> pro-api.coingecko.com + x-cg-pro-api-key
                (key starts with "CG-"; sending it to the public host is
                rejected with error 10010, so the host must switch too)

Every market number HELM reports — prices, volatility, drawdown, spread,
backtest inputs — comes through this module, so each figure is traceable
to a live CoinGecko response. Retries use exponential backoff on HTTP 429.
The key is read from COINGECKO_API_KEY and is never logged or written to
any report.
"""
import os
import time

import requests

PUBLIC_BASE_URL = "https://api.coingecko.com/api/v3"
PRO_BASE_URL = "https://pro-api.coingecko.com/api/v3"
USER_AGENT = "HELM-Solana-Position-Risk-Agent/1.0 (+https://github.com/BangkitNovendy11)"


class CoinGeckoError(Exception):
    pass


class CoinGeckoClient:
    def __init__(self, api_key=None, min_interval=None, timeout=25):
        self.api_key = api_key or os.environ.get("COINGECKO_API_KEY", "")
        # Pro/Analyst keys start with "CG-" and only work on the pro host.
        self.is_pro = self.api_key.startswith("CG-")
        self.base_url = PRO_BASE_URL if self.is_pro else PUBLIC_BASE_URL
        self.tier = ("pro" if self.is_pro
                     else "demo" if self.api_key else "public")
        if min_interval is None:
            # Analyst allows 500 req/min; public/demo need gentle spacing.
            min_interval = 0.25 if self.is_pro else 2.0
        self.min_interval = min_interval
        self.timeout = timeout
        self.rate_limited = False
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        if self.api_key:
            header = "x-cg-pro-api-key" if self.is_pro else "x-cg-demo-api-key"
            self.session.headers.update({header: self.api_key})
        self._last_call = 0.0

    def _get(self, path, params=None, retries=3):
        for attempt in range(retries):
            wait = self.min_interval - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                resp = self.session.get(
                    self.base_url + path, params=params or {},
                    timeout=self.timeout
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

        days=30 returns daily points — the raw input for HELM's
        volatility, drawdown and backtest math.
        """
        return self._get(
            f"/coins/{coin_id}/market_chart",
            {"vs_currency": "usd", "days": days},
        )

    def ohlc(self, coin_id, days=30):
        """OHLC candles [[ms, open, high, low, close], ...].

        days=30 gives 4-hour candles — intraday highs/lows that daily
        closes hide, used for the true peak-to-trough drawdown and ATR.
        """
        return self._get(
            f"/coins/{coin_id}/ohlc",
            {"vs_currency": "usd", "days": days},
        ) or []

    def tickers(self, coin_id):
        """Exchange tickers for a coin: per-market bid/ask spread and
        converted USD volume — the raw input for HELM's liquidity read
        (median spread, market count, volume concentration)."""
        data = self._get(
            f"/coins/{coin_id}/tickers",
            {"include_exchange_logo": "false", "depth": "false"},
        ) or {}
        return data.get("tickers") or []

    def token_prices_solana(self, mint_addresses):
        """Live USD prices for Solana mints.

        The public/demo tiers allow ONE contract address per call
        (error 10012 otherwise); Pro/Analyst allows batches. Chunking
        is handled here so callers just pass every mint they have.
        """
        chunk = 50 if self.is_pro else 1
        prices = {}
        mints = list(mint_addresses)
        for i in range(0, len(mints), chunk):
            batch = mints[i:i + chunk]
            data = self._get(
                "/simple/token_price/solana",
                {"contract_addresses": ",".join(batch),
                 "vs_currencies": "usd",
                 "include_24hr_change": "true"},
            ) or {}
            prices.update(data)
        return prices
