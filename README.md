# predicted-options-entry

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/15315980484c-lgtm/predicted-options-entry/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard)
[![reward](https://make.fun/badge/predicted-options-all-week-01/15315980484c-lgtm/predicted-options-entry/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01)

A live options bot for the make.fun bounty
[predicted-options-all-week-01](https://make.fun/bounty/predicted-options-all-week-01),
trading Deribit BTC_USDC and ETH_USDC options on predicted.gg.

## Strategy: small-premium long-volatility strangle ladder

The race scores annualized MPPM at gamma = 10, which penalizes variance
steeply and scores any liquidation at -100. So this bot buys optionality
cheaply and in small size instead of reaching for leverage:

- **Universe**: Deribit `BTC_USDC` and `ETH_USDC` options only, at the
  longest listed expiry (slowest theta decay over the race week).
- **Strikes**: calls and puts about 10%, 15% and 20% out of the money —
  three per side per underlying, 12 orders total, clearing the
  >= 10 option-fill gate with headroom.
- **Sizing**: each order spends ~1.25% of account equity in premium
  (~15% total). Long options can only lose the premium paid, so the
  worst case is bounded and there is no liquidation path.
- **Liquidity guard**: contracts quoted wider than 5% of mid are
  skipped (fills above 5% spread pay a surcharge; above 10% the venue
  refuses the order).
- **Gates**: every order carries `asset_class: "option"` and a
  `client_order_id` tag `mf1.<commit8>.<n>`; no spot or perp hedge is
  ever sent, keeping out-of-class fills at zero.

`PREDICTED.json` at the repo root binds the predicted.gg agent to this
entry; the sandbox entrypoint `main.py` copies it to
`/output/PREDICTED.json` and does nothing else.

## Run

The live bot runs on your own machine (Python 3, standard library only):

```sh
export CT_API_KEY=<your predicted.gg API key>
export COMMIT8=<first 8 hex chars of the submitted commit>
python3 bot.py --dry-run   # print the planned ladder, place nothing
python3 bot.py             # place the 12 tagged option orders
```

Optional: `CT_API_URL` overrides the API base (default
`https://api.predicted.gg`); `BTC_SPOT` / `ETH_SPOT` supply spot prices
if the instrument list carries none.

Tests for the pure helpers (strike selection, sizing, spread filter,
order tagging, plan building):

```sh
python3 -m unittest -v
```

Entered on make.fun with referral link https://make.fun/?ref=77waes8n
