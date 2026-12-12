"""Position risk scoring + sizing for HELM.

Risk score 0-100 (higher = riskier), built from data actually fetched —
a component only fires when its input exists. Verdicts:
  LOW       0-24   | MODERATE 25-49 | HIGH 50-74 | EXTREME 75-100.

Position sizing is deliberately conservative and transparent: the
suggested max allocation for a token is a fixed fraction of the user's
capital that shrinks as risk rises, plus a volatility cap — a position
may never be sized so that one average bad day (1 daily vol) costs more
than 2% of the whole portfolio. The formula is printed in the report,
so anyone can check the number.
"""
import math


def _pct(n):
    return None if n is None else round(float(n), 2)


def score_position(evidence):
    """evidence keys: vol_daily_pct, vol_annual_pct, drawdown_30d_pct,
    ath_drawdown_pct, volume_mcap_ratio, mcap_usd, onchain (mint/freeze
    authority), holders_top10_pct (optional). Returns (score, verdict,
    components, flags)."""
    score = 0.0
    components = []
    flags = []
    cg = evidence.get("coingecko") or {}
    md = cg.get("market_data") or {}
    onchain = evidence.get("onchain") or {}
    vol_d = evidence.get("vol_daily_pct")
    vol_a = evidence.get("vol_annual_pct")
    dd30 = evidence.get("drawdown_30d_pct")
    ath_dd = None
    ath = (md.get("ath") or {}).get("usd")
    price = (md.get("current_price") or {}).get("usd")
    if ath and price:
        ath_dd = (price / ath - 1) * 100
    mcap = md.get("market_cap", {}).get("usd")
    vol24 = md.get("total_volume", {}).get("usd")
    vol_mcap = (vol24 / mcap) if (vol24 and mcap) else None

    def add(points, name, value, text, severity="info"):
        nonlocal score
        score += points
        components.append({"name": name, "points": round(points, 1), "value": value})
        if text:
            flags.append({"severity": severity, "text": text})

    # --- Volatility (0-30 pts): the dominant risk driver ---
    if vol_a is not None:
        pts = min(30.0, vol_a / 200.0 * 30.0)  # 200% annualised vol = full 30
        add(pts, "annualised volatility",
            f"{vol_a:.0f}%/yr",
            f"Annualised volatility {vol_a:.0f}% — a 1-standard-deviation "
            f"yearly move is that large in either direction."
            if vol_a >= 100 else None,
            "warning" if vol_a >= 100 else "info")
    elif vol_d is not None:
        add(min(30.0, vol_d / 10.0 * 30.0), "daily volatility",
            f"{vol_d:.1f}%/day", None)

    # --- Drawdown (0-15 pts): worst of daily-close and intraday OHLC ---
    # Daily closes hide the worst moment inside the day; when OHLC
    # candles were fetched, score the deeper of the two readings.
    dd_intra = evidence.get("drawdown_intraday_pct")
    dd_candidates = [d for d in (dd30, dd_intra) if d is not None]
    if dd_candidates:
        dd_worst = min(dd_candidates)
        pts = min(15.0, abs(dd_worst) / 50.0 * 15.0)
        label = ("30-day max drawdown (intraday OHLC)"
                 if dd_intra is not None and dd_worst == dd_intra
                 and (dd30 is None or dd_intra < dd30)
                 else "30-day max drawdown")
        add(pts, label, f"{dd_worst:.1f}%",
            f"Price fell {abs(dd_worst):.1f}% peak-to-trough in the last "
            "30 days" + (" (intraday low, not just daily closes)."
                         if label.endswith("(intraday OHLC)") else ".")
            if dd_worst <= -25 else None,
            "warning" if dd_worst <= -25 else "info")

    # --- Distance from all-time high (0-10 pts) ---
    if ath_dd is not None:
        pts = min(10.0, abs(ath_dd) / 90.0 * 10.0)
        add(pts, "drawdown from ATH", f"{ath_dd:.1f}%",
            f"Price is {abs(ath_dd):.1f}% below its all-time high."
            if ath_dd <= -80 else None,
            "warning" if ath_dd <= -80 else "info")

    # --- Liquidity (0-15 pts): volume/mcap (0-8) + bid-ask spread (0-7) ---
    # Volume says how much trades; the spread says what an exit actually
    # costs. Both come from CoinGecko (market data + exchange tickers).
    if vol_mcap is not None:
        if vol_mcap < 0.01:
            add(8, "thin trading", f"vol/mcap {vol_mcap:.3f}",
                "24h volume is under 1% of market cap — thin trading, "
                "exits may move the price.", "warning")
        elif vol_mcap < 0.05:
            add(4, "thin trading", f"vol/mcap {vol_mcap:.3f}",
                "24h volume is under 5% of market cap — liquidity is modest.",
                "info")
        else:
            add(0, "thin trading", f"vol/mcap {vol_mcap:.3f}", None)
    spread = evidence.get("median_spread_pct")
    if spread is not None:
        # 0% spread = 0 pts, >=2% median spread = full 7 pts.
        pts = min(7.0, spread / 2.0 * 7.0)
        add(pts, "bid-ask spread (median)", f"{spread:.2f}%",
            f"Median bid-ask spread across exchanges is {spread:.2f}% — "
            "every round trip pays roughly that before price moves."
            if spread >= 0.5 else None,
            "warning" if spread >= 1.0 else "info")

    # --- Size: small caps are riskier (0-10 pts) ---
    if mcap is not None:
        if mcap < 10_000_000:
            add(10, "micro cap", f"${mcap:,.0f}",
                "Micro cap (<$10M) — a single seller can move this a lot.",
                "warning")
        elif mcap < 100_000_000:
            add(5, "small cap", f"${mcap:,.0f}",
                "Small cap (<$100M) — higher volatility than large caps.",
                "info")
        else:
            add(0, "size", f"${mcap:,.0f}", None)

    # --- On-chain authorities (0-20 pts): the rug vectors ---
    if onchain:
        if onchain.get("mint_authority") is not None:
            add(12, "mint authority live", onchain["mint_authority"][:8] + "...",
                "Mint authority is still LIVE — supply can be inflated at "
                "any time.", "critical")
        else:
            add(0, "mint authority", "renounced",
                "Mint authority renounced — no new supply can be created.")
        if onchain.get("freeze_authority") is not None:
            add(8, "freeze authority live", onchain["freeze_authority"][:8] + "...",
                "Freeze authority is still LIVE — holder balances can be "
                "frozen.", "critical")
        else:
            add(0, "freeze authority", "none",
                "No freeze authority — balances cannot be frozen.")

    score = max(0.0, min(100.0, score))
    if score < 25:
        verdict = "LOW"
    elif score < 50:
        verdict = "MODERATE"
    elif score < 75:
        verdict = "HIGH"
    else:
        verdict = "EXTREME"
    return round(score, 1), verdict, components, flags


def suggest_position_size(risk_score, vol_daily_pct, capital_usd):
    """Max sensible allocation for one token, in USD and % of capital.

    Two caps, the tighter one wins:
      risk cap   = capital * (10% at score 0, sliding to 1% at score 100)
      vol cap    = capital * (2% / daily vol) — one average bad day may
                   cost at most 2% of the whole portfolio.
    """
    risk_frac = 0.10 - (risk_score / 100.0) * 0.09  # 10% -> 1%
    risk_cap = capital_usd * risk_frac
    if vol_daily_pct and vol_daily_pct > 0:
        vol_cap = capital_usd * 0.02 / (vol_daily_pct / 100.0)
    else:
        vol_cap = risk_cap
    suggested = min(risk_cap, vol_cap)
    binding = "volatility cap" if vol_cap < risk_cap else "risk-score cap"
    return {
        "capital_usd": capital_usd,
        "suggested_usd": round(suggested, 2),
        "suggested_pct_of_capital": round(suggested / capital_usd * 100, 2),
        "risk_cap_usd": round(risk_cap, 2),
        "vol_cap_usd": round(vol_cap, 2),
        "binding_cap": binding,
        "formula": ("min(capital x (10% - 9% x score/100), "
                    "capital x 2% / daily_vol)"),
    }


def portfolio_concentration(holdings):
    """holdings: [{symbol, value_usd}]. Returns HHI (0-10,000) and the
    top holding's share. HHI > 2,500 = concentrated, > 5,000 = very."""
    total = sum(h.get("value_usd") or 0 for h in holdings)
    if total <= 0:
        return None
    hhi = sum(((h.get("value_usd") or 0) / total * 100) ** 2 for h in holdings)
    top = max(holdings, key=lambda h: h.get("value_usd") or 0)
    return {
        "total_value_usd": round(total, 2),
        "holdings_count": len(holdings),
        "hhi": round(hhi),
        "top_holding": top.get("symbol"),
        "top_share_pct": round((top.get("value_usd") or 0) / total * 100, 1),
        "concentrated": hhi > 2500,
    }
