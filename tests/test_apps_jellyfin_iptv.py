"""jellyfin's live TV source, declared against mocks, and its `serve` container's own command run over the files the pod carries.

The streams are answered by a server of the test's own on the loopback, and a
pass is a file in the form iptv-api writes at its end, which is a
contract of iptv-api's, as are the names it reads its configuration under.
"""

from __future__ import annotations

import http.client
import os
import socket
import sys
import threading
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import apps_jellyfin
import pytest
import pytest_asyncio
import waiting
from held_ports import held
from k8s_base_installation import VERSIONS_CONFIG
from mock_monitor import Autonaming, Recorder, declaring, run_with
from node_selection import NODES, schedulable
from process_sessions import started
from rendered_pods import config_files, container_of, mount_path, mounts, pod_of, the_one

from kluster import conventions
from kluster.components.apps import jellyfin
from kluster.components.apps.jellyfin import iptv
from kluster.lib.versions import set_pins

SERVICE = 'kubernetes:core/v1:Service'

#: How long the pod's own program may take to answer once it is started: a stop-loss.
START_TIMEOUT = 30


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def declared() -> Recorder:
    """jellyfin, whose component declares the source."""
    monitor = await run_with(Autonaming(), stack='apps')
    set_pins(VERSIONS_CONFIG)
    async with declaring():
        _ = apps_jellyfin.declared()
    return monitor


def pod(monitor: Recorder) -> dict[str, Any]:
    return pod_of(monitor, iptv.NAME)


# -- the pod -------------------------------------------------------------------


def test_iptv_api_finds_each_file_of_its_configuration_where_it_reads_it(declared: Recorder) -> None:
    """A file it finds elsewhere, or not at all, leaves it on the image's default, which has no playlist and says nothing of it."""
    update = container_of(pod(declared), 'update')
    files = config_files(declared, pod(declared), update)

    assert set(files) == {
        f'/iptv-api/config/{file}'
        for file in ('config.ini', 'demo.txt', 'subscribe.txt', 'local.txt', 'epg.txt', 'blacklist.txt')
    }
    assert all(files.values())
    assert update['workingDir'] == '/iptv-api'


def test_both_containers_are_given_the_directory_a_pass_is_written_to(declared: Recorder) -> None:
    update, serve = (container_of(pod(declared), it) for it in ('update', 'serve'))

    assert mount_path(update, 'output') == '/iptv-api/output'
    assert f'--output={mount_path(serve, "output")}' in serve['command']


def test_the_pod_runs_at_the_site_the_server_plays_the_streams_from(declared: Recorder) -> None:
    """A pass elsewhere measures another uplink than the one the server fetches the streams over, and nothing reports it."""
    source, server = (schedulable(pod_of(declared, it)['spec']) for it in (iptv.NAME, jellyfin.NAME))
    sites = {NODES[node][conventions.SITE_LABEL] for node in server}

    assert source
    assert {NODES[node][conventions.SITE_LABEL] for node in source} == sites
    assert len(sites) == 1


# -- what jellyfin reads, from the program as the pod runs it ------------------


@dataclass(frozen=True)
class Serving:
    """The `serve` container's command, answering on the loopback over the output directory `output`."""

    port: int
    output: Path

    def get(self, url: str) -> http.client.HTTPResponse:
        """What it answers at the path of `url`, with no redirect followed."""
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        connection.request('GET', urlsplit(url).path)
        return connection.getresponse()

    def listed(self) -> Mapping[str, str]:
        """The URL of each channel of the list, by its name."""
        lines = self.get('/channels.m3u').read().decode().splitlines()
        assert lines[0] == '#EXTM3U'
        return {entry.rpartition(',')[2]: url for entry, url in zip(lines[1::2], lines[2::2], strict=True)}

    def passed(self, kept: Mapping[str, Sequence[str]]) -> None:
        """Ends a pass that kept the streams `kept` of each channel, the best first."""
        entries = [
            f'#EXTINF:-1 tvg-id="{name}" tvg-name="{name}" tvg-logo="https://logo.example.invalid/a,b.png" '
            f'group-title="G",{name}\n{stream}\n'
            for name, streams in kept.items()
            for stream in streams
        ]
        (self.output / 'result.m3u').write_text('#EXTM3U x-tvg-url="http://127.0.0.1/epg/epg.gz"\n' + ''.join(entries))

    def listens(self) -> bool:
        with socket.socket() as probe:
            return probe.connect_ex(('127.0.0.1', self.port)) == 0


@pytest.fixture
def serving(declared: Recorder, tmp_path: Path) -> Generator[Serving]:
    """The container's own command, over the ConfigMaps' files where the pod mounts them, before any pass.

    What the container has of the machine is moved under a directory of the
    case's own: its mounts and its port.
    """
    container = container_of(pod(declared), 'serve')
    for path in mounts(pod(declared), container):
        (tmp_path / path.removeprefix('/')).mkdir(parents=True)
    for path, text in config_files(declared, pod(declared), container).items():
        (tmp_path / path.removeprefix('/')).write_text(text)

    def moved(argument: str, port: int) -> str:
        if argument == 'python':
            return sys.executable
        if argument.startswith('--address='):
            return argument
        if argument.startswith('--port='):
            return f'--port={port}'
        flag, equals, path = argument.rpartition('=')
        return f'{flag}{equals}{tmp_path}{path}'

    with held() as port:
        running = Serving(port, tmp_path / mount_path(container, 'output').removeprefix('/'))
        command = [moved(it, port) for it in container['command']]
        with started(command, env={'PATH': os.environ['PATH']}) as program:

            def listens() -> bool:
                status = program.poll()
                assert status is None, f'the program ended with status {status}'
                return running.listens()

            _ = waiting.until(listens, 'the program listens', within=START_TIMEOUT)
            yield running


@pytest.fixture(scope='module')
def streams() -> Generator[str]:
    """The URL of a server of live streams.

    A path under `/alive/` is the playlist of a stream that arrives faster than
    it plays, and one under `/plays/<seconds>/` of a stream whose segment plays
    for that long, which decides how the time it takes to arrive compares. One
    under `/breaks-off/` is of a stream of which next to nothing arrives, one
    under `/begins/` of a stream alive at its third segment from the end alone,
    and one under `/variants/` lists two of one stream, of which the one of more
    bandwidth is alive. Every other path but the segments' is refused.
    """
    long = '#EXTINF:1000000,\n'

    def played(path: str) -> str | None:
        match path.split('/')[1:]:
            case ['segment' | 'broken']:
                return 'a picture'
            case ['alive', _]:
                return f'#EXTM3U\n{long}/segment\n'
            case ['breaks-off', _]:
                return f'#EXTM3U\n{long}/broken\n'
            case ['begins', _]:
                return f'#EXTM3U\n{long}/gone\n{long}/segment\n{long}/gone\n{long}/gone\n'
            case ['plays', seconds, _]:
                return f'#EXTM3U\n#EXTINF:{seconds},\n/segment\n'
            case ['variants', name]:
                return (
                    f'#EXTM3U\n#EXT-X-STREAM-INF:AVERAGE-BANDWIDTH=9,BANDWIDTH=20\n/alive/{name}\n'
                    '#EXT-X-STREAM-INF:BANDWIDTH=10\n/gone\n'
                )
            case _:
                return None

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = played(self.path)
            self.send_response(404 if body is None else 200)
            self.send_header('Content-Length', str(10**18 if self.path == '/broken' else len(body or '')))
            self.end_headers()
            _ = self.wfile.write((body or '').encode())

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's parameter name
            del format, args

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield f'http://127.0.0.1:{server.server_address[1]}'
        server.shutdown()
        thread.join()


def test_each_channel_iptv_api_is_given_is_listed_at_a_url_of_the_pods_service(
    declared: Recorder, serving: Serving
) -> None:
    service = the_one(declared, SERVICE, iptv.NAME)
    (port,) = service['spec']['ports']
    (template,) = [
        text
        for path, text in config_files(declared, pod(declared), container_of(pod(declared), 'update')).items()
        if path.endswith('/demo.txt')
    ]
    channels = [it for it in template.splitlines() if it and not it.endswith(',#genre#')]
    listed = serving.listed()

    assert channels
    assert list(listed) == channels
    assert {urlsplit(it).netloc for it in listed.values()} == {
        f'{service["metadata"]["name"]}.{service["metadata"]["namespace"]}.svc:{int(port["port"])}'
    }


def test_the_list_is_the_same_before_and_after_a_pass(serving: Serving, streams: str) -> None:
    """jellyfin knows a channel by its URL, and deletes one a refresh does not find."""
    before = serving.get('/channels.m3u').read()
    serving.passed({next(iter(serving.listed())): [f'{streams}/alive/a']})

    assert serving.get('/channels.m3u').read() == before


def test_the_url_of_each_channel_leads_to_that_channels_stream(serving: Serving, streams: str) -> None:
    """Whatever its name holds: a plus sign, or characters outside ASCII."""
    listed = serving.listed()
    serving.passed({name: [f'{streams}/alive/{number}'] for number, name in enumerate(listed)})

    answers = [serving.get(url) for url in listed.values()]

    assert {it.status for it in answers} == {302}
    assert [it.getheader('location') for it in answers] == [
        f'{streams}/alive/{number}' for number in range(len(listed))
    ]


def test_a_channel_leads_past_a_stream_that_has_died_to_the_next_best_that_answers(
    serving: Serving, streams: str
) -> None:
    (name, url), *_ = serving.listed().items()
    with held() as nobody:
        serving.passed(
            {
                name: [
                    f'http://127.0.0.1:{nobody}/refused',
                    f'{streams}/gone',
                    f'{streams}/alive/b',
                    f'{streams}/alive/c',
                ]
            }
        )

        assert serving.get(url).getheader('location') == f'{streams}/alive/b'


def test_a_channel_leads_past_a_stream_that_arrives_slower_than_it_plays(serving: Serving, streams: str) -> None:
    """Such a stream answers, and stalls the player for most of the time."""
    (name, url), *_ = serving.listed().items()
    serving.passed({name: [f'{streams}/plays/0.000000000001/a', f'{streams}/variants/b']})

    assert serving.get(url).getheader('location') == f'{streams}/variants/b'


def test_a_channel_leads_past_a_stream_of_which_little_arrives(serving: Serving, streams: str) -> None:
    """However long the segment it begins at plays."""
    (name, url), *_ = serving.listed().items()
    serving.passed({name: [f'{streams}/breaks-off/a', f'{streams}/alive/b']})

    assert serving.get(url).getheader('location') == f'{streams}/alive/b'


def test_a_channel_leads_to_the_best_of_the_pass_that_keeps_up_and_not_to_a_faster_one(
    serving: Serving, streams: str
) -> None:
    """A player asks more than once for one playback, and the fastest of the moment changes between."""
    (name, url), *_ = serving.listed().items()
    serving.passed({name: [f'{streams}/alive/a', f'{streams}/plays/1000000000000000/b']})

    assert serving.get(url).getheader('location') == f'{streams}/alive/a'


def test_a_stream_is_measured_at_the_segment_a_player_begins_at(serving: Serving, streams: str) -> None:
    """The oldest one listed may be gone by then, and the newest not whole yet."""
    (name, url), *_ = serving.listed().items()
    serving.passed({name: [f'{streams}/begins/a']})

    assert serving.get(url).getheader('location') == f'{streams}/begins/a'


def test_a_channel_whose_every_stream_is_slow_leads_to_the_fastest(serving: Serving, streams: str) -> None:
    (name, url), *_ = serving.listed().items()
    serving.passed({name: [f'{streams}/plays/{seconds}/a' for seconds in ('0.000000000001', '0.00001')]})

    assert serving.get(url).getheader('location') == f'{streams}/plays/0.00001/a'


def test_a_channel_with_no_stream_that_answers_is_an_error_to_the_player(serving: Serving, streams: str) -> None:
    (name, url), (_, other), *_ = serving.listed().items()

    before = serving.get(url).status
    serving.passed({name: [f'{streams}/gone']})

    assert [before, serving.get(url).status, serving.get(other).status] == [503, 503, 503]


def test_the_guide_is_the_last_passs(serving: Serving) -> None:
    before = serving.get('/guide.xml').status
    guide = "<?xml version='1.0' encoding='utf-8'?>\n<tv></tv>"
    (serving.output / 'epg').mkdir()
    (serving.output / 'epg' / 'epg.xml').write_text(guide)

    assert before == 503
    assert serving.get('/guide.xml').read().decode() == guide


def test_the_probes_ask_what_answers_before_any_pass(declared: Recorder, serving: Serving) -> None:
    """A probe that waited for a stream would restart the pod whenever the playlists are out of reach."""
    container = container_of(pod(declared), 'serve')

    assert {serving.get(container[it]['httpGet']['path']).status for it in ('readinessProbe', 'livenessProbe')} == {200}
