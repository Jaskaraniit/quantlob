"""A connection that is told to close has to close, whatever arrives at that moment and whichever Python runs it."""
import asyncio

from quantlob.live import connection


class Busy:
    """An exchange that never stops talking."""

    async def recv(self):
        await asyncio.sleep(0)
        return "{}"

    async def send(self, text): ...

    async def close(self): ...

    async def ping(self):
        f = asyncio.get_running_loop().create_future()
        f.set_result(None)
        return f


def test_a_lost_cancellation_does_not_keep_the_line_open(monkeypatch):
    """Before Python 3.12 `asyncio.wait_for` returns the message and forgets the cancellation when both come at once. Here it
    always does; on 3.11 the real one already does so in this test."""
    real = asyncio.wait_for

    async def forgetful(what, timeout):
        try:
            return await real(what, timeout)
        except asyncio.CancelledError:
            return "{}"

    async def main():
        got = []

        async def dial(url):
            return Busy()
        c = connection.Connection(lambda: "x", lambda: [], lambda *a: got.append(a[0]), dialer=dial)
        c.start()
        await asyncio.sleep(0.05)
        monkeypatch.setattr(asyncio, "wait_for", forgetful)
        done, _ = await asyncio.wait([asyncio.ensure_future(c.stop())], timeout=3)
        monkeypatch.setattr(asyncio, "wait_for", real)
        assert done, "the line stayed open"
        return got, c.status
    got, status = asyncio.run(main())
    assert got[0] == "open" and got[-1] == "close" and got.count("data") > 10 and status == connection.DISCONNECTED
