"""Replay the whole team over real saved candles, cycle by cycle (15 minutes), with config overrides.
python3 tools/replay.py replay/candles.json START_UNIX [--set key=json ...]"""
import argparse, copy, json, os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from desk.data import OfflineData
from desk.run import cycle


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def replay(candles, start, overrides=None, end=None, step=900, offset=20, quiet=True):
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")))
    cfg.update(overrides or {})
    bars = candles["bars"]
    end = end or candles["fetched_at"]
    t0 = (start // step + 1) * step + offset
    clock = Clock(t0)
    data = OfflineData(bars, clock, spread=0.0008, fng={"value": 8, "label": "Extreme Fear"})
    d = tempfile.mkdtemp()
    decisions, closed = [], []
    try:
        while clock.t <= end:
            state, dec, cl = cycle(cfg, data, d, log=(lambda *a: None) if quiet else print)
            decisions += dec
            closed += cl
            clock.t += step
        state = json.load(open(os.path.join(d, "ledger.json")))
    finally:
        shutil.rmtree(d)
    return state, decisions, closed, cfg


def summary(state, closed, cfg):
    eq = state["equity"]
    allc = state["closed"]
    return {"equity": round(eq, 2), "pnl": round(eq - cfg["starting_cash"], 2), "trades": len(allc),
            "open": len(state["positions"]), "wins": sum(1 for c in allc if c["pnl"] > 0),
            "avg_r": round(sum(c["r"] for c in allc) / len(allc), 2) if allc else None,
            "runs": state["runs"]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("candles")
    ap.add_argument("start", type=int)
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args()
    ov = {k: json.loads(v) for k, v in (x.split("=", 1) for x in a.set)}
    st, dec, cl, cfg = replay(json.load(open(a.candles)), a.start, ov)
    print(json.dumps(summary(st, cl, cfg)))
