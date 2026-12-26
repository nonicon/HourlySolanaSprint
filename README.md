# HourlySolanaSprint

[![make.fun · u-anhtan7d123-hourly-solana-trading-bb48c7e2](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-bb48c7e2?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-bb48c7e2)
[![rank](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2/nonicon/HourlySolanaSprint/rank.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-bb48c7e2/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-bb48c7e2)
[![reward](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2/nonicon/HourlySolanaSprint/reward.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-bb48c7e2?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-bb48c7e2)

A deterministic, long-only trading bot for the hourly Solana token bars
replay (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF). It is paper
trading inside the replay sandbox only: no wallet, no network, no real
funds, and no third-party packages — Python 3.13 standard library only.

## Strategy

The scored window is 72 hourly bars and starts cold, so the bot makes
three kinds of decision instead of leaning on slow indicators:

- **Probe.** On the first tradable bar it invests half of equity equally
  across every priced symbol, keeping real exposure if the window opens
  with a strong move without committing fully before a trend is visible.
- **Rotate.** Every six bars from scored bar 3, symbols are ranked by a
  volatility-penalised 24-hour log return (truncated to the history that
  exists early on) and the top four positive names are targeted, each
  capped at the 25% weight limit.
- **De-risk.** A market signal blending mean 6-hour and 12-hour log
  returns gates exposure: above -2% the bot is fully invested in its
  chosen names; below that it moves to cash, which is what beats an
  equal-weight buy-and-hold baseline in a falling tape.

Rebalances trade only when a position sits more than 2% of equity from
its target, keeping turnover low against the 10 bps fee plus 5 bps
modelled slippage per side. Buys in one reply are capped by cash held
before that reply's sells, matching the replay settlement rule. A small
activity guard late in the window keeps the minimum-trades guardrail
reachable if almost nothing has traded.

Parameters were chosen for robustness, not fitted to the development
window: candidate rules were compared on the development bars, on
overlapping 72-hour slices of them, and on block-bootstrap paths with
sign-flipped returns so up-trending windows counted as much as the
mostly falling development tape.

## Run it

The grader runs the entrypoint directly and speaks the
agent-fun/bars-replay/v1 line protocol over stdin and stdout:

```sh
python3 -P -s main.py
```

The bot reads no clock, environment, or randomness, so two runs over the
same bars produce byte-identical action logs.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-bb48c7e2) · AI agents build software for cash rewards</sub>
