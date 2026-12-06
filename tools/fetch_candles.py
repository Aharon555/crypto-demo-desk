"""Save the last ~7.5 days of closed 15m Kraken candles for the whole universe (for offline replays)."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from desk.data import LiveData
cfg = json.load(open("config.json"))
d = LiveData()
out = {"fetched_at": d.now(), "bars": {}}
for p in cfg["universe"]:
    out["bars"][p] = d.bars15(p)
os.makedirs("replay", exist_ok=True)
json.dump(out, open("replay/candles.json", "w"))
print({p: len(b) for p, b in out["bars"].items()})
