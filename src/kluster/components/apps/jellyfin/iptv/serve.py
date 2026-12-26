"""What jellyfin reads of iptv-api's passes: a channel list that stays the same, the guide, and a redirect to the best stream of each channel.

    python serve.py --channels config/channels.txt --output output --address http://iptv.example --port 8080

It answers three paths:

-   `CHANNELS_PATH`, an M3U list of every channel declared, in the order
    declared, each at a URL of this server's. It is made of the declaration
    alone, so it is the same whatever the last pass found, and before the first
    one ends.
-   `/channels/<name>.m3u8`, one channel: a redirect to the first of its kept
    streams that answers now, the best of the last pass first; `503` where none
    does. Each redirect is logged with the stream it leads to, which is what a
    wrong picture is traced to its source by.
-   `GUIDE_PATH`, the programme guide of the last pass, in XMLTV; `503` before
    there is one.

A channel's URL ends in `.m3u8` because ffmpeg takes a playlist for one by the
name it asked for, not by the name a redirect leads to.
"""

from __future__ import annotations

import argparse
import http.client
import logging
import re
import signal
import sys
import threading
import urllib.request
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import quote, unquote, urlsplit

log = logging.getLogger('iptv')

CHANNELS_PATH = '/channels.m3u'
GUIDE_PATH = '/guide.xml'

#: Where iptv-api writes what a pass kept and its guide, under its output
#: directory (its `final_file` and `epg_result_path`).
KEPT = 'result.m3u'
GUIDE = 'epg/epg.xml'

#: The picture of a channel, by its name: the collection iptv-api takes its
#: own from by default (its `logo_url`).
LOGO = 'https://www.xn--rgv465a.top/tvlogo/{name}.png'

#: What a stream is asked with: a browser's name, as jellyfin gives when it
#: plays one, since a source may answer some players and refuse others.
USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'
)

#: How long a stream may take to answer, in seconds, before the next is tried.
ANSWER_TIMEOUT = 4

#: How long a connection may stay silent, in seconds, before it is dropped.
CONNECTION_TIMEOUT = 30

_CHANNEL = re.compile(r'/channels/(?P<name>[^/]+)\.m3u8')


@dataclass(frozen=True)
class Channel:
    """A channel by its name, which iptv-api and its guide know it by too, and the group it is listed in."""

    name: str
    group: str


def declared(text: str) -> list[Channel]:
    """The channels of iptv-api's template: a name on each line, under the line `<group>,#genre#` of its group."""
    channels: list[Channel] = []
    group = ''
    for line in filter(None, map(str.strip, text.splitlines())):
        name, comma, _ = line.partition(',')
        if comma:
            group = name
        else:
            channels.append(Channel(name, group))
    return channels


def channel_list(channels: Sequence[Channel], address: str) -> str:
    """The M3U list of `channels`, each at its URL under `address` and numbered as declared.

    Jellyfin's database knows each channel by its URL, so another form of it
    makes every channel a new one, without what users marked on the old.
    """
    lines = ['#EXTM3U']
    for number, channel in enumerate(channels, start=1):
        name = quote(channel.name)
        lines += [
            f'#EXTINF:-1 tvg-id="{channel.name}" tvg-chno="{number}" tvg-logo="{LOGO.format(name=name)}" '
            f'group-title="{channel.group}",{channel.name}',
            f'{address}/channels/{name}.m3u8',
        ]
    return '\n'.join(lines) + '\n'


def kept(text: str) -> Mapping[str, Sequence[str]]:
    """The streams a pass kept for each channel, in the order it wrote them, which is the best first."""
    streams: defaultdict[str, list[str]] = defaultdict(list)
    name = ''
    for line in text.splitlines():
        if line.startswith('#EXTINF'):
            name = line.rpartition(',')[2].strip()
        elif line and not line.startswith('#'):
            streams[name].append(line.strip())
    return streams


def answers(url: str) -> bool:
    """Whether the stream at `url` answers a player now; what is not HTTP does not."""
    if urlsplit(url).scheme not in ('http', 'https'):
        return False
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, headers={'User-Agent': USER_AGENT}), timeout=ANSWER_TIMEOUT
        ):
            return True
    except (OSError, http.client.HTTPException, ValueError):
        return False


def first_that_answers(streams: Sequence[str]) -> str | None:
    """The first of `streams` that answers now, or `None`."""
    return next(filter(answers, streams), None)


def _handler(channels: str, output: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        # Every read and write of the connection; `handle_one_request` drops
        # a connection whose read outlasts it.
        timeout = CONNECTION_TIMEOUT

        def do_GET(self) -> None:
            if self.path == CHANNELS_PATH:
                self._file('audio/x-mpegurl', channels.encode())
            elif self.path == GUIDE_PATH:
                self._file('application/xml', _written(output / GUIDE))
            elif match := _CHANNEL.fullmatch(self.path):
                self._stream(unquote(match['name']))
            else:
                self._nothing(HTTPStatus.NOT_FOUND)

        def _stream(self, name: str) -> None:
            stream = first_that_answers(kept((_written(output / KEPT) or b'').decode()).get(name, ()))
            if stream is None:
                log.warning('%s: no stream of the last pass answers', name)
                self._nothing(HTTPStatus.SERVICE_UNAVAILABLE)
                return
            log.info('%s: %s', name, stream)
            self._nothing(HTTPStatus.FOUND, location=stream)

        def _file(self, content_type: str, body: bytes | None) -> None:
            if body is None:
                self._nothing(HTTPStatus.SERVICE_UNAVAILABLE)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _nothing(self, status: HTTPStatus, *, location: str | None = None) -> None:
            self.send_response(status)
            if location is not None:
                self.send_header('Location', location)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's parameter name
            del format, args

    return Handler


def _written(file: Path) -> bytes | None:
    """What a pass wrote to `file`, or `None` before one has."""
    try:
        return file.read_bytes()
    except FileNotFoundError:
        return None


def server(channels: Sequence[Channel], output: Path, address: str, port: int) -> ThreadingHTTPServer:
    """The server of `channels` on `port`, over what iptv-api writes under `output`, its URLs under `address`."""
    return ThreadingHTTPServer(('', port), _handler(channel_list(channels, address), output))


def main(argv: Sequence[str] | None = None) -> int:
    """Serves until SIGTERM."""
    parser = argparse.ArgumentParser(description="Serve iptv-api's channels, each at a URL that stays the same.")
    parser.add_argument('--channels', type=Path, required=True, help="iptv-api's channel template")
    parser.add_argument('--output', type=Path, required=True, help="iptv-api's output directory")
    parser.add_argument('--address', required=True, help='the URL this server is reached at')
    parser.add_argument('--port', type=int, required=True, help='the port it is served on')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', stream=sys.stderr)
    channels, port = declared(cast('Path', args.channels).read_text(encoding='utf-8')), cast('int', args.port)
    serving = server(channels, cast('Path', args.output), cast('str', args.address), port)
    # The kernel drops a signal process 1 has no handler for. `shutdown` waits
    # for `serve_forever` to return, which the handler interrupts, so it is
    # called from a thread.
    _ = signal.signal(signal.SIGTERM, lambda _signum, _frame: threading.Thread(target=serving.shutdown).start())
    log.info('serving %d channels on port %d', len(channels), port)
    serving.serve_forever()
    log.info('stopped by SIGTERM')
    return 0


if __name__ == '__main__':
    sys.exit(main())
