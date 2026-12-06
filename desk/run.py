"""One desk cycle. Run every 15 minutes:  python3 -m desk.run
Paper money only. State lives in state/ and is committed back to the repo by the workflow."""
import argparse
import datetime
import json
import os
import sys
import time

from . import agents as A
from .data import LiveData

IL_OFFSET = 2  # Israel winter time (Dec): UTC+2


def il(ts):
    return (datetime.datetime.utcfromtimestamp(ts) + datetime.timedelta(hours=IL_OFFSET)).strftime("%a %d/%m %H:%M")


def load(path, default):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)


def new_state(cfg, now):
    return {"status": "running", "started_at": now, "ends_at": now + int(cfg["demo_days"] * 86400),
            "cash": cfg["starting_cash"], "positions": [], "closed": [], "blocks": {},
            "day": {"date": "", "realized": 0.0, "trades": 0}, "runs": 0, "notes": {}, "errors": []}


def equity_of(state, tickers):
    eq = state["cash"]
    unreal = 0.0
    for p in state["positions"]:
        t = tickers.get(p["pair"])
        px = t["bid"] if t else p.get("mark", p["entry"])
        p["mark"] = px
        eq += px * p["qty"]
        unreal += (px - p["entry"]) * p["qty"] - p["fees"]
    return eq, unreal


def cycle(cfg, data, state_dir, log=print):
    os.makedirs(state_dir, exist_ok=True)
    spath = os.path.join(state_dir, "ledger.json")
    now = data.now()
    state = load(spath, None) or new_state(cfg, now)
    state["runs"] += 1
    state["last_run"] = now
    errors = []
    today = datetime.datetime.utcfromtimestamp(now).strftime("%Y-%m-%d")
    if state["day"]["date"] != today:
        state["day"] = {"date": today, "realized": 0.0, "trades": 0}

    # data
    market = {}
    for pair in cfg["universe"]:
        try:
            bars = data.bars15(pair)
            if len(bars) >= 120:
                market[pair] = A.features(bars)
        except Exception as e:  # one coin failing never stops the desk
            errors.append("%s: %s" % (pair, str(e)[:120]))
    try:
        tickers = data.tickers(list(market) or cfg["universe"])
    except Exception as e:
        tickers = {}
        errors.append("tickers: %s" % str(e)[:120])

    # 9. exits first: getting out is never blocked
    closed_now = A.alerts(state, market, tickers, cfg, now)
    if state["status"] == "running" and now >= state["ends_at"]:
        closed_now += A.alerts(state, market, tickers, cfg, now, force_all="demo end")
        if not state["positions"]:
            state["status"] = "finished"
    eq, unreal = equity_of(state, tickers)
    state["unrealized"] = unreal

    # 10, 11, 2
    an = A.analyst(market, cfg, now)
    se = A.sentiment(data.fear_greed())
    heads = data.headlines()
    bad = A.news_monitor(heads, cfg, now)
    for pair, titles in bad.items():
        state["blocks"][pair] = {"until": now + cfg["news_block_hours"] * 3600, "why": titles[0][:140]}
    state["blocks"] = {p: b for p, b in state["blocks"].items() if b["until"] > now}
    blocks = {p: b["why"] for p, b in state["blocks"].items()}

    # 1 -> 3 -> 4 -> 5 -> 7 -> 6 -> 8
    decisions = []
    order_rank = {"breakout": 0, "pullback": 1, "bounce": 2}
    cands = sorted(A.scanner(market, cfg, now), key=lambda c: order_rank[c["setup"]])
    for cand in cands[:4]:
        d = {"t": now, "pair": cand["pair"], "setup": cand["setup"], "trigger": cand["close"]}
        ok, why = A.entry_timer(cand, tickers.get(cand["pair"]))
        d["entry_timer"] = why
        if ok and state["status"] == "running":
            t = tickers[cand["pair"]]
            plan = A.exit_planner(cand, t["ask"], cfg, now)
            tm = A.time_machine(market[cand["pair"]], plan, cand, cfg)
            order = A.budget(plan, cfg, eq, state["cash"], se["risk_mult"])
            verdict, reasons = A.risk_manager(order, plan, cand, tm, t, state, cfg, blocks, an["crash"], now, an.get("breadth_n"))
            d.update(plan=plan, time_machine=tm, order=order, verdict=verdict, reasons=reasons)
            if verdict == "PASS":
                pos = A.broker_buy(state, cand, plan, order, t, cfg, now)
                d["filled"] = {"id": pos["id"], "price": pos["entry"], "qty": pos["qty"]}
                eq, unreal = equity_of(state, tickers)
        else:
            d["verdict"] = "SKIP"
        decisions.append(d)

    eq, unreal = equity_of(state, tickers)
    state["unrealized"] = unreal
    state["equity"] = round(eq, 2)
    state["notes"] = {"analyst": an, "sentiment": se["note"], "news_blocks": blocks, "news": "%d headlines read" % len(heads),
                      "scanner": "%d coins scanned, %d setups" % (len(market), len(cands))}
    state["errors"] = (state.get("errors", []) + ["%s %s" % (il(now), e) for e in errors])[-30:]
    save(spath, state)
    with open(os.path.join(state_dir, "decisions.jsonl"), "a") as fh:
        for d in decisions:
            fh.write(json.dumps(d) + "\n")
        for c in closed_now:
            fh.write(json.dumps({"t": now, "closed": c}) + "\n")
    eqpath = os.path.join(state_dir, "equity.csv")
    new = not os.path.exists(eqpath)
    with open(eqpath, "a") as fh:
        if new:
            fh.write("time_utc,equity,cash,open_positions\n")
        fh.write("%d,%.2f,%.2f,%d\n" % (now, eq, state["cash"], len(state["positions"])))
    write_report(state, cfg, decisions, closed_now, tickers, os.path.join(state_dir, "report.md"))
    log("run %d  equity $%.2f  open %d  closed now %d  setups %d  errors %d" % (
        state["runs"], eq, len(state["positions"]), len(closed_now), len(cands), len(errors)))
    return state, decisions, closed_now


def write_report(state, cfg, decisions, closed_now, tickers, path):
    start = cfg["starting_cash"]
    eq = state["equity"]
    wins = [c for c in state["closed"] if c["pnl"] > 0]
    L = ["# Crypto Demo Desk (paper money)", "",
         "Updated %s Israel time. Demo %s -> %s, status **%s**." % (
             il(state["last_run"]), il(state["started_at"]), il(state["ends_at"]), state["status"]), "",
         "**Equity $%.2f** (%+.2f, %+.2f%%), cash $%.2f, open P&L %+.2f" % (
             eq, eq - start, (eq / start - 1) * 100, state["cash"], state.get("unrealized", 0)),
         "Closed trades %d, wins %d, today realized %+.2f, trades today %d" % (
             len(state["closed"]), len(wins), state["day"]["realized"], state["day"]["trades"]), "",
         "## Open positions"]
    for p in state["positions"]:
        t = tickers.get(p["pair"])
        px = t["bid"] if t else p["entry"]
        L.append("- %s %s %s: entry %.6g, now %.6g, stop %.6g, target %.6g, P&L %+.2f" % (
            p["id"], A.coin(p["pair"], cfg), p["setup"], p["entry"], px, p["stop"], p["target"],
            (px - p["entry"]) * p["qty"] - p["fees"]))
    if not state["positions"]:
        L.append("- none")
    L += ["", "## Last 10 closed trades"]
    for c in state["closed"][-10:][::-1]:
        L.append("- %s %s %s: %s, %+.2f$ (%+.2fR), %s" % (
            c["id"], A.coin(c["pair"], cfg), c["setup"], c["exit_reason"], c["pnl"], c["r"], il(c["closed_at"])))
    n = state["notes"]
    L += ["", "## Team notes", "- Analyst: %s" % json.dumps(n.get("analyst")),
          "- Sentiment: %s" % n.get("sentiment"), "- Scanner: %s" % n.get("scanner"),
          "- News: %s, blocks: %s" % (n.get("news"), n.get("news_blocks") or "none"), "", "## This run's decisions"]
    for d in decisions:
        L.append("- %s %s: %s %s" % (A.coin(d["pair"], cfg), d["setup"], d.get("verdict"),
                                     "; ".join(d.get("reasons") or [d.get("entry_timer", "")])))
    if not decisions:
        L.append("- no setups")
    with open(path, "w") as fh:
        fh.write("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--state", default="state")
    a = ap.parse_args()
    cfg = load(a.config, None)
    if not cfg:
        sys.exit("config.json missing")
    cycle(cfg, LiveData(), a.state)


if __name__ == "__main__":
    main()
