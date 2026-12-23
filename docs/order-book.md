# Order book

The book holds every resting order, not only sizes per price. That is what makes a place in a queue measurable.

## Normalized events

Every source becomes one stream of 40-byte records:

| Type | Meaning |
|---|---|
| `ADD` | A new order joins the back of its queue |
| `CANCEL` | An order leaves, or shrinks by a size, without trading |
| `MODIFY` | New price or size. A pure decrease keeps the place; anything else goes to the back |
| `EXECUTE` | A resting order trades against an aggressor |
| `TRADE` | A trade against an order that was never displayed |
| `CLEAR` | The book starts over, for example after a new snapshot |

Times are integers in nanoseconds on the clock of the exchange. Prices and sizes are integers in the smallest units of the source; no floating-point number touches the book. Events with one time stamp form a batch. Strategies see the book after the whole batch, never in between.

## Structure

Two sorted arrays of price levels, one per side, best price at the end. Each level is a doubly linked list of orders in order of arrival. Orders live in one pool and are found by number through an open-addressing hash map. Adding, cancelling and executing cost constant time once the level is found, and the level is almost always near the touch.

Every order carries a global sequence number: its time priority. The numbers have gaps, because a source with limited depth can reveal an order late, and such an order is then put at the place it always had.

## Matching engine

`MatchingEngine` is a complete price-time matching engine for limit, market, immediate-or-cancel, fill-or-kill and post-only orders. It builds the synthetic markets, and it is the referee for the fill rules: for random orders placed into recorded flow, the first fill of the simulator has to equal that of a matching engine that really contained the order.

## How the book is checked

- Invariants after every batch: best bid below best ask, level sizes equal the sum of their orders, no order twice.
- LOBSTER days: best quotes against the vendor's own book on every row.
- Bitstamp: the rebuilt book against independent full books of the exchange, order by order.
- An independent book in Python, and a third one in the browser.
