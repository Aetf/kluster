"""The nodes' disk check, run as its CronJob runs it, over the kernel lines the pinned agent sends the pinned store.

The one case holds two programs to each other that nothing else compares: the
agent, which writes the fields a kernel's line carries, and the check, whose
queries name them. The agent runs under the flags and the environment
`logs.agent_spec` declares, and the check is the command, the files and the
user of the CronJob `k8s-base` declares, in the image its pin names. All of it
runs in one container of that image, with no network but its own loopback, where
the store answers under its Service's name. A node is an agent run with that
node's name, over that node's file, one after another at the one path.

It runs as `pinned_image` has a case run an image: skipped where podman is not
on `PATH`, failed on CI's runner. The lines are the kernel's: the two of a write
the worker's disk failed, and the rest as its source formats them at 6.18
(`node_disk_check.FAILURES` names where).
"""

from __future__ import annotations

import json
import re
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, cast

import image_busybox
import process_sessions
import pytest
import pytest_asyncio
from k8s_base_installation import VERSIONS_CONFIG, Run, applied
from mock_monitor import AUTONAME_SUFFIX
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT, PULL_TIMEOUT, pinned, pulled, require_podman
from pod_containers import lay_in, podman
from rendered_pods import mounts

from kluster import conventions
from kluster.components.monitoring import logs
from kluster.components.monitoring.node_disk_check import QUOTED, SILENCE
from kluster.conventions.schedule import NODE_DISK_CHECK

pytestmark = pytest.mark.images(pinned('oci-sdk'), pinned('logs-store'), pinned('logs-agent'))

CRONJOB = 'kubernetes:batch/v1:CronJob'
CONFIGMAP = 'kubernetes:core/v1:ConfigMap'

#: The label the container carries, and so the census of what a run has left:
#: `podman ps --all --filter label=kluster-test=test_node_disk_check`.
LABEL = f'kluster-test={Path(__file__).stem}'

#: Where each image keeps its one binary, by the name of its pin.
BINARIES = {'logs-store': '/victoria-logs-prod', 'logs-agent': '/vlagent-prod'}

#: The bound on what the container does, and on each wait inside it for the
#: store to answer or to hold what an agent read: stop-losses, which nothing
#: asserts on.
RUN_TIMEOUT = 120
WAIT_TIMEOUT = 30
CASE_TIMEOUT = 3 * PULL_TIMEOUT + RUN_TIMEOUT + 120

#: The write the worker's pool disk failed: the request, and the file behind it.
DISK = 'I/O error, dev vdc, sector 22129312 op 0x1:(WRITE) flags 0x100000 phys_seg 1 prio class 2'
INODE = 'dm-29: writeback error on inode 6367694, offset 0, sector 6382112'
LOST_WRITE = (
    f'kern:     err: [2026-12-25T10:24:28.612643855Z]: {DISK}',
    f'kern:     err: [2026-12-25T10:24:27.96117797Z]: {INODE}',
)

#: What is no failure: a discard a disk refused, a program that writes such a
#: line itself, and a volume mounted.
HARMLESS = (
    'kern:     err: [2026-12-25T11:00:00.1Z]: critical target error, dev sda, sector 8 op 0x3:(DISCARD) flags 0x800 phys_seg 1 prio class 2',
    f'user: warning: [2026-12-25T11:00:01.1Z]: {DISK}',
    'kern:  notice: [2026-12-25T11:00:02.1Z]: XFS (dm-3): Mounting V5 Filesystem 1ec0e5c4-bda2-4836-9809-3cc786f1e5bf',
    'kern:    info: [2026-12-25T11:00:02.2Z]: XFS (dm-3): Ending clean mount',
)

#: The other forms, in the order the kernel gave them, as many as a run quotes of a node.
OTHERS = (
    'critical medium error, dev sda, sector 2048 op 0x0:(READ) flags 0x80700 phys_seg 1 prio class 2',
    'Buffer I/O error on dev dm-3, logical block 11, lost async page write',
    'XFS (dm-3): log I/O error -5',
    'XFS (dm-3): Metadata CRC error detected at xfs_agf_read_verify+0x5d/0x100, xfs_agf block 0x1',
    'XFS (dm-3): Filesystem has been shut down due to log error (0x2).',
)

#: A record of a filesystem's log that is not the one written, by which a volume
#: does not mount (`xlog_recover_process`, `fs/xfs/xfs_log_recover.c`).
UNMOUNTABLE = 'XFS (dm-7): log record CRC mismatch: found 0x5d2c1d0f, expected 0x9a41e07b.'

#: What runs in the container, handed on its standard input what to run: the
#: check with no store, the store, and then each step's files, a node's lines
#: at a time, and the check again. It prints each run's status and log.
DRIVER = r"""
import datetime, json, os, subprocess, sys, time, urllib.parse, urllib.request

given = json.load(sys.stdin)


def post(path, body):
    with urllib.request.urlopen(given['store'] + path, data=body.encode()) as answer:
        return answer.read().decode()


def held(node):
    # By their stream, as the check asks: the store finds a new one by it once it has flushed, which it does by itself each second.
    post('/internal/force_flush', '')
    query = f'{{file="{given["file"]}",node="{node}"}}'
    return len(post('/select/logsql/query', urllib.parse.urlencode({'query': query})).splitlines())


def until(ready, what):
    deadline = time.monotonic() + given['wait']
    while True:
        try:
            if ready():
                return
        except OSError:
            pass
        if time.monotonic() > deadline:
            sys.exit(f'{what} did not come within {given["wait"]}s')
        time.sleep(0.05)


def aged(node, line):
    # A line an agent read before the silence the check allows.
    read = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=given['aged_seconds'])
    row = {'_time': read.isoformat(), '_msg': line, 'file': given['file'], 'node': node}
    post('/insert/jsonline?_stream_fields=file,node', json.dumps(row) + '\n')
    until(lambda: held(node), f'the aged line of {node}')


def collected(node, lines):
    before = held(node)
    with open(given['file'], 'w') as out:
        out.write(''.join(f'{line}\n' for line in lines))
    agent = subprocess.Popen(
        ['/agent', *given['agent'], f'-tmpDataPath=/work/{node}'],
        env={given['node_variable']: node}, cwd='/work', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    until(lambda: held(node) >= before + len(lines), f'the lines of {node}')
    agent.terminate()
    agent.wait()
    os.unlink(given['file'])


def checked():
    done = subprocess.run(given['check'], capture_output=True, text=True)
    return {'status': done.returncode, 'log': done.stderr}


runs = [checked()]
subprocess.Popen(
    ['/store', '-storageDataPath=/work/store', f'-retentionPeriod={given["retention"]}'],
    cwd='/work', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
until(lambda: post('/health', '') == 'OK', 'the store')
for step in given['steps']:
    for node, line in step['aged'].items():
        aged(node, line)
    for node, lines in step['files'].items():
        collected(node, lines)
    runs.append(checked())
json.dump(runs, sys.stdout)
"""

#: A verdict as a run logs it, after the time and the level.
VERDICT = re.compile(r'^\S+ \S+ [A-Z]+ (?P<subject>[^:]+): (?P<verdict>ok|FAILED) — (?P<observed>.*)$', re.M)


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    return await applied()


def _runs(run: Run, steps: list[dict[str, Any]], cache: Path) -> list[dict[str, Any]]:
    """The declared check run once with no store and once after each of `steps`: each run's status, and its log."""
    require_podman('the check runs in its pinned image')
    (job,) = [
        it.inputs for it in run.monitor.of_type(CRONJOB) if it.inputs['metadata']['name'] == NODE_DISK_CHECK.cronjob
    ]
    pod = job['spec']['jobTemplate']['spec']['template']
    (container,) = pod['spec']['containers']
    ((directory, mount),) = mounts(pod, container).items()
    (files,) = [
        it.inputs['data']
        for it in run.monitor.of_type(CONFIGMAP)
        if f'{it.name}-{AUTONAME_SUFFIX}' == mount.volume['configMap']['name']
    ]
    agent = cast('dict[str, Any]', logs.agent_spec(image=pinned('logs-agent')))
    (node_variable,), (remote,) = agent['extraEnvs'], agent['remoteWrite']
    given = {
        'store': logs.URL,
        'file': logs.KERNEL_LOG,
        'check': container['command'],
        'agent': [
            *(f'-{flag}={value}' for flag, value in agent['extraArgs'].items()),
            f'-remoteWrite.url={remote["url"]}',
            '-httpListenAddr=127.0.0.1:0',
            # How long it gathers lines before it sends them, a second by default.
            '-remoteWrite.flushInterval=20ms',
        ],
        'node_variable': node_variable['name'],
        'retention': conventions.duration(logs.RETENTION),
        'aged_seconds': int(SILENCE.total_seconds()) + 3600,
        'wait': WAIT_TIMEOUT,
        'steps': steps,
    }
    user = int(pod['spec']['securityContext']['runAsUser'])
    image = pulled(pinned(image_busybox.pins_of(VERSIONS_CONFIG)[container['image']]))
    name = f'kluster-test-node-disk-check-{uuid.uuid4().hex[:12]}'
    with process_sessions.removing(name, timeout=COMMAND_TIMEOUT):
        _ = podman(
            'create', '--rm', '--interactive', f'--timeout={CONTAINER_TIMEOUT}', f'--label={LABEL}',
            process_sessions.LOG_TO_FILE, f'--name={name}', '--network=none', '--http-proxy=false', '--read-only',
            f'--add-host={logs.WORKLOAD}.{conventions.MONITORING_NAMESPACE}.svc:127.0.0.1',
            f'--tmpfs={Path(logs.KERNEL_LOG).parent}:mode=1777', '--tmpfs=/work:mode=1777',
            f'--user={user}:{user}', '--entrypoint=python', image, '-I', '-B', '-c', DRIVER,
        )  # fmt: skip
        lay_in(name, {f'{directory}/{it}': text for it, text in files.items()})
        for pin, binary in BINARIES.items():
            held = image_busybox.copied(pinned(pin), binary, cache)
            _ = podman('cp', '--archive=false', str(held), f'{name}:/{pin.removeprefix("logs-")}')
        done = process_sessions.run(
            ['podman', 'start', '--attach', '--interactive', name],
            input=json.dumps(given).encode(),
            timeout=RUN_TIMEOUT,
        )
    assert done.returncode == 0, done.stderr.decode()
    return json.loads(done.stdout)


def _verdicts(run: dict[str, Any]) -> tuple[set[str], dict[str, list[str]]]:
    """Whom a run passed, and what it found of each it failed, where every one names the row's playbook."""
    passed: set[str] = set()
    found: defaultdict[str, list[str]] = defaultdict(list)
    for verdict in VERDICT.finditer(run['log']):
        if verdict['verdict'] == 'ok':
            passed.add(verdict['subject'])
            continue
        observed, _, playbook = verdict['observed'].partition('; playbook: ')
        assert playbook == str(NODE_DISK_CHECK.playbook)
        found[verdict['subject']].append(observed)
    assert run['status'] == (1 if found else 0), run['log']
    return passed, dict(found)


@pytest.mark.timeout(CASE_TIMEOUT)
def test_a_failed_read_or_write_fails_the_run_and_names_its_node_and_so_does_a_node_that_went_silent(
    applied: Run, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The lost write of 2026-12-25 is found and named, each once; what is no failure passes, and so does a node a new store holds nothing of.

    A node is silent once the store has held kernel lines for longer than the
    silence the check allows, and none of that node within it.
    """
    quiet, healthy, unheard, hit = conventions.ALL_NODES
    others = [f'kern:     err: [2026-12-25T12:00:0{at}.5Z]: {it}' for at, it in enumerate(OTHERS)]

    unanswered, clean, lost, last = _runs(
        applied,
        [
            {'aged': {}, 'files': {healthy: HARMLESS}},
            # An agent that was killed sends lines again.
            {'aged': {quiet: HARMLESS[-1]}, 'files': {hit: (*LOST_WRITE, *LOST_WRITE)}},
            {
                'aged': {},
                'files': {unheard: others, quiet: [f'kern:   alert: [2026-12-25T13:00:00.5Z]: {UNMOUNTABLE}']},
            },
        ],
        image_busybox.cache_directory(request.config, tmp_path_factory),
    )

    passed, found = _verdicts(unanswered)
    assert not passed
    assert list(found) == ['the log store']

    assert _verdicts(clean) == (set(conventions.ALL_NODES), {})

    passed, found = _verdicts(lost)
    assert passed == {healthy}
    assert found.pop(hit) == [f'2026-12-25T10:24:27.96117797Z {INODE}', f'2026-12-25T10:24:28.612643855Z {DISK}']
    assert set(found) == {quiet, unheard}
    assert all('no line' in line for (line,) in found.values())

    _, found = _verdicts(last)
    assert len(OTHERS) == QUOTED
    assert [line.split(' ', 1)[1] for line in found[unheard]] == list(OTHERS)
    assert found[quiet] == [f'2026-12-25T13:00:00.5Z {UNMOUNTABLE}']
    assert set(found) == {quiet, unheard, hit}
