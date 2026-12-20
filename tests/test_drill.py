"""`drill rebuild`: operations.md §3.5's steps as the script runs them, against stand-ins for every tool.

Every command a step starts goes to `Estate`, which answers as the estate
would -- `pulumi`, `kubectl`, `kubeseal`, `talosctl`, `doggo`, `gh`,
`credentials` -- and records what was started, in which mode and under which
environment. The operator is `Operator`, answering each question by what it
asks. What is under test is the script's own: which commands run in which
order, what is refused before anything runs, what a reading is judged, and
what reaches the run's directory.

The seam between §3.5 and the script is held here too: the runbook's step
headings and `steps.STEPS` are one list, each heading naming its own
`drill rebuild <n>`. And the scope's patterns are held to the URNs the
`physical` program registers, the side of that seam the drill does not write.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import process_sessions
import pytest
import pytest_asyncio
from engine_urns import engine_urns
from mock_monitor import declaring
from physical_installation import install

from kluster import conventions
from kluster.conventions import schedule
from kluster.lib import workstation
from kluster.scripts import manual_run
from kluster.scripts.credentials import oci_recovery, sealing
from kluster.scripts.drill import capacity, chain, cli, readings, record, scope, steps, tools
from kluster.scripts.drill.readings import NoReading
from kluster.scripts.drill.record import Verdict
from kluster.scripts.drill.tools import Completed, Mode
from kluster.scripts.perf import cluster
from kluster.stacks import physical

ROOT = Path(__file__).parent.parent
RUNBOOK = ROOT / 'docs' / 'operations.md'

#: A fixed moment every case's clock reads.
NOW = dt.datetime(2026, 11, 21, 8, 0, tzinfo=dt.UTC)

#: The environment `mise x` starts the drill with: the stack passphrase and
#: the estate's backend, both from the checkout's slots.
BASE = {
    'PATH': os.environ.get('PATH', ''),
    'PULUMI_CONFIG_PASSPHRASE': 'the-stack-passphrase',
    'PULUMI_BACKEND_URL': 'postgres://operator@192.0.2.10:5432/pulumi_state',
}

#: What the stand-in prints under `--show-secrets` and nowhere else.
SECRET = 'a-value-only-show-secrets-prints'

COMMITTED_CERTIFICATE = conventions.SEALING_CERTIFICATE.read_text()

NODES = {'cp1': '10.20.0.11', 'cp2': '10.20.0.12', 'cp3': '10.20.0.13'}
VOLUME = next(iter(conventions.NODE_VOLUMES))


# --------------------------------------------------------------------------
# The stand-ins.
# --------------------------------------------------------------------------

type Reply = Completed | Callable[[tuple[str, ...]], Completed]


@dataclass(frozen=True)
class Call:
    argv: tuple[str, ...]
    mode: Mode
    env: dict[str, str]


def _holds(argv: Sequence[str], needle: Sequence[str]) -> bool:
    """Whether every word of `needle` is in `argv`, in order."""
    words = iter(argv)
    return all(any(word == wanted for word in words) for wanted in needle)


def done(out: str = '', *, exit: int = 0, err: str = '') -> Completed:  # noqa: A002 -- named as `Completed` names it
    return Completed((), exit, out, err)


#: A finished Job's conditions as Kubernetes 1.36's controller leaves them: two
#: of them true.
COMPLETE = [('SuccessCriteriaMet', 'True'), ('Complete', 'True')]
FAILED = [('FailureTarget', 'True'), ('Failed', 'True')]


@dataclass
class Jobs:
    """The monitoring namespace's Jobs, by name, each with its conditions; one not named here has completed."""

    conditions: dict[str, list[tuple[str, str]]] = field(default_factory=dict[str, list[tuple[str, str]]])
    active: list[str] = field(default_factory=list[str])

    def held(self, name: str) -> list[tuple[str, str]]:
        return self.conditions.get(name, COMPLETE)

    def wait(self, argv: tuple[str, ...]) -> Completed:
        """`kubectl wait` on a Job, as the pinned release answers it."""
        (target,) = [word.removeprefix('job/') for word in argv if word.startswith('job/')]
        for word in argv:
            if word.startswith('--for=condition='):
                kind = word.removeprefix('--for=condition=')
                return done() if (kind, 'True') in self.held(target) else done(exit=1, err='timed out waiting')
            matched = sum(1 for _, status in self.held(target) if status == 'True')
            if word.startswith('--for=jsonpath=') and '@.status=="True"' in word and matched > 1:
                return done(exit=1, err='given jsonpath expression matches more than one value')
        return done(exit=1, err='no condition this stand-in reads')

    def get(self, argv: tuple[str, ...]) -> Completed:
        name = argv[argv.index('job') + 1]
        conditions = [{'type': kind, 'status': status} for kind, status in self.held(name)]
        return done(json.dumps({'metadata': {'name': name}, 'status': {'conditions': conditions}}))

    def listed(self, argv: tuple[str, ...]) -> Completed:
        del argv
        items = [{'metadata': {'name': name}, 'status': {'active': 1}} for name in self.active]
        return done(json.dumps({'items': items}))


@dataclass
class Estate:
    """Every tool a step starts, answering by the words of its command line; the last rule given wins."""

    rules: list[tuple[tuple[str, ...], Reply]] = field(default_factory=list[tuple[tuple[str, ...], Reply]])
    calls: list[Call] = field(default_factory=list[Call])
    jobs: Jobs = field(default_factory=Jobs)

    def answer(self, *needle: str, reply: Reply) -> None:
        self.rules.insert(0, (needle, reply))

    def __call__(self, argv: Sequence[str], *, env: dict[str, str] | Any, cwd: Path, mode: Mode) -> Completed:
        del cwd
        self.calls.append(Call(tuple(argv), mode, dict(env)))
        for needle, reply in self.rules:
            if _holds(argv, needle):
                got = reply(tuple(argv)) if callable(reply) else reply
                return Completed(tuple(argv), got.exit, got.out, got.err)
        return Completed(tuple(argv), 127, '', f'no stand-in answers {" ".join(argv)}')

    def ran(self, *needle: str) -> list[Call]:
        return [call for call in self.calls if _holds(call.argv, needle)]


@dataclass
class Operator:
    """The person at the terminal: each question answered by the first key it contains, in turn."""

    answers: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    asked: list[str] = field(default_factory=list[str])

    def __call__(self, question: str) -> str | None:
        self.asked.append(question)
        for key, queue in self.answers.items():
            if key in question:
                return queue.pop(0) if queue else None
        return None


def _resource(urn: str, *, protect: bool = False, secret: str = 'ciphertext') -> dict[str, Any]:
    return {'urn': urn, 'type': urn.split('::')[2].rsplit('$', 1)[-1], 'protect': protect, 'outputs': {'value': secret}}


#: `physical`'s state as the stand-in exports it: the node volume, outside
#: the scope and protected; the three instances, each in an availability
#: domain of its own; and the dedicated VIP's reserved address.
PROTECTED_URN = 'urn:pulumi:physical::kluster::oci:Core/volume:Volume::kluster-hath-cache'
IN_SCOPE_URN = f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/instance:Instance::kluster-cp1'
INSTANCES = [f'kluster-{node}' for node in conventions.CLOUD_NODES]
DOMAINS = [f'ZRbp:PHX-AD-{index}' for index in range(1, len(INSTANCES) + 1)]
VIP_OCID = 'ocid1.publicip.vip1'
VOLUME_OCID = 'ocid1.volume.hath-cache'


def exported(*, private_ip_id: str = '') -> Callable[[tuple[str, ...]], Completed]:
    """The export of that state, its reserved address on `private_ip_id`; every value secret under `--show-secrets`."""

    def export(argv: tuple[str, ...]) -> Completed:
        secret = SECRET if '--show-secrets' in argv else '[secret]'
        volume = _resource(PROTECTED_URN, protect=True, secret=secret)
        volume |= {'id': VOLUME_OCID, 'outputs': {'displayName': f'kluster-{VOLUME}', 'value': secret}}
        instances = [
            {
                'urn': f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/instance:Instance::{name}',
                'type': steps.INSTANCE,
                'id': f'ocid1.instance.{name}',
                'outputs': {'displayName': name, 'availabilityDomain': domain, 'value': secret},
            }
            for name, domain in zip(INSTANCES, DOMAINS, strict=True)
        ]
        vip = {
            'urn': f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/publicIp:PublicIp::{steps.VIP}',
            'type': steps.PUBLIC_IP,
            'id': VIP_OCID,
            'outputs': {'displayName': steps.VIP, 'privateIpId': private_ip_id},
        }
        return done(json.dumps({'deployment': {'resources': [volume, *instances, vip]}}))

    return export


def _left_read(argv: tuple[str, ...]) -> Completed:
    """`credentials derived oci-physical read` over the reserved address and the volume, as its own lines print them."""
    del argv
    lines = [
        oci_recovery.Reading(
            'public-ip', VIP_OCID, steps.VIP, 'AVAILABLE', ('address=203.0.113.20', 'lifetime=RESERVED', 'assigned=-')
        ),
        oci_recovery.Reading('volume', VOLUME_OCID, f'kluster-{VOLUME}', 'AVAILABLE', ('attached-to=-',)),
    ]
    return done('\n'.join(line.line() for line in lines) + '\n')


def _discovered(uuid: str | None, partition_uuid: str | None, *, label: str = f'u-{VOLUME}') -> str:
    spec = {'partition_label': label, 'name': 'xfs', 'uuid': uuid, 'partition_uuid': partition_uuid}
    other = {'partition_label': 'EPHEMERAL', 'name': 'xfs', 'uuid': 'e', 'partition_uuid': 'e'}
    return '\n'.join(json.dumps({'node': '10.20.0.11', 'spec': each}, indent=2) for each in (other, spec))


def _sources(copy_methods: dict[str, str]) -> str:
    """The backed claims' sources, by `<namespace>/<name>`, as `kubectl get -o json` lists them."""
    items = [
        {
            'metadata': dict(zip(('namespace', 'name'), key.split('/'), strict=True)),
            'spec': {'restic': {'copyMethod': how}},
        }
        for key, how in copy_methods.items()
    ]
    return json.dumps({'items': items})


def estate() -> Estate:
    """The estate as a rebuild meets it: every read answers whole, every write succeeds."""
    stand = Estate()
    outputs = dict(zip(readings.OUTPUTS, ('203.0.113.10', '2001:db8::10', '203.0.113.20', '2001:db8::a'), strict=True))
    stand.answer('gh', reply=done())
    stand.answer('pulumi', reply=done())
    stand.answer('pulumi', 'stack', 'export', reply=exported())
    for name, value in outputs.items():
        stand.answer('pulumi', 'stack', 'output', name, reply=done(value + '\n'))
    stand.answer('pulumi', 'stack', 'output', 'node_private_ips', '--json', reply=done(json.dumps(NODES)))
    anchors = {
        readings.ANCHORS[0]: '203.0.113.10\n',
        readings.ANCHORS[1]: '2001:db8::10\n',
        readings.ANCHORS[2]: '203.0.113.20\n',
        readings.ANCHORS[3]: '',
    }
    for (name, kind), printed in anchors.items():
        stand.answer('doggo', '--short', name, kind, reply=done(printed))
    stand.answer('talosctl', 'get', 'discoveredvolumes', reply=done(_discovered('fs-uuid', 'gpt-guid')))
    stand.answer('kubeseal', reply=done(COMMITTED_CERTIFICATE))
    stand.answer('kubectl', reply=done())
    stand.answer(
        'kubectl',
        'get',
        '--raw',
        cluster.history('/metrics'),
        reply=done('vm_rows{type="storage/big"} 100\nvm_rows{type="storage/small"} 20\n'),
    )
    stand.answer(
        'kubectl',
        'get',
        '--raw',
        cluster.history(readings.EARLIEST_QUERY),
        reply=done('{"data":{"result":[{"value":[0,"1700000000"]}]}}'),
    )
    stand.answer('kubectl', 'get', 'replicationsource', reply=done(_sources({'apps/one': 'Clone'})))
    stand.answer('kubectl', 'get', 'jobs', reply=stand.jobs.listed)
    stand.answer('kubectl', 'get', 'job', '-o', 'json', reply=stand.jobs.get)
    stand.answer('kubectl', 'get', 'job', steps.DRILL_BACKUP_JOB, '-o', 'jsonpath={.status.succeeded}', reply=done('1'))
    stand.answer(
        'kubectl',
        'wait',
        reply=lambda argv: stand.jobs.wait(argv) if any(word.startswith('job/') for word in argv) else done(),
    )
    stand.answer('ssh', reply=done())
    stand.answer('credentials', reply=done())
    stand.answer('credentials', 'derived', 'oci-physical', 'read', reply=_left_read)
    stand.answer('perf', reply=done())
    return stand


def operator(**extra: list[str]) -> Operator:
    """The operator of a deliberate run: a capacity reading in which every AD passes, and the go."""
    return Operator(
        {
            'paste its lines': [f'{DOMAINS[0]} AVAILABLE null', *(f'{each} AVAILABLE 3' for each in DOMAINS[1:]), ''],
            'Type `go`': ['go'],
            **extra,
        }
    )


@dataclass
class Drill:
    """One checkout's rebuild, run against the stand-ins."""

    checkout: Path
    stand: Estate
    person: Operator
    said: list[str] = field(default_factory=list[str])

    @property
    def directory(self) -> Path:
        return self.checkout / record.DIRECTORY

    def record(self) -> record.Record:
        return record.Record.open(self.directory)

    def configure(self, context: steps.Context) -> None:
        context.clock = lambda: NOW
        context.pause = lambda _: None
        context.kubeconfig = self.checkout / 'home' / 'kubeconfig'
        context.talosconfig = self.checkout / 'home' / 'talosconfig'

    def run(
        self,
        step: str | None = None,
        *,
        require_main: Callable[[Path], None] = lambda _: None,
        base: dict[str, str] = BASE,
    ) -> int:
        return cli.rebuild(
            self.checkout,
            step,
            base=base,
            helm=self.checkout / 'helm',
            ask=self.person,
            say=self.said.append,
            exec=self.stand,
            physical=lambda: 'physicals-own-passphrase',
            require_main=require_main,
            configure=self.configure,
        )

    def passed(self, *keys: str, parts: dict[str, Sequence[str]] | None = None) -> None:
        """Record `keys` as passed, and `parts` of a step as passed within it."""
        kept = self.record()
        for key in keys:
            kept.started(key, NOW)
            kept.ended(key, Verdict.PASS, NOW)
        for key, names in (parts or {}).items():
            for name in names:
                kept.part_passed(key, name)

    def kept(self, kind: readings.Kind[Any], reading: object) -> None:
        self.record().keep_baseline(kind.name, kind.keep(reading))

    def transcripts(self) -> str:
        return '\n'.join(path.read_text() for path in sorted(self.directory.iterdir()))


@pytest.fixture
def drill(tmp_path: Path) -> Drill:
    checkout = tmp_path / 'kluster'
    checkout.mkdir()
    _ = (checkout / 'Pulumi.yaml').write_text((ROOT / 'Pulumi.yaml').read_text())
    return Drill(checkout=checkout, stand=estate(), person=operator())


def _whole_baselines(drill: Drill) -> None:
    drill.kept(readings.PROTECTED, frozenset({PROTECTED_URN}))
    drill.kept(readings.OUTSIDE, 'digest')
    drill.kept(readings.METRICS, readings.Metrics(rows=120, earliest='1700000000'))


# --------------------------------------------------------------------------
# The seam with operations.md §3.5.
# --------------------------------------------------------------------------


def _rebuild_section() -> str:
    """§3.5, from its label to the next runbook of the census, or to §4 where none follows it."""
    text = RUNBOOK.read_text()
    start = text.index('**§3.5 ')
    ends = [end for end in (text.find('\n-   **§3.', start), text.find('\n## 4. ', start)) if end != -1]
    return text[start : min(ends)]


def test_the_runbooks_steps_are_the_scripts_steps_in_order() -> None:
    """§3.5's `**Step N: …**` headings are `steps.STEPS`, in order: a step added to either side alone fails here."""
    headings = re.findall(r'\*\*Step (\d+):', _rebuild_section())

    assert headings == [step.key for step in steps.STEPS]


def test_each_step_of_the_runbook_opens_with_the_command_that_runs_it() -> None:
    """Each step's paragraph names `drill rebuild <n>` with its own number, before the next step begins."""
    section = _rebuild_section()
    starts = [match.start() for match in re.finditer(r'\*\*Step \d+:', section)]
    paragraphs = [section[start:end] for start, end in zip(starts, [*starts[1:], len(section)], strict=True)]

    named = [re.findall(r'`drill rebuild (\w+)`', ' '.join(paragraph.split()))[:1] for paragraph in paragraphs]

    assert named == [[step.key] for step in steps.STEPS]


def test_the_runbooks_rebuild_carries_no_shell_block() -> None:
    """The commands are the script's: §3.5 keeps no indented block of them."""
    # A block inside the section's list item is indented eight spaces; a
    # nested list item is too, behind its marker.
    blocks = re.findall(r'\n\n( {8}(?![-*] |\d+\. )\S[^\n]*)', _rebuild_section())

    assert blocks == []


# --------------------------------------------------------------------------
# Every step starts from the forge's main.
# --------------------------------------------------------------------------

GIT_ENV = {
    'GIT_CONFIG_GLOBAL': os.devnull,
    'GIT_CONFIG_NOSYSTEM': '1',
    'GIT_AUTHOR_NAME': 'probe',
    'GIT_AUTHOR_EMAIL': 'probe@example.invalid',
    'GIT_COMMITTER_NAME': 'probe',
    'GIT_COMMITTER_EMAIL': 'probe@example.invalid',
}


def _git(*args: str, cwd: Path) -> None:
    _ = process_sessions.run(['git', *args], cwd=cwd, env=os.environ | GIT_ENV, text=True, check=True, timeout=60)


@pytest.fixture
def behind(drill: Drill, tmp_path: Path) -> Drill:
    """The drill's checkout, a clone whose forge has moved on since, and has been fetched."""
    forge, other = tmp_path / 'forge.git', tmp_path / 'other'
    _git('init', '-q', '--bare', '-b', 'main', str(forge), cwd=tmp_path)
    _git('init', '-q', '-b', 'main', cwd=drill.checkout)
    _git('remote', 'add', 'origin', str(forge), cwd=drill.checkout)
    _git('add', 'Pulumi.yaml', cwd=drill.checkout)
    _git('commit', '-q', '-m', 'first', cwd=drill.checkout)
    _git('push', '-q', 'origin', 'main', cwd=drill.checkout)
    _git('clone', '-q', str(forge), str(other), cwd=tmp_path)
    _ = (other / 'landed.txt').write_text('a change that landed\n')
    _git('add', 'landed.txt', cwd=other)
    _git('commit', '-q', '-m', 'landed', cwd=other)
    _git('push', '-q', 'origin', 'main', cwd=other)
    _git('fetch', '-q', 'origin', cwd=drill.checkout)
    drill.passed('0')
    return drill


@pytest.mark.parametrize('step', [step.key for step in steps.SEQUENCE])
def test_a_step_from_a_working_copy_behind_main_is_refused_before_any_command_runs(behind: Drill, step: str) -> None:
    exit_status = behind.run(step, require_main=manual_run.require_main)

    assert exit_status == cli.REFUSED
    assert behind.stand.calls == []
    assert behind.person.asked == []
    assert behind.record().verdict(step) is (Verdict.PASS if step == '0' else None)
    assert any('refused before any command ran' in line for line in behind.said)


@pytest.mark.parametrize('step', [step.key for step in steps.SEQUENCE[1:]])
def test_a_named_step_is_refused_until_step_0_has_passed(drill: Drill, step: str) -> None:
    assert drill.run(step) == cli.REFUSED

    assert drill.stand.calls == []
    assert any(steps.LOSS_MODE in line for line in drill.said)


def test_a_run_the_manual_run_preflight_refuses_starts_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = tmp_path / '.claude' / 'workspaces' / 'probe'
    checkout.mkdir(parents=True)
    monkeypatch.setattr(workstation, 'repo_root', lambda: checkout)

    assert cli.main(['rebuild', '0']) == cli.REFUSED
    assert list(checkout.iterdir()) == []


# --------------------------------------------------------------------------
# Step 0: the baselines, and the go.
# --------------------------------------------------------------------------


def test_a_whole_estate_takes_every_baseline_and_goes(drill: Drill) -> None:
    assert drill.run('0') == cli.DONE

    assert drill.record().verdict('0') is Verdict.PASS
    assert (
        steps.unwhole_baselines(steps.Context(drill.checkout, drill.record(), cast('Any', None), drill.person, print))
        == []
    )
    assert drill.stand.ran('gh', 'workflow', 'disable', chain.WORKFLOW)
    assert drill.stand.ran('kubectl', 'create', 'job', steps.DRILL_BACKUP_JOB)


def _no_answer(argv: tuple[str, ...]) -> Completed:
    del argv
    return done(exit=1, err='connection timed out')


#: Each way a baseline read comes back not whole, as the stand-in's answer
#: that makes it so.
NOT_WHOLE: dict[str, tuple[tuple[str, ...], Reply]] = {
    'protected: an export with nothing protected': (
        ('pulumi', 'stack', 'export'),
        done(json.dumps({'deployment': {'resources': [_resource(IN_SCOPE_URN)]}})),
    ),
    'outside: an export that failed': (('pulumi', 'stack', 'export', '--show-secrets'), _no_answer),
    'anchors: a query with no answer': (('doggo', '--short', readings.ANCHORS[0][0], 'A'), _no_answer),
    'anchors: a name with no address': (('doggo', '--short', readings.ANCHORS[1][0], 'AAAA'), done('')),
    'ids: no partition found': (('talosctl', 'get', 'discoveredvolumes'), done(_discovered('u', 'p', label='other'))),
    'ids: a partition with no GUID': (('talosctl', 'get', 'discoveredvolumes'), done(_discovered('u', None))),
    'ids: a read that failed': (('talosctl', 'get', 'discoveredvolumes'), _no_answer),
    'ids: a node whose address is not one': (
        ('pulumi', 'stack', 'output', 'node_private_ips', '--json'),
        done(json.dumps(dict.fromkeys(NODES, 'not an address'))),
    ),
    'metrics: a read that failed, so no rows': (('kubectl', 'get', '--raw', cluster.history('/metrics')), _no_answer),
    'metrics: no earliest sample': (
        ('kubectl', 'get', '--raw', cluster.history(readings.EARLIEST_QUERY)),
        done('{"data":{"result":[]}}'),
    ),
    'outputs: one that holds nothing': (('pulumi', 'stack', 'output', readings.OUTPUTS[3]), done('\n')),
}


@pytest.mark.parametrize('case', list(NOT_WHOLE))
def test_the_go_is_refused_over_each_kind_of_reading_that_is_not_whole(drill: Drill, case: str) -> None:
    needle, reply = NOT_WHOLE[case]
    drill.stand.answer(*needle, reply=reply)

    assert drill.run('0') == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert not any('Type `go`' in question for question in drill.person.asked)
    assert not drill.stand.ran('kubectl', 'create', 'job')


def test_a_baseline_not_whole_refuses_the_go_however_the_step_resumes(drill: Drill) -> None:
    """The go reads the kept baselines itself, so a resume that skips the readings meets the same refusal."""
    drill.passed(parts={'0': ['freeze', 'converged', 'baselines', 'backup', 'gateway-health', 'capacity']})
    _whole_baselines(drill)
    drill.kept(readings.OUTSIDE, NoReading('the export of physical with its secrets failed'))

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.NO_READING
    assert not any('Type `go`' in question for question in drill.person.asked)


def test_a_capacity_reading_that_does_not_pass_stands_the_run_down(drill: Drill) -> None:
    drill.person.answers['paste its lines'] = [
        f'{DOMAINS[0]} OUT_OF_HOST_CAPACITY 0',
        *(f'{each} AVAILABLE 3' for each in DOMAINS[1:]),
        '',
    ]

    assert drill.run('0') == cli.STOPPED

    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)
    suspended = [call.argv[-1] for call in drill.stand.ran('kubectl', 'patch', 'cronjob')]
    assert suspended.count('{"spec":{"suspend":false}}') == len(schedule.METRICS_BACKUPS)
    assert drill.record().passed_parts('0') == (), 'a run that stood down resumes at the freeze'


# --------------------------------------------------------------------------
# What reaches the run's directory.
# --------------------------------------------------------------------------


def test_a_value_printed_under_show_secrets_never_reaches_the_run_directory(drill: Drill) -> None:
    drill.stand.answer(
        'pulumi', 'stack', 'output', '--show-secrets', reply=done(f'kubeconfig: {SECRET}\n', err=f'warning {SECRET}')
    )
    assert drill.run('0') == cli.DONE
    drill.passed('1', '2', '3', '4', '5', '6')
    _ = drill.run('7')

    written = drill.transcripts()
    assert written, 'the run wrote nothing to look through'
    assert SECRET not in written
    assert record.WITHHELD in written
    assert SECRET in (drill.checkout / 'home' / 'kubeconfig').read_text(), 'the client configuration was not written'


@pytest.mark.parametrize('backend', [None, ''], ids=['absent', 'empty'])
def test_a_pulumi_run_whose_environment_names_no_backend_is_refused_before_it_starts(
    drill: Drill, backend: str | None
) -> None:
    base = {name: value for name, value in BASE.items() if name != 'PULUMI_BACKEND_URL'}
    if backend is not None:
        base['PULUMI_BACKEND_URL'] = backend

    assert drill.run('0', base=base) == cli.STOPPED

    assert drill.stand.ran('pulumi') == []
    assert 'names no PULUMI_BACKEND_URL' in (drill.directory / 'step-0.log').read_text()


# --------------------------------------------------------------------------
# Steps 1 to 5.
# --------------------------------------------------------------------------


def _reading(at: dt.datetime, *, failing: str | None = None, leaving_out: str | None = None) -> dict[str, object]:
    """A capacity reading taken `at`, one line per AD of the instances in state but `leaving_out`."""
    return capacity.Capacity(
        tuple(
            capacity.Domain(each, 'OUT_OF_HOST_CAPACITY' if each == failing else capacity.AVAILABLE, None)
            for each in DOMAINS
            if each != leaving_out
        ),
        at,
    ).dump()


def _instances(drill: Drill) -> None:
    """Steps 0 to 2 passed, and the capacity reading of the hour."""
    drill.passed('0', '1', '2')
    drill.record().keep_fact('capacity', _reading(NOW))


def test_step_3_is_refused_over_a_capacity_reading_in_which_an_ad_fails(drill: Drill) -> None:
    _instances(drill)
    drill.record().keep_fact('capacity', _reading(NOW, failing=DOMAINS[1]))
    drill.person.answers['paste its lines'] = [f'{DOMAINS[1]} OUT_OF_HOST_CAPACITY 0', '']

    assert drill.run('3') == cli.STOPPED

    assert drill.stand.ran('credentials') == []


def test_a_capacity_reading_that_leaves_out_an_instances_domain_is_refused(drill: Drill) -> None:
    _instances(drill)
    drill.record().keep_fact('capacity', _reading(NOW, leaving_out=DOMAINS[2]))
    drill.person.answers['paste its lines'] = [f'{each} AVAILABLE null' for each in DOMAINS[:2]] + ['']
    drill.person.answers['Type the names'] = [' '.join(INSTANCES)]

    assert drill.run('3') == cli.STOPPED

    assert drill.stand.ran('credentials') == []
    assert any(DOMAINS[2] in line for line in drill.said)


def test_a_capacity_paste_naming_a_domain_twice_is_not_read() -> None:
    with pytest.raises(capacity.Unreadable):
        _ = capacity.parse([f'{DOMAINS[0]} AVAILABLE null', f'{DOMAINS[0]} AVAILABLE 3'], NOW)


def test_step_3_is_refused_over_a_capacity_reading_that_is_stale(drill: Drill) -> None:
    _instances(drill)
    drill.record().keep_fact('capacity', _reading(NOW - dt.timedelta(hours=2)))
    drill.person.answers['paste its lines'] = ['']
    drill.person.answers['Type the names'] = [' '.join(INSTANCES)]

    assert drill.run('3') == cli.STOPPED

    assert drill.stand.ran('credentials') == []
    assert drill.record().verdict('3') is Verdict.FAIL


def test_a_resume_hours_after_the_capacity_part_passed_terminates_nothing(drill: Drill) -> None:
    """The termination is licensed as it starts, not by the part that passed when the reading was fresh."""
    _instances(drill)
    drill.record().part_passed('3', 'capacity')
    drill.record().keep_fact('capacity', _reading(NOW - dt.timedelta(hours=5)))
    drill.person.answers['Type the names'] = [' '.join(INSTANCES)]

    assert drill.run() == cli.STOPPED

    assert any('Type the names' in question for question in drill.person.asked)
    assert drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate') == []


def test_the_termination_is_refused_from_a_working_copy_that_left_main_during_the_step(drill: Drill) -> None:
    _instances(drill)
    drill.person.answers['Type the names'] = [' '.join(INSTANCES)]
    checks: list[Path] = []

    def moved(checkout: Path) -> None:
        checks.append(checkout)
        if len(checks) > 1:
            raise manual_run.CheckRefused("the forge's main moved")

    assert drill.run('3', require_main=moved) == cli.STOPPED

    assert len(checks) == 2
    assert drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate') == []


def test_a_whole_step_3_terminates_and_reads_the_loss(drill: Drill) -> None:
    _instances(drill)
    drill.person.answers['Type the names'] = [' '.join(INSTANCES)]

    assert drill.run('3') == cli.DONE

    assert drill.stand.ran('credentials', 'derived', 'oci-physical', 'read', VIP_OCID, VOLUME_OCID)


def test_step_3_terminates_only_the_instances_confirmed_by_name(drill: Drill) -> None:
    _instances(drill)
    drill.person.answers['Type the names'] = [' '.join(INSTANCES[:2]), ' '.join(INSTANCES)]

    assert drill.run('3') == cli.STOPPED
    assert drill.stand.ran('credentials', 'terminate') == []
    _ = drill.run()

    (terminated,) = drill.stand.ran('credentials', 'derived', 'oci-physical', 'terminate')
    assert terminated.argv[-3:] == tuple(f'ocid1.instance.{name}' for name in INSTANCES)
    assert terminated.mode is Mode.ATTACHED


def test_a_target_list_off_its_count_runs_nothing(drill: Drill) -> None:
    drill.passed('0')
    listed = '\n'.join(
        f'    URN: urn:pulumi:physical::kluster::{scope.TALOS_DAY1}$talos:x:Y::n{index}' for index in range(5)
    )
    drill.stand.answer('pulumi', 'stack', '--show-urns', reply=done(listed))

    assert drill.run('1') == cli.STOPPED

    assert drill.stand.ran('pulumi', 'destroy') == []


def test_a_plan_stepping_outside_the_scope_is_not_applied(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4')
    listed = '\n'.join(
        f'    URN: urn:pulumi:physical::kluster::libvirt:index/volume:Volume::{name}'
        for name in (scope.WORKER_IMAGE, scope.WORKER_DISK)
    )
    drill.stand.answer('pulumi', 'stack', '--show-urns', reply=done(listed))
    beyond = 'urn:pulumi:physical::kluster::oci:Core/volume:Volume::kluster-hath-cache'
    drill.stand.answer(
        'pulumi', 'preview', '--json', reply=done(json.dumps({'steps': [{'op': 'replace', 'urn': beyond}]}))
    )

    assert drill.run('5') == cli.STOPPED

    assert drill.stand.ran('pulumi', 'up') == []
    assert drill.record().fact('scope checks') == [[beyond]]


# --------------------------------------------------------------------------
# Step 7's comparison of the node volume's partition.
# --------------------------------------------------------------------------


def _ids(uuid: str | None, partition_uuid: str | None, *, found: int = 1) -> readings.Ids:
    return readings.Ids(tuple(readings.Partition('xfs', uuid, partition_uuid) for _ in range(found)))


IDS_CASES: dict[str, tuple[readings.Reading[readings.Ids], readings.Reading[readings.Ids], bool]] = {
    'matching UUIDs': (_ids('fs', 'gpt'), _ids('fs', 'gpt'), True),
    'a baseline read on the boot that provisioned the volume': (_ids(None, 'gpt'), _ids('fs', 'gpt'), True),
    'a rebuilt partition with a fresh GUID': (_ids('fs', 'gpt'), _ids('fs', 'another-gpt'), False),
    'a rebuilt filesystem with a fresh UUID': (_ids('fs', 'gpt'), _ids('another-fs', 'gpt'), False),
    'a rebuilt partition discovery found empty': (_ids(None, 'gpt'), _ids(None, 'gpt'), False),
    '0 found on the rebuilt node': (_ids('fs', 'gpt'), _ids('fs', 'gpt', found=0), False),
    'a read of the rebuilt node that failed': (_ids('fs', 'gpt'), NoReading('failed'), False),
    'a baseline with no GUID': (_ids('fs', None), _ids('fs', None), False),
}


@pytest.mark.parametrize('case', list(IDS_CASES))
def test_the_node_volumes_partition_is_judged_by_step_7s_rule(case: str) -> None:
    baseline, rebuilt, passes = IDS_CASES[case]

    assert readings.ids_pass(baseline, rebuilt) is passes


def test_a_null_uuid_is_read_from_talos_as_none() -> None:
    read = readings.ids(VOLUME, Completed((), 0, _discovered('null', 'gpt')))

    assert read == _ids(None, 'gpt')


def test_an_empty_outside_never_compares_equal_to_an_empty_baseline() -> None:
    empty = Completed((), 0, json.dumps({'deployment': {'resources': []}}))
    failed = Completed((), 1, '', 'the backend did not answer')

    readings_taken = [readings.outside(each, scope.SCOPE) for each in (empty, failed)]

    assert all(isinstance(each, NoReading) for each in readings_taken)
    assert not any(readings.same(baseline, now) for baseline in readings_taken for now in readings_taken)


# --------------------------------------------------------------------------
# Step 7's etcd item: figures printed as a diagnostic.
# --------------------------------------------------------------------------


def _slow_disks(drill: Drill) -> None:
    """Steps 0 to 6 and step 7's parts ahead of the etcd item passed, on control planes whose disks stall etcd."""
    drill.passed('0', '1', '2', '3', '4', '5', '6', parts={'7': ['clients', 'versions', 'link-local']})
    drill.stand.answer(
        'kubectl', 'get', 'nodes', '-l', steps.CONTROL_PLANE_LABEL, reply=done(' '.join(conventions.CLOUD_NODES))
    )
    within = f'etcd_disk_wal_fsync_duration_seconds_bucket{{le="{steps.FSYNC_BUCKET}"}}'
    for name in conventions.CLOUD_NODES:
        drill.stand.answer(
            'kubectl',
            'get',
            '--raw',
            cluster.etcd_metrics(name),
            reply=done(f'{within} 37\netcd_disk_wal_fsync_duration_seconds_count 1000\n'),
        )
    drill.stand.answer('talosctl', 'logs', 'etcd', reply=done('slow fdatasync\n' * 13))


def test_slow_disks_pass_the_etcd_item_with_each_control_planes_figures_printed(drill: Drill) -> None:
    _slow_disks(drill)

    _ = drill.run()

    assert 'etcd' in drill.record().passed_parts('7')
    for name in conventions.CLOUD_NODES:
        printed = [line for line in drill.said if line.startswith(f'{name}:')]
        assert any('37' in line and '1000' in line for line in printed), f'no share printed for {name}'
        assert any('13' in line for line in printed), f'no stalls printed for {name}'


UNREAD: dict[str, tuple[tuple[str, ...], Completed]] = {
    "a control plane's metrics": (
        ('kubectl', 'get', '--raw', cluster.etcd_metrics(next(iter(conventions.CLOUD_NODES)))),
        done(exit=1, err='Error from server (ServiceUnavailable)'),
    ),
    "a control plane's etcd log": (('talosctl', 'logs', 'etcd'), done(exit=1, err='rpc error: code = Unavailable')),
    'a control plane the label misses': (
        ('kubectl', 'get', 'nodes', '-l', steps.CONTROL_PLANE_LABEL),
        done(' '.join(list(conventions.CLOUD_NODES)[1:])),
    ),
}


@pytest.mark.parametrize('case', list(UNREAD))
def test_a_control_plane_the_etcd_item_did_not_read_is_no_reading(drill: Drill, case: str) -> None:
    _slow_disks(drill)
    needle, reply = UNREAD[case]
    drill.stand.answer(*needle, reply=reply)

    assert drill.run() == cli.STOPPED

    assert drill.record().verdict('7') is Verdict.NO_READING
    assert 'etcd' not in drill.record().passed_parts('7')


# --------------------------------------------------------------------------
# Steps 8 and 9: the sealing key, the dispatched chain, the controller.
# --------------------------------------------------------------------------


def _run_row(run_id: int) -> dict[str, Any]:
    return {'databaseId': run_id, 'url': f'https://forge.invalid/runs/{run_id}'}


#: What the carry's question holds, and no other.
CARRY = 'carry its sealing keys'

#: When every run's `up-apps` started, and a time before and one after it.
EARLIER, STARTED, LATER = '2026-01-02T03:00:00Z', '2026-01-02T04:00:00Z', '2026-01-02T04:15:00.123456789Z'


def _viewed(**conclusions: str) -> Completed:
    """A run's view: the applying jobs `conclusions` name, with `_` for the hyphen, and success for the rest."""
    ended = dict.fromkeys(chain.APPLYING_JOBS, 'success') | {
        job.replace('_', '-'): conclusion for job, conclusion in conclusions.items()
    }
    jobs = [{'name': job, 'conclusion': conclusion, 'startedAt': STARTED} for job, conclusion in ended.items()]
    return done(json.dumps({'attempt': 1, 'conclusion': 'failure' if conclusions else 'success', 'jobs': jobs}))


def _schedules(*keys: str) -> str:
    return json.dumps(
        {'items': [{'metadata': dict(zip(('namespace', 'name'), key.split('/'), strict=True))} for key in keys]}
    )


def _step_9_estate(drill: Drill) -> None:
    """Steps 0 to 8 passed, and the estate as step 9 meets it."""
    drill.passed('0', '1', '2', '3', '4', '5', '6', '7', '8')
    _whole_baselines(drill)
    drill.record().keep_fact('dispatched before', [1])
    stand = drill.stand
    stand.answer(
        'gh', 'run', 'list', '--event', 'workflow_dispatch', reply=done(json.dumps([_run_row(1), _run_row(2)]))
    )
    stand.answer('gh', 'run', 'view', reply=_viewed())
    stand.answer('kubectl', 'get', 'scheduledbackup', reply=done(_schedules('apps/db')))
    nodes = [
        {'metadata': {'name': name}, 'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]}}
        for name in conventions.ALL_NODES
    ]
    stand.answer('kubectl', 'get', 'nodes', '-o', 'json', reply=done(json.dumps({'items': nodes})))
    stand.answer('kubectl', 'get', 'daemonset', 'kube-proxy', reply=done(exit=1, err='Error from server (NotFound)'))
    drill.person.answers.update(
        {
            'make-again': [steps.READ],
            'available memory': ['9 GiB'],
            'peak recorder': [''],
        }
    )


def test_a_dispatched_run_is_the_one_listed_after_the_dispatch_and_not_before() -> None:
    before = [1, 2]
    after = [chain.Run(number, f'u{number}') for number in (1, 2, 7)]

    assert chain.created(before, after) == after[2]
    assert chain.created(before, after[:2]) is None
    with pytest.raises(chain.Ambiguous):
        _ = chain.created([1], after)


def test_no_chain_is_dispatched_over_a_cluster_that_was_not_given_the_sealing_key(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4', '5', '6', '7')
    drill.stand.answer(*steps.RESTORE, reply=done(exit=1))

    assert drill.run() == cli.STOPPED

    assert [call.argv for call in drill.stand.calls] == [steps.RESTORE]


def _step_8_estate(drill: Drill, *, keys: Completed) -> None:
    """Steps 0 to 7 passed, and the active sealing keys in the cluster listed as `keys`."""
    drill.passed('0', '1', '2', '3', '4', '5', '6', '7')
    drill.stand.answer('gh', 'run', 'list', reply=done(json.dumps([_run_row(1)])))
    drill.stand.answer('kubectl', 'get', 'secrets', reply=keys)
    drill.person.answers[CARRY] = [steps.CARRIED]


OWN_KEYS = ''.join(f'secret/{sealing.key_secret_name(generation)}\n' for generation in (1, 2))


def test_a_carry_that_left_a_legacy_key_goes_on_to_the_dispatch(drill: Drill) -> None:
    _step_8_estate(drill, keys=done(f'{OWN_KEYS}secret/sealed-secrets-keyabcde\n'))

    assert drill.run('8') == cli.DONE

    assert drill.stand.ran('gh', 'workflow', 'run', chain.WORKFLOW)


@pytest.mark.parametrize(
    ('keys', 'verdict'),
    [(done(OWN_KEYS), Verdict.FAIL), (done(exit=1, err='connection refused'), Verdict.NO_READING)],
)
def test_a_carry_that_left_no_legacy_key_dispatches_nothing(drill: Drill, keys: Completed, verdict: Verdict) -> None:
    _step_8_estate(drill, keys=keys)

    assert drill.run('8') == cli.STOPPED

    assert drill.record().verdict('8') is verdict
    assert drill.stand.ran('pulumi', 'refresh') == []
    assert drill.stand.ran('gh', 'workflow') == []


def _watched(drill: Drill) -> list[str]:
    return [call.argv[3] for call in drill.stand.ran('gh', 'run', 'watch')]


def test_a_whole_step_9_waits_for_the_dispatched_chain(drill: Drill) -> None:
    _step_9_estate(drill)

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2']


def test_the_dispatched_run_is_waited_for_until_the_forge_lists_it(drill: Drill) -> None:
    _step_9_estate(drill)
    listings = iter([[_run_row(1)], [_run_row(1)], [_run_row(1), _run_row(2)]])
    drill.stand.answer('gh', 'run', 'list', reply=lambda _: done(json.dumps(next(listings))))

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2']


@pytest.mark.parametrize(('step', 'next_question'), [('0', 'Type `go`'), (steps.STEP_9, 'make-again')])
def test_a_controller_serving_another_certificate_than_the_committed_one_stops_the_step(
    drill: Drill, step: str, next_question: str
) -> None:
    if step == steps.STEP_9:
        _step_9_estate(drill)
    drill.stand.answer('kubeseal', reply=done(sealing.draw_key()))

    assert drill.run(step) == cli.STOPPED

    assert not any(next_question in question for question in drill.person.asked)


def test_a_backed_claim_of_local_path_stops_the_rebuild_before_the_go(drill: Drill) -> None:
    drill.stand.answer(
        'kubectl', 'get', 'replicationsource', reply=done(_sources({'apps/one': 'Clone', 'apps/two': 'Direct'}))
    )

    assert drill.run('0') == cli.STOPPED

    assert drill.record().verdict('0') is Verdict.FAIL
    assert any('apps/two' in line and 'apps/one' not in line for line in drill.said)
    assert not any('Type `go`' in question for question in drill.person.asked)


# --------------------------------------------------------------------------
# A chain that ended while a claim still restored.
# --------------------------------------------------------------------------


def _failed_on(name: str, *reasons: str, modified: str = LATER) -> dict[str, Any]:
    """An object of `apps`'s state that did not come up, as the provider records it."""
    return {
        'type': 'kubernetes:apps/v1:Deployment',
        'id': f'apps/{name}',
        'modified': modified,
        'initErrors': [f"'{name}' timed out waiting to be Ready", *reasons],
    }


def _unbound(*claims: str) -> str:
    return f'Failed to bind PersistentVolumeClaim(s): "{",".join(claims)}"'


@dataclass
class Chain:
    """The forge's dispatched runs and `apps`'s state: each dispatch lists the next run, which ends as `ends` says."""

    stand: Estate
    #: How each dispatched run's `up-apps` ends, the first one's from step 8.
    ends: list[str]
    #: What `apps`'s state holds once a failed run has ended, and how many resources its log counts as failed.
    resources: list[dict[str, Any]]
    errored: int | None = 1
    #: The node the scheduler chose for the pod of `one`, the claim that restores itself.
    node: str | None = 'cp1'

    def install(self) -> None:
        self.stand.answer('gh', 'run', 'list', reply=lambda _: done(json.dumps(self._listed())))
        self.stand.answer('gh', 'run', 'view', reply=self._view)
        summary = '' if self.errored is None else f'up-apps Up 2026 <{{%fg 1%}}>{self.errored} errored<{{%reset%}}>\n'
        self.stand.answer('gh', 'run', 'view', '--log-failed', reply=done(f'45 unchanged\n{summary}'))
        self.stand.answer(
            *('pulumi', 'stack', 'export', '--stack', steps.APPS),
            reply=done(json.dumps({'deployment': {'resources': self.resources}})),
        )
        source = {'dataSourceRef': {'kind': 'ReplicationDestination', 'name': 'one'}}
        chosen = {steps.SELECTED_NODE: self.node} if self.node is not None else {}
        claims = [
            {'metadata': {'namespace': 'apps', 'name': 'one', 'annotations': chosen}, 'spec': source},
            {'metadata': {'namespace': 'apps', 'name': 'plain', 'annotations': chosen}, 'spec': {}},
        ]
        self.stand.answer('kubectl', 'get', 'persistentvolumeclaims', reply=done(json.dumps({'items': claims})))

    def dispatched(self) -> int:
        return len(self.stand.ran('gh', 'workflow', 'run', chain.WORKFLOW))

    def _listed(self) -> list[dict[str, Any]]:
        return [_run_row(run) for run in range(1, self.dispatched() + 3)]

    def _view(self, argv: tuple[str, ...]) -> Completed:
        return _viewed(up_apps=end) if (end := self.ends[int(argv[3]) - 2]) != 'success' else _viewed()


def test_a_chain_that_outran_a_restore_is_dispatched_again_once_the_claim_is_bound(drill: Drill) -> None:
    """The further run is judged as the first was, and asks for no key, carry or refresh."""
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure', 'failure', 'success'], [_failed_on('web', _unbound('one'))])
    runs.install()

    assert drill.run('9') == cli.DONE

    assert _watched(drill) == ['2', '3', '4']
    words = [call.argv for call in drill.stand.calls]
    bound = [index for index, argv in enumerate(words) if 'pvc/one' in argv and 'wait' in argv]
    again = [index for index, argv in enumerate(words) if argv[:3] == ('gh', 'workflow', 'run')]
    assert len(bound) == len(again) == 2
    assert all(before < after for before, after in zip(bound, again, strict=True))
    assert drill.stand.ran('credentials') == []
    assert drill.stand.ran('pulumi', 'refresh') == []


OTHER_CAUSES: dict[str, tuple[list[dict[str, Any]], int | None]] = {
    'a workload whose claims were bound': ([_failed_on('web', 'Minimum number of live Pods was not attained')], 1),
    'a claim that restores nothing': ([_failed_on('web', _unbound('plain'))], 1),
    'a resource the API refused beside one that waited': ([_failed_on('web', _unbound('one'))], 2),
    'a program that failed': ([], None),
    'a refused resource, beside one an earlier run left waiting': (
        [_failed_on('web', _unbound('one'), modified=EARLIER)],
        1,
    ),
}


@pytest.mark.parametrize('cause', list(OTHER_CAUSES))
def test_a_chain_that_failed_on_anything_else_is_not_dispatched_again(drill: Drill, cause: str) -> None:
    _step_9_estate(drill)
    resources, errored = OTHER_CAUSES[cause]
    runs = Chain(drill.stand, ['failure'], resources, errored=errored)
    runs.install()

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert runs.dispatched() == 0


def test_a_claim_whose_pod_is_not_placed_is_not_waited_for(drill: Drill) -> None:
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure'], [_failed_on('web', _unbound('one'))], node=None)
    runs.install()

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert drill.stand.ran('kubectl', 'wait', 'pvc/one') == []
    assert runs.dispatched() == 0


@pytest.mark.parametrize(
    ('mover', 'verdict'),
    [({'result': 'Failed', 'logs': 'Fatal: no key found'}, Verdict.FAIL), (None, Verdict.NO_READING)],
)
def test_a_restore_that_does_not_end_stops_the_step(
    drill: Drill, mover: dict[str, str] | None, verdict: Verdict
) -> None:
    """A failed mover ends the wait with its log; one that has not reported yet ends it at the bound."""
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure'], [_failed_on('web', _unbound('one'))])
    runs.install()
    drill.stand.answer('kubectl', 'wait', 'pvc/one', reply=done(exit=1, err='error: timed out waiting for it'))
    destination = {'status': {'latestMoverStatus': mover} if mover is not None else {}}
    drill.stand.answer('kubectl', 'get', 'replicationdestination', 'one', reply=done(json.dumps(destination)))

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is verdict
    assert runs.dispatched() == 0
    assert any('Fatal: no key found' in line for line in drill.said) == (mover is not None)


def test_a_chain_that_failed_on_anything_else_is_dispatched_again_on_the_word_alone(drill: Drill) -> None:
    """The word may come after the step stopped, and no key, carry or refresh is asked for with it."""
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure', 'success'], [], errored=None)
    runs.install()
    drill.person.answers[f'`{steps.AGAIN}`'] = ['', steps.AGAIN]

    assert drill.run('9') == cli.STOPPED
    assert runs.dispatched() == 0
    _ = drill.run()

    assert drill.record().verdict(steps.STEP_9) is Verdict.PASS
    assert _watched(drill) == ['2', '2', '3']
    assert drill.stand.ran('credentials', *steps.RESTORE[1:]) == []
    assert not any(CARRY in question for question in drill.person.asked)
    assert drill.stand.ran('pulumi', 'refresh') == []


def test_a_chain_whose_platform_stack_failed_is_not_dispatched_again(drill: Drill) -> None:
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure'], [_failed_on('web', _unbound('one'))])
    runs.install()
    drill.stand.answer('gh', 'run', 'view', '--json', reply=_viewed(up_k8s_base='failure', up_apps='skipped'))

    assert drill.run('9') == cli.STOPPED

    assert drill.record().verdict(steps.STEP_9) is Verdict.FAIL
    assert runs.dispatched() == 0


def test_a_step_stopped_after_the_second_dispatch_resumes_on_the_run_it_created(drill: Drill) -> None:
    _step_9_estate(drill)
    runs = Chain(drill.stand, ['failure', 'success'], [_failed_on('web', _unbound('one'))])
    runs.install()
    drill.stand.answer('gh', 'run', 'view', '3', reply=done(exit=1, err='HTTP 502'))

    assert drill.run('9') == cli.STOPPED
    drill.stand.answer('gh', 'run', 'view', '3', reply=_viewed())
    assert drill.run() == cli.STOPPED  # at the pass readings, which nothing here sets up

    assert drill.record().verdict(steps.STEP_9) is Verdict.PASS
    assert _watched(drill) == ['2', '3', '3']
    assert runs.dispatched() == 1


def test_step_9_asks_for_the_reading_of_every_database(drill: Drill) -> None:
    _step_9_estate(drill)
    drill.stand.answer('kubectl', 'get', 'scheduledbackup', reply=done(_schedules('one/db', 'two/other')))
    drill.person.answers['make-again'] = ['']

    assert drill.run('9') == cli.STOPPED

    (question,) = [each for each in drill.person.asked if 'make-again' in each]
    assert 'one/db' in question
    assert 'two/other' in question


# --------------------------------------------------------------------------
# Resuming.
# --------------------------------------------------------------------------


def test_a_run_resumes_at_the_first_part_not_recorded_as_a_pass(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', parts={'4': ['refresh']})

    _ = drill.run()

    assert '-- refresh' not in drill.said
    assert drill.said.index('-- recorded') == drill.said.index('step 4: the state records the loss') + 1


def test_naming_a_step_runs_it_from_its_first_part(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', parts={'4': ['refresh']})

    _ = drill.run('4')

    assert drill.said.index('-- refresh') == drill.said.index('step 4: the state records the loss') + 1


# --------------------------------------------------------------------------
# The scope, against the URNs the `physical` program registers.
# --------------------------------------------------------------------------


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def registered(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """Every URN of the `physical` program, at the engine's form: each type qualified by its whole chain of parents."""
    with pytest.MonkeyPatch.context() as patch:
        recorded = await install(patch, tmp_path_factory.mktemp('checkout'))
        async with declaring():
            await physical.main()
    return list(engine_urns(recorded.registrations).values())


TARGETS = {'day-1 chain': scope.DAY1, "worker's disk": scope.DISK, "worker's image and disk": scope.WORKER}


@pytest.mark.parametrize('name', list(TARGETS))
def test_each_steps_targets_find_their_count_in_the_program(registered: list[str], name: str) -> None:
    targets = TARGETS[name]

    assert len(targets.of(registered)) == targets.count


def test_the_losss_targets_find_their_count_in_the_program(registered: list[str]) -> None:
    sets = sum(1 for urn in registered if scope.BACKEND_SETS.search(urn))
    targets = scope.loss(sets)

    assert sets > 0
    assert len(targets.of(registered)) == targets.count


def test_the_scope_holds_every_target_and_leaves_out_what_the_rebuild_keeps(registered: list[str]) -> None:
    targeted = {urn for targets in (*TARGETS.values(), scope.loss(1)) for urn in targets.of(registered)}
    kept = [
        urn
        for urn in registered
        if re.search(
            r'oci:Core/volume:Volume::|backendSet:BackendSet::|networkLoadBalancer:NetworkLoadBalancer::|Core/vcn:Vcn::',
            urn,
        )
    ]

    assert {urn for urn in targeted if not scope.SCOPE.search(urn)} == set()
    assert kept, 'the program registers none of what the rebuild keeps'
    assert [urn for urn in kept if scope.SCOPE.search(urn)] == []


def test_a_dispatch_starts_step_9_over(drill: Drill) -> None:
    drill.passed('0', '1', '2', '3', '4', '5', '6', '7', '9', parts={'9': ['dispatched']})
    drill.stand.answer('gh', 'run', 'list', reply=done(json.dumps([_run_row(1)])))
    drill.person.answers[CARRY] = [steps.DECOMMISSIONED]

    assert drill.run('8') == cli.DONE

    assert drill.record().verdict(steps.STEP_9) is None
    assert drill.record().passed_parts(steps.STEP_9) == ()


# --------------------------------------------------------------------------
# Refusals that keep secrets, Jobs, the freeze.
# --------------------------------------------------------------------------


def test_a_failed_show_secrets_command_names_its_exit_alone(drill: Drill) -> None:
    drill.stand.answer(
        'pulumi', 'stack', 'export', '--show-secrets', reply=done(exit=1, err=f'error: decrypting {SECRET} failed')
    )

    assert drill.run('0') == cli.STOPPED

    assert SECRET not in drill.transcripts()
    assert not any(SECRET in line for line in drill.said)


def test_a_backup_job_holding_two_true_conditions_is_read_as_ended(drill: Drill) -> None:
    """A job that failed while the drill waited ends the wait as one that completed does; the drill's own must complete."""
    drill.stand.jobs.active = ['vmbackup-recent-1']
    drill.stand.jobs.conditions['vmbackup-recent-1'] = FAILED

    assert drill.run('0') == cli.DONE
    assert drill.stand.ran('kubectl', 'create', 'job', steps.DRILL_BACKUP_JOB)

    drill.stand.jobs.conditions[steps.DRILL_BACKUP_JOB] = FAILED
    assert drill.run('0') == cli.STOPPED


def test_a_step_0_that_stops_after_the_freeze_says_so_and_stands_down_on_the_word(drill: Drill) -> None:
    drill.stand.answer('pulumi', 'preview', reply=done(exit=1, err='1 change planned'))
    drill.person.answers[steps.STAND_DOWN] = [steps.STAND_DOWN]

    assert drill.run('0') == cli.STOPPED

    (question,) = [each for each in drill.person.asked if steps.STAND_DOWN in each]
    assert 'deploy.yml is disabled' in question
    assert drill.stand.ran('gh', 'workflow', 'enable', chain.WORKFLOW)
    assert drill.record().passed_parts('0') == ()


def test_a_step_0_left_frozen_says_what_is_still_frozen(drill: Drill) -> None:
    drill.stand.answer('ssh', reply=done('gw: BGP session down\n', exit=1))

    assert drill.run('0') == cli.STOPPED

    (question,) = [each for each in drill.person.asked if steps.STAND_DOWN in each]
    assert 'both backup schedules are suspended' in question
    assert drill.stand.ran('gh', 'workflow', 'enable') == []
    assert any('left frozen' in line for line in drill.said)


def test_a_stand_down_that_did_not_take_says_what_is_still_frozen(drill: Drill) -> None:
    drill.stand.answer('gh', 'workflow', 'enable', reply=done(exit=1, err='HTTP 502'))
    drill.person.answers['paste its lines'] = [f'{DOMAINS[0]} OUT_OF_HOST_CAPACITY 0', '']

    assert drill.run('0') == cli.STOPPED

    assert any('still frozen' in line and 'gh workflow enable' in line for line in drill.said)


def _loss_state(drill: Drill, *, private_ip_id: str) -> None:
    drill.passed('0', '1', '2', '3', parts={'4': ['refresh']})
    urns = [
        'urn:pulumi:physical::kluster::kluster:cloud:Balancer$oci:NetworkLoadBalancer/backendSet:BackendSet::set',
        f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:Core/publicIp:PublicIp::{steps.VIP}',
        *(
            f'urn:pulumi:physical::kluster::{scope.CLOUD_NODES}$oci:NetworkLoadBalancer/backend:Backend::b-{node}'
            for node in conventions.CLOUD_NODES
        ),
    ]
    drill.stand.answer('pulumi', 'stack', '--show-urns', reply=done('\n'.join(f'    URN: {urn}' for urn in urns)))
    drill.stand.answer('pulumi', 'stack', 'export', reply=exported(private_ip_id=private_ip_id))


@pytest.mark.parametrize(('private_ip_id', 'verdict'), [('', Verdict.PASS), ('ocid1.privateip.old', Verdict.FAIL)])
def test_step_4_reads_the_reserved_ip_with_no_private_ip(drill: Drill, private_ip_id: str, verdict: Verdict) -> None:
    _loss_state(drill, private_ip_id=private_ip_id)

    _ = drill.run()

    assert drill.record().verdict('4') is verdict


def test_a_node_reporting_disk_pressure_fails_the_gate(drill: Drill) -> None:
    _step_9_estate(drill)
    nodes = [
        {
            'metadata': {'name': name},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True'}, {'type': 'DiskPressure', 'status': 'True'}]},
        }
        for name in conventions.ALL_NODES
    ]
    drill.stand.answer('kubectl', 'get', 'nodes', '-o', 'json', reply=done(json.dumps({'items': nodes})))

    assert drill.run('9') == cli.STOPPED

    assert drill.record().passed_parts(steps.STEP_9)[-1] == 'databases'


# --------------------------------------------------------------------------
# The second review round.
# --------------------------------------------------------------------------


@pytest.mark.parametrize('later', ['1', '3', steps.STEP_9])
def test_step_0_is_not_run_again_once_a_later_step_has_started(drill: Drill, later: str) -> None:
    drill.passed('0')
    drill.record().started(later, NOW)

    assert drill.run('0') == cli.REFUSED

    assert drill.stand.calls == []
    assert any(f'step {later} has started' in line for line in drill.said)
    assert drill.record().verdict('0') is Verdict.PASS
    assert drill.record().times(later)[0] is not None


def _interrupted(argv: tuple[str, ...]) -> Completed:
    del argv
    raise KeyboardInterrupt


def test_a_ctrl_c_during_step_0s_backup_says_what_is_still_frozen(drill: Drill) -> None:
    drill.stand.answer('kubectl', 'get', 'jobs', reply=_interrupted)

    assert drill.run('0') == cli.STOPPED

    assert any('interrupted at backup' in line for line in drill.said)
    assert any('left frozen' in line and 'both backup schedules are suspended' in line for line in drill.said)


def test_a_stand_down_whose_patch_did_not_take_still_counts_the_schedules_suspended(drill: Drill) -> None:
    drill.stand.answer('kubectl', 'patch', 'cronjob', '{"spec":{"suspend":false}}', reply=done(exit=1, err='Forbidden'))
    drill.person.answers['paste its lines'] = [f'{DOMAINS[0]} OUT_OF_HOST_CAPACITY 0', '']

    assert drill.run('0') == cli.STOPPED

    assert drill.record().fact(steps.SUSPENDED) is True


# --------------------------------------------------------------------------
# The tools a step starts.
# --------------------------------------------------------------------------


def _whole_step_3(drill: Drill) -> None:
    _instances(drill)
    drill.person.answers['Type the names'] = [' '.join(INSTANCES)]


#: Each step a case runs whole, from the estate it meets.
WHOLE_STEPS: dict[str, Callable[[Drill], None]] = {'0': lambda _: None, '3': _whole_step_3, '9': _step_9_estate}


@pytest.mark.parametrize('step', list(WHOLE_STEPS))
def test_every_command_a_whole_step_starts_is_a_pin_a_console_script_or_the_hosts(drill: Drill, step: str) -> None:
    WHOLE_STEPS[step](drill)
    pinned = set(tomllib.loads((ROOT / 'mise.toml').read_text())['tools'])
    scripts = set(tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']['scripts'])

    assert drill.run(step) == cli.DONE

    started = {call.argv[0] for call in drill.stand.calls}
    assert started - pinned - scripts - tools.HOST_TOOLS == set()
