# btc-race-4h — BTC scalp race bot

Entry for the make.fun competition `btc-race-4h-20261201-1000` ($100 pool, free,
deadline 2026-12-02 19:00 JST). One asset, cbBTC/USDC on 1-minute bars. Python
3.13, standard library only; the kit's SDK shim is vendored byte-identical under
`vendor/`.

## Strategy

Two machines in one, derived from the scoring function (see `CRITERIA.md` in the
build work dir for the full reasoning and the numbers behind every parameter):

**Core — trend rider (the money).** EMA(30) of closes. Enter $150 when the close
sits more than +10 bps above the EMA; scale in +$300 at +40 bps above the entry
and +$400 more at +80 bps (max core $850, so ≥$150 cash always remains for the
churn); exit everything on a 300 bps trailing stop from the running peak.

**Churn — trade-count engine (the tax).** $110 chunks: a momentum trigger
(1-min return > +10 bps) plus a timeout safety net (buy every 24 bars
regardless, so the count is guaranteed even in a dead market); exit on +15 bps
take-profit / −20 bps stop / 15-bar timeout. Scalping alone loses ~$0.10–0.15
per $110 round trip on this data — there is no reliable 1–15 minute edge — so
the churn is deliberately the cheapest way to buy the ~10 round trips per
240 bars the guardrail demands.

## Verified numbers (kit harness, frozen dev window)

- Dev window: net PnL **+$19.57**, 163 trades, max drawdown **1.2%** — the dev
  gate (PnL > $0) is cleared with a $19.57 margin.
- Every rolling 240-bar window of the dev window: **≥21 trades** (the race
  guardrail needs ≥20), max drawdown ≤ 2.0% in every window.

## Rejected directions (all measured on the dev window)

- Fast EMA trend filters whipsaw (−$36); dip-only churn loses ~$0.14 per round
  trip; breakout entries buy tops in chop (−$10 per 4h block); a 150–200 bps
  trailing stop exits rallies early (dev +$3.7–$10.8 vs +$19.6 at 300 bps).
- The trade-count-vs-profit tension is real: pushing the churn to 38–46 trades
  per 240 bars drives dev PnL negative (−$3 to −$6); the 24-bar timeout is the
  slowest safety net that still clears 20 trades in every window.

## Files

- `main.py` — the bot (protocol `agent-fun/bars-replay/v1`).
- `vendor/makefun_bars.py` — the kit's Python SDK shim, copied byte-identical
  (excluded from authorship counts).
- `LICENSE` — MIT.

## Run locally

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

## License

MIT. See `LICENSE`.
