"""The terminal's server with an exchange that plays back a recording, for browser tests. python tests/live_server.py PORT

The exchange is named "TEST RECORDING" on every screen, so that nobody can take it for a live market. This file is not part of the package.
"""
import json
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "python")]

from live_fixture import CLASS, Playback, settings  # noqa: E402

from quantlob.live import recorder  # noqa: E402
from quantlob.live.hub import LiveHub  # noqa: E402
from quantlob.live.market import LiveMarket  # noqa: E402
from quantlob.live.venues import NasdaqITCHAdapter  # noqa: E402
from quantlob.terminal import server  # noqa: E402


class TestBitstamp(CLASS["bitstamp"]):
    title = "TEST RECORDING"


class TestBinance(CLASS["binance"]):
    title = "TEST RECORDING 2"


def main(port: int) -> None:
    home = Path(tempfile.mkdtemp(prefix="quantlob_live_"))
    recorder.HOME = LiveMarket.home = home
    x = {}

    def make(cls):
        x[cls.venue] = Playback(cls.venue, 1.0, 3.0)
        return x[cls.venue].adapter(cls)
    hub = LiveHub(dict(bitstamp=TestBitstamp, binance=TestBinance, nasdaq=NasdaqITCHAdapter), make=make, clock=lambda: x["bitstamp"].clock() if x else 1, audits=False)
    # a market maker close to the market, so that half a minute is enough for fills
    hub.settings = lambda m, source: dict(label="test settings", families={f: settings(spread_mult=0.05, weights=dict(imb1=1.0, ofi_w1=1.0) if f == "signal" else {}) for f in ("fixed", "avellaneda_stoikov", "inventory_aware", "signal")})
    server._hub = hub

    def finish(sid: str) -> None:
        from quantlob.live.report import write
        from quantlob.live.sessions import Session, compare
        s = Session(sid)
        compare(s)
        write(s)
    server._finish = lambda sid: threading.Thread(target=finish, args=(sid,), daemon=True).start()

    class Handler(server.Handler):
        def do_POST(self):
            if self.path.startswith("/test/"):
                what, b = self.path[6:], x["bitstamp"]
                if what == "cut":
                    b.cut()
                elif what in ("mute", "unmute"):
                    b.mute = what == "mute"
                elif what == "lose":
                    b.damage = [lambda t: None]
                return self._send(json.dumps(dict(ok=True)).encode(), "application/json")
            return super().do_POST()
    print(f"ready on {port}", flush=True)
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main(int(sys.argv[1]))
