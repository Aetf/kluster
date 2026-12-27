"""What jellyfin reads of iptv-api's passes: a channel list that stays the same, the guide, and a redirect to the best stream of each channel.

    python serve.py --channels config/channels.txt --output output --address http://iptv.example --port 8080

It answers three paths:

-   `CHANNELS_PATH`, an M3U list of every channel declared, in the order
    declared, each at a URL of this server's. It is made of the declaration
    alone, so it is the same whatever the last pass found, and before the first
    one ends.
-   `/channels/<name>.m3u8`, one channel: a redirect to one of its kept
    streams that arrives faster than it plays, by what each brings when the
    channel is asked for (`led_to`); `503` where none brings anything. Each
    redirect is logged with the stream it leads to, which is what a wrong
    picture is traced to its source by.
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
import time
import urllib.request
from collections import defaultdict, deque
from collections.abc import Generator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import quote, unquote, urljoin, urlsplit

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

#: How long the streams of a channel are measured for, all at once, in seconds,
#: when it is asked for, and how long after that one still busy is waited for
#: before it counts as bringing nothing. The player waits for as long as both,
#: unless the best stream of the last pass proves itself sooner.
MEASURE_TIME = 4
GRACE = 0.5

#: How many seconds of play a stream has to bring in one for a playback to be
#: led to it whatever the others bring. A connection to a source far away can be
#: several times slower than the last one to it, so one that barely kept up when
#: it was measured is weighed against the others.
KEEPS_UP = 2.0

#: How many bytes of a playlist are read, so that no stranger's fills the memory.
PLAYLIST_LIMIT = 1 << 18

#: How long a connection may stay silent, in seconds, before it is dropped.
CONNECTION_TIMEOUT = 30

_SEGMENT = re.compile(r'#EXTINF:\s*(\d+(?:\.\d+)?)')
_VARIANT = re.compile(r'#EXT-X-STREAM-INF:(?:.*,)?\s*BANDWIDTH=(\d+)')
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


def _asked(url: str, until: float) -> http.client.HTTPResponse:
    """The answer at `url`, of whose server no silence past `until` of the monotonic clock is waited out.

    What HTTP does not answer is refused: a playlist can name a file here, and a
    redirect lead to FTP.
    """
    if urlsplit(url).scheme not in ('http', 'https'):
        raise ValueError(f'not a URL of HTTP: {url}')
    if (left := until - time.monotonic()) <= 0:
        raise TimeoutError
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    answer = cast('object', urllib.request.urlopen(request, timeout=left))
    if not isinstance(answer, http.client.HTTPResponse):
        raise ValueError(f'led out of HTTP: {url}')
    return answer


def _arriving(answer: http.client.HTTPResponse, until: float) -> Generator[bytes]:
    """What arrives of `answer` until `until` of the monotonic clock, or until its server falls silent."""
    with suppress(TimeoutError):
        while time.monotonic() < until and (chunk := answer.read1(1 << 16)):
            yield chunk


def _playlist(url: str, until: float) -> tuple[tuple[float, str] | None, str | None]:
    """What the playlist at `url` leads a player to: the segment it begins at, with the seconds that plays, or the variant of the most bandwidth.

    A player begins a live stream at the third segment from its end, as ffmpeg
    does.
    """
    body = b''
    with _asked(url, until) as answer:
        for chunk in _arriving(answer, until):
            body += chunk
            if len(body) > PLAYLIST_LIMIT:
                raise ValueError(f'a playlist too long to read: {url}')
        base = answer.url
    segments: deque[tuple[float, str]] = deque(maxlen=3)
    most, variant = 0.0, None
    seconds, bandwidth = 0.0, None
    for line in filter(None, map(str.strip, body.decode(errors='replace').splitlines())):
        if match := _SEGMENT.match(line):
            seconds = float(match[1])
        elif match := _VARIANT.match(line):
            bandwidth = float(match[1])
        elif line.startswith('#'):
            continue
        elif bandwidth is None:
            segments.append((seconds, urljoin(base, line)))
        else:
            if bandwidth >= most:
                most, variant = bandwidth, urljoin(base, line)
            bandwidth = None
    return segments[0] if segments else None, variant


def rate(url: str, until: float) -> float:
    """How many seconds of the stream at `url` arrive in one, by what comes until `until` of the segment a player begins at; 0 where nothing does.

    Of a stream with several variants the one of the most bandwidth is measured,
    the most a player can ask for. A segment that states no length and has not
    ended is taken to arrive as fast as it plays, since what is missing of it is
    unknown.
    """
    try:
        segment, variant = _playlist(url, until)
        if variant is not None:
            segment, _ = _playlist(variant, until)
        if segment is None:
            return 0
        seconds, at = segment
        begun = time.monotonic()
        with _asked(at, until) as answer:
            received = sum(map(len, _arriving(answer, until)))
            missing = 0 if answer.isclosed() and answer.length is None else answer.length
    except (OSError, http.client.HTTPException, ValueError):
        return 0
    if not received:
        return 0
    if missing is None:
        return 1
    return seconds * received / (received + missing) / (time.monotonic() - begun)


def led_to(streams: Sequence[str]) -> str | None:
    """The one of `streams` that a playback is led to, or `None` where nothing arrives of any.

    It is the first of them, the best of the last pass, unless it does not
    arrive `KEEPS_UP` times as fast as it plays; then the next that does, and
    where none does, the fastest. The first is preferred to a faster one so that
    the requests a player makes for one playback lead to one stream.
    """
    if not streams:
        return None
    until = time.monotonic() + MEASURE_TIME
    pool = ThreadPoolExecutor(len(streams))
    measured = [pool.submit(rate, stream, until) for stream in streams]
    pool.shutdown(wait=False)
    rates: dict[str, float] = {}
    for stream, its in zip(streams, measured, strict=True):
        try:
            rates[stream] = its.result(timeout=max(0, until + GRACE - time.monotonic()))
        except TimeoutError:
            rates[stream] = 0
        if rates[stream] >= KEEPS_UP:
            return stream
    fastest = max(rates, key=rates.__getitem__)
    return fastest if rates[fastest] else None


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
            stream = led_to(kept((_written(output / KEPT) or b'').decode()).get(name, ()))
            if stream is None:
                log.warning('%s: nothing arrives of any stream of the last pass', name)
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
