"""10 separate full end-to-end demo runs on synthetic markets, plus scenario checks.
python3 -m unittest tests.test_full -v"""
import copy
import email.utils
import json
import math
import os
import random
import shutil
import tempfile
import unittest

from desk import agents as A
from desk.data import OfflineData
from desk.run import cycle, load

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_CFG = json.load(open(os.path.join(ROOT, "config.json")))
PAIRS = ["XBTUSD", "ETHUSD", "SOLUSD", "XRPUSD", "ADAUSD", "XDGUSD"]
T0 = 1796342400  # a UTC midnight


def market(seed, drift, vol=0.004, history=760, ahead=6 * 96, pairs=PAIRS, shocks=()):
    rng = random.Random(seed)
    out = {}
    start = T0 - history * 900
    for k, p in enumerate(pairs):
        price = [52000, 1560, 66, 0.6, 0.4, 0.15][k % 6]
        regime = drift
        bars = []
        for i in range(history + ahead):
            if i % 200 == 0:
                regime = drift + rng.gauss(0, abs(drift) + 0.0004)
            r = rng.gauss(regime, vol)
            for at, size in shocks:
                if i == history + at:
                    r = size
            o = price
            c = price * math.exp(r)
            h = max(o, c) * (1 + abs(rng.gauss(0, vol / 2)))
            l = min(o, c) * (1 - abs(rng.gauss(0, vol / 2)))
            v = rng.lognormvariate(3, 0.5) * (4 if rng.random() < 0.05 else 1)
            bars.append({"t": start + i * 900, "o": o, "h": h, "l": l, "c": c, "v": v})
            price = c
        out[p] = bars
    return out


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def run_demo(test, seed, drift, days=2.0, cfg_over=None, headlines=None, fail=(), shocks=(),
             step=900, jitter=True):
    cfg = copy.deepcopy(BASE_CFG)
    cfg.update({"universe": PAIRS, "demo_days": days, "timemachine_replays": 400})
    cfg.update(cfg_over or {})
    bars = market(seed, drift, shocks=shocks)
    clock = Clock(T0 + 60)
    data = OfflineData(bars, clock, headlines=headlines, fng={"value": 40, "label": "Fear"}, fail=fail)
    d = tempfile.mkdtemp()
    rng = random.Random(seed)
    all_dec, all_closed, states = [], [], []
    try:
        end = T0 + int(days * 86400) + 3 * 3600
        while clock.t < end:
            state, dec, closed = cycle(cfg, data, d, log=lambda *a: None)
            all_dec += dec
            all_closed += closed
            check_invariants(test, state, cfg)
            states.append(json.loads(json.dumps(state)))
            clock.t += step + (rng.randint(0, 600) if jitter else 0)  # cron delays
        final = load(os.path.join(d, "ledger.json"), None)
        eq_lines = open(os.path.join(d, "equity.csv")).read().strip().splitlines()
        report = open(os.path.join(d, "report.md")).read()
    finally:
        shutil.rmtree(d)
    return final, all_dec, all_closed, eq_lines, report, cfg


def check_invariants(t, s, cfg):
    t.assertGreaterEqual(s["cash"], -1e-6, "cash went negative")
    t.assertLessEqual(len(s["positions"]), cfg["max_open_positions"])
    pairs = [p["pair"] for p in s["positions"]]
    t.assertEqual(len(pairs), len(set(pairs)), "duplicate position")
    t.assertLessEqual(s["day"]["trades"], cfg["max_trades_per_day"])
    for p in s["positions"]:
        t.assertLess(p["stop"], p["entry"])
        t.assertGreater(p["target"], p["entry"])
        t.assertLessEqual(p["max_loss"], cfg["risk_per_trade"] * 1.05)


def check_final(t, final, closed, cfg):
    t.assertEqual(final["status"], "finished")
    t.assertEqual(final["positions"], [])
    pnl = sum(c["pnl_raw"] for c in final["closed"])
    t.assertAlmostEqual(final["cash"], cfg["starting_cash"] + pnl, places=4)  # books reconcile
    t.assertAlmostEqual(final["equity"], final["cash"], places=2)
    t.assertEqual(len(final["closed"]), len(closed))
    for c in final["closed"]:
        if c["exit_reason"] == "stop":
            gap = max(0.0, c["stop"] - c["exit"] / (1 - cfg["slippage"])) * c["qty"]
            t.assertGreaterEqual(c["pnl"], -c["max_loss"] - gap - 1.0, c)
        if c["exit_reason"] == "target":
            t.assertGreater(c["pnl"], 0, c)
        t.assertLessEqual(c["closed_at"] - c["opened_at"], cfg["time_stop_hours"] * 3600 + 3600)


class FullDemos(unittest.TestCase):
    """Ten separate full demos, different markets, every agent in the loop."""


SEEDS = [(1, 0.0004), (2, 0.0006), (3, -0.0003), (4, 0.0), (5, 0.0008),
         (6, -0.0006), (7, 0.0003), (8, 0.0005), (9, -0.0001), (10, 0.001)]
for _i, (_seed, _drift) in enumerate(SEEDS, 1):
    def _make(seed, drift):
        def test(self):
            final, dec, closed, eq, report, cfg = run_demo(self, seed, drift)
            check_final(self, final, closed, cfg)
            self.assertGreater(len(eq), 150)
            self.assertIn("Crypto Demo Desk", report)
            passes = [d for d in dec if d.get("verdict") == "PASS"]
            self.assertEqual(len(passes), len(final["closed"]))
            for d in passes:
                self.assertGreaterEqual(d["time_machine"]["ev_r"], cfg["timemachine_min_ev_r"])
            print("\n  demo seed %d drift %+.4f: %d setups, %d trades, equity $%.2f, exits %s" % (
                seed, drift, len(dec), len(closed), final["equity"],
                sorted({c["exit_reason"] for c in closed})))
        return test
    setattr(FullDemos, "test_demo_%02d" % _i, _make(_seed, _drift))


class Scenarios(unittest.TestCase):
    def test_crash_guard_blocks_entries(self):
        final, dec, closed, *_ , cfg = run_demo(self, 10, 0.001, days=1.0,
                                               shocks=[(5 + k, -0.012) for k in range(5)])
        crash_blocks = [d for d in dec if any("crash guard" in r for r in d.get("reasons", []))]
        for d in dec:
            if d.get("verdict") == "PASS":
                self.assertFalse(any("crash" in r for r in d["reasons"]))
        self.assertTrue(crash_blocks or not [d for d in dec if d.get("plan")], "crash guard never consulted")

    def test_news_block(self):
        when = email.utils.formatdate(T0 + 600)
        heads = [{"title": "Solana DeFi protocol exploit drains $40M", "date": when, "source": "x"}]
        final, dec, *_ = run_demo(self, 5, 0.0008, days=0.5, headlines=heads)
        for d in dec:
            if d["pair"] == "SOLUSD" and d.get("verdict") in ("PASS", "BLOCK"):
                self.assertNotEqual(d["verdict"], "PASS")

    def test_data_failure_one_coin(self):
        final, dec, closed, eq, report, cfg = run_demo(self, 2, 0.0006, days=1.0, fail={"ETHUSD"})
        self.assertTrue(any("ETHUSD" in e for e in final["errors"]))
        self.assertFalse(any(d["pair"] == "ETHUSD" for d in dec))
        check_final(self, final, closed, cfg)

    def test_stale_data_never_trades(self):
        cfg = copy.deepcopy(BASE_CFG)
        cfg.update({"universe": PAIRS, "timemachine_replays": 200})
        bars = market(5, 0.0008)
        f = {p: A.features(b[:760]) for p, b in bars.items()}
        # clock 3 hours after the last closed bar: scanner must ignore everything
        now = bars["XBTUSD"][759]["t"] + 900 + 3 * 3600
        self.assertEqual(A.scanner(f, cfg, now), [])

    def test_daily_loss_limit(self):
        state = {"status": "running", "positions": [], "day": {"trades": 2, "realized": -250.0},
                 "unrealized": 0.0, "ends_at": T0 + 999999}
        cand = {"pair": "XBTUSD"}
        plan = {"target_r": 2.0}
        order = {"qty": 1, "max_loss": 99.0, "notional": 1000}
        tm = {"ev_r": 0.5, "history_n": 0, "history_ev_r": None}
        tk = {"ask": 100.0, "bid": 99.95}
        v, why = A.risk_manager(order, plan, cand, tm, tk, state, BASE_CFG, {}, None, T0)
        self.assertEqual(v, "BLOCK")
        self.assertTrue(any("daily loss" in r for r in why))
        state["day"]["realized"] = -100.0
        v, why = A.risk_manager(order, plan, cand, tm, tk, state, BASE_CFG, {}, None, T0)
        self.assertEqual(v, "PASS", why)

    def test_stop_checked_before_target_and_gap(self):
        out, px = A._walk(iter([(100, 112, 89, 105)]), 100, 90, 110)
        self.assertEqual((out, px), ("stop", 90))
        out, px = A._walk(iter([(85, 86, 80, 82)]), 100, 90, 110)
        self.assertEqual((out, px), ("stop", 85))  # gap through the stop fills worse

    def test_budget_sizes_to_max_loss_with_fees(self):
        o = A.budget({"entry": 100.0, "stop": 95.0}, BASE_CFG, 10000, 10000)
        self.assertAlmostEqual(o["max_loss"], 100.0, places=6)   # fees included in the $100
        self.assertFalse(o["capped"])
        o = A.budget({"entry": 100.0, "stop": 98.0}, BASE_CFG, 10000, 10000)
        self.assertTrue(o["capped"])                              # 25% cap wins
        self.assertLessEqual(o["notional"], 2500 + 1e-6)
        self.assertLess(o["max_loss"], 100.0)


if __name__ == "__main__":
    unittest.main()
