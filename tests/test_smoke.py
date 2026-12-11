"""Smoke test: run HELM end-to-end on one real token and check the report.

Requires network (live CoinGecko API + Solana RPC). Run:
    python3 -m pytest tests/test_smoke.py -v
or:
    python3 tests/test_smoke.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from helm.agent import HelmAgent  # noqa: E402


def test_bonk_report(tmp_path):
    agent = HelmAgent(out_dir=str(tmp_path))
    summary, report_path = agent.run("BONK", verbose=False)
    assert os.path.exists(report_path)
    with open(report_path) as f:
        report = f.read()
    assert "Risk" in report
    assert "CoinGecko" in report
    assert "Backtest" in report
    assert "Suggested position size" in report
    assert summary["symbol"] == "BONK"
    assert 0 <= summary["risk_score"] <= 100
    assert summary["risk_verdict"] in ("LOW", "MODERATE", "HIGH", "EXTREME")
    assert summary["backtest"] is not None  # live 30d history was fetched
    assert summary["backtest"]["days"] >= 7
    bt = summary["backtest"]["strategies"]
    assert set(bt) == {"lump_sum", "dca", "vol_scaled_dca"}
    assert summary["suggested_position_usd"] is not None
    print(f"OK: BONK risk {summary['risk_verdict']} "
          f"{summary['risk_score']}/100 -> {report_path}")


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        test_bonk_report(d)
