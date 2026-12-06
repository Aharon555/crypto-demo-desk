"""The 11 agents of the crypto demo desk.

Adapted from github.com/Jakeschincariol/day-trader-skill (MIT) for 24/7 crypto:
  1 Scanner      2 News Monitor   3 Entry Timer    4 Exit Planner
  5 Time Machine 6 Risk Manager   7 Budget Manager 8 Paper Broker
  9 Alerts (exit monitor)  10 Market Analyst  11 Sentiment Tracker
Long only, spot, no leverage. Paper money only: nothing here talks to an exchange account.
"""
import email.utils
import random

from . import ind

BAR = 900
SLOTS = 96  # 15-minute slots per day

COIN_WORDS = {
    "BTC": ["bitcoin", "btc"], "ETH": ["ethereum", "ether", "eth"], "SOL": ["solana", "sol"],
    "XRP": ["xrp", "ripple"], "ADA": ["cardano", "ada"], "DOGE": ["dogecoin", "doge"],
    "AVAX": ["avalanche", "avax"], "LINK": ["chainlink"], "DOT": ["polkadot"],
    "LTC": ["litecoin", "ltc"], "BCH": ["bitcoin cash", "bch"], "ATOM": ["cosmos", "atom"],
    "UNI": ["uniswap"], "NEAR": ["near protocol"], "SUI": ["sui"], "AAVE": ["aave"],
    "TRX": ["tron", "trx"], "XLM": ["stellar", "xlm"], "ARB": ["arbitrum"], "OP": ["optimism"],
}
BAD_WORDS = ["hack", "hacked", "exploit", "delist", "lawsuit", "sues", "halt", "outage", "bankrupt",
             "drained", "rug pull", "breach", "insolven", "frozen", "suspends withdrawals"]


def coin(pair, cfg):
    return cfg.get("names", {}).get(pair, pair[:-3])


# ------------------------------------------------------------------ features (shared)

def features(bars):
    n = len(bars)
    c = [b["c"] for b in bars]
    f = {"bars": bars, "c": c, "ema20": ind.ema(c, 20), "ema50": ind.ema(c, 50),
         "atr": [None] * n, "hh96": [None] * n, "vavg96": [None] * n,
         "emah20": [None] * n, "emah50": [None] * n, "rsih": [None] * n}
    # ATR (Wilder) per index
    trs, a = [], None
    for i in range(1, n):
        h, l, pc = bars[i]["h"], bars[i]["l"], bars[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        if len(trs) == 14:
            a = sum(trs) / 14
        elif len(trs) > 14:
            a = (a * 13 + trs[-1]) / 14
        f["atr"][i] = a
    for i in range(96, n):
        win = bars[i - 96:i]
        f["hh96"][i] = max(b["h"] for b in win)
        f["vavg96"][i] = sum(b["v"] for b in win) / 96
    # hourly, mapped to the 15m index whose close completes or follows that hour
    hourly = ind.to_hourly(bars)
    hc = [h["c"] for h in hourly]
    he20, he50 = ind.ema(hc, 20), ind.ema(hc, 50)
    hrsi = [None] * len(hc)
    for k in range(len(hc)):
        if k >= 15:
            hrsi[k] = ind.rsi(hc[max(0, k - 60):k + 1])
    k = -1
    for i in range(n):
        end = bars[i]["t"] + BAR
        while k + 1 < len(hourly) and hourly[k + 1]["t"] + 3600 <= end:
            k += 1
        if k >= 50:
            f["emah20"][i], f["emah50"][i], f["rsih"][i] = he20[k], he50[k], hrsi[k]
    return f


# ------------------------------------------------------------------ 1. Scanner

def detect(f, i, cfg):
    """Setup that fired on the close of bar i, or None."""
    b = f["bars"]
    if i < 100 or f["atr"][i] is None or f["emah50"][i] is None:
        return None
    c, o, a = b[i]["c"], b[i]["o"], f["atr"][i]
    up = f["emah20"][i] > f["emah50"][i]
    low8 = min(x["l"] for x in b[i - 7:i + 1])
    setup = None
    if (f["hh96"][i] and c > f["hh96"][i] and b[i]["v"] > 1.5 * f["vavg96"][i] and up
            and c - f["hh96"][i] < a):
        setup, stop_raw, r = "breakout", c - 1.5 * a, 2.0
    elif (up and min(x["l"] for x in b[i - 3:i + 1]) <= f["ema50"][i] * 1.002
          and f["c"][i - 1] <= f["ema20"][i - 1] and c > f["ema20"][i] and c > o):
        setup, stop_raw, r = "pullback", low8 - 0.2 * a, 2.0
    elif (f["rsih"][i] is not None and f["rsih"][i] < 32 and f["c"][i - 1] < f["ema20"][i - 1]
          and c > f["ema20"][i] and c > o):
        setup, stop_raw, r = "bounce", low8 - 0.2 * a, 1.5
    if not setup:
        return None
    dist = min(max(c - stop_raw, cfg["min_stop_pct"] * c), cfg["max_stop_pct"] * c)
    return {"setup": setup, "close": c, "stop_dist": dist, "target_r": r, "atr": a, "bar_t": b[i]["t"]}


def scanner(market, cfg, now):
    """Fresh setups on the last closed bar of every coin."""
    out = []
    for pair, f in market.items():
        i = len(f["bars"]) - 1
        if i < 0:
            continue
        if now - (f["bars"][i]["t"] + BAR) > cfg["max_bar_age_minutes"] * 60:
            continue  # stale data: never trade on it
        s = detect(f, i, cfg)
        if s:
            s["pair"] = pair
            out.append(s)
    return out


# ------------------------------------------------------------------ 2. News Monitor

def news_monitor(headlines, cfg, now):
    """pair -> list of bad headlines in the last news_block_hours."""
    hits = {}
    horizon = now - cfg["news_block_hours"] * 3600
    for h in headlines:
        try:
            ts = email.utils.parsedate_to_datetime(h["date"]).timestamp()
        except Exception:
            continue
        if ts < horizon:
            continue
        t = " " + h["title"].lower() + " "
        if not any(w in t for w in BAD_WORDS):
            continue
        for pair in cfg["universe"]:
            words = COIN_WORDS.get(coin(pair, cfg), [coin(pair, cfg).lower()])
            if any((" " + w + " ") in t.replace(",", " ").replace(":", " ").replace("'s", " ") for w in words):
                hits.setdefault(pair, []).append(h["title"])
    return hits


# ------------------------------------------------------------------ 3. Entry Timer

def entry_timer(cand, ticker):
    """Enter now only if the live price has not run away from the trigger close."""
    if not ticker:
        return False, "no live quote"
    ask, bid = ticker["ask"], ticker["bid"]
    if ask > cand["close"] + 0.5 * cand["atr"]:
        return False, "ran away: ask %.6g vs trigger %.6g" % (ask, cand["close"])
    if ask <= cand["close"] - cand["stop_dist"]:
        return False, "already below the stop"
    return True, "triggered on the %s close, ask %.6g" % (cand["setup"], ask)


# ------------------------------------------------------------------ 4. Exit Planner

def exit_planner(cand, entry, cfg, now):
    stop = entry - cand["stop_dist"]
    target = entry + cand["target_r"] * cand["stop_dist"]
    return {"entry": entry, "stop": stop, "target": target, "target_r": cand["target_r"],
            "time_stop": now + cfg["time_stop_hours"] * 3600}


# ------------------------------------------------------------------ 5. Time Machine

def _walk(bars_iter, entry, stop, target):
    """Stop is checked before target in every bar (the conservative call)."""
    last = entry
    for o, h, l, c in bars_iter:
        if l <= stop:
            return "stop", min(stop, o)
        if h >= target:
            return "target", max(target, o)
        last = c
    return "neither", last


def time_machine(f, plan, cand, cfg, seed=19):
    bars = f["bars"]
    steps = int(cfg["time_stop_hours"] * 3600 // BAR)
    pool = [[] for _ in range(SLOTS)]
    for k in range(1, len(bars)):
        pc = bars[k - 1]["c"]
        b = bars[k]
        pool[(b["t"] // BAR) % SLOTS].append((b["o"] / pc, b["h"] / pc, b["l"] / pc, b["c"] / pc))
    if cfg.get("tm_detrend"):
        # remove the window's average drift so last week's trend doesn't decide the verdict
        import math
        all_c = [x for cell in pool for x in cell]
        if all_c:
            mu = math.exp(sum(math.log(x[3]) for x in all_c) / len(all_c))
            pool = [[(o / mu, h / mu, l / mu, c / mu) for o, h, l, c in cell] for cell in pool]
    entry, stop, target = plan["entry"], plan["stop"], plan["target"]
    risk = entry - stop
    fr = cfg["taker_fee"] + cfg["slippage"]
    rng = random.Random(seed)
    start = (cand["bar_t"] // BAR + 1) % SLOTS
    n = cfg["timemachine_replays"]
    counts = {"target": 0, "stop": 0, "neither": 0}
    total_r = 0.0

    def path():
        p = entry
        for s in range(steps):
            cell = pool[(start + s + rng.randint(-2, 2)) % SLOTS]
            ro, rh, rl, rc = rng.choice(cell)
            yield p * ro, p * rh, p * rl, p * rc
            p *= rc

    for _ in range(n):
        out, px = _walk(path(), entry, stop, target)
        counts[out] += 1
        total_r += ((px - entry) - (entry + px) * fr) / risk
    ev = total_r / n
    # history: the same rule on every past bar of this coin, real candles, same fees
    hist = {"target": 0, "stop": 0, "neither": 0}
    hist_r = 0.0
    for i in range(100, len(bars) - 1):
        s = detect(f, i, cfg)
        if not s or s["setup"] != cand["setup"]:
            continue
        e = s["close"]
        st, tg = e - s["stop_dist"], e + s["target_r"] * s["stop_dist"]
        fut = [(x["o"], x["h"], x["l"], x["c"]) for x in bars[i + 1:i + 1 + steps]]
        out, px = _walk(iter(fut), e, st, tg)
        hist[out] += 1
        hist_r += ((px - e) - (e + px) * fr) / (e - st)
    hn = sum(hist.values())
    return {"replays": n, "seed": seed, "counts": counts, "ev_r": round(ev, 3),
            "target_share": round(counts["target"] / n, 3),
            "history": hist, "history_n": hn, "history_ev_r": round(hist_r / hn, 3) if hn else None}


# ------------------------------------------------------------------ 7. Budget Manager

def budget(plan, cfg, equity, cash, risk_mult=1.0):
    fr = cfg["taker_fee"] + cfg["slippage"]
    entry, stop = plan["entry"], plan["stop"]
    per_unit = (entry - stop) + (entry + stop) * fr
    qty = cfg["risk_per_trade"] * risk_mult / per_unit
    cap = min(cfg["max_position_pct"] * equity, cash * 0.98) / (entry * (1 + fr))
    capped = qty > cap
    qty = max(0.0, min(qty, cap))
    return {"qty": qty, "notional": qty * entry, "max_loss": qty * per_unit, "capped": capped}


# ------------------------------------------------------------------ 6. Risk Manager

def risk_manager(order, plan, cand, tm, ticker, state, cfg, blocks, crash, now, breadth=None):
    reasons = []
    need = cfg.get("regime_min_breadth")
    if need and breadth is not None and breadth[0] < need:
        reasons.append("market regime: %d/%d coins above their EMA50 (need %d)" % (breadth[0], breadth[1], need))
    pair = cand["pair"]
    if state["status"] != "running":
        reasons.append("demo is not running")
    if crash:
        reasons.append("crash guard: " + crash)
    if pair in blocks:
        reasons.append("news block: " + blocks[pair])
    if any(p["pair"] == pair for p in state["positions"]):
        reasons.append("already holding " + pair)
    if len(state["positions"]) >= cfg["max_open_positions"]:
        reasons.append("max open positions (%d)" % cfg["max_open_positions"])
    if state["day"]["trades"] >= cfg["max_trades_per_day"]:
        reasons.append("max trades today (%d)" % cfg["max_trades_per_day"])
    if state["day"]["realized"] + state.get("unrealized", 0.0) - order["max_loss"] < -cfg["daily_loss_limit"]:
        reasons.append("daily loss limit $%.0f" % cfg["daily_loss_limit"])
    if plan["target_r"] < cfg["min_reward_risk"]:
        reasons.append("reward:risk %.1f < %.1f" % (plan["target_r"], cfg["min_reward_risk"]))
    spread = (ticker["ask"] - ticker["bid"]) / ticker["ask"] if ticker else 1
    if spread > cfg["max_spread"]:
        reasons.append("spread %.2f%% too wide" % (spread * 100))
    if order["qty"] <= 0 or order["max_loss"] > cfg["risk_per_trade"] * 1.05:
        reasons.append("size: max loss $%.2f over $%.0f" % (order["max_loss"], cfg["risk_per_trade"]))
    if order["notional"] < 25:
        reasons.append("position too small ($%.2f)" % order["notional"])
    if tm["ev_r"] < cfg["timemachine_min_ev_r"]:
        reasons.append("time machine: expected %.2fR after fees (need %.2fR)" % (tm["ev_r"], cfg["timemachine_min_ev_r"]))
    if (cfg.get("history_gate", True) and tm["history_n"] >= 5 and tm["history_ev_r"] is not None
            and tm["history_ev_r"] < -0.3):
        reasons.append("history: this setup averaged %.2fR on this coin" % tm["history_ev_r"])
    if now >= state["ends_at"]:
        reasons.append("demo window over")
    return ("PASS", []) if not reasons else ("BLOCK", reasons)


# ------------------------------------------------------------------ 8. Paper Broker

def broker_buy(state, cand, plan, order, ticker, cfg, now):
    fill = ticker["ask"] * (1 + cfg["slippage"])
    qty = order["qty"]
    fee = fill * qty * cfg["taker_fee"]
    state["cash"] -= fill * qty + fee
    shift = fill - plan["entry"]  # keep the planned risk distance from the real fill
    pos = {"id": "T%03d" % (len(state["closed"]) + len(state["positions"]) + 1),
           "pair": cand["pair"], "setup": cand["setup"], "qty": qty, "entry": fill,
           "stop": plan["stop"] + shift, "target": plan["target"] + shift,
           "opened_at": now, "time_stop": plan["time_stop"], "fees": fee,
           "last_checked_t": cand["bar_t"], "max_loss": order["max_loss"]}
    state["positions"].append(pos)
    state["day"]["trades"] += 1
    return pos


def broker_sell(state, pos, price, reason, cfg, now):
    fill = price * (1 - cfg["slippage"])
    fee = fill * pos["qty"] * cfg["taker_fee"]
    state["cash"] += fill * pos["qty"] - fee
    pnl = (fill - pos["entry"]) * pos["qty"] - pos["fees"] - fee
    risk = pos["max_loss"] or 1
    rec = dict(pos, exit=fill, exit_reason=reason, closed_at=now, fees=pos["fees"] + fee,
               pnl=round(pnl, 2), pnl_raw=pnl, r=round(pnl / risk, 2))
    state["positions"].remove(pos)
    state["closed"].append(rec)
    state["day"]["realized"] += pnl
    return rec


# ------------------------------------------------------------------ 9. Alerts (exit monitor)

def alerts(state, market, tickers, cfg, now, force_all=None):
    """Walks every closed bar since the last check: stop first, then target; then the time stop."""
    done = []
    for pos in list(state["positions"]):
        f = market.get(pos["pair"])
        hit = None
        if f:
            for b in f["bars"]:
                if b["t"] <= pos["last_checked_t"]:
                    continue
                pos["last_checked_t"] = b["t"]
                if b["l"] <= pos["stop"]:
                    hit = ("stop", min(pos["stop"], b["o"]))
                    break
                if b["h"] >= pos["target"]:
                    hit = ("target", max(pos["target"], b["o"]))
                    break
        t = tickers.get(pos["pair"])
        if not hit and force_all and t:
            hit = (force_all, t["bid"])
        if not hit and now >= pos["time_stop"] and t:
            hit = ("time stop", t["bid"])
        if hit:
            done.append(broker_sell(state, pos, hit[1], hit[0], cfg, now))
    return done


# ------------------------------------------------------------------ 10. Market Analyst

def analyst(market, cfg, now):
    btc = market.get("XBTUSD")
    note = {"crash": None}
    if btc and len(btc["bars"]) > 100:
        c = btc["c"]
        note["btc"] = c[-1]
        note["btc_24h"] = round((c[-1] / c[-97] - 1) * 100, 2)
        drop = c[-1] / max(c[-16:]) - 1
        if drop < -cfg["crash_guard_pct"]:
            note["crash"] = "BTC fell %.1f%% in 4h" % (drop * 100)
        if btc["emah50"][-1]:
            note["btc_trend"] = "up" if btc["emah20"][-1] > btc["emah50"][-1] else "down"
    above, total, movers = 0, 0, []
    for pair, f in market.items():
        if len(f["c"]) > 97:
            total += 1
            above += f["c"][-1] > f["ema50"][-1]
            movers.append((round((f["c"][-1] / f["c"][-97] - 1) * 100, 2), coin(pair, cfg)))
    note["breadth"] = "%d/%d coins above their 15m EMA50" % (above, total)
    note["breadth_n"] = [above, total]
    movers.sort()
    note["worst"] = movers[:3]
    note["best"] = movers[-3:][::-1]
    return note


# ------------------------------------------------------------------ 11. Sentiment Tracker

def sentiment(fng):
    if not fng:
        return {"fng": None, "risk_mult": 1.0, "note": "Fear & Greed unavailable"}
    mult = 0.5 if fng["value"] >= 80 else 1.0
    return {"fng": fng, "risk_mult": mult,
            "note": "Fear & Greed %d (%s)%s" % (fng["value"], fng["label"],
                                               ", half size on new entries" if mult < 1 else "")}
