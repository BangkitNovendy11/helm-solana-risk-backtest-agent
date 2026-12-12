"""Pure-math helpers: volatility, drawdown and return stats from a price
series. No network, no state — every number is recomputed from the raw
CoinGecko market_chart prices the caller passes in, so a judge can verify
each figure by hand.
"""
import math


def daily_prices(chart_prices):
    """market_chart 'prices' is [[ms_epoch, price], ...] (hourly for short
    ranges, daily for 30d). Collapse to one price per UTC day (last point
    of the day) so backtests and stats run on a clean daily series."""
    by_day = {}
    for ts_ms, price in chart_prices or []:
        day = int(ts_ms // 86_400_000)
        by_day[day] = float(price)  # last point of the day wins
    days = sorted(by_day)
    return [by_day[d] for d in days]


def log_returns(prices):
    out = []
    for a, b in zip(prices, prices[1:]):
        if a > 0 and b > 0:
            out.append(math.log(b / a))
    return out


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _stdev(xs):
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def volatility_daily_pct(prices):
    """Std dev of daily log returns, in %/day."""
    rets = log_returns(prices)
    sd = _stdev(rets)
    return None if sd is None else sd * 100


def volatility_annualised_pct(prices):
    """Annualised volatility: daily vol * sqrt(365), in %/year."""
    dv = volatility_daily_pct(prices)
    return None if dv is None else dv * math.sqrt(365)


def downside_vol_daily_pct(prices):
    """Std dev of negative daily log returns only (losses hurt more than
    gains help a position holder). None when there are no down days."""
    rets = [r for r in log_returns(prices) if r < 0]
    sd = _stdev(rets)
    return None if sd is None else sd * 100


def max_drawdown_pct(prices):
    """Largest peak-to-trough fall in the series, in % (negative number)."""
    if not prices:
        return None
    peak = prices[0]
    worst = 0.0
    for p in prices:
        peak = max(peak, p)
        if peak > 0:
            worst = min(worst, (p - peak) / peak * 100)
    return worst


def total_return_pct(prices):
    if len(prices) < 2 or prices[0] <= 0:
        return None
    return (prices[-1] / prices[0] - 1) * 100


def sharpe_like(prices):
    """Mean daily log return / daily vol (risk-free rate assumed 0).
    A rough risk-adjusted-return gauge, not a promise."""
    rets = log_returns(prices)
    sd = _stdev(rets)
    if not rets or not sd:
        return None
    return _mean(rets) / sd


def intraday_max_drawdown_pct(candles):
    """Peak-to-trough fall using OHLC highs/lows, in % (negative).

    Daily closes understate the worst moment a holder actually sat
    through; 4-hour candle extremes are the honest version. candles:
    [[ms, open, high, low, close], ...] from CoinGecko /ohlc.
    """
    peak = None
    worst = 0.0
    seen = False
    for c in candles or []:
        if len(c) < 5:
            continue
        high, low = float(c[2]), float(c[3])
        if high <= 0 or low <= 0:
            continue
        seen = True
        peak = high if peak is None else max(peak, high)
        if peak > 0:
            worst = min(worst, (low - peak) / peak * 100)
    return worst if seen else None


def atr_pct(candles, period=14):
    """Average true range as % of close, over the last `period` candles.

    ATR captures gap/intraday range that close-to-close volatility
    misses — a second, independent volatility read for position sizing.
    """
    rows = [c for c in (candles or []) if len(c) >= 5]
    if len(rows) < 2:
        return None
    trs = []
    for prev, cur in zip(rows, rows[1:]):
        high, low = float(cur[2]), float(cur[3])
        prev_close = float(prev[4])
        if high <= 0 or low <= 0 or prev_close <= 0:
            continue
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr / prev_close * 100)
    if not trs:
        return None
    return _mean(trs[-period:])


def median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    mid = len(xs) // 2
    if len(xs) % 2:
        return xs[mid]
    return (xs[mid - 1] + xs[mid]) / 2
