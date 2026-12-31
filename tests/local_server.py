"""An HTTP server a case runs on a thread of its own process, for as long as a block lasts.

`socketserver`'s `shutdown` returns once `serve_forever` has looked whether it
is to stop, which it does every half second unless told otherwise. That half
second is all a case would spend on most of these servers, so `serving` has
one look far more often. The pause changes how soon the block ends, and
nothing a case finds.
"""

from __future__ import annotations

import socketserver
import threading
from collections.abc import Generator
from contextlib import contextmanager

#: The pause, in seconds, between two looks of a server at whether it is to stop.
POLL_INTERVAL = 0.01


@contextmanager
def serving(server: socketserver.TCPServer) -> Generator[str]:
    """`server` answering for as long as the block lasts, at the URL it yields, which ends without a slash; closed after."""
    thread = threading.Thread(target=server.serve_forever, args=(POLL_INTERVAL,), daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}'
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
