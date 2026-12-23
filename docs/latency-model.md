# Latency model

```
market event ──feed──► we see it ──decision──► order leaves ──network──► ──exchange──► order is live
     our fill ──────────────────────────feed──────────────────────────► we know our position
```

A strategy decides on what has already reached it. An order acts on the book that exists when it arrives. A cancel can come too late, and then the fill stands. The strategy knows its position only after the notification has travelled back.

| Leg | Share of a total of 1 ms | Meaning |
|---|---|---|
| feed | 40% | From the exchange's time stamp to our process |
| decision | 10% | Our own computation |
| network | 40% | From us to the exchange |
| exchange | 10% | Until the order is in the book |

By default each leg is constant. `jitter` multiplies every leg with a mean-preserving lognormal factor, drawn from the run's seed.

**All of this is a model assumption.** Studies use 1 ms in total and are repeated from 0 to 250 ms. The 1 ms is not a measurement, and QUANTLOB makes no claim about the latency of a real trading system.

## Measured on live feeds

In LIVE mode the terminal measures what can be measured: time from the exchange's stamp to receipt (which contains the difference of two clocks, given as an interval), the round trip of a ping, and each stage of our own processing. The way of an order to the exchange cannot be measured without sending one, and none is ever sent. Paper orders therefore use either a delay chosen by hand or one put together from the measured parts. Both are labelled MODELED.
