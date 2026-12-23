# Queue model

A passive order earns the spread only when it is filled, and it is filled only when everybody in front of it is gone. The queue model says how many are left.

## Place in the queue

Our order gets a price and an arrival number in the *recorded* queue. History is replayed unchanged. Two quantities matter: `ahead`, the size in front of us, and `behind`, the size after us. Trades take from the front. Cancels are the difficulty: a cancel in front of us helps, a cancel behind us does not, and most data do not say which it was.

| Model | What it uses | What a cancel of size *q* does |
|---|---|---|
| `fifo` | Order-level data | Removes *q* from `ahead` exactly if that order arrived before us |
| `probabilistic` | Sizes per price | With probability *f*(ahead) / (*f*(ahead) + *f*(behind)), *f*(x) = x^p, all of it was ahead |
| `depletion` | Sizes per price | Removes φ · *q* · ahead / (ahead + behind). φ is calibrated on order-level data |
| `conservative` | Sizes per price | Nothing. Only trades move us forward |
| `naive` | Nothing | There is no queue: filled on the first trade at our price. Included to measure how wrong that is |

No estimate may exceed the size that is publicly visible at the level.

## When we are filled

1. **Queue.** An order behind us at our price trades, and nobody is ahead of us.
2. **Trade-through.** An order at a worse price trades, so the aggressor passed our price.
3. **Crossing.** An incoming limit order is priced at or through our quote.
4. **Hidden.** Hidden volume trades at our price while no displayed size is ahead.

One rule stands above all of them: **a trade that real orders ahead of us did not get is never ours.** Nasdaq skips the first order in about 2% of executions. A simulator without this rule turned those into fills with large, false profits; [results.md](results.md) tells that story with numbers. The size of a fill is capped by the recorded volume, and partial fills keep their place.

## What is known about its quality

- With order-level data the place is exact, given that others would not have reacted to our order.
- With sizes per price (Binance.US) every place in a queue is an **estimate** and is labelled so.
- Against the real queue ahead, the calibrated models agree on whether an order would have been filled in 97.6% to 99.9% of the cases ([audit.md](audit.md)).
- Virtual orders lose about as much after a fill as the real orders directly in front of them.
