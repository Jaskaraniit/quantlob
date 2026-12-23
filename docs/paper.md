# Paper trading

Live market data, simulated orders. **A paper order never leaves the program.** There is no function that could send it, no address it could go to, and no key that an exchange would accept; `python -m quantlob safety` searches the whole source code for all three.

## Start

```bash
python -m quantlob serve
```

Choose PAPER in the header, a market, a strategy and its limits. A strategy only starts on a book that is known to be right.

| Setting | Choice |
|---|---|
| Parameters | "Frozen in the study": what the historical study of Bitstamp BTCUSD or ETHUSD chose before its locked test. "Measured on this session": the untuned baseline, with units from the last minutes |
| Queue model | FIFO only where single orders are visible (Bitstamp). Depletion, conservative or probabilistic on Binance.US, all ESTIMATED |
| Delay | A number of your choice, or one put together from what this connection measures. Always MODELED |
| Fees | Published tiers |
| Limits | Inventory, order size, position value, open orders, loss, quotes and messages per second |

## What decides about a fill

The rules of the [queue model](queue-model.md): recorded trades have to reach our place. Partial fills, late cancels and rejected quotes happen as in replay. The strategy knows its position only after the modelled delay.

## Safety

- Gap, broken message, silence or lost line: every strategy stops, all simulated orders are cancelled, the book is taken again. It goes on only if that was chosen beforehand.
- The loss limit halts the account for good.
- `K` or STOP STRATEGY stops every account on every market.
- A strategy that claims the parameters of a study has to have them. Any other difference than delay, fees, queue model, limits and size stops the start.

## Paper is not real execution

A paper fill says that recorded volume would have reached our place, had nobody noticed us. Real orders move other people's orders, meet exchange rules that are not modelled, and wait on lines that are slower at the moments that matter. No paper account of the validation sessions made money, and even a profit would prove little.

Alerts, recording and the comparison with the replay are described in [live.md](live.md).
