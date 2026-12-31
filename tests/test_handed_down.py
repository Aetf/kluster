"""`handed-down`: the one word an apply of `physical` gives, and all that has it say none.

The cases of `nothing` hand it the outputs that `pulumi` would print. One case
runs the command over a scratch stack named `physical`, on the pinned
`pulumi`: only the engine shows what the URN of a step under a component is,
and that a refresh writes the stack's outputs ahead of the `up`
(framework/testing.md §8).
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import process_sessions
import pytest
from scratch_projects import scratch_project

from kluster.lib import Refused
from kluster.scripts import handed_down
from kluster.scripts.stack_plan import words

#: The case bound and the command bound of the case that runs the pinned CLI:
#: stop-losses, which nothing asserts on. The case took 4 s on 24 cores at a
#: load average of 15.
CASE_TIMEOUT = 240
COMMAND_TIMEOUT = 120

GATEWAY = 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$kluster:gateway:Container$a:b:File::a-file'
OVERLAY = 'urn:pulumi:physical::kluster-py::kluster:overlay:Overlay$zerotier:index/member:Member::a-member'
NODE = 'urn:pulumi:physical::kluster-py::kluster:talos:TalosDay1$talos:machine/configurationApply:Apply::cp1'

#: An apply that hands nothing down: what `pulumi` printed before and after, the
#: steps between, and how the Kubernetes step ended.
QUIET: dict[str, Any] = {
    'before': {'address': '10.0.5.1', 'kubeconfig': '[secret]'},
    'after': {'address': '10.0.5.1', 'kubeconfig': '[secret]'},
    'steps': [['update', GATEWAY], ['delete', OVERLAY], ['read', NODE]],
    'complete': True,
    'kubernetes': 'success',
    'report': '',
}


def _answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **apply: Any) -> str:
    outputs, steps = tmp_path / 'outputs.json', tmp_path / 'steps.json'
    _ = outputs.write_text(json.dumps(apply['before']))
    _ = steps.write_text(json.dumps({'steps': apply['steps'], 'complete': apply['complete']}))
    monkeypatch.setattr(handed_down, 'published', lambda: json.dumps(apply['after']))
    return handed_down.nothing(outputs=outputs, steps=steps, kubernetes=apply['kubernetes'], report=apply['report'])


def test_an_apply_of_the_gateway_and_the_overlay_alone_hands_nothing_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _answer(tmp_path, monkeypatch, **QUIET) == 'nothing'


@pytest.mark.parametrize(
    'apply',
    [
        pytest.param({'steps': [['update', GATEWAY], ['update', NODE]]}, id='a node'),
        pytest.param({'steps': [['a later operation', NODE]]}, id='an operation nobody knows'),
        pytest.param(
            {'steps': [['update', 'urn:pulumi:physical::kluster-py::pulumi:providers:oci::kluster-oci']]},
            id='a provider',
        ),
        pytest.param(
            {
                'steps': [
                    ['update', 'urn:pulumi:physical::kluster-py::kluster:gateway:Gateway$pulumi:providers:unifi::u']
                ]
            },
            id='a provider of the gateway',
        ),
        pytest.param({'complete': False}, id='a record that is not complete'),
        pytest.param({'after': QUIET['after'] | {'address': '10.0.5.2'}}, id='an output that changed'),
        pytest.param({'after': QUIET['after'] | {'new': 1}}, id='an output that is new'),
        pytest.param({'before': {'a': words.UNKNOWN}, 'after': {'a': words.UNKNOWN}}, id='an unknown output'),
        pytest.param({'before': {}, 'after': {}}, id='no outputs'),
        pytest.param({'report': 'upgrade-k8s finished.'}, id='a Kubernetes report'),
        pytest.param({'kubernetes': ''}, id='a Kubernetes step that says no outcome'),
    ],
)
def test_an_apply_that_may_have_handed_something_down_gives_no_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, apply: dict[str, Any]
) -> None:
    with pytest.raises(Refused):
        _ = _answer(tmp_path, monkeypatch, **QUIET | apply)


@pytest.mark.parametrize('missing', ['outputs.json', 'steps.json'])
def test_a_file_that_is_not_there_gives_no_word_and_fails_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    """The apply has landed by then, and a failed step would stop the stacks behind it."""
    said = tmp_path / 'said'
    monkeypatch.setenv('GITHUB_OUTPUT', str(said))
    _ = _answer(tmp_path, monkeypatch, **QUIET)
    answer = [
        *('answer', '--outputs', str(tmp_path / 'outputs.json'), '--steps', str(tmp_path / 'steps.json')),
        *('--kubernetes', 'success', '--kubernetes-report', ''),
    ]
    assert handed_down.main(answer) == 0
    assert said.read_text() == 'handed-down=nothing\n'

    said.unlink()
    (tmp_path / missing).unlink()

    assert handed_down.main(answer) == 0
    assert not said.exists()


def test_outputs_that_cannot_be_read_leave_none_of_an_earlier_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused() -> str:
        raise Refused('the backend does not answer')

    kept = tmp_path / 'outputs.json'
    _ = kept.write_text('{"address": "10.0.5.1"}')
    monkeypatch.setattr(handed_down, 'published', refused)

    assert handed_down.main(['keep', str(kept)]) == 0
    assert not kept.exists()


#: A stack with a gateway, whose one file takes its content from `PROBE_FILE`,
#: and an output that `PROBE_ADDRESS` moves with no step.
PROGRAM = """\
import os

import pulumi
from pulumi.dynamic import CreateResult, Resource, ResourceProvider


class Provider(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='stand-in', outs=dict(props))


class File(Resource):
    def __init__(self, name, props, opts):
        super().__init__(Provider(), name, props, opts)


class Gateway(pulumi.ComponentResource):
    def __init__(self, name):
        super().__init__('kluster:gateway:Gateway', name)
        File('file', {'content': os.environ.get('PROBE_FILE', '')}, pulumi.ResourceOptions(parent=self))


Gateway('gateway')
pulumi.export('address', os.environ.get('PROBE_ADDRESS', 'an-address'))
pulumi.export('kubeconfig', pulumi.Output.secret('a-kubeconfig'))
"""

#: `stack-up` with the release of its lock answered, since a case's backend is a
#: directory, where `pulumi` deletes its own.
STACK_UP = (
    'import sys\nfrom kluster.scripts import stack_up\nstack_up.release = lambda *_: True\nsys.exit(stack_up.main())'
)


@pytest.mark.skipif(
    shutil.which('pulumi') is None or shutil.which('uv') is None, reason='the pinned pulumi CLI or uv is not on PATH'
)
@pytest.mark.timeout(CASE_TIMEOUT)
def test_on_the_pinned_cli_a_gateways_step_hands_nothing_down_and_a_refreshed_output_does(tmp_path: Path) -> None:
    scratch = scratch_project(tmp_path, PROGRAM)
    outputs, steps, said = tmp_path / 'outputs.json', tmp_path / 'steps.json', tmp_path / 'said'
    handed = str(Path(sys.executable).parent / 'handed-down')
    pulumi = ('pulumi', '--non-interactive')
    up = (sys.executable, '-c', STACK_UP, '--stack', 'physical', '--yes', '--skip-preview')
    answer = [
        *(handed, 'answer', '--outputs', str(outputs), '--steps', str(steps)),
        *('--kubernetes', 'success', '--kubernetes-report', ''),
    ]

    def run(*argv: str, **probe: str) -> str:
        env = scratch.env | {'GITHUB_OUTPUT': str(said), 'RUNNER_TEMP': scratch.env['TMPDIR']} | probe
        done = process_sessions.run(argv, cwd=scratch.directory, env=env, text=True, timeout=COMMAND_TIMEOUT)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout + done.stderr

    # The backend in hand is the case's own, and holds nothing yet
    # (framework/testing.md §5.1).
    assert (
        json.loads(
            process_sessions.run(
                [*pulumi, 'stack', 'ls', '--all', '--json'],
                cwd=scratch.directory,
                env=scratch.env,
                text=True,
                timeout=COMMAND_TIMEOUT,
            ).stdout
        )
        == []
    )
    _ = run(*pulumi, 'stack', 'init', 'physical')
    _ = run(*up)
    _ = run(handed, 'keep', str(outputs))
    _ = run(*up, '--record-steps', str(steps), PROBE_FILE='changed')

    quiet = run(*answer)

    assert said.read_text() == 'handed-down=nothing\n', quiet

    said.unlink()
    refreshed = {'PROBE_FILE': 'changed', 'PROBE_ADDRESS': 'another-address'}
    _ = run(*pulumi, 'refresh', '--yes', '--skip-preview', '--run-program', '--stack', 'physical', **refreshed)

    moved = run(*answer)

    assert not said.exists(), moved
    assert 'unknown: address\n' in moved
    assert 'another-address' not in moved
