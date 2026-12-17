# solana-bars-20261217-v1

[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/sanschiko3-dotcom/solana-bars-20261217-v1/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/sanschiko3-dotcom/solana-bars-20261217-v1/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)

Bounty: [Free Solana Hourly Bars Sprint: 72h Net PnL (Top 10 Paid)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e)

A deterministic hourly Solana trading bot for the bars-replay/v1
harness. It ranks the seven symbols by volatility-adjusted momentum
(6h/12h/24h log returns over realised volatility), buys only symbols
with a positive 12-hour return trading above their 24-hour EMA, holds
at most the top three near the 25% weight cap when breadth is strong,
rebalances at most every four bars with rank hysteresis to keep fees
down, and exits any position down 7% from cost. Python standard
library only; speaks newline-delimited JSON on stdin/stdout.

## Run it

```sh
python3 -P -s main.py
```
