"""Turn state/ into the dashboard's data files.  python3 tools/export.py OUT_DIR"""
import csv, datetime, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMES = {"XBTUSD": "BTC", "XDGUSD": "DOGE"}
IL = datetime.timedelta(hours=2)


def coin(p):
    return NAMES.get(p, p[:-3])


def il(ts):
    return (datetime.datetime.utcfromtimestamp(ts) + IL).strftime("%Y-%m-%d %H:%M")


def main(out):
    os.makedirs(out, exist_ok=True)
    s = json.load(open(os.path.join(ROOT, "state", "ledger.json")))
    cfg = json.load(open(os.path.join(ROOT, "config.json")))
    start = cfg["starting_cash"]
    closed = s["closed"]
    an = s["notes"].get("analyst", {})
    summary = [{
        "equity": round(s["equity"], 2), "pnl": round(s["equity"] - start, 2),
        "pnl_pct": round((s["equity"] / start - 1) * 100, 2), "cash": round(s["cash"], 2),
        "open_positions": len(s["positions"]), "closed_trades": len(closed),
        "wins": sum(1 for c in closed if c["pnl"] > 0), "status": s["status"],
        "updated_il": il(s["last_run"]), "started_il": il(s["started_at"]), "ends_il": il(s["ends_at"]),
        "runs": s["runs"], "btc": an.get("btc"), "btc_24h": an.get("btc_24h"),
        "btc_trend": an.get("btc_trend"), "breadth": an.get("breadth"),
        "sentiment": s["notes"].get("sentiment"), "news": s["notes"].get("news"),
        "starting_cash": start}]
    eq = []
    with open(os.path.join(ROOT, "state", "equity.csv")) as fh:
        for r in csv.DictReader(fh):
            eq.append({"time_il": il(int(r["time_utc"])), "equity": float(r["equity"]),
                       "open_positions": int(r["open_positions"])})
    trades = [{"id": c["id"], "coin": coin(c["pair"]), "setup": c["setup"],
               "opened_il": il(c["opened_at"]), "closed_il": il(c["closed_at"]),
               "entry": c["entry"], "exit": c["exit"], "exit_reason": c["exit_reason"],
               "pnl": c["pnl"], "r": c["r"]} for c in closed][::-1]
    pos = [{"id": p["id"], "coin": coin(p["pair"]), "setup": p["setup"], "opened_il": il(p["opened_at"]),
            "entry": p["entry"], "mark": p.get("mark", p["entry"]), "stop": p["stop"], "target": p["target"],
            "pnl": round((p.get("mark", p["entry"]) - p["entry"]) * p["qty"] - p["fees"], 2)}
           for p in s["positions"]]
    dec = []
    path = os.path.join(ROOT, "state", "decisions.jsonl")
    if os.path.exists(path):
        for line in open(path):
            d = json.loads(line)
            if "pair" not in d:
                continue
            tm = d.get("time_machine") or {}
            dec.append({"time_il": il(d["t"]), "coin": coin(d["pair"]), "setup": d["setup"],
                        "verdict": d.get("verdict", "SKIP"),
                        "why": "; ".join(d.get("reasons") or []) or d.get("entry_timer", ""),
                        "tm_ev_r": tm.get("ev_r")})
    dec = dec[::-1][:40]
    for name, rows in (("summary", summary), ("trades", trades), ("positions", pos), ("decisions", dec)):
        json.dump(rows, open(os.path.join(out, name + ".json"), "w"))
    with open(os.path.join(out, "equity.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, ["time_il", "equity", "open_positions"])
        w.writeheader()
        w.writerows(eq)
    print("exported", len(eq), "equity points,", len(trades), "trades,", len(pos), "open,", len(dec), "decisions")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "dash_out")
