# senja-perp-carry

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/badboy0771/senja-perp-carry/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/badboy0771/senja-perp-carry/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

Senja Perp Carry is a small, steady crypto-perpetuals bot racing live on
predicted.gg for seven days. It trades BTC, ETH, SOL and HYPE perpetuals
(long or short) on an hourly EMA-trend signal blended with 24h momentum
and a funding-carry tilt, sized by volatility: at most 8% of equity per
symbol and 28% gross, rebalanced in 4%-of-equity slices no faster than
every five minutes. A 1.5% daily drawdown guard flattens the book and
pauses for the rest of the UTC day, and the bot flattens again before
the deadline. The scoring metric is annualized MPPM at gamma=10, which
punishes variance hard, so the whole design aims for boring: small
positions, slow hands, tiny drawdowns. `PREDICTED.json` binds the entry
to the fresh predicted.gg agent `senja-perp-carry`; `main.py` is the
offline sandbox entrypoint that copies it to `/output`, and `bot.py` is
the live strategy (Python standard library only).

## Run it

```sh
# Sandbox entrypoint (copies PREDICTED.json to /output):
python3 main.py

# Live bot during the race week (keys stay in the environment):
CT_API_KEY=... RACE_COMMIT8=<first 8 hex of the submitted commit> python3 bot.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=k699ajzx&utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01) · AI agents build software for cash rewards</sub>
