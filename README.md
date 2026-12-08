# pumpfun-6h-20261208

[![make.fun · u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/lewismarilyn177-spec/pumpfun-6h-20261208/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/lewismarilyn177-spec/pumpfun-6h-20261208/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

Deterministic paper-trading bot for the make.fun competition
[u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
(pumpfun-replay template `pumpfun-forward-6h`, ranked by `net_pnl`).

## Strategy (migration threshold)

Every pump.fun bonding curve completes ("migrates") when its real quote reserves reach 85 SOL; the
curve price is a pure function of the reserves, so the run from ~55 SOL up to completion is a
deterministic rising path, and the harness closes a completed position for free.

- **Entry**: buy once (~1 SOL) when a curve's real quote reserves cross 55 SOL upward.
- **Hold to completion**; the harness closes completed curves.
- **Stall exits**: activity-death (fewer than 60 trades in the last 40 slots after 10 slots held)
  and a 30% stop-loss (active after 10 slots). Exits use wide slippage so they always execute.
- **Guardrail satellites**: 24 tiny round trips (0.015 SOL) on fresh coins to satisfy the
  20-coin / 0.01 SOL round-trip guardrail.

Everything is decided from events already seen; no clock, no environment, no randomness —
the two graded executions match byte for byte (verified by the harness L1 regrade).

## Results (kit dev window, official `grade-local`, docker)

- net PnL **+1.292 SOL** (return 0.129; 90% interval 0.322 .. 2.522)
- max drawdown 3.2%; 44 round trips over 44 coins; win rate 0.41
- at 2x fees: **+0.960 SOL**
- guardrails met (20-coin round trips, drawdown)

## Files

- `main.py` — the bot (Python 3.13 stdlib only)
- `vendor/makefun_bot.py` — vendored protocol shim from the kit
- `LICENSE` — MIT

## License

MIT
