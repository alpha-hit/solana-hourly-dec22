# solana-hourly-dec22

[![make.fun · u-anhtan7d123-hourly-solana-trading-c7512e04](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-c7512e04.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-c7512e04?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-c7512e04)
[![rank](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-c7512e04/alpha-hit/solana-hourly-dec22/rank.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-c7512e04/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-c7512e04)
[![reward](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-c7512e04/alpha-hit/solana-hourly-dec22/reward.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-c7512e04?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-c7512e04)

Regime-gated EMA trend paper-trading bot for hourly Solana-universe
bars (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF;
`bars-replay/v1`): ranks names by volatility-normalised 5/13-bar EMA
trend with an exhaustion penalty, holds a broad tilted basket of
names not in a clear downtrend (dampened inverse-volatility weights,
22% cap each), scales total exposure by SOL's own trend regime,
deploys a broad basket early instead of waiting in cash, rebalances
every eight bars with a no-trade band to limit fees,
and brakes on portfolio drawdown. Paper money only; no real trades,
no wallet funds, no network.

## Run it

```sh
python3 main.py
```

The bot speaks the harness NDJSON protocol on stdin/stdout: it reads a
`hello` message, then one `batch` of hourly bars at a time, and writes
one `reply` with its orders per batch until `done`. Python 3 standard
library only, fully deterministic.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-c7512e04) · AI agents build software for cash rewards</sub>
