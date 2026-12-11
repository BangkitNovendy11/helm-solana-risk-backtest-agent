"""Solana RPC client for HELM (read-only). No keys, no transactions, no wallet.

Primary RPC: api.mainnet-beta.solana.com (needs a non-browser User-Agent).
Fallback for getAccountInfo: solana-rpc.publicnode.com.
"""
import os

import requests

DEFAULT_RPC = "https://api.mainnet-beta.solana.com"
FALLBACK_RPC = "https://solana-rpc.publicnode.com"
USER_AGENT = "helm-agent/1.0"


class SolanaError(Exception):
    pass


class SolanaClient:
    def __init__(self, rpc_url=None, timeout=25):
        self.rpc_url = rpc_url or os.environ.get("SOLANA_RPC_URL", DEFAULT_RPC)
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        )

    def _call(self, url, method, params):
        resp = self.session.post(
            url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=self.timeout,
        )
        data = resp.json()
        if "error" in data:
            raise SolanaError(f"{method}: {data['error']}")
        return data.get("result")

    def _call_with_fallback(self, method, params):
        try:
            return self._call(self.rpc_url, method, params)
        except Exception:
            if method == "getAccountInfo":
                return self._call(FALLBACK_RPC, method, params)
            raise

    def mint_info(self, mint):
        """Parsed mint account: decimals, mint/freeze authority, supply flag.

        Returns None if the address is not an SPL token mint.
        """
        result = self._call_with_fallback(
            "getAccountInfo", [mint, {"encoding": "jsonParsed"}]
        )
        if not result or not result.get("value"):
            return None
        data = result["value"]["data"]
        if isinstance(data, str) or data.get("program") != "spl-token":
            return None
        info = data["parsed"]["info"]
        # A real mint always carries an integer `decimals`. An address
        # whose parsed info lacks it (e.g. an authority PDA) is not a mint.
        if info.get("decimals") is None:
            return None
        return {
            "decimals": info.get("decimals"),
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "is_initialized": info.get("isInitialized"),
            "slot": result.get("context", {}).get("slot"),
        }

    def token_supply(self, mint):
        """On-chain total supply (uiAmount) or None."""
        result = self._call(self.rpc_url, "getTokenSupply", [mint])
        if not result or not result.get("value"):
            return None
        return result["value"].get("uiAmount")

    def token_accounts_by_owner(self, owner, limit=100):
        """All SPL token accounts owned by `owner` (parsed).

        Returns a list of {mint, ui_amount, decimals, account} with
        zero-balance accounts dropped. This is how wallet mode discovers
        a position list without ever asking for a key or a signature.
        """
        result = self._call(
            self.rpc_url,
            "getTokenAccountsByOwner",
            [
                owner,
                {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"},
                {"encoding": "jsonParsed"},
            ],
        )
        if not result or not result.get("value"):
            return []
        holdings = []
        for entry in result["value"]:
            info = (entry.get("account") or {}).get("data", {}).get("parsed", {}).get("info") or {}
            token_amount = info.get("tokenAmount") or {}
            amount = float(token_amount.get("uiAmount") or 0)
            if amount <= 0:
                continue
            holdings.append(
                {
                    "mint": info.get("mint"),
                    "ui_amount": amount,
                    "decimals": token_amount.get("decimals"),
                    "account": entry.get("pubkey"),
                }
            )
        return holdings[:limit]

    def sol_balance(self, owner):
        """Native SOL balance in SOL (or None)."""
        result = self._call(self.rpc_url, "getBalance", [owner])
        if not result or result.get("value") is None:
            return None
        return result["value"] / 1_000_000_000
