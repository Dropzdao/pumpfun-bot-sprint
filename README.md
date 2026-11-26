# Probe-and-Trail Pump.fun Replay Bot

[![make.fun](https://make.fun/badge/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed.svg)](https://make.fun/competitions/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed)
[![rank](https://make.fun/badge/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed/Dropzdao/pumpfun-bot-sprint/rank.svg)](https://make.fun/competitions/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed)
[![reward](https://make.fun/badge/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed/Dropzdao/pumpfun-bot-sprint/reward.svg)](https://make.fun/competitions/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed)

A trading bot for the **Pump.fun Bot Sprint: Make Bot And Win** bounty on
[make.fun](https://make.fun). It trades paper money on a replay of pump.fun
bonding-curve events (`agent-fun/replay/v2`) and is ranked on net PnL.

## Strategy

Most fresh pump.fun coins die fast; a few run hard. The bot buys only a small
0.04 SOL probe of a coin whose opening tape already shows real, broad buying
(several distinct buyers, net SOL flowing in, price up a little but not
parabolic, creator still holding), then lets winners run with a staged exit
ladder: sell half at +30%, the rest at +80% or on a trailing stop once up 25%,
and cut losers at -25% or after a short max hold. It never shorts, never uses
leverage, respects the 5 open-position cap, the 16 orders-per-batch cap and
the 1%-of-real-reserve order size cap, and every rule is a pure function of
the batches it is fed — no clock, no randomness, no network — so the two
graded executions produce byte-identical action logs.

## Layout

- `main.py` — the bot (entrypoint, run as `python3 -P -s main.py`).
- `vendor/makefun_bot.py` — the protocol shim from the competition kit.
- `.makefun/owner.json` — claim file naming the entry's payout wallet.

## License

MIT — see `LICENSE`.
