"""Real markets while they run: public market data in, analytics and PAPER execution out. Nothing in this package can send an order.

    WebSocket -> connection -> decoder -> sequence check -> normalizer -> book -> analytics -> strategy -> paper orders

The canonical events that leave the normalizer are the same kind of events that recorded data consist of. From there on live and
replay use the same C++ code: order book, features, strategies, queue models, fills and P&L.
"""
