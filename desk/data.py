"""Market data: Kraken public API (no key). Live provider + offline provider for tests."""
import json
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

UA = "Mozilla/5.0 (crypto-demo-desk; paper trading only)"
KRAKEN = "https://api.kraken.com/0/public/"
NEWS_FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
]
FNG = "https://api.alternative.me/fng/?limit=2"


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


class LiveData:
    """Talks to Kraken. Every method returns plain python data or raises."""

    def __init__(self, pause=1.05):
        self.pause = pause
        self._last = 0.0

    def _kraken(self, method, **params):
        wait = self.pause - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        url = KRAKEN + method + ("?" + urllib.parse.urlencode(params) if params else "")
        for attempt in range(3):
            try:
                self._last = time.time()
                doc = json.loads(http_get(url))
                if doc.get("error"):
                    raise RuntimeError("kraken %s: %s" % (method, doc["error"]))
                return doc["result"]
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(3 * (attempt + 1))

    def now(self):
        return int(self._kraken("Time")["unixtime"])

    def bars15(self, pair):
        """Closed 15-minute bars, oldest first: dicts t (open time), o h l c v."""
        res = self._kraken("OHLC", pair=pair, interval=15)
        key = [k for k in res if k != "last"][0]
        rows = res[key][:-1]  # the last row is the still-forming candle
        return [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]),
                 "c": float(r[4]), "v": float(r[6])} for r in rows]

    def tickers(self, pairs):
        """pair -> {'bid','ask','last'}; matched back to the altnames we asked for."""
        res = self._kraken("Ticker", pair=",".join(pairs))
        info = self._kraken("AssetPairs", pair=",".join(pairs))
        alt = {k: v.get("altname", k) for k, v in info.items()}
        out = {}
        for k, v in res.items():
            out[alt.get(k, k)] = {"ask": float(v["a"][0]), "bid": float(v["b"][0]), "last": float(v["c"][0])}
        return out

    def headlines(self):
        items = []
        for url in NEWS_FEEDS:
            try:
                root = ET.fromstring(http_get(url))
                for it in root.iter("item"):
                    items.append({"title": (it.findtext("title") or "").strip(),
                                  "date": (it.findtext("pubDate") or "").strip(),
                                  "source": url.split("/")[2]})
            except Exception:
                continue
        return items

    def fear_greed(self):
        try:
            d = json.loads(http_get(FNG))["data"][0]
            return {"value": int(d["value"]), "label": d["value_classification"]}
        except Exception:
            return None


class OfflineData:
    """Scripted market for tests. bars: pair -> full list of 15m bars; the clock
    decides which are closed. Ticker = last closed close +/- half spread."""

    def __init__(self, bars, clock, spread=0.0008, headlines=None, fng=None, fail=()):
        self.all = bars
        self.clock = clock          # callable -> unix time
        self.spread = spread
        self._headlines = headlines or []
        self._fng = fng
        self.fail = set(fail)

    def now(self):
        return int(self.clock())

    def bars15(self, pair):
        if pair in self.fail:
            raise RuntimeError("offline: %s unavailable" % pair)
        now = self.now()
        return [b for b in self.all[pair] if b["t"] + 900 <= now]

    def tickers(self, pairs):
        out = {}
        for p in pairs:
            if p in self.fail:
                continue
            bs = self.bars15(p)
            if not bs:
                continue
            c = bs[-1]["c"]
            out[p] = {"ask": c * (1 + self.spread / 2), "bid": c * (1 - self.spread / 2), "last": c}
        return out

    def headlines(self):
        return list(self._headlines)

    def fear_greed(self):
        return self._fng
