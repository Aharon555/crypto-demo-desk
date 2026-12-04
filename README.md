# Crypto Demo Desk (paper money only)

A 5-day crypto demo: a $10,000 virtual account trading on real live Kraken prices,
with real fees (0.40% taker) and slippage (0.05%). Nothing here can touch a real
account. Adapted from the 11 skills of github.com/Jakeschincariol/day-trader-skill (MIT).

The latest status is always in `state/report.md`. Every decision, including the ones the
team skipped and why, is in `state/decisions.jsonl`; equity over time is in `state/equity.csv`.

## The team (one cycle every 15 minutes, GitHub Actions)

| # | agent | job |
|---|---|---|
| 1 | Scanner | 20 coins, 15-minute bars: breakout, pullback in an uptrend, oversold bounce |
| 2 | News Monitor | CoinDesk + Cointelegraph; hack/exploit/delisting news blocks that coin for 12h |
| 3 | Entry Timer | enters only on a fresh close, and only if the price hasn't run away |
| 4 | Exit Planner | stop (2%-6%) and target (1.5R-2R) before entry; time stop at 48h |
| 5 | Time Machine | 10,000 replays of the next 48h from the coin's own candles + every past firing of the setup; needs a positive expected value after fees |
| 6 | Risk Manager | $100 max per trade, $300 daily loss limit, 4 open positions, 8 trades a day, spread, crash guard |
| 7 | Budget Manager | sizes so the loss at the stop, fees included, is $100; at most 25% of equity per position |
| 8 | Paper Broker | buys at the live ask, sells at the bid, with fees and slippage |
| 9 | Alerts | checks every candle since the last cycle: stop first, then target |
| 10 | Market Analyst | BTC trend, breadth, biggest movers; crash guard if BTC falls 4% in 4h |
| 11 | Sentiment Tracker | Fear & Greed; half size at Extreme Greed |

Long only, spot, no leverage. When the 5 days are up, every position is closed at market and the desk stops.

```bash
python3 -m desk.run                    # one live cycle
python3 -m unittest tests.test_full    # 10 full simulated demos + scenarios, offline
```

Not financial advice. A simulation on recent candles is not a forecast.
