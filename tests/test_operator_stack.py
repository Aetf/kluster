"""The `operator-stack` driver: what a run of a stack no CI job runs is given, refused and checked.

Three levels, because they answer different questions:

-   **A fake `pulumi`** that records what it is started with and answers from
    fixtures says what the driver asks for and when: the environment, the
    arguments, whether an `up` is made at all, what the checks make of a
    checkpoint, and what the driver makes of each answer the preview without
    a refresh can give.
-   **A scratch repository** — a bare repository standing for the forge and a
    clone of it standing for the checkout — says the working-copy checks read
    git's own answers the way they are believed to. The checks' `git` and
    `jj` run with none of the caller's configuration or `GIT_` variables,
    and `git` looks no higher than the case's own directory.
-   **The real engine over a scratch `file://` backend**, with programs of
    dynamic resources that need no credential and so reach no network,
    says the driver's handling of a committed checkpoint
    holds against what the pinned CLI actually writes: that the preview's
    plan is read from its streamed events, that a change no step carries is
    planned, shown and applied while a value only the refresh moved is not,
    that the apply writes to the
    driver's own output, a terminal's or a pipe's, and is still read from
    the events and the state, that no `up` runs over nothing planned, that
    a write over an unchanged deployment keeps the file's bytes, whatever
    order it lists a resource's dependencies in, that no switch of the
    caller's moves the state out of the file the checks read,
    that the check needing no value finds a secret in the clear at each
    place the engine marks one, and that a held step is named by the
    driver's progress lines, in the preview and in an apply under a pipe.
    The driver reaches the engine there through `Bounded`, each command in
    a POSIX session of its own and bounded below the case
    (framework/testing.md §1.2, §8); a case whose subject is the
    production `Cli` runs the driver in a session `started` ends instead.
    Skipped where the pinned CLI or `uv` is not installed.

The cases that need a committed stack add `probe` to the census for their own
duration, so they run no program of the census's own and hold no stack's real
configuration.

A committed checkpoint lands through `FakeVcs` and `FakeForge` wherever the
landing is not the case's subject, and its own cases drive the driver's
decisions through them: what a run lands, what it refuses before `pulumi`
starts, what it exits with when the landing fails, and what `land` does a
second time. The repository half of the landing, the pinned `jj` and `git`,
runs for real against the scratch repository; the forge's `gh` is never run.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import io
import itertools
import json
import logging
import os
import pty
import re
import selectors
import shlex
import shutil
import signal
import site
import struct
import subprocess as sp
import sys
import termios
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import pinned_tools
import process_sessions
import pytest
from credentials_command_tree import named_leaves
from memory_keyring import MemoryKeyring, installed
from scratch_projects import cli_directories, scrubbed

from kluster import conventions
from kluster.lib import (
    Refused,
    acquisition,
    bundle,
    pulumi_cli,
    pulumi_engine,
    stack_environment,
    state_only,
    workstation,
)
from kluster.lib.state_backend import permission, settings, state, table
from kluster.scripts import manual_run
from kluster.scripts.credentials import derived, escrow
from kluster.scripts.credentials import workstation as credential_slots
from kluster.scripts.dispatch import forge as dispatch_forge
from kluster.scripts.dispatch import prbody, prcheck
from kluster.scripts.operator_stack import appliance, checkpoint, cli, driver, landing, preview
from kluster.scripts.state_backend import cli as state_backend_cli

#: The stack a committed-state case adds to the census.
PROBE = 'probe'
OPERATOR_PASSPHRASE = 'the-operator-passphrase'
#: What the process the driver runs in carries: the estate's stack passphrase
#: and a backend of its own, as `mise.toml` and a scratch probe leave them,
#: and switches that would move or reroute the state.
AMBIENT = {
    'PULUMI_CONFIG_PASSPHRASE': 'an-ambient-stack-passphrase',
    'PULUMI_CONFIG_PASSPHRASE_FILE': '/ambient/stack.passphrase',
    'PULUMI_BACKEND_URL': 'file:///ambient/state',
    'PULUMI_ACCESS_TOKEN': 'an-ambient-token',
    'PULUMI_DIY_BACKEND_GZIP': 'true',
    'PULUMI_RETAIN_CHECKPOINTS': 'true',
    'PULUMI_HOME': '/ambient-home/.pulumi',
    'PULUMI_SKIP_UPDATE_CHECK': 'true',
    'AWS_ACCESS_KEY_ID': 'an-ambient-key',
    'PGCONNECT_TIMEOUT': '0',
    'PGPASSWORD': 'an-ambient-password',
    'PGSSLROOTCERT': '/ambient/ca.crt',
    'PGSSLCERT': '/ambient/client.crt',
    'PGSSLKEY': '/ambient/client.key',
    'PATH': os.environ.get('PATH', ''),
}
#: What the driver sets on a run itself, beside what the caller may keep: an
#: estate stack is also stored as `mise.toml` has every writer of a stack CI
#: deploys store one (`stack_environment.state_switches`), and the preview
#: without a refresh takes `--event-log`.
SET_BY_THE_DRIVER = {
    'PULUMI_CONFIG_PASSPHRASE',
    'PULUMI_BACKEND_URL',
    'PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS',
    *stack_environment.state_switches(),
    driver.STREAMING_JSON_ENV,
    pulumi_engine.DEBUG_COMMANDS_ENV,
    bundle.CA_ENV,
    bundle.CERT_ENV,
    bundle.KEY_ENV,
    table.CONNECT_TIMEOUT_ENV,
}
SLOT_URL = 'postgres://operator@192.0.2.10:5432/pulumi_state'
SECRET_ENVELOPE = {pulumi_engine.SIGNATURE_KEY: pulumi_engine.SECRET_SIGNATURE}

GIT_ENV = {
    'GIT_CONFIG_GLOBAL': os.devnull,
    'GIT_CONFIG_NOSYSTEM': '1',
    'GIT_AUTHOR_NAME': 'probe',
    'GIT_AUTHOR_EMAIL': 'probe@example.invalid',
    'GIT_COMMITTER_NAME': 'probe',
    'GIT_COMMITTER_EMAIL': 'probe@example.invalid',
}


# --------------------------------------------------------------------------
# Fixtures.
# --------------------------------------------------------------------------


def _vcs_isolation(tmp_path: Path) -> dict[str, str]:
    """The variables that keep `git` and `jj` to the case of `tmp_path`, in this process and in one it starts."""
    return {
        # `git` does not move up *into* a ceiling, so the case's own directory
        # is the last one it looks in.
        'GIT_CEILING_DIRECTORIES': str(tmp_path.parent),
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
        'JJ_CONFIG': os.devnull,
    }


@pytest.fixture(autouse=True)
def isolated_vcs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The `git` and `jj` the code under test runs, kept to this case's own repositories and configuration.

    The checks call both with this process's environment. A `GIT_DIR` or
    `GIT_WORK_TREE` the caller carries would point them elsewhere, and so
    would a case directory inside a repository -- a `--basetemp` under a
    `jj` workspace sits inside the primary checkout, whose forge `git` would
    then ask. So no `GIT_` variable of the caller's reaches them, `git`
    never looks above the case's directory, and neither tool reads the
    operator's configuration.
    """
    for name in [name for name in os.environ if name.startswith('GIT_')]:
        monkeypatch.delenv(name)
    for name, value in _vcs_isolation(tmp_path).items():
        monkeypatch.setenv(name, value)


@pytest.fixture(autouse=True)
def secret_store(monkeypatch: pytest.MonkeyPatch) -> Iterator[MemoryKeyring]:
    """An empty secret store in place of the operator's, and nobody at a terminal.

    The driver finds the operator passphrase through the acquisition chain,
    whose first layer is the desktop secret store and whose last is a prompt
    where standard input is a terminal: without this a case would read the
    operator's store, and one run with `-s` would wait at a prompt.
    """
    monkeypatch.setattr('sys.stdin', io.StringIO())
    backend = MemoryKeyring()
    with installed(backend):
        yield backend


#: A summary the event log of a preview ends with.
SUMMARY: dict[str, Any] = {'summaryEvent': {'resourceChanges': {'same': 3}}}


@dataclass
class Unrefreshed:
    """What the preview without a refresh answers: its exit, its document, and the event log it writes."""

    status: int = 0
    document: str = json.dumps({'steps': []})
    #: The event log's lines; `None` writes no log.
    events: list[dict[str, Any]] | None = field(default_factory=lambda: [SUMMARY])


@dataclass
class FakePulumi:
    """A `pulumi` that runs nothing, records what it was started with, and answers from its fields."""

    #: What a preview's summary counts, by operation.
    changes: dict[str, int] = field(default_factory=lambda: {'same': 3})
    #: What `stack export --show-secrets` prints, one answer per call.
    exports: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    config: dict[str, Any] = field(default_factory=dict[str, Any])
    #: The stacks the backend serves.
    held: Collection[str] = (*conventions.STACK_NAMES, PROBE)
    #: Called for every streamed command other than a preview: a stand-in for
    #: what the command writes.
    effect: Callable[[list[str]], None] = lambda _args: None
    #: The export call, counted from one, that fails as a backend that stopped
    #: answering would.
    failing_export: int | None = None
    #: What a preview prints, one engine event per line, where a case writes
    #: the events out; otherwise a summary counting `changes`.
    printed: str | None = None
    #: What a preview asked to replace a resource prints, where it differs.
    replacing: str | None = None
    #: What a streamed command exits with.
    code: int = 0
    #: What a preview without a refresh answers.
    unrefreshed: Unrefreshed = field(default_factory=Unrefreshed)
    #: The arguments of each preview without a refresh, which `streamed` does not hold.
    previewed_without_refresh: list[list[str]] = field(default_factory=list[list[str]])
    streamed: list[list[str]] = field(default_factory=list[list[str]])
    captured: list[list[str]] = field(default_factory=list[list[str]])
    envs: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    #: What each streamed command and preview was said to be doing, in order.
    doings: list[str | None] = field(default_factory=list[str | None])

    def stream(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None) -> int:
        args = list(args)
        self.streamed.append(args)
        self.doings.append(doing)
        self.envs.append(dict(env))
        self.effect(args)
        return self.code

    def events(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None
    ) -> tuple[int, str]:
        args = list(args)
        if '--refresh' not in args:
            return self._without_refresh(args, env=env, doing=doing)
        self.streamed.append(args)
        self.doings.append(doing)
        self.envs.append(dict(env))
        assert args[:3] == ['preview', '--refresh', '--json'], args
        assert env[driver.STREAMING_JSON_ENV] == 'true'
        if self.replacing is not None and '--replace' in args:
            return 0, self.replacing
        if self.printed is not None:
            return 0, self.printed
        return 0, json.dumps({'summaryEvent': {'resourceChanges': self.changes}}) + '\n'

    def _without_refresh(self, args: list[str], *, env: Mapping[str, str], doing: str | None) -> tuple[int, str]:
        # Its environment and what it is said to be doing are recorded beside
        # every other run's; its arguments apart, so `streamed` stays the runs
        # whose output reaches the operator.
        self.previewed_without_refresh.append(args)
        self.envs.append(dict(env))
        self.doings.append(doing)
        if self.unrefreshed.events is not None:
            _ = Path(args[args.index('--event-log') + 1]).write_text(_events(*self.unrefreshed.events))
        return self.unrefreshed.status, self.unrefreshed.document

    def capture(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> str:
        args = list(args)
        self.captured.append(args)
        self.envs.append(dict(env))
        if args[:2] == ['stack', 'export']:
            if sum(1 for call in self.captured if call[:2] == ['stack', 'export']) == self.failing_export:
                raise pulumi_cli.PulumiRefused('`pulumi stack export` failed: the backend did not answer')
            return json.dumps(self.exports.pop(0) if len(self.exports) > 1 else self.exports[0])
        if args[0] == 'config':
            return json.dumps(self.config)
        if args[:2] == ['stack', 'ls']:
            return json.dumps([{'name': name} for name in self.held])
        raise AssertionError(f'unexpected query {args}')

    def ups(self) -> list[list[str]]:
        return [args for args in self.streamed if args[0] == 'up']


#: The ledger issue a case's run is made under.
ISSUE = 4242
#: The commit a case's fake landing makes, by its `jj` change id and its commit id.
LANDED = landing.Commit(change='zzzzlandedchange', commit='c0' * 20)
LANDED_URL = 'https://github.com/Aetf/kluster/pull/4243'


@dataclass
class FakeVcs:
    """The checkout's repository as the landing reaches it: records what it is asked, and answers from its fields.

    `main` holds what the working copy held under `checkpoints/` when the
    fake was made, which is when the run opens, unless a case sets it: a
    run starts from a working copy whose checkpoint is `main`'s, and what it
    writes then differs from it. Where `merges`, every landing is merged by
    the time the next run asks for one: `main` holds what it committed, and
    no branch stands.
    """

    checkout: Path
    merges: bool = False
    main: dict[str, bytes | None] = field(default_factory=dict[str, bytes | None])
    #: The local landing bookmark, and the commit the forge's branch holds.
    local: landing.Commit | None = None
    forge: str | None = None
    #: Each step that fails, by its method's name.
    failing: set[str] = field(default_factory=set[str])
    #: What the forge's branch holds once a push of it fails: another run's commit.
    raced: str | None = None
    committed: list[tuple[str, list[str], str]] = field(default_factory=list[tuple[str, list[str], str]])
    messages: dict[str, str] = field(default_factory=dict[str, str])
    files: dict[str, bytes] = field(default_factory=dict[str, bytes])
    pushes: int = 0
    dry_runs: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    def __post_init__(self) -> None:
        held = self.checkout / stack_environment.CHECKPOINTS
        found = held.rglob('*') if held.is_dir() else iter(())
        self.main = {
            path.relative_to(self.checkout).as_posix(): path.read_bytes() for path in found if path.is_file()
        } | self.main

    def _fail(self, step: str) -> None:
        if step in self.failing:
            raise landing.VcsError(f'`{step}` failed: the case says so')

    def alone(self) -> AbstractContextManager[None]:
        return nullcontext()

    def read(self, commit: str, path: str) -> bytes | None:
        self._fail('read')
        if self.local is not None and commit == self.local.commit:
            return self.files.get(path)
        return self.main.get(path)

    def bookmark(self, name: str) -> landing.Commit | None:
        self._fail('bookmark')
        if self.merges:
            self.local = self.forge = None
        return self.local

    def on_forge(self, branch: str) -> str | None:
        return self.forge

    def push_allowed(self, commit: str, branch: str) -> None:
        self.dry_runs.append((commit, branch))
        self._fail('push_allowed')

    def commit(self, parent: str, paths: Sequence[str], message: str, *, bookmark: str) -> landing.Commit:
        self._fail('commit')
        if self.local is not None:
            raise landing.VcsError(f"another run's landing ({self.local.commit}) is on the bookmark {bookmark}")
        self.committed.append((parent, list(paths), message))
        self.local = LANDED
        self.messages[LANDED.commit] = message
        self.files = {path: (self.checkout / path).read_bytes() for path in paths}
        if self.merges:
            self.main |= self.files
        return LANDED

    def message(self, commit: str) -> str:
        return self.messages[commit]

    def push(self, bookmark: str) -> None:
        if 'push' in self.failing:
            self.forge = self.raced
        self._fail('push')
        assert self.local is not None
        self.pushes += 1
        self.forge = self.local.commit

    def grep(self, commit: str, needle: str, *, outside: str) -> tuple[int, int]:
        return 0, 7


@dataclass
class FakeForge:
    """GitHub as the landing reaches it: records the pull requests it opens, and answers from its fields."""

    open_issues: set[int] = field(default_factory=lambda: {ISSUE})
    pushes: bool = True
    #: The open pull request from each branch.
    pulls: dict[str, str] = field(default_factory=dict[str, str])
    failing: bool = False
    #: The `deploy` runs that are not over; None where the forge does not say.
    going: list[landing.DeployRun] | None = field(default_factory=list[landing.DeployRun])
    #: Each pull request opened: its branch, its title and its description.
    opened: list[tuple[str, str, str]] = field(default_factory=list[tuple[str, str, str]])

    def issue_open(self, number: int) -> bool:
        return number in self.open_issues

    def can_push(self) -> bool:
        return self.pushes

    def pull_request_from(self, branch: str) -> str | None:
        return self.pulls.get(branch)

    def open_pull_request(self, *, branch: str, title: str, body: Path) -> str:
        if self.failing:
            raise dispatch_forge.ForgeError('`gh pr create` failed: the case says so')
        self.opened.append((branch, title, body.read_text()))
        self.pulls[branch] = LANDED_URL
        return LANDED_URL

    def deploys(self) -> list[landing.DeployRun]:
        if self.going is None:
            raise dispatch_forge.ForgeError('`gh api` failed: the case says so')
        return self.going


def _git(*args: str, cwd: Path) -> str:
    # Through a POSIX session of its own: a push, a fetch or a clone starts
    # processes of its own (`git-receive-pack`, `git-upload-pack`).
    return process_sessions.run(
        ['git', *args], cwd=cwd, env=os.environ | GIT_ENV, text=True, check=True, timeout=60
    ).stdout


@dataclass(frozen=True)
class Repository:
    """A forge and two clones of it: the checkout a run starts from, and another that pushes past it."""

    checkout: Path
    other: Path

    def advance_the_forge(self) -> None:
        """A commit on the forge's `main` that the checkout has not fetched."""
        _ = (self.other / 'landed.txt').write_text('a change that landed\n')
        _ = _git('add', 'landed.txt', cwd=self.other)
        _ = _git('commit', '-q', '-m', 'landed', cwd=self.other)
        _ = _git('push', '-q', 'origin', 'main', cwd=self.other)

    def fetch(self) -> None:
        _ = _git('fetch', '-q', 'origin', cwd=self.checkout)


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    forge = tmp_path / 'forge.git'
    _ = _git('init', '-q', '--bare', '-b', 'main', str(forge), cwd=tmp_path)
    checkout = tmp_path / 'kluster'
    _ = _git('clone', '-q', str(forge), str(checkout), cwd=tmp_path)
    _ = _git('checkout', '-q', '-b', 'main', cwd=checkout)
    _ = (checkout / 'README.md').write_text('a checkout\n')
    _ = _git('add', 'README.md', cwd=checkout)
    _ = _git('commit', '-q', '-m', 'first', cwd=checkout)
    _ = _git('push', '-q', 'origin', 'main', cwd=checkout)
    other = tmp_path / 'other'
    _ = _git('clone', '-q', str(forge), str(other), cwd=tmp_path)
    _fill_slots(checkout)
    return Repository(checkout=checkout, other=other)


def _open(stack: str, checkout: Path, **overrides: Any) -> driver.Run:
    """The run of `stack` the command line opens, its Helm homes under a directory beside the checkout.

    Made under `ISSUE`, and landing through a fake repository and forge,
    unless a case gives its own.
    """
    landing_through = {'issue': ISSUE, 'vcs': FakeVcs(checkout), 'forge': FakeForge()}
    return driver.Run.open(stack, checkout, helm_homes=checkout.parent / 'helm', **(landing_through | overrides))


def _fill_slots(checkout: Path) -> None:
    slots = workstation.slots(checkout)
    (slots / stack_environment.BUNDLE_SLOT).mkdir(parents=True)
    _ = (slots / stack_environment.BUNDLE_SLOT / bundle.URL_FILE).write_text(SLOT_URL + '\n')
    _ = (slots / credential_slots.PASSPHRASE).write_text('a-slot-stack-passphrase\n')
    _ = (slots / stack_environment.OPERATOR_PASSPHRASE_SLOT).write_text(OPERATOR_PASSPHRASE + '\n')


@pytest.fixture
def committed(monkeypatch: pytest.MonkeyPatch) -> str:
    """`probe`, in the census as a stack whose state is committed, for this case alone."""
    monkeypatch.setattr(
        conventions, 'OPERATOR_STACKS', {**conventions.OPERATOR_STACKS, PROBE: conventions.StateHome.COMMITTED}
    )
    return PROBE


def _stack_of(argv: list[str]) -> str:
    """The stack a `pulumi` invocation names, by its `--stack` option."""
    return argv[argv.index('--stack') + 1]


def _writes_the_operator_bundle(refusal: BaseException) -> bool:
    """Whether the one `state-backend` command a refusal names writes the operator's bundle.

    Parsed by that command's own parser, so the remedy is one an operator can
    run as written.
    """
    (command,) = re.findall(r'`state-backend ([^`]*)`', str(refusal))
    parsed = state_backend_cli.build_parser().parse_args(shlex.split(command))
    return (parsed.action, parsed.name) == ('bundle', 'operator')


def _checkpoint(checkout: Path, resources: list[dict[str, Any]], *, time: str = 't0') -> Path:
    """A committed checkpoint of `probe` holding `resources`, as `pulumi` lays one out."""
    path = checkout / stack_environment.CHECKPOINTS / '.pulumi' / 'stacks' / 'probe' / f'{PROBE}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        'version': 3,
        'checkpoint': {'stack': PROBE, 'latest': {'manifest': {'time': time}, 'resources': resources}},
    }
    _ = path.write_text(json.dumps(document))
    return path


def _export(
    resources: list[dict[str, Any]], *, time: str = 't0', metadata: Mapping[str, object] | None = None
) -> dict[str, Any]:
    return {
        'version': 3,
        'deployment': {'manifest': {'time': time}, 'resources': resources, 'metadata': metadata or {}},
    }


def _ciphertext(text: str) -> dict[str, str]:
    return {**SECRET_ENVELOPE, 'ciphertext': f'v1:{len(text)}:not-a-real-ciphertext'}


def _plaintext(value: object) -> dict[str, str]:
    return {**SECRET_ENVELOPE, 'plaintext': json.dumps(value)}


# --------------------------------------------------------------------------
# The environment a run is given.
# --------------------------------------------------------------------------


def test_the_estate_backend_stack_runs_under_its_slots_and_nothing_its_caller_carries(repository: Repository) -> None:
    checkout = repository.checkout
    fake = FakePulumi()
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == driver.NOTHING_PLANNED

    slot = workstation.slots(checkout) / stack_environment.BUNDLE_SLOT
    for env in fake.envs:
        assert env['PULUMI_CONFIG_PASSPHRASE'] == OPERATOR_PASSPHRASE
        # The bundle's URL with the parameter the driver behind `pulumi`'s
        # backend reads, which no libpq tool is handed (`bundle.pulumi_url`).
        assert env['PULUMI_BACKEND_URL'] == f'{SLOT_URL}?binary_parameters=yes'
        assert {name: env[name] for name in (bundle.CA_ENV, bundle.CERT_ENV, bundle.KEY_ENV)} == bundle.ssl_env(slot)
        assert env[table.CONNECT_TIMEOUT_ENV] == str(table.CONNECT_TIMEOUT)
        # Of the caller's variables that steer `pulumi` or its backend, only
        # the allowed ones reach the process.
        steering = {name for name in env if name.startswith(stack_environment.STEERING)}
        assert steering <= SET_BY_THE_DRIVER | stack_environment.ALLOWED, steering - SET_BY_THE_DRIVER
        assert env['PULUMI_HOME'] == AMBIENT['PULUMI_HOME']
        # And no value the caller carried for any other of them does.
        kept = {'PATH', *stack_environment.ALLOWED}
        leaked = {name for name, value in AMBIENT.items() if name not in kept and env.get(name) == value}
        assert leaked == set()
    assert fake.envs, 'the driver started no pulumi, so the environment was never looked at'


def test_the_committed_stack_runs_against_the_checkouts_checkpoints(repository: Repository, committed: str) -> None:
    fake = FakePulumi()
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == driver.NOTHING_PLANNED

    assert fake.envs, 'the driver started no pulumi, so the environment was never looked at'
    for env in fake.envs:
        assert (
            env['PULUMI_BACKEND_URL']
            == f'{(repository.checkout / stack_environment.CHECKPOINTS).as_uri()}?metadata=skip'
        )
        assert env['PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS'] == 'true'
        assert env['PULUMI_CONFIG_PASSPHRASE'] == OPERATOR_PASSPHRASE
        assert table.CONNECT_TIMEOUT_ENV not in env
        assert not [value for value in env.values() if 'stack-passphrase' in value or '/ambient/' in value]


def test_backend_variables_bounds_connect_timeout_for_postgres_alone() -> None:
    """`PGCONNECT_TIMEOUT` is set only when `estate_url` targets a Postgres backend."""
    pg = stack_environment.backend_variables('dns', checkout=None, estate_url=SLOT_URL)
    file_backend = stack_environment.backend_variables('dns', checkout=None, estate_url='file:///scratch/state')

    assert pg[table.CONNECT_TIMEOUT_ENV] == str(table.CONNECT_TIMEOUT)
    assert table.CONNECT_TIMEOUT_ENV not in file_backend


def test_a_machine_without_the_operator_passphrase_is_refused_naming_the_command(tmp_path: Path) -> None:
    """No layer of the chain holds it and nobody is at a terminal: the refusal names the command that fills it."""
    checkout = tmp_path / 'kluster'
    _fill_slots(checkout)
    (workstation.slots(checkout) / stack_environment.OPERATOR_PASSPHRASE_SLOT).unlink()

    with pytest.raises(stack_environment.EnvironmentRefused) as refusal:
        _ = _open('github', checkout, pulumi=FakePulumi(), base=AMBIENT)

    assert named_leaves(str(refusal.value)) == [('derived', stack_environment.OPERATOR_PASSPHRASE_ROW, 'recover')]
    assert stack_environment.OPERATOR_PASSPHRASE_ENV in str(refusal.value)


#: Each layer of the chain holding a value of its own, in the chain's order;
#: the prompt is the last, standing for a terminal that answers.
LAYERS = ('store', 'slot', 'variable', 'prompt')


@pytest.mark.parametrize('first', LAYERS)
def test_the_operator_passphrase_is_found_by_the_chain_in_its_order(
    first: str, secret_store: MemoryKeyring, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every layer from `first` on holds a different value, and the first of them is the one a run is given.

    Walked from each layer in turn, so each is shown both answering and being
    passed over for the layer before it: the store over the slot, the slot
    over the variable, the variable over the prompt, and the prompt asked only
    when nothing above it holds a value.
    """
    checkout = tmp_path / 'kluster'
    _fill_slots(checkout)
    slot = workstation.slots(checkout) / stack_environment.OPERATOR_PASSPHRASE_SLOT
    slot.unlink()
    held = LAYERS[LAYERS.index(first) :]
    if 'store' in held:
        secret_store.items[(acquisition.KEYRING_SERVICE, stack_environment.OPERATOR_PASSPHRASE_ACCOUNT)] = 'from-store'
    if 'slot' in held:
        _ = slot.write_text('from-slot\n')
    if 'variable' in held:
        monkeypatch.setenv(stack_environment.OPERATOR_PASSPHRASE_ENV, 'from-variable')
    asked: list[str] = []

    def ask(question: str) -> str:
        asked.append(question)
        return 'from-prompt'

    found = stack_environment.operator_passphrase(checkout, ask)

    assert found == f'from-{first}'
    assert (asked != []) == (first == 'prompt')


def test_an_empty_layer_is_passed_over_rather_than_handed_to_pulumi(
    secret_store: MemoryKeyring, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blank store entry and a blank slot are absent layers, not an empty passphrase."""
    checkout = tmp_path / 'kluster'
    _fill_slots(checkout)
    secret_store.items[(acquisition.KEYRING_SERVICE, stack_environment.OPERATOR_PASSPHRASE_ACCOUNT)] = '  '
    _ = (workstation.slots(checkout) / stack_environment.OPERATOR_PASSPHRASE_SLOT).write_text('\n')
    monkeypatch.setenv(stack_environment.OPERATOR_PASSPHRASE_ENV, 'from-variable')

    assert stack_environment.operator_passphrase(checkout, lambda _question: None) == 'from-variable'


def test_an_empty_answer_at_the_prompt_is_refused(tmp_path: Path) -> None:
    checkout = tmp_path / 'kluster'
    _fill_slots(checkout)
    (workstation.slots(checkout) / stack_environment.OPERATOR_PASSPHRASE_SLOT).unlink()

    with pytest.raises(stack_environment.EnvironmentRefused) as refusal:
        _ = stack_environment.operator_passphrase(checkout, lambda _question: '  ')

    assert named_leaves(str(refusal.value)) == [('derived', stack_environment.OPERATOR_PASSPHRASE_ROW, 'recover')]


class _Terminal(io.StringIO):
    """Standard input that answers as a terminal does."""

    def isatty(self) -> bool:
        return True


def test_a_run_at_a_terminal_is_asked_for_the_operator_passphrase_the_chain_does_not_hold(
    repository: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chain's last layer as a run meets it: a prompt where standard input is a terminal, and its answer used."""
    checkout = repository.checkout
    (workstation.slots(checkout) / stack_environment.OPERATOR_PASSPHRASE_SLOT).unlink()
    monkeypatch.setattr('sys.stdin', _Terminal())
    asked: list[str] = []

    def typed(question: str) -> str:
        asked.append(question)
        return 'typed-at-the-terminal'

    monkeypatch.setattr('getpass.getpass', typed)
    fake = FakePulumi()

    assert _open('github', checkout, pulumi=fake, base=AMBIENT).plan() == driver.NOTHING_PLANNED

    assert len(asked) == 1
    assert fake.envs, 'the driver started no pulumi, so the passphrase was never handed on'
    assert {env['PULUMI_CONFIG_PASSPHRASE'] for env in fake.envs} == {'typed-at-the-terminal'}


@pytest.mark.skipif(os.geteuid() == 0, reason='root reads a file whatever its mode')
def test_an_unreadable_slot_is_refused_naming_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A slot that is there and cannot be read is the operator's to repair, not a layer to skip or a traceback."""
    checkout = tmp_path / 'kluster'
    _fill_slots(checkout)
    slot = workstation.slots(checkout) / stack_environment.OPERATOR_PASSPHRASE_SLOT
    slot.chmod(0)
    monkeypatch.setenv(stack_environment.OPERATOR_PASSPHRASE_ENV, 'from-variable')

    try:
        with pytest.raises(stack_environment.EnvironmentRefused) as refusal:
            _ = _open('github', checkout, pulumi=FakePulumi(), base=AMBIENT)
    finally:
        slot.chmod(0o600)

    assert str(slot) in str(refusal.value)


def test_the_slots_the_driver_reads_are_the_ones_the_credentials_commands_write() -> None:
    """The bundle's slot and the passphrase's row, each spelled on both sides; the passphrase's slot is spelled once."""
    assert stack_environment.BUNDLE_SLOT == credential_slots.BUNDLE
    assert escrow.row_name(escrow.OPERATOR_PASSPHRASE) == stack_environment.OPERATOR_PASSPHRASE_ROW


# --------------------------------------------------------------------------
# What a run refuses.
# --------------------------------------------------------------------------


@pytest.mark.parametrize('args', [[], ['--color', 'never', 'stack']], ids=['no-words', 'flag-first'])
def test_a_passthrough_that_does_not_name_its_command_first_starts_no_pulumi(
    repository: Repository, args: list[str]
) -> None:
    fake = FakePulumi()
    run = _open('github', repository.checkout, pulumi=fake, base=AMBIENT)

    with pytest.raises(Refused):
        _ = run.passthrough(args)
    assert fake.streamed == []


def test_a_passed_through_pulumi_killed_by_a_signal_exits_128_plus_the_signal(repository: Repository) -> None:
    fake = FakePulumi(code=-signal.SIGTERM)
    run = _open('github', repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['up', '--yes']) == 128 + signal.SIGTERM


def test_the_stack_goes_ahead_of_a_double_dash_and_words_after_it_are_the_callers(repository: Repository) -> None:
    checkout = repository.checkout
    fake = FakePulumi()
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['config', 'set', 'key', '--', '-s', 'dev']) == 0

    assert fake.streamed == [['config', 'set', 'key', '--stack', 'github', '--', '-s', 'dev']]


@pytest.mark.parametrize(
    ('under', 'argv', 'refusal'),
    [
        ('.claude/workspaces/w', ['github', 'plan'], 'under a .claude/ directory'),
        ('', ['github', 'pulumi', 'stack', '-s', 'other'], '`-s` names a stack'),
    ],
    ids=['claude-checkout', 'stack-word'],
)
def test_the_command_line_opens_no_run_the_manual_run_preflight_refuses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    under: str,
    argv: list[str],
    refusal: str,
) -> None:
    # The checkout and the passed-through words both reach the preflight.
    workspace = tmp_path / 'kluster' / under
    _fill_slots(workspace)
    opened: list[object] = []

    def recorded(_cls: type[driver.Run], *args: object, **_kwargs: object) -> driver.Run:
        opened.append(args)
        raise AssertionError('a run opened past the preflight')

    monkeypatch.setattr(workstation, 'repo_root', lambda: workspace)
    monkeypatch.setattr(driver.Run, 'open', classmethod(recorded))

    assert cli.main(argv) == driver.FAILED
    assert opened == []
    assert refusal in caplog.text


def test_a_query_the_backend_does_not_answer_is_a_refusal_line_and_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stopped = '`pulumi stack export` against postgres://192.0.2.10:5432 did not finish within its bound of 120s'

    class Silent:
        def passthrough(self, args: Sequence[str]) -> int:
            raise pulumi_cli.BackendTimedOut(stopped)

    def opened(_cls: type[driver.Run], *_args: object, **_kwargs: object) -> Silent:
        return Silent()

    monkeypatch.setattr(workstation, 'repo_root', lambda: tmp_path)
    monkeypatch.setattr(driver.Run, 'open', classmethod(opened))

    assert cli.main(['github', 'pulumi', 'refresh', '--yes']) == driver.FAILED
    assert stopped in caplog.text


def test_the_command_line_refuses_a_stack_outside_the_census(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        _ = cli.main(['dns', 'plan'])

    assert refused.value.code == 2
    assert "invalid choice: 'dns'" in capsys.readouterr().err


@pytest.mark.parametrize(
    'args',
    [
        ['import', 'oci:Core/instance:Instance', 'box', 'ocid1.instance.oc1..x'],
        ['stack', 'import', '--file', 'edited.json'],
        # A flag, or a flag and its value, between the command's words.
        ['stack', '--color=never', 'import', '--file', 'edited.json'],
        ['stack', '--color', 'never', 'import', '--file', 'edited.json'],
        ['import', '--color', 'never', 'oci:Core/instance:Instance', 'box', 'ocid1.instance.oc1..x'],
        ['stack', '--color', 'never', '--non-interactive', 'import', '--file', 'edited.json'],
    ],
)
def test_a_passed_through_import_is_refused_for_a_committed_stack(
    repository: Repository, committed: str, args: list[str]
) -> None:
    fake = FakePulumi()
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    with pytest.raises(Refused) as refused:
        _ = run.passthrough(args)
    assert ' '.join(args) in str(refused.value)
    assert fake.streamed == []


def test_a_passed_through_import_reaches_pulumi_for_a_backend_stack(repository: Repository) -> None:
    # The refusal is about a committed state; the estate's backend is not
    # published, and `framework/github.md` §3.1's adoption runs this way.
    checkout = repository.checkout
    fake = FakePulumi()
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['import', 'github:index/repository:Repository', 'kluster', 'kluster']) == 0
    assert fake.streamed[0][0] == 'import'


# --------------------------------------------------------------------------
# `plan` and `up`.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('changes', 'expected'),
    [
        ({'same': 4}, driver.NOTHING_PLANNED),
        ({'same': 3, 'read': 1}, driver.NOTHING_PLANNED),
        ({'same': 3, 'update': 1}, driver.PLANNED),
        ({'create': 1}, driver.PLANNED),
    ],
)
def test_plan_previews_with_a_refresh_and_makes_no_up(
    repository: Repository, changes: dict[str, int], expected: int
) -> None:
    checkout = repository.checkout
    fake = FakePulumi(changes=changes)
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == expected

    (preview,) = fake.streamed
    assert preview[:2] == ['preview', '--refresh']
    assert preview[-2:] == ['--stack', 'github']
    assert fake.ups() == []


def test_up_with_nothing_planned_makes_no_up(repository: Repository) -> None:
    checkout = repository.checkout
    fake = FakePulumi()
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.up(yes=True) == driver.NOTHING_PLANNED
    assert fake.ups() == []


@dataclass
class Marking(FakePulumi):
    """A `FakePulumi` that logs a mark as each streamed command or preview starts, so the log orders the runs."""

    def stream(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None) -> int:
        logging.getLogger(MARKS).info('run')
        return super().stream(args, cwd=cwd, env=env, doing=doing)

    def events(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None
    ) -> tuple[int, str]:
        logging.getLogger(MARKS).info('run')
        return super().events(args, cwd=cwd, env=env, doing=doing)


#: The logger `Marking` marks each run on.
MARKS = 'test_operator_stack.runs'


@pytest.mark.usefixtures('committed')
@pytest.mark.parametrize('stack', ['github', PROBE], ids=['estate', 'committed'])
def test_a_passthrough_on_a_stack_its_backend_does_not_hold_starts_no_pulumi_on_the_terminal(
    repository: Repository, stack: str
) -> None:
    fake = FakePulumi(held=())
    run = _open(stack, repository.checkout, pulumi=fake, base=AMBIENT, issue=ISSUE)

    with pytest.raises(manual_run.CheckRefused):
        _ = run.passthrough(['stack', '--show-urns'])

    assert fake.streamed == []


def test_a_plan_and_an_up_ask_for_their_runs_progress_and_a_passthrough_for_none(
    repository: Repository, caplog: pytest.LogCaptureFixture
) -> None:
    # What each run is said to be doing is a phrase the driver logged since
    # the run before it; the narration itself is `Cli`'s (`progress`).
    checkout = repository.checkout
    fake = Marking(changes={'same': 2, 'update': 1})
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    with caplog.at_level(logging.INFO):
        _ = run.plan()
        _ = run.up(yes=True)
        _ = run.passthrough(['stack', 'ls'])

    # The plan's preview, the up's own preview, the apply; then the passthrough.
    assert [doing is not None for doing in fake.doings] == [True, True, True, False]
    said: list[list[str]] = [[]]
    for record in caplog.records:
        if record.name == MARKS:
            said.append([])
        else:
            said[-1].append(record.getMessage())
    for doing, before in zip(fake.doings, said, strict=False):
        assert doing is None or doing in before, (doing, before)


@pytest.mark.parametrize(('yes', 'answer', 'ups'), [(True, False, 1), (False, True, 1), (False, False, 0)])
def test_up_applies_what_is_planned_once_confirmed(repository: Repository, yes: bool, answer: bool, ups: int) -> None:
    checkout = repository.checkout
    fake = FakePulumi(changes={'same': 2, 'update': 1})
    asked: list[str] = []

    def confirm(question: str) -> bool:
        asked.append(question)
        return answer

    run = _open('github', checkout, pulumi=fake, confirm=confirm, base=AMBIENT)

    assert run.up(yes=yes) == (0 if ups else driver.PLANNED)

    assert [_stack_of(up) for up in fake.ups()] == ['github'] * ups
    assert len(asked) == (0 if yes else 1)


def _events(*events: dict[str, Any]) -> str:
    return ''.join(json.dumps(event) + '\n' for event in events)


def _step(op: str) -> dict[str, Any]:
    return {'resourcePreEvent': {'metadata': {'op': op, 'urn': 'urn:box', 'type': 'probe:index:Box'}}}


@pytest.mark.parametrize(
    'printed',
    [
        _events(_step('same')),
        _events(_step('same'), {'summaryEvent': {'result': 'succeeded'}}),
        _events({'summaryEvent': {'resourceChanges': {}}}),
        _events({'summaryEvent': {'resourceChanges': ['same']}}),
        _events(_step('update'), {'summaryEvent': {'resourceChanges': {'same': 2}}}),
        # An old copy's delete, which no summary counts, explains none of the other steps.
        _events(_step('delete-replaced'), _step('replace'), {'summaryEvent': {'resourceChanges': {'same': 2}}}),
        # A line that is not an event, among a stream that is otherwise whole.
        _events(_step('same'))
        + 'Previewing update (probe):\n'
        + _events({'summaryEvent': {'resourceChanges': {'same': 1}}}),
    ],
    ids=[
        'no-summary',
        'summary-without-counts',
        'counts-nothing',
        'not-a-count',
        'disagrees',
        'disagrees-beside-a-delete',
        'not-events',
    ],
)
def test_a_preview_whose_plan_cannot_be_read_is_refused(printed: str) -> None:
    # "Nothing planned" is the answer that stays quiet, so every way the
    # events stop saying what was planned refuses instead.
    with pytest.raises(Refused):
        _ = preview.read_preview(printed)


#: A resource of the `github` stack, as the preview without a refresh names it.
RESOURCE_URN = 'urn:pulumi:github::kluster::github:index/branchProtection:BranchProtection::kluster-main'
#: Its state as that preview's document serializes it.
RESOURCE_STATE: dict[str, Any] = {
    'urn': RESOURCE_URN,
    'custom': True,
    'type': 'github:index/branchProtection:BranchProtection',
    'inputs': {'pattern': 'main'},
    'dependencies': ['urn:pulumi:github::kluster::github:index/repository:Repository::kluster'],
}
RESOURCE_OUTPUTS: dict[str, Any] = {
    'resOutputsEvent': {
        'metadata': {
            'op': 'same',
            'urn': RESOURCE_URN,
            'old': {'outputs': {'pattern': 'main'}},
            'new': {'outputs': {'pattern': 'main'}},
        }
    }
}


def _unrefreshed(
    old: dict[str, Any], new: dict[str, Any], *, events: list[dict[str, Any]] | None = None
) -> Unrefreshed:
    """A preview without a refresh whose one step is `same`, between these states; its log as `events` says, or whole."""
    document = json.dumps({'steps': [{'op': 'same', 'urn': RESOURCE_URN, 'oldState': old, 'newState': new}]})
    return Unrefreshed(document=document, events=[RESOURCE_OUTPUTS, SUMMARY] if events is None else events)


#: A dependency the program added, which the refreshed preview plans no step for.
DEPENDENCY_ADDED = _unrefreshed(
    RESOURCE_STATE,
    RESOURCE_STATE
    | {
        'dependencies': [
            *RESOURCE_STATE['dependencies'],
            'urn:pulumi:github::kluster::github:index/teamRepository:TeamRepository::kluster-admins',
        ]
    },
)


@pytest.mark.parametrize(('yes', 'answer', 'ups'), [(True, False, 1), (False, True, 1), (False, False, 0)])
def test_a_field_the_preview_without_a_refresh_finds_is_planned_and_applied_once_confirmed(
    repository: Repository, capsys: pytest.CaptureFixture[str], yes: bool, answer: bool, ups: int
) -> None:
    checkout = repository.checkout
    fake = FakePulumi(unrefreshed=DEPENDENCY_ADDED)
    asked: list[str] = []

    def confirm(question: str) -> bool:
        asked.append(question)
        return answer

    run = _open('github', checkout, pulumi=fake, confirm=confirm, base=AMBIENT)

    assert run.plan() == driver.PLANNED
    shown = capsys.readouterr().out.splitlines()
    at = [line.strip() for line in shown].index(RESOURCE_URN)
    assert 'dependencies' in shown[at + 1] and 'kluster-admins' in shown[at + 1], shown
    assert fake.ups() == []

    assert run.up(yes=yes) == (0 if ups else driver.PLANNED)

    assert [_stack_of(up) for up in fake.ups()] == ['github'] * ups
    assert len(asked) == (0 if yes else 1)


@pytest.mark.parametrize(
    'unrefreshed',
    [
        pytest.param(_unrefreshed(RESOURCE_STATE, RESOURCE_STATE), id='nothing'),
        pytest.param(
            _unrefreshed(RESOURCE_STATE | {'dependencies': ['a', 'b']}, RESOURCE_STATE | {'dependencies': ['b', 'a']}),
            id='the same dependencies in another order',
        ),
    ],
)
def test_a_preview_without_a_refresh_that_finds_nothing_plans_nothing_and_makes_no_up(
    repository: Repository, unrefreshed: Unrefreshed
) -> None:
    checkout = repository.checkout
    fake = FakePulumi(unrefreshed=unrefreshed)
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == driver.NOTHING_PLANNED
    assert run.up(yes=True) == driver.NOTHING_PLANNED
    assert fake.ups() == []


def test_a_step_only_the_preview_without_a_refresh_plans_is_planned(repository: Repository) -> None:
    # Previewed against the state the backend holds, the program plans a step
    # the refreshed preview does not: the stored state is behind what the
    # provider reads, and an `up`'s refresh writes it.
    checkout = repository.checkout
    fake = FakePulumi(unrefreshed=Unrefreshed(status=state_only.REFUSED, document='', events=None))
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == driver.PLANNED
    assert run.up(yes=True) == 0
    assert [_stack_of(up) for up in fake.ups()] == ['github']


def test_the_preview_without_a_refresh_is_given_no_progress_of_its_own(repository: Repository) -> None:
    # `--event-log` names one file, and that file is the reading's: a run
    # handed a `doing` would get `progress`'s log as well, and the pinned CLI
    # writes only the last one it is given.
    checkout = repository.checkout
    fake = FakePulumi(unrefreshed=DEPENDENCY_ADDED)
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == driver.PLANNED

    (refreshed, unrefreshed) = fake.doings
    assert refreshed is not None
    assert unrefreshed is None


def test_a_refreshed_preview_that_plans_a_step_makes_no_preview_without_a_refresh(repository: Repository) -> None:
    # The fields an `up` writes beside a step are not listed: the steps are
    # what the question is about.
    checkout = repository.checkout
    fake = FakePulumi(changes={'same': 2, 'update': 1}, unrefreshed=Unrefreshed(status=255, document='', events=None))
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == driver.PLANNED
    assert run.up(yes=True) == 0
    assert fake.previewed_without_refresh == []


#: A failed JSON preview's error, which it writes into its document and nowhere else.
FAILURE = 'error: Program failed with an unhandled exception: RuntimeError: the program raised this'


@pytest.mark.parametrize(
    ('unrefreshed', 'naming'),
    [
        pytest.param(
            Unrefreshed(
                status=255,
                document=json.dumps({'steps': [], 'diagnostics': [{'message': FAILURE + '\n', 'severity': 'error'}]}),
                events=None,
            ),
            FAILURE,
            id='an exit other than 0 and a step',
        ),
        pytest.param(
            Unrefreshed(document='Previewing update (github):'),
            'not JSON',
            id='a document that is not JSON',
        ),
        pytest.param(
            _unrefreshed(RESOURCE_STATE, RESOURCE_STATE, events=[RESOURCE_OUTPUTS]),
            'cut short',
            id='an event log that ends before its summary',
        ),
        pytest.param(
            _unrefreshed(RESOURCE_STATE, RESOURCE_STATE, events=[SUMMARY]),
            RESOURCE_URN,
            id='a step whose resource has no outputs event',
        ),
        pytest.param(
            replace(_unrefreshed(RESOURCE_STATE, RESOURCE_STATE), events=None),
            'event log',
            id='no event log',
        ),
    ],
)
def test_a_preview_without_a_refresh_that_does_not_say_what_an_up_writes_is_refused(
    repository: Repository, unrefreshed: Unrefreshed, naming: str
) -> None:
    # "Nothing to write" is the answer that stays quiet, so each of these is
    # a refusal, exit 2 at the command line, rather than a plan of nothing.
    checkout = repository.checkout
    fake = FakePulumi(unrefreshed=unrefreshed)
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    for command in (run.plan, lambda: run.up(yes=True)):
        with pytest.raises(Refused) as refused:
            _ = command()

        assert naming in str(refused.value)
    assert fake.ups() == []


# --------------------------------------------------------------------------
# The working copy, over a scratch repository.
# --------------------------------------------------------------------------


def _named_commands(refusal: BaseException) -> list[list[str]]:
    """Each command a refusal's sentence names in backticks, as a reader copies it out to run."""
    return [shlex.split(span) for span in re.findall(r'`([^`]+)`', str(refusal))]


CONFLICTED = '<<<<<<< Conflict 1 of 1\n+++++++ side #1\n{"version":3}\n+++++++ side #2\n{"version":3}\n>>>>>>> Conflict 1 of 1 ends\n'


def test_a_conflicted_checkpoint_is_refused_naming_the_reconcile(repository: Repository, committed: str) -> None:
    path = _checkpoint(repository.checkout, [])
    _ = path.write_text(CONFLICTED)
    fake = FakePulumi()
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    with pytest.raises(manual_run.CheckRefused) as refused:
        _ = run.plan()
    # Keeping main's side of the one file that is conflicted.
    assert ['jj', 'restore', '--from', 'main@origin', str(path.relative_to(repository.checkout))] in _named_commands(
        refused.value
    )
    assert fake.streamed == []


#: Each command of the driver, as a case runs it against a run.
COMMANDS: dict[str, Callable[[driver.Run], int]] = {
    'plan': lambda run: run.plan(),
    'up': lambda run: run.up(yes=True),
    'pulumi': lambda run: run.passthrough(['stack', 'output']),
}


def test_a_forge_with_no_main_is_refused_before_pulumi_starts(repository: Repository) -> None:
    empty = repository.checkout.parent / 'empty.git'
    _ = _git('init', '-q', '--bare', str(empty), cwd=repository.checkout.parent)
    _ = _git('remote', 'set-url', 'origin', str(empty), cwd=repository.checkout)
    fake = FakePulumi()
    run = _open('github', repository.checkout, pulumi=fake, base=AMBIENT)

    with pytest.raises(manual_run.CheckRefused):
        _ = run.plan()
    assert fake.envs == []


@pytest.mark.usefixtures('committed')
@pytest.mark.parametrize('fetched', [False, True], ids=['main not fetched', 'main fetched'])
@pytest.mark.parametrize('command', list(COMMANDS))
@pytest.mark.parametrize('stack', ['github', PROBE], ids=['estate', 'committed'])
def test_a_stack_behind_the_forge_is_refused_before_pulumi_starts(
    repository: Repository, stack: str, command: str, fetched: bool
) -> None:
    # `github` keeps its state in the estate's backend, so no checkpoint of
    # the checkout's is behind; the code a run plans against is. A stack whose
    # state is committed has both behind.
    assert stack_environment.home('github') is conventions.StateHome.BACKEND
    repository.advance_the_forge()
    if fetched:
        repository.fetch()
    fake = FakePulumi()
    run = _open(stack, repository.checkout, pulumi=fake, base=AMBIENT)

    with pytest.raises(manual_run.CheckRefused):
        _ = COMMANDS[command](run)

    assert fake.envs == [], 'pulumi started before the working copy was checked'


#: A `pulumi` that records the environment it was started with, and what the
#: directory its Helm homes are under holds, in the file `STAND_IN_RECORD`
#: names, and answers that its backend holds `github`.
PULUMI_RECORDING_ITS_ENVIRONMENT = f"""\
#!{sys.executable}
import json, os
from pathlib import Path
home = os.environ.get('HELM_CONFIG_HOME')
homes = None if home is None else Path(home).parent
held = sorted(os.listdir(homes)) if homes is not None and homes.is_dir() else None
Path(os.environ['STAND_IN_RECORD']).write_text(
    json.dumps({{'env': dict(os.environ), 'homes': None if homes is None else str(homes), 'held': held}})
)
print(json.dumps([{{'name': 'github'}}]))
"""

#: A passed-through command of `github`'s, run by the production `Cli` in a
#: process of its own under Helm homes as the command line makes them, the
#: secret store empty as the fixture `secret_store` leaves it.
PASSED_THROUGH_IN_A_PROCESS = """\
import json, sys
from pathlib import Path
sys.path.insert(0, {tests!r})
from memory_keyring import MemoryKeyring, installed
from kluster.scripts import manual_run
from kluster.scripts.operator_stack import driver
with installed(MemoryKeyring()), manual_run.helm_homes(prefix='case-') as helm:
    run = driver.Run.open('github', Path({checkout!r}), helm_homes=helm, base=json.loads({base!r}))
    code = run.passthrough(['about'])
sys.exit(code)
"""

#: A caller's Helm configuration: homes of its own, a variable that names
#: `repositories.yaml` outright, and the Kubernetes provider's override of
#: the repository cache.
CALLERS_HELM = {
    'HELM_CONFIG_HOME': '/caller/helm-config',
    'HELM_REPOSITORY_CONFIG': '/caller/repositories.yaml',
    'PULUMI_K8S_HELM_REPOSITORY_CACHE': '/caller/provider-cache',
}


def test_a_pulumi_the_driver_starts_is_handed_ci_helms_environment(repository: Repository, tmp_path: Path) -> None:
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    stand_in = bin_dir / 'pulumi'
    _ = stand_in.write_text(PULUMI_RECORDING_ITS_ENVIRONMENT)
    stand_in.chmod(0o755)
    record = tmp_path / 'record.json'
    base = os.environ | CALLERS_HELM | {'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'STAND_IN_RECORD': str(record)}
    script = PASSED_THROUGH_IN_A_PROCESS.format(
        tests=str(Path(__file__).parent), checkout=str(repository.checkout), base=json.dumps(base)
    )

    _ = process_sessions.run([sys.executable, '-c', script], env=base, text=True, check=True, timeout=120)

    recorded = json.loads(record.read_text())
    assert recorded['homes'] is not None, 'pulumi was handed no Helm home'
    handed, homes = recorded['env'], Path(recorded['homes'])
    assert handed == manual_run.ci_helm(handed, homes)
    assert {name: value for name, value in handed.items() if value in CALLERS_HELM.values()} == {}
    assert recorded['held'] == [], 'the Helm homes were under a directory something had written to'
    assert not homes.exists(), 'the run left its Helm directory behind'


@pytest.fixture(scope='module')
def pinned_jj() -> None:
    """The pinned `jj`, refused when missing rather than skipped."""
    pinned_tools.require('jj')


needs_jj = pytest.mark.usefixtures('pinned_jj')


@needs_jj
def test_in_a_jj_checkout_the_working_copy_is_jjs(repository: Repository, committed: str) -> None:
    # `@` in a colocated checkout is a commit git's HEAD is the parent of; the
    # forge's main is checked against it, as it is where a run's checkpoint
    # sits.
    jj_env = os.environ | {'JJ_CONFIG': os.devnull, 'JJ_USER': 'probe', 'JJ_EMAIL': 'probe@example.invalid'}
    _ = process_sessions.run(
        ['jj', 'git', 'init', '--colocate'], cwd=repository.checkout, env=jj_env, check=True, timeout=60
    )
    at = process_sessions.run(
        ['jj', 'log', '--no-graph', '-r', '@', '-T', 'commit_id'],
        cwd=repository.checkout,
        env=jj_env,
        text=True,
        check=True,
        timeout=60,
    ).stdout

    assert manual_run.working_copy(repository.checkout) == at
    assert _open(committed, repository.checkout, pulumi=FakePulumi(), base=AMBIENT).plan() == 0

    # Fetched as an operator fetches in a jj checkout, which moves the main
    # bookmark the remedy rebases onto.
    repository.advance_the_forge()
    _ = process_sessions.run(['jj', 'git', 'fetch'], cwd=repository.checkout, env=jj_env, check=True, timeout=60)
    with pytest.raises(manual_run.CheckRefused) as refused:
        _ = _open(committed, repository.checkout, pulumi=FakePulumi(), base=AMBIENT).plan()

    # The commands the refusal names are ones this checkout's jj runs as
    # written, and once they have run the working copy is one a run starts from.
    named = _named_commands(refused.value)
    assert named, str(refused.value)
    for command in named:
        _ = process_sessions.run(command, cwd=repository.checkout, env=jj_env, check=True, timeout=60)
    assert _open(committed, repository.checkout, pulumi=FakePulumi(), base=AMBIENT).plan() == 0


def _jj(*args: str, cwd: Path) -> str:
    # Through a POSIX session of its own: `jj git fetch` runs `git fetch`,
    # which starts processes of its own.
    return process_sessions.run(['jj', *args], cwd=cwd, text=True, check=True, timeout=60).stdout


@needs_jj
def test_a_primary_working_copy_another_workspace_rewrote_is_refused(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The primary's `@` holds its own run's checkpoint when a landed one is
    # fetched and `@` is rebased onto it from a second workspace. The files on
    # disk are still the primary's older checkpoint; `@` is now on `main`.
    # Read past the staleness, the ancestry passes and the run starts from the
    # older file; refused, it cannot.
    monkeypatch.setenv('JJ_CONFIG', os.devnull)
    monkeypatch.setenv('JJ_USER', 'probe')
    monkeypatch.setenv('JJ_EMAIL', 'probe@example.invalid')
    primary = repository.checkout
    _ = _jj('git', 'init', '--colocate', cwd=primary)
    ours = _checkpoint(primary, [])
    _ = ours.write_text('{"c":1}')
    _ = _jj('describe', '-m', 'our run', cwd=primary)
    theirs = repository.other / ours.relative_to(primary)
    theirs.parent.mkdir(parents=True)
    _ = theirs.write_text('{"c":2}')
    _ = _git('add', str(theirs.relative_to(repository.other)), cwd=repository.other)
    _ = _git('commit', '-q', '-m', 'a landed run', cwd=repository.other)
    _ = _git('push', '-q', 'origin', 'main', cwd=repository.other)
    _ = _jj('git', 'fetch', cwd=primary)
    second = primary.parent / 'second'
    _ = _jj('workspace', 'add', str(second), cwd=primary)
    _ = _jj('rebase', '-b', 'default@', '-d', 'main@origin', cwd=second)

    with pytest.raises(manual_run.CheckRefused):
        checkpoint.require_current(primary, ours)


# --------------------------------------------------------------------------
# What a committed checkpoint may publish.
# --------------------------------------------------------------------------

TOKEN = 'a-token-the-program-marks-secret'
KEY = 'MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7\nVJTUt9Us8cKjMzEfYyjiWA4R4/M2bS1GB4t7NXp98C3SC6dV\n'


def _write_run(checkout: Path, fake: FakePulumi, resources: list[dict[str, Any]]) -> Callable[[list[str]], None]:
    """What a writing command leaves behind: the checkpoint rewritten to hold `resources`."""

    def effect(_args: list[str]) -> None:
        _ = _checkpoint(checkout, resources)

    return effect


@pytest.mark.parametrize(
    ('resource', 'config', 'property_'),
    [
        # A secret value, from the configuration, in an output of another name.
        (
            {'urn': 'urn:box', 'inputs': {}, 'outputs': {'echo': TOKEN}},
            {'probe:token': {'value': TOKEN, 'secret': True}},
            'urn:box outputs.echo',
        ),
        # One line of a multi-line secret, re-wrapped inside another string.
        (
            {'urn': 'urn:box', 'inputs': {}, 'outputs': {'userData': 'key: |\n  ' + KEY.splitlines()[1] + '\n'}},
            {'probe:key': {'value': KEY, 'secret': True}},
            'urn:box outputs.userData',
        ),
    ],
)
def test_a_secret_value_in_the_clear_fails_the_run_naming_the_property(
    repository: Repository,
    committed: str,
    caplog: pytest.LogCaptureFixture,
    resource: dict[str, Any],
    config: dict[str, Any],
    property_: str,
) -> None:
    fake = FakePulumi(exports=[_export([resource])], config=config)
    fake.effect = _write_run(repository.checkout, fake, [resource])
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['state', 'unprotect', 'urn:box', '--yes']) == driver.FAILED

    path = stack_environment.checkpoint(repository.checkout, committed)
    assert path is not None
    record = checkpoint.record(repository.checkout, committed).read_text()
    assert property_ in record
    assert property_ in caplog.text
    # The value itself is named nowhere a finding goes.
    assert TOKEN not in record + caplog.text
    assert KEY.splitlines()[1] not in record + caplog.text


def _found(caplog: pytest.LogCaptureFixture, committed: str, checkout: Path) -> list[str]:
    """The findings a run left in its record file, one a line, each of which it also logged."""
    found = checkpoint.record(checkout, committed).read_text().splitlines()
    assert all(finding in caplog.messages for finding in found), caplog.messages
    return found


def test_a_secret_value_from_the_state_is_searched_for_too(
    repository: Repository, committed: str, caplog: pytest.LogCaptureFixture
) -> None:
    resource = {
        'urn': 'urn:key',
        'inputs': {},
        'outputs': {'secret': _ciphertext(TOKEN), 'copy': TOKEN},
    }
    exported = {**resource, 'outputs': {'secret': _plaintext(TOKEN), 'copy': TOKEN}}
    fake = FakePulumi(exports=[_export([exported])])
    fake.effect = _write_run(repository.checkout, fake, [resource])
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['refresh', '--yes']) == driver.FAILED
    path = stack_environment.checkpoint(repository.checkout, committed)
    assert path is not None
    assert str(
        checkpoint.Finding('urn:key outputs.copy', checkpoint.Kind.CLEARTEXT, sources=('urn:key outputs.secret',))
    ) in (_found(caplog, committed, repository.checkout))


@pytest.mark.parametrize(
    ('resource', 'found'),
    [
        (
            {'urn': 'urn:key', 'additionalSecretOutputs': ['secret'], 'inputs': {}, 'outputs': {'secret': 'k'}},
            checkpoint.Finding('urn:key outputs.secret', checkpoint.Kind.DECLARED_OUTPUT),
        ),
        (
            {'urn': 'urn:box', 'inputs': {'metadata': _ciphertext('m')}, 'outputs': {'metadata': 'm'}},
            checkpoint.Finding('urn:box outputs.metadata', checkpoint.Kind.CARRIED, input_to_mark='metadata'),
        ),
    ],
)
def test_a_declared_secret_property_in_the_clear_fails_the_run_naming_it(
    repository: Repository,
    committed: str,
    caplog: pytest.LogCaptureFixture,
    resource: dict[str, Any],
    found: checkpoint.Finding,
) -> None:
    fake = FakePulumi(exports=[_export([resource])])
    fake.effect = _write_run(repository.checkout, fake, [resource])
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['refresh', '--yes']) == driver.FAILED
    path = stack_environment.checkpoint(repository.checkout, committed)
    assert path is not None
    assert str(found) in _found(caplog, committed, repository.checkout)


def test_a_checkpoint_holding_its_secrets_as_ciphertext_passes(repository: Repository, committed: str) -> None:
    resource = {
        'urn': 'urn:box',
        'additionalSecretOutputs': ['secret'],
        'inputs': {'metadata': _ciphertext('m')},
        'outputs': {'metadata': _ciphertext('m'), 'secret': _ciphertext(TOKEN), 'plain': 'an identifier'},
    }
    exported = {
        **resource,
        'inputs': {'metadata': _plaintext('m')},
        'outputs': {'metadata': _plaintext('m'), 'secret': _plaintext(TOKEN), 'plain': 'an identifier'},
    }
    fake = FakePulumi(exports=[_export([exported])], config={'probe:token': {'value': TOKEN, 'secret': True}})
    fake.effect = _write_run(repository.checkout, fake, [resource])
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['refresh', '--yes']) == 0
    path = stack_environment.checkpoint(repository.checkout, committed)
    assert path is not None
    assert not checkpoint.record(repository.checkout, committed).exists()


def test_a_write_over_an_unchanged_deployment_keeps_the_files_bytes(repository: Repository, committed: str) -> None:
    resource = {'urn': 'urn:box', 'inputs': {}, 'outputs': {'plain': 'an identifier'}}
    path = _checkpoint(repository.checkout, [resource])
    before = path.read_bytes()
    # The engine's rewrite: a new timestamp, the same deployment.
    fake = FakePulumi(exports=[_export([resource], time='t0'), _export([resource], time='t1')])

    def rewrite(_args: list[str]) -> None:
        _ = path.write_text(
            json.dumps(
                {
                    'version': 3,
                    'checkpoint': {'stack': PROBE, 'latest': {'manifest': {'time': 't1'}, 'resources': [resource]}},
                }
            )
        )

    fake.effect = rewrite
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['state', 'unprotect', 'urn:box', '--yes']) == 0
    assert path.read_bytes() == before


def test_a_write_that_lists_dependencies_in_another_order_keeps_the_files_bytes(
    repository: Repository, committed: str
) -> None:
    """The engine lists `dependencies` and each list of `propertyDependencies` in a fresh order on every `up`."""

    def gathered(dependencies: list[str], value: list[str]) -> dict[str, Any]:
        return {
            'urn': 'urn:gathered',
            'inputs': {},
            'outputs': {},
            'dependencies': dependencies,
            'propertyDependencies': {'value': value},
        }

    as_it_was = gathered(['urn:a', 'urn:b', 'urn:c', 'urn:d'], ['urn:c', 'urn:d'])
    reordered = gathered(['urn:c', 'urn:a', 'urn:d', 'urn:b'], ['urn:d', 'urn:c'])
    one_fewer = gathered(['urn:c', 'urn:a', 'urn:d'], ['urn:d', 'urn:c'])
    path = _checkpoint(repository.checkout, [as_it_was])
    before = path.read_bytes()
    # Each `up` is exported before and after it, and writes its own state.
    fake = FakePulumi(
        exports=[
            _export([as_it_was]),
            _export([reordered], time='t1'),
            _export([as_it_was]),
            _export([one_fewer], time='t2'),
        ]
    )
    writes = [('t1', reordered), ('t2', one_fewer)]

    def rewrite(_args: list[str]) -> None:
        time, written = writes.pop(0)
        _ = _checkpoint(repository.checkout, [written], time=time)

    fake.effect = rewrite
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['up', '--yes', '--skip-preview']) == 0
    assert path.read_bytes() == before
    # A dependency gone is a change, and the file keeps what the engine wrote.
    assert run.passthrough(['up', '--yes', '--skip-preview']) == 0
    assert checkpoint.resources(json.loads(path.read_text())) == [one_fewer]


def test_a_secret_that_lost_its_marking_in_the_run_fails_it(
    repository: Repository, committed: str, caplog: pytest.LogCaptureFixture
) -> None:
    # A generated secret with no input of the same name: once the command
    # drops its only marking, only the state before the command says it was
    # secret.
    before = {'urn': 'urn:dumpkey', 'inputs': {}, 'outputs': {'key': _plaintext(TOKEN)}}
    after = {'urn': 'urn:dumpkey', 'inputs': {}, 'outputs': {'key': TOKEN}}
    _ = _checkpoint(repository.checkout, [{**before, 'outputs': {'key': _ciphertext(TOKEN)}}])
    fake = FakePulumi(exports=[_export([before]), _export([after])])
    fake.effect = _write_run(repository.checkout, fake, [after])
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['up', '--yes', '--skip-preview']) == driver.FAILED
    # The place holds its own value, which only the state before the command
    # marked secret.
    (finding,) = _found(caplog, committed, repository.checkout)
    assert finding.startswith('urn:dumpkey outputs.key: '), finding


@pytest.mark.parametrize('stray', ['probe.json.gz', 'probe.json.zst', 'probe.json.1790591454000000000'])
def test_a_file_for_the_stack_beside_its_checkpoint_fails_the_run_naming_it(
    repository: Repository, committed: str, caplog: pytest.LogCaptureFixture, stray: str
) -> None:
    resource = {'urn': 'urn:box', 'inputs': {}, 'outputs': {'plain': 'an identifier'}}
    fake = FakePulumi(exports=[_export([resource])])

    def effect(_args: list[str]) -> None:
        path = _checkpoint(repository.checkout, [resource])
        _ = (path.parent / stray).write_text('a copy of the state the checks never read')

    fake.effect = effect
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.passthrough(['up', '--yes', '--skip-preview']) == driver.FAILED
    written = stack_environment.checkpoint(repository.checkout, committed)
    assert written is not None
    beside = str((written.parent / stray).relative_to(repository.checkout))
    assert str(checkpoint.Finding(beside, checkpoint.Kind.STRAY)) in _found(caplog, committed, repository.checkout)


def test_a_run_stopped_before_its_checks_leaves_the_record_and_the_next_up_checks_again(
    repository: Repository, committed: str
) -> None:
    resource = {'urn': 'urn:box', 'inputs': {}, 'outputs': {'plain': 'an identifier'}}
    _ = _checkpoint(repository.checkout, [resource])
    # The export before the write answers and the one after it does not.
    fake = FakePulumi(exports=[_export([resource])], failing_export=2)
    fake.effect = _write_run(repository.checkout, fake, [resource])
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)

    with pytest.raises(pulumi_cli.PulumiRefused):
        _ = run.passthrough(['refresh', '--yes'])

    record = checkpoint.record(repository.checkout, committed)
    assert ' '.join(['refresh', '--yes']) in record.read_text().splitlines()[0]
    fake.failing_export = None
    assert run.up(yes=True) == 0
    assert [_stack_of(up) for up in fake.ups()] == [committed]
    assert not record.exists()


def test_each_export_around_a_write_is_announced_before_it_starts(
    repository: Repository, committed: str, caplog: pytest.LogCaptureFixture
) -> None:
    # Each reads the backend under a network timeout, so a slow one is a
    # silence the line before it explains.
    caplog.set_level(logging.INFO)
    resource = {'urn': 'urn:box', 'inputs': {}, 'outputs': {'plain': 'an identifier'}}
    _ = _checkpoint(repository.checkout, [resource])
    fake = FakePulumi(exports=[_export([resource])])
    answer = fake.capture
    # At each export: how many lines had been logged, and the last of them.
    announced: list[tuple[int, str]] = []

    def announcing(args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> str:
        if list(args[:2]) == ['stack', 'export']:
            announced.append((len(caplog.records), caplog.messages[-1]))
        return answer(args, cwd=cwd, env=env)

    fake.capture = announcing
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT)
    before = len(caplog.records)

    assert run.passthrough(['state', 'unprotect', 'urn:box', '--yes']) == 0
    # A line of its own ahead of each export, logged since the one before it,
    # and naming the stack whose state the export reads.
    counts = [before, *(count for count, _ in announced)]
    assert len(announced) == 2
    assert all(earlier < later for earlier, later in itertools.pairwise(counts)), counts
    assert all(committed in line for _, line in announced), announced


def test_one_place_holding_a_secret_is_one_finding_naming_every_source() -> None:
    document = {'checkpoint': {'latest': {'resources': [{'urn': 'urn:box', 'outputs': {'echo': TOKEN}}]}}}

    secrets = {'config probe:token': TOKEN, 'urn:key outputs.secret': TOKEN}

    findings = checkpoint.cleartext(document, secrets)

    assert findings == [checkpoint.Finding('urn:box outputs.echo', checkpoint.Kind.CLEARTEXT, sources=tuple(secrets))]


def test_a_failed_git_is_quoted_whole(tmp_path: Path) -> None:
    # Outside a repository `git ls-remote` explains itself over several lines,
    # and the one that says what failed is the first.
    with pytest.raises(manual_run.CheckRefused, match=r'fatal: .*\n'):
        checkpoint.require_current(tmp_path, None)


# --------------------------------------------------------------------------
# The checks as functions.
# --------------------------------------------------------------------------


#: What `pulumi` from 3.280.0 on records in `metadata` of an edit by hand.
MANUAL_EDIT = {'manual_edit': {'command': 'pulumi state repair', 'flags': ['--stack', '--yes']}}


def test_an_export_that_moved_only_its_timestamp_metadata_and_resource_order_is_the_same_deployment() -> None:
    first = {'urn': 'urn:a', 'outputs': {'s': _plaintext('x')}}
    second: dict[str, Any] = {'urn': 'urn:b', 'outputs': {}}

    assert checkpoint.same_deployment(
        _export([first, second], time='t0'), _export([second, first], time='t1', metadata=MANUAL_EDIT)
    )
    # A property that became secret is a change, although its value is not.
    assert not checkpoint.same_deployment(
        _export([{'urn': 'urn:a', 'outputs': {'s': 'x'}}]),
        _export([{'urn': 'urn:a', 'outputs': {'s': _plaintext('x')}}]),
    )


def test_a_repair_that_only_sorts_the_resources_is_another_deployment() -> None:
    needed: dict[str, Any] = {'urn': 'urn:a'}
    needing = {'urn': 'urn:b', 'dependencies': ['urn:a']}
    # `pulumi state repair` leaves the record of what was broken, which the next `up` clears.
    broken = {'integrity_error': {'command': 'pulumi up', 'error': 'urn:a comes after it'}}

    assert not checkpoint.same_deployment(
        _export([needing, needed], metadata=broken), _export([needed, needing], metadata=broken | MANUAL_EDIT)
    )


def test_a_pending_operation_whose_dependencies_moved_only_their_order_is_the_same_deployment() -> None:
    def pending(dependencies: list[str]) -> dict[str, Any]:
        resource = {'urn': 'urn:b', 'dependencies': dependencies, 'propertyDependencies': {'value': dependencies}}
        export = _export([])
        export['deployment']['pending_operations'] = [{'type': 'creating', 'resource': resource}]
        return export

    assert checkpoint.same_deployment(pending(['urn:a', 'urn:c']), pending(['urn:c', 'urn:a']))
    assert not checkpoint.same_deployment(pending(['urn:a', 'urn:c']), pending(['urn:a']))


def test_a_resource_whose_inputs_depend_on_nothing_is_the_same_deployment_without_the_field() -> None:
    listed: dict[str, Any] = {'urn': 'urn:a', 'propertyDependencies': {'value': [], 'token': []}}

    assert checkpoint.same_deployment(_export([listed]), _export([{'urn': 'urn:a'}]))


def test_a_landing_names_the_resource_whose_output_moved_and_none_that_is_only_declared_elsewhere() -> None:
    def recorded(line: int, address: str) -> dict[str, Any]:
        position = f'project:///program.py#{line}'
        declared = {'sourcePosition': position, 'stackTrace': [{'sourcePosition': position}]}
        box = {'urn': 'urn:box', 'outputs': {'address': address}, **declared}
        return {'checkpoint': {'latest': {'resources': [box, {'urn': 'urn:key', **declared}]}}}

    before = recorded(1, 'as it was')

    assert landing.difference(before, recorded(9, 'as it was')).changed == ()
    assert [moved.urn for moved in landing.difference(before, recorded(9, 'moved')).changed] == ['urn:box']


def test_a_landing_names_a_resource_made_again_under_the_id_it_had() -> None:
    def recorded(created: str) -> dict[str, Any]:
        check = {'urn': 'urn:ready', 'id': 'address:5432', 'created': created, 'modified': created}
        return {'checkpoint': {'latest': {'resources': [check]}}}

    assert [moved.urn for moved in landing.difference(recorded('t0'), recorded('t1')).changed] == ['urn:ready']


def test_a_value_too_short_to_identify_and_pem_armor_are_not_searched_for() -> None:
    found = checkpoint.needles(
        {'config k': '-----BEGIN KEY-----\nshort\n' + 'x' * 40 + '\n-----END KEY-----\n', 'config t': 'true'}
    )

    assert {needle for needle, _ in found} == {
        '-----BEGIN KEY-----\nshort\n' + 'x' * 40 + '\n-----END KEY-----\n',
        'x' * 40,
    }


# --------------------------------------------------------------------------
# The real engine, over a scratch `file://` backend.
# --------------------------------------------------------------------------

needs_pulumi = pytest.mark.skipif(shutil.which('pulumi') is None, reason='the pinned pulumi CLI is not on PATH')

#: The bounds a case that runs the real engine runs under, set from measured
#: durations rather than from the suite's per-case bound (testing.md §8). On
#: four cores the slowest whole case here, a change no step carries -- its
#: stack's set-up and every command, `plan`, `up` and `plan` with two previews
#: each -- took 19 s idle, 31 s with twice as many busy processes as cores,
#: and 37 s with four times as many. One command is bounded at that worst case
#: three times over, rounded up to whole minutes, and the case at twice the
#: command, so a stalled command fails by its own `TimeoutExpired`, naming
#: it, before the case's bound fires; both are stop-losses, and nothing
#: asserts on elapsed time.
ENGINE_COMMAND_TIMEOUT = 120
ENGINE_CASE_TIMEOUT = 240
engine_bound = pytest.mark.timeout(ENGINE_CASE_TIMEOUT)

#: A program with one real resource and no credential: a dynamic resource
#: whose `gen` input replaces nothing and updates in place, and the stack's
#: own outputs, one of them secret so that every write re-encrypts something.
#: Its `update` or its `read`, as the run's environment says, can be held.
#: What it declares is read from `settings.json` beside it, so a case changes
#: the program's answer without changing the program.
PROGRAM = """\
import json
import os
import pathlib

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, ReadResult, Resource, ResourceProvider, UpdateResult


def held(op):
    # The operation `PROBE_HOLD_OP` names waits for the case to open the FIFO
    # `PROBE_HOLD` names: a step held as long as the case needs, as an event.
    if os.environ.get('PROBE_HOLD_OP') == op:
        open(os.environ['PROBE_HOLD']).read()


class Box(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='box', outs=dict(props))

    def diff(self, _id, olds, news):
        return DiffResult(changes=olds.get('gen') != news.get('gen'))

    def update(self, _id, _olds, news):
        held('update')
        return UpdateResult(outs=dict(news))

    def read(self, id_, props):
        held('read')
        return ReadResult(id_=id_, outs=props)


class BoxResource(Resource):
    def __init__(self, name, gen, opts):
        super().__init__(Box(), name, {'gen': gen}, opts)


settings = json.loads(pathlib.Path('settings.json').read_text())
BoxResource('box', settings['gen'], pulumi.ResourceOptions(protect=settings['protect']))
pulumi.export('plain', settings['plain'])
pulumi.export('token', pulumi.Output.secret(settings['secret']))
"""

#: The project around it: a Python program run under the `uv` toolchain in a
#: virtual environment of the case's own, whose `.pth` file reaches the test
#: run's own packages, so nothing is installed and nothing is fetched.
PROJECT = """\
name: probe
runtime:
  name: python
  options:
    toolchain: uv
    virtualenv: {venv}
"""
PYPROJECT = """\
[project]
name = "probe"
version = "0"
requires-python = ">={major}.{minor}"
dependencies = []

[tool.uv]
package = false
"""


@dataclass
class Scratch:
    run: driver.Run
    checkout: Path
    base: dict[str, str]

    @property
    def path(self) -> Path:
        path = stack_environment.checkpoint(self.checkout, PROBE)
        assert path is not None
        return path

    def history(self) -> int:
        """How many records of an update the backend holds: the engine adds a pair for each one it runs."""
        return len(list((self.checkout / stack_environment.CHECKPOINTS / '.pulumi' / 'history').rglob('*.json')))

    def settings(
        self,
        *,
        gen: str = 'g1',
        plain: str = 'hello',
        secret: str = 'a-secret-the-probe-outputs',
        protect: bool = False,
    ) -> None:
        _ = (self.checkout / 'settings.json').write_text(
            json.dumps({'gen': gen, 'plain': plain, 'secret': secret, 'protect': protect})
        )

    def files(self) -> set[str]:
        return {path.name for path in self.path.parent.iterdir()}


class Bounded:
    """The driver's `Pulumi` for a case: the pinned CLI, each command in a POSIX session of its own.

    The production `Cli` waits on an operator's run with no bound, which is
    right at a terminal and wrong in a case: a stalled command would hang the
    case past its bound. Here every command goes through
    `process_sessions.run` at `ENGINE_COMMAND_TIMEOUT`, so a stall fails as a
    `TimeoutExpired` naming it, and nothing the command started -- the
    language host, a dynamic provider -- outlives the call. What the driver
    reads it reads the same way: `events` hands back standard output,
    `capture` refuses a failure naming the command and its standard error,
    and `stream`'s output is the case's. What each run is said to be doing
    is taken and left unused: the production `Cli` is what narrates.
    """

    def _run(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> sp.CompletedProcess[str]:
        return process_sessions.run(['pulumi', *args], cwd=cwd, env=env, text=True, timeout=ENGINE_COMMAND_TIMEOUT)

    def stream(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None) -> int:
        ran = self._run(args, cwd=cwd, env=env)
        _ = sys.stdout.write(ran.stdout)
        _ = sys.stderr.write(ran.stderr)
        return ran.returncode

    def events(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None
    ) -> tuple[int, str]:
        ran = self._run(args, cwd=cwd, env=env)
        _ = sys.stderr.write(ran.stderr)
        return ran.returncode, ran.stdout

    def capture(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> str:
        ran = self._run([*args, '--non-interactive'], cwd=cwd, env=env)
        if ran.returncode != 0:
            raise pulumi_cli.PulumiRefused(
                f'`pulumi {" ".join(args[:2])}` failed: {ran.stderr.strip() or ran.returncode}'
            )
        return ran.stdout


def _initialized(repository: Repository, stack: str, tmp_path: Path, program: str) -> Scratch:
    """`program` as `probe`'s, with its stack initialized and nothing applied."""
    if shutil.which('pulumi') is None or shutil.which('uv') is None:
        pytest.skip('the pinned pulumi CLI or uv is not on PATH')
    venv = tmp_path / 'venv'
    # `uv` keeps what it learns of an interpreter in its cache, which is the
    # case's own here, as it is for the language host's `uv` below.
    uv_env = os.environ | {'UV_CACHE_DIR': str(tmp_path / 'uv-cache')}
    _ = process_sessions.run(
        ['uv', 'venv', '-q', '--python', sys.executable, str(venv)], env=uv_env, timeout=60, check=True
    )
    (site_packages,) = venv.glob('lib/python*/site-packages')
    _ = (site_packages / 'test_run.pth').write_text('\n'.join(site.getsitepackages()) + '\n')
    checkout = repository.checkout
    _ = (checkout / '__main__.py').write_text(program)
    _ = (checkout / 'Pulumi.yaml').write_text(PROJECT.format(venv=venv))
    _ = (checkout / 'pyproject.toml').write_text(
        PYPROJECT.format(major=sys.version_info.major, minor=sys.version_info.minor)
    )
    _ = process_sessions.run(['uv', 'lock', '-q', '--offline'], cwd=checkout, env=uv_env, timeout=60, check=True)
    # The CLI's home and its temporary directory are the case's
    # (`scratch_projects.cli_directories`), so what a run leaves goes with it.
    base = (
        scrubbed(os.environ)
        | _vcs_isolation(tmp_path)
        | cli_directories(tmp_path)
        | {
            'PULUMI_SKIP_UPDATE_CHECK': 'true',
            'UV_OFFLINE': '1',
            'UV_CACHE_DIR': uv_env['UV_CACHE_DIR'],
        }
    )
    # Each run's landing merges before the next run, so each case's runs
    # follow one another as runs a day apart do.
    run = _open(stack, checkout, base=base, pulumi=Bounded(), vcs=FakeVcs(checkout, merges=True))
    made = Scratch(run=run, checkout=checkout, base=base)
    assert made.run.passthrough(['stack', 'init']) == 0
    return made


@pytest.fixture
def scratch(repository: Repository, committed: str, tmp_path: Path) -> Iterator[Scratch]:
    made = _initialized(repository, committed, tmp_path, PROGRAM)
    made.settings()
    assert made.run.passthrough(['up', '--yes', '--skip-preview']) == 0
    yield made


@needs_pulumi
@engine_bound
def test_the_real_preview_is_read_for_what_it_plans(scratch: Scratch) -> None:
    assert scratch.run.plan() == driver.NOTHING_PLANNED

    # A resource that changes is a step the summary counts.
    scratch.settings(gen='g2')
    assert scratch.run.plan() == driver.PLANNED

    # A plain stack output that changes is no step, and still planned.
    scratch.settings(plain='changed')
    assert scratch.run.plan() == driver.PLANNED


@needs_pulumi
@engine_bound
def test_a_real_preview_that_fails_says_why_before_it_is_refused(
    scratch: Scratch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The refresh's read of the box opens a file that is not there, so its
    # provider refuses it: an error the engine reports as an event of its own,
    # with the resource beside it.
    missing = scratch.checkout.parent / 'missing'
    scratch.base.update({'PROBE_HOLD_OP': 'read', 'PROBE_HOLD': str(missing)})
    _ = capsys.readouterr()

    with pytest.raises(Refused):
        _ = scratch.run.plan()

    shown = capsys.readouterr().out
    (named,) = [line for line in shown.splitlines() if line.startswith('urn:') and '::box: error: ' in line]
    assert 'Traceback' in named, shown
    # Once, and as text: the provider's message, and none of the events.
    assert shown.count(f"FileNotFoundError: [Errno 2] No such file or directory: '{missing}'") == 1, shown
    assert 'diagnosticEvent' not in shown, shown


@needs_pulumi
@engine_bound
def test_a_real_change_to_a_resources_protect_alone_is_planned_and_applied(scratch: Scratch) -> None:
    # The engine counts the step `same`; the state it writes carries the
    # option all the same, and `protect` refuses a replacement only once the
    # state holds it.
    scratch.settings(protect=True)

    assert scratch.run.plan() == driver.PLANNED
    assert scratch.run.up(yes=True) == 0

    (box,) = [
        r
        for r in json.loads(scratch.path.read_text())['checkpoint']['latest']['resources']
        if r['urn'].endswith('::box')
    ]
    assert box.get('protect') is True
    assert scratch.run.plan() == driver.NOTHING_PLANNED


#: The secrets `UNSTEPPED` registers: an input, a stack output, and the
#: output its component registers under the change
#: `component output made secret`.
SECRET_INPUT = 'an-input-nobody-may-read'
SECRET_OUTPUT = 'an-output-nobody-may-read'
SECRET_COMPONENT_OUTPUT = 'a-component-output-nobody-may-read'

#: A program of stand-ins for the changes an `up` writes with no step: two
#: dynamic resources, `first` and `second`, a component, `holder`, that
#: registers an output, a stack output, and a resource, `gathered`, that
#: depends on several `part`s, some through `depends_on` and some through its
#: input, whose state therefore lists several members in each of its
#: dependency fields. The change a case makes is `settings.json`'s `change`.
UNSTEPPED = f"""\
import json
import pathlib

import pulumi
from pulumi.dynamic import CreateResult, ReadResult, Resource, ResourceProvider

CHANGE = json.loads(pathlib.Path('settings.json').read_text())['change']


class Provider(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='stand-in', outs=dict(props))

    def read(self, id_, props):
        return ReadResult(id_=id_, outs=props)


class Stand(Resource):
    def __init__(self, name, props, opts=None):
        super().__init__(Provider(), name, props, opts)


class Holder(pulumi.ComponentResource):
    def __init__(self, name):
        super().__init__('probe:index:Holder', name)
        held = {{
            'component output': 'changed',
            'component output made secret': pulumi.Output.secret({SECRET_COMPONENT_OUTPUT!r}),
        }}.get(CHANGE, 'as it was')
        self.register_outputs({{'held': held}})


holder = Holder('holder')

first = Stand('first', {{'value': 'as it was', 'token': pulumi.Output.secret({SECRET_INPUT!r})}})

second_options = pulumi.ResourceOptions(depends_on=[first]) if CHANGE == 'depends on' else None
Stand('second', {{'value': 'as it was'}}, second_options)

parts = [Stand(f'part-{{number}}', {{'value': str(number)}}) for number in range(8)]
Stand(
    'gathered',
    {{'value': pulumi.Output.all(*(part.urn for part in parts[4:])).apply(' '.join)}},
    pulumi.ResourceOptions(depends_on=parts[:4]),
)

pulumi.export('token', pulumi.Output.secret({SECRET_OUTPUT!r}))
"""


def _change(scratch: Scratch, change: str) -> None:
    _ = (scratch.checkout / 'settings.json').write_text(json.dumps({'change': change}))


@pytest.fixture
def unstepped(repository: Repository, committed: str, tmp_path: Path) -> Scratch:
    """`UNSTEPPED` as `probe`'s program, after its first `up` of the unchanged program."""
    made = _initialized(repository, committed, tmp_path, UNSTEPPED)
    _change(made, '')
    assert made.run.passthrough(['up', '--yes', '--skip-preview']) == 0
    return made


#: A change of `UNSTEPPED` that an `up` writes and the refreshed preview
#: plans no step for, from each surface of the preview without a refresh, as
#: the resource it moves and the field that moves: a state field, which the
#: JSON document carries, and a component's output, which only the event log
#: does. A change to `protect` alone and to a stack output, the fields a step
#: event and the stack's outputs carry, are cases of their own above. Every
#: kind of such change is `tests/test_stack_plan_engine.py`'s, through
#: the reading the driver shares (`kluster.lib.state_only`); what each case
#: here holds is the driver's own: its plan, its listing, and the `up` that
#: settles it.
STATE_ONLY = {
    'depends on': ('second', 'dependencies'),
    'component output': ('holder', 'outputs.held'),
}


@needs_pulumi
@engine_bound
@pytest.mark.parametrize(('change', 'moved'), list(STATE_ONLY.items()), ids=list(STATE_ONLY))
def test_a_real_change_no_step_carries_is_planned_shown_and_applied(
    unstepped: Scratch, capsys: pytest.CaptureFixture[str], change: str, moved: tuple[str, str]
) -> None:
    _change(unstepped, change)
    _ = capsys.readouterr()

    assert unstepped.run.plan() == driver.PLANNED

    name, moves = moved
    shown = capsys.readouterr().out.splitlines()
    (at,) = [number for number, line in enumerate(shown) if line.startswith('  urn:') and line.endswith(f'::{name}')]
    under = itertools.takewhile(lambda line: line.startswith('      '), shown[at + 1 :])
    assert any(line.strip().startswith(moves) for line in under), shown

    assert unstepped.run.up(yes=True) == 0
    # The field settles: an `up` under the driver's refresh writes it, and the
    # next run does not ask again.
    assert unstepped.run.plan() == driver.NOTHING_PLANNED


@needs_pulumi
@engine_bound
def test_an_unchanged_real_program_plans_nothing_whatever_order_its_dependencies_come_in(unstepped: Scratch) -> None:
    """`gathered`'s dependencies come in a fresh order on every registration, and are the same members."""
    history = unstepped.history()

    assert unstepped.run.plan() == driver.NOTHING_PLANNED
    assert unstepped.run.up(yes=True) == driver.NOTHING_PLANNED

    assert unstepped.history() == history


@needs_pulumi
@engine_bound
def test_a_real_write_that_lists_dependencies_in_a_fresh_order_keeps_the_files_bytes(unstepped: Scratch) -> None:
    """Every `up` lists `gathered`'s dependencies, and those of its `value`, in a fresh order.

    The verdict holds whichever order an `up` writes. The case bites only on
    an order other than the file's, and one `up` can write the file's own by
    chance, so it runs two.
    """
    before, history = unstepped.path.read_bytes(), unstepped.history()

    for _ in range(2):
        assert unstepped.run.passthrough(['up', '--yes', '--skip-preview']) == 0

    # The engine did write, and what it wrote differed in no member.
    assert unstepped.history() > history
    assert unstepped.path.read_bytes() == before


@needs_pulumi
@engine_bound
def test_a_real_plan_that_rewrites_beside_a_secret_prints_no_secret(
    unstepped: Scratch, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    """A component output turned secret is a line of the plan, beside a secret input and a secret stack output."""
    _change(unstepped, 'component output made secret')
    _ = capfd.readouterr()

    with caplog.at_level(logging.INFO):
        assert unstepped.run.plan() == driver.PLANNED

    captured = capfd.readouterr()
    shown = captured.out + captured.err + caplog.text
    assert any(line.strip().startswith('outputs.held') for line in captured.out.splitlines()), shown
    for secret in (SECRET_INPUT, SECRET_OUTPUT, SECRET_COMPONENT_OUTPUT):
        assert secret not in shown


#: A program whose one resource reads a value from `reading.txt` beside it
#: whenever the provider is asked to read it, as a refresh does, and whose
#: stack exports that value: an output that moves only when the world, as a
#: refresh reads it, moves.
READS = """\
import pathlib

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, ReadResult, Resource, ResourceProvider


class Provider(ResourceProvider):
    def diff(self, _id, olds, news):
        return DiffResult(changes=olds.get('path') != news.get('path'))

    def create(self, props):
        return CreateResult(id_='reader', outs={**props, 'value': pathlib.Path(props['path']).read_text()})

    def read(self, id_, props):
        return ReadResult(id_=id_, outs={**props, 'value': pathlib.Path(props['path']).read_text()})


class Reader(Resource):
    value: pulumi.Output[str]

    def __init__(self, name, path):
        super().__init__(Provider(), name, {'path': path, 'value': None})


reader = Reader('reader', str(pathlib.Path('reading.txt').resolve()))
pulumi.export('read', reader.value)
"""


@needs_pulumi
@engine_bound
def test_a_real_stack_output_only_the_refresh_moved_is_not_planned(
    repository: Repository, committed: str, tmp_path: Path
) -> None:
    # The driver plans what the program declares and the state the backend
    # holds does not hold, or the world does not; an output that differs
    # from the stored state only because the refresh read the world is
    # written by the next `up` made for something else (framework/pulumi.md
    # §3.3).
    scratch = _initialized(repository, committed, tmp_path, READS)
    reading = scratch.checkout / 'reading.txt'
    _ = reading.write_text('as it was')
    assert scratch.run.passthrough(['up', '--yes', '--skip-preview']) == 0
    _ = reading.write_text('as the world reads it now')
    history = scratch.history()

    assert scratch.run.plan() == driver.NOTHING_PLANNED
    assert scratch.run.up(yes=True) == driver.NOTHING_PLANNED

    assert scratch.history() == history


@needs_pulumi
@engine_bound
def test_the_real_up_over_nothing_planned_writes_nothing(scratch: Scratch) -> None:
    before, history = scratch.path.read_bytes(), scratch.history()

    assert scratch.run.up(yes=True) == driver.NOTHING_PLANNED

    assert scratch.path.read_bytes() == before
    # No update ran at all, rather than one whose bytes were put back.
    assert scratch.history() == history


@needs_pulumi
@engine_bound
def test_a_real_write_over_an_unchanged_deployment_keeps_the_files_bytes(scratch: Scratch) -> None:
    before, history = scratch.path.read_bytes(), scratch.history()

    assert scratch.run.passthrough(['up', '--yes', '--skip-preview']) == 0

    # The engine did write, and what it wrote differed only in its timestamp
    # and its ciphertexts.
    assert scratch.history() > history
    assert scratch.path.read_bytes() == before


@needs_pulumi
@engine_bound
def test_a_real_up_over_nothing_planned_runs_while_a_failed_check_is_recorded_and_clears_it(scratch: Scratch) -> None:
    record = checkpoint.record(scratch.checkout, PROBE)
    _ = record.write_text('urn:box outputs.metadata: holds ciphertext as an input and is not ciphertext as an output\n')
    history = scratch.history()

    assert scratch.run.up(yes=True) == 0

    assert scratch.history() > history
    assert not record.exists()


#: The driver's `up`, run from a process of its own whose standard streams
#: the case chooses: the stack in the census as the fixture `committed` puts
#: it there, an empty secret store as the fixture `secret_store` installs,
#: the driver's log on standard error as `operator-stack` configures it, and
#: the landing through the cases' fakes.
UP_IN_A_PROCESS = """\
import json, logging, sys
from pathlib import Path
sys.path.insert(0, {tests!r})
from memory_keyring import MemoryKeyring, installed
from scratch_projects import cli_directories
from kluster import conventions
from kluster.scripts.operator_stack import driver
from test_operator_stack import ISSUE, FakeForge, FakeVcs
logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
conventions.OPERATOR_STACKS = {{**conventions.OPERATOR_STACKS, {stack!r}: conventions.StateHome.COMMITTED}}
with installed(MemoryKeyring()):
    run = driver.Run.open(
        {stack!r}, Path({checkout!r}), helm_homes=Path({checkout!r}).parent / 'helm', base=json.loads({base!r}),
        issue=ISSUE, vcs=FakeVcs(Path({checkout!r})), forge=FakeForge(),
    )
    sys.exit(run.up(yes=True))
"""

#: A cursor moved up a line or more: how `pulumi`'s interactive display
#: redraws its tree in place, and something its non-interactive display,
#: which only appends lines, never writes.
REDRAW = re.compile(rb'\x1b\[\d+A')

#: A colour: what `pulumi` writes only where its standard output is a
#: terminal, whichever display it then draws. The driver's own lines carry none.
COLOUR = re.compile(rb'\x1b\[38;5;\d+m')


def _drained(reader: int, command: process_sessions.Command) -> bytes:
    """Everything written to `reader` until its last writer is gone, or a `TimeoutExpired` naming the run.

    The bound is on the whole read, `ENGINE_COMMAND_TIMEOUT` from its start,
    not on a silence: a stalled `pulumi` is not silent, since its display
    redraws at a terminal, and under a pipe the driver says what is in
    flight every `progress.INTERVAL`. The
    `started` block the timeout is raised in then ends the run's whole
    session.
    """
    read = b''
    deadline = time.monotonic() + ENGINE_COMMAND_TIMEOUT  # noqa: TID251 -- hang guard: the bound of a read that blocks on the event
    with selectors.DefaultSelector() as selector:
        _ = selector.register(reader, selectors.EVENT_READ)
        while True:
            left = deadline - time.monotonic()  # noqa: TID251 -- hang guard: the bound of a read that blocks on the event
            if left <= 0 or not selector.select(timeout=left):
                raise sp.TimeoutExpired(command.args, ENGINE_COMMAND_TIMEOUT, output=read)
            try:
                chunk = os.read(reader, 65536)
            except OSError:  # a pty whose last writer is gone reads as EIO
                return read
            if not chunk:
                return read
            read += chunk


@needs_pulumi
@engine_bound
@pytest.mark.parametrize('terminal', [True, False], ids=['terminal', 'pipe'])
def test_a_real_up_hands_pulumi_the_drivers_own_output_and_reads_what_it_needs_from_the_events(
    scratch: Scratch, terminal: bool
) -> None:
    # Pins what the driver does today, as a tripwire against capturing the
    # apply's output: with a terminal of real dimensions `pulumi` draws its
    # interactive display, whose elapsed times tick, and under a pipe its
    # non-interactive one. Either way the plan, the apply and the checkpoint's
    # checks are read from the events and the state, never from the display.
    scratch.settings(gen='g2')
    # The kind of terminal, which with the streams below is all that decides
    # the display: `scratch.base` holds nothing else `pulumi` reads for it
    # (`scratch_projects.scrubbed`).
    env = scratch.base | {'TERM': 'xterm-256color'}
    program = UP_IN_A_PROCESS.format(
        tests=str(Path(__file__).parent), stack=PROBE, checkout=str(scratch.checkout), base=json.dumps(env)
    )
    # The driver's standard streams: a terminal of real dimensions, or a pipe.
    if terminal:
        reader, writer = pty.openpty()
        fcntl.ioctl(writer, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 120, 0, 0))
    else:
        reader, writer = os.pipe()
    try:
        with process_sessions.started(
            [sys.executable, '-c', program],
            env=env,
            stdin=writer if terminal else process_sessions.DEVNULL,
            stdout=writer,
            stderr=process_sessions.STDOUT,
        ) as command:
            # The driver holds its own copy; with this one closed, the read
            # meets its end once every writer in the run is gone.
            os.close(writer)
            writer = -1
            shown = _drained(reader, command)
            code = command.wait(timeout=ENGINE_COMMAND_TIMEOUT)
    finally:
        os.close(reader)
        if writer >= 0:
            os.close(writer)

    assert code == 0, shown.decode()
    # The driver's own log, in the format the program above gives it, reaches
    # the same stream.
    assert b'INFO: ' in shown, shown.decode()
    assert bool(COLOUR.search(shown)) is terminal, shown.decode()
    assert bool(REDRAW.search(shown)) is terminal, shown.decode()
    (box,) = [
        r
        for r in json.loads(scratch.path.read_text())['checkpoint']['latest']['resources']
        if r['urn'].endswith('::box')
    ]
    assert box['outputs']['gen'] == 'g2'
    assert not checkpoint.record(scratch.checkout, PROBE).exists()
    assert scratch.run.plan() == driver.NOTHING_PLANNED


#: The driver's `plan` or `up` in a process of its own, as `UP_IN_A_PROCESS`
#: runs it, with the production `Cli`, ticking every `PROGRESS_INTERVAL`.
DRIVEN_IN_A_PROCESS = """\
import json, logging, sys
from pathlib import Path
sys.path.insert(0, {tests!r})
from memory_keyring import MemoryKeyring, installed
from kluster import conventions
from kluster.scripts.operator_stack import driver, progress
from test_operator_stack import ISSUE, FakeForge, FakeVcs
logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
progress.INTERVAL = {interval!r}
conventions.OPERATOR_STACKS = {{**conventions.OPERATOR_STACKS, {stack!r}: conventions.StateHome.COMMITTED}}
with installed(MemoryKeyring()):
    run = driver.Run.open(
        {stack!r}, Path({checkout!r}), helm_homes=Path({checkout!r}).parent / 'helm', base=json.loads({base!r}),
        issue=ISSUE, vcs=FakeVcs(Path({checkout!r})), forge=FakeForge(),
    )
    sys.exit(run.up(yes=True) if {how!r} == 'up' else run.plan())
"""

#: The driver's pause between two readings of the engine's events in those
#: cases: how soon the line the case waits for comes after the step is held,
#: and nothing it finds. Not zero, at which `Popen.communicate` raises before
#: it reads, so the driver would never read the plan `pulumi` prints.
PROGRESS_INTERVAL = 0.05


def _read_until(reader: int, wanted: Callable[[bytes], bool], awaited: str, command: process_sessions.Command) -> bytes:
    """What `reader` gives until a complete line is `wanted`, or a `TimeoutExpired` naming the run.

    `awaited` says what the line is, for the failure. The bound is on the
    whole read, as in `_drained`.
    """
    read = b''
    deadline = time.monotonic() + ENGINE_COMMAND_TIMEOUT  # noqa: TID251 -- hang guard: the bound of a read that blocks on the event
    with selectors.DefaultSelector() as selector:
        _ = selector.register(reader, selectors.EVENT_READ)
        while not any(wanted(line) for line in read.split(b'\n')[:-1]):
            left = deadline - time.monotonic()  # noqa: TID251 -- hang guard: the bound of a read that blocks on the event
            if left <= 0 or not selector.select(timeout=left):
                expired = sp.TimeoutExpired(command.args, ENGINE_COMMAND_TIMEOUT, output=read)
                expired.add_note(f'waiting for {awaited}')
                raise expired
            chunk = os.read(reader, 65536)
            assert chunk, f'the driver ended before {awaited}:\n{read.decode()}'
            read += chunk
    return read


def _held_run(scratch: Scratch, how: str, op: str) -> tuple[int, bytes, bytes]:
    """The driver's `how` with `op` held: what it said until it named the held step, its code, and the rest.

    The step is named when a line of the driver's log -- `INFO: `, the
    prefix `DRIVEN_IN_A_PROCESS` gives it -- holds the step's operation and
    the box's URN as the state records it. The prefix is what tells it from
    `pulumi`'s own planned-step line, which holds both as well.
    """
    (urn,) = [
        r['urn'] for r in checkpoint.resources(json.loads(scratch.path.read_text())) if r['urn'].endswith('::box')
    ]
    step = (b'update' if op == 'update' else b'refresh', urn.encode())

    def named(line: bytes) -> bool:
        return line.startswith(b'INFO: ') and step[0] in line.split() and step[1] in line

    hold = scratch.checkout.parent / 'hold'
    os.mkfifo(hold)
    env = scratch.base | {'PROBE_HOLD': str(hold), 'PROBE_HOLD_OP': op}
    program = DRIVEN_IN_A_PROCESS.format(
        tests=str(Path(__file__).parent),
        interval=PROGRESS_INTERVAL,
        stack=PROBE,
        checkout=str(scratch.checkout),
        base=json.dumps(env),
        how=how,
    )
    with process_sessions.started(
        [sys.executable, '-c', program],
        env=env,
        stdout=process_sessions.PIPE,
        stderr=process_sessions.STDOUT,
    ) as command:
        assert command.stdout is not None
        reader = command.stdout.fileno()
        said = _read_until(reader, named, f'a line of the driver naming {step[0].decode()} {urn}', command)
        # The step has been said; the program's provider waits on the FIFO.
        with hold.open('w'):
            pass
        rest = _drained(reader, command)
        code = command.wait(timeout=ENGINE_COMMAND_TIMEOUT)
    return code, said, rest


@needs_pulumi
@engine_bound
def test_a_real_apply_under_a_pipe_says_which_step_it_waits_on(scratch: Scratch) -> None:
    # The non-interactive display prints a step when it starts and when it
    # ends; between, the driver says the step is still in flight, read from
    # the engine's events, and the display carries no dots. A pulumi bump that
    # drops `--event-log` or its file form fails here, at the bound, naming the
    # line it waited for: the apply's narration rests on both
    # (`progress`, pulumi/pulumi#11139).
    scratch.settings(gen='g2')

    code, said, rest = _held_run(scratch, 'up', 'update')

    shown = said + rest
    assert code == 0, shown.decode()
    assert b'box updating' in shown and b'box updated' in shown, shown.decode()
    assert b'@ updating' not in shown, shown.decode()
    assert not checkpoint.record(scratch.checkout, PROBE).exists()
    (box,) = [r for r in checkpoint.resources(json.loads(scratch.path.read_text())) if r['urn'].endswith('::box')]
    assert box['outputs']['gen'] == 'g2'


@needs_pulumi
@engine_bound
def test_a_real_plan_says_which_refresh_it_waits_on_and_then_plans_as_before(scratch: Scratch) -> None:
    # The preview's standard output is the events the plan is read from, so
    # pulumi shows nothing of it; the driver says what the refresh is on.
    code, _, _ = _held_run(scratch, 'plan', 'read')

    assert code == driver.NOTHING_PLANNED


@needs_pulumi
@engine_bound
@pytest.mark.parametrize(
    'switch',
    [
        {'PULUMI_DIY_BACKEND_GZIP': 'true'},
        {'PULUMI_SELF_MANAGED_STATE_GZIP': 'true'},
        {'PULUMI_DIY_BACKEND_ZSTD': 'true'},
        {'PULUMI_RETAIN_CHECKPOINTS': 'true'},
    ],
)
def test_a_real_run_under_a_callers_state_switch_writes_the_checkpoint_the_checks_read(
    scratch: Scratch, switch: dict[str, str]
) -> None:
    # Each switch would write the stack's state as a file beside the
    # checkpoint, or in its place, where the checks never look.
    run = _open(PROBE, scratch.checkout, base=scratch.base | switch, pulumi=Bounded())
    scratch.settings(gen='g2')

    assert run.passthrough(['up', '--yes', '--skip-preview']) == 0

    assert scratch.files() == {'probe.json', 'probe.json.bak'}


#: A program whose one resource echoes its inputs as its outputs, with a
#: secret placed where `settings.json`'s `shape` says: inside an object; as
#: an array inside an object; inside an object the provider hands back as a
#: string; or as the input of a property `additional_secret_outputs` names,
#: plain or, as `marked`, secret. Where `copy` names a path, the create copies
#: the stack's checkpoint file, `checkpoint`, there before it returns: the file
#: the engine wrote for that create in flight.
ECHO = """\
import json
import pathlib
import shutil

import pulumi
from pulumi.dynamic import CreateResult, Resource, ResourceProvider


class Echo(ResourceProvider):
    def create(self, props):
        if props.get('copy'):
            shutil.copyfile(props['checkpoint'], props['copy'])
        outs = dict(props)
        if props.get('reshape'):
            outs['deep'] = json.dumps(props['deep'], sort_keys=True)
        return CreateResult(id_='echo', outs=outs)


class EchoResource(Resource):
    def __init__(self, name, props, opts):
        super().__init__(Echo(), name, props, opts)


settings = json.loads(pathlib.Path('settings.json').read_text())
secret = pulumi.Output.secret(settings['secret'])
names = []
if settings['shape'] in ('object', 'reshaped'):
    props = {'deep': {'a': secret, 'b': 'plain'}, 'reshape': settings['shape'] == 'reshaped'}
elif settings['shape'] == 'array':
    props = {'box': {'keys': ['k1', secret]}}
elif settings['shape'] == 'additional':
    props, names = {'x': settings['secret']}, ['x']
else:
    props, names = {'x': secret}, ['x']
if settings['copy']:
    props['checkpoint'], props['copy'] = settings['checkpoint'], settings['copy']
EchoResource('echo', props, pulumi.ResourceOptions(additional_secret_outputs=names))
"""
ECHOED = 'a-secret-the-echo-carries'


@pytest.fixture
def echo(repository: Repository, committed: str, tmp_path: Path) -> Scratch:
    return _initialized(repository, committed, tmp_path, ECHO)


def _echo_settings(scratch: Scratch, shape: str, copy: Path | None = None) -> None:
    _ = (scratch.checkout / 'settings.json').write_text(
        json.dumps(
            {
                'shape': shape,
                'secret': ECHOED,
                'checkpoint': str(scratch.path),
                'copy': str(copy) if copy else None,
            }
        )
    )


#: `pulumi up` of `probe`, run outside the driver, whose own checks would
#: refuse some of these files: what is read is what the engine wrote.
UP = ('pulumi', 'up', '--yes', '--skip-preview', '--non-interactive', '--stack', PROBE)


def _echo_up(scratch: Scratch, shape: str, copy: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """The checkpoint the engine writes for `shape`, and the echo resource in it."""
    _echo_settings(scratch, shape, copy)
    up = process_sessions.run(UP, cwd=scratch.checkout, env=scratch.run.env, text=True, timeout=ENGINE_COMMAND_TIMEOUT)
    assert up.returncode == 0, up.stdout + up.stderr
    document = json.loads(scratch.path.read_text())
    (resource,) = [r for r in checkpoint.resources(document) if r['urn'].endswith('::echo')]
    return document, resource


def _at(values: dict[str, Any], path: str) -> Any:
    for key in path.split('.'):
        values = values[key]
    return values


@needs_pulumi
@engine_bound
@pytest.mark.parametrize(
    ('shape', 'place', 'input_whole', 'value'),
    [
        ('object', 'outputs.deep.a', True, ECHOED),
        ('array', 'outputs.box.keys', True, ['k1', ECHOED]),
        ('reshaped', 'outputs.deep', False, json.dumps({'a': ECHOED, 'b': 'plain'}, sort_keys=True)),
    ],
    ids=['inside-an-object', 'array-inside-an-object', 'object-returned-as-a-string'],
)
def test_a_marking_the_real_engine_makes_below_the_top_is_found_once_lost(
    echo: Scratch, shape: str, place: str, input_whole: bool, value: object
) -> None:
    document, resource = _echo_up(echo, shape)
    parent, _, key = place.rpartition('.')

    # The engine marks the place and nothing above it, and the check passes
    # the file it wrote. Where the provider handed the object back
    # as a string, the input of that name is an object with a secret inside
    # it rather than an envelope: the output is marked for a secret anywhere
    # under the input.
    assert pulumi_engine.is_secret(_at(resource, place))
    assert not pulumi_engine.is_secret(_at(resource, parent))
    assert pulumi_engine.is_secret(_at(resource, place.replace('outputs', 'inputs', 1))) is input_whole
    assert checkpoint.undeclared(document) == []

    _at(resource, parent)[key] = value

    # The remedy names the resource's input the place is under.
    top = place.split('.')[1]
    assert checkpoint.undeclared(document) == [
        checkpoint.Finding(f'{resource["urn"]} {place}', checkpoint.Kind.CARRIED, input_to_mark=top)
    ]


@needs_pulumi
@engine_bound
def test_the_real_engine_leaves_an_additional_secret_outputs_input_in_the_clear_and_it_is_found(
    echo: Scratch,
) -> None:
    document, resource = _echo_up(echo, 'additional')

    # What the pinned engine writes for an ordinary program: the output
    # marked, the input of the same name as the program passed it.
    assert pulumi_engine.is_secret(resource['outputs']['x'])
    assert resource['inputs']['x'] == ECHOED
    assert checkpoint.undeclared(document) == [
        checkpoint.Finding(f'{resource["urn"]} inputs.x', checkpoint.Kind.DECLARED_INPUT, input_to_mark='x')
    ]

    # The way on: the program marks the input secret as well, and the next
    # write holds it as ciphertext.
    document, resource = _echo_up(echo, 'marked')

    assert pulumi_engine.is_secret(resource['inputs']['x'])
    assert checkpoint.undeclared(document) == []


@needs_pulumi
@engine_bound
def test_a_real_operation_left_pending_is_checked_like_a_resource(echo: Scratch, tmp_path: Path) -> None:
    # The copy the echo's create takes is the file a run killed at that moment
    # would leave. The engine saves a step's begin mutation, which records the
    # operation as pending, before it calls the provider, and saves each
    # earlier step's end before the steps that wait on it begin, so the copy
    # holds the echo's create pending and nothing else -- not the stack's, nor
    # the default provider's, each of which the file holds pending for a while
    # earlier in the run. `check` and `diff` run before the begin mutation is
    # saved, which is why the copy is taken in `create`. The run's environment
    # carries no `PULUMI_SKIP_CHECKPOINTS`, which would hold every write back
    # until the run ends. A release that stopped writing the file before each
    # provider call fails here, and should: the driver's checks read that file.
    copy = tmp_path / 'pending.json'
    _, resource = _echo_up(echo, 'additional', copy)
    pending = json.loads(copy.read_text())

    operations = pending['checkpoint']['latest']['pending_operations']
    assert [operation['resource']['urn'] for operation in operations] == [resource['urn']]
    assert not [r for r in checkpoint.resources(pending) if r['urn'] == resource['urn']]
    assert checkpoint.undeclared(pending) == [
        checkpoint.Finding(
            f'pending_operations[0] {resource["urn"]} inputs.x', checkpoint.Kind.DECLARED_INPUT, input_to_mark='x'
        )
    ]


# --------------------------------------------------------------------------
# The `state-backend` stack's gate, over the fake `pulumi`.
# --------------------------------------------------------------------------

STATE_BACKEND = appliance.STACK
#: The type tokens the OCI provider registers the box and the reserved address
#: under, which every step event about them names and the URNs in state are
#: keyed by: the provider's contract, written here as it spells it rather than
#: read off the gate's own constants.
INSTANCE_TYPE = 'oci:Core/instance:Instance'
ADDRESS_TYPE = 'oci:Core/publicIp:PublicIp'
INSTANCE_URN = (
    f'urn:pulumi:{STATE_BACKEND}::kluster-py::kluster:state_backend:StateBackend${INSTANCE_TYPE}::state-backend-vm'
)
ADDRESS_URN = (
    f'urn:pulumi:{STATE_BACKEND}::kluster-py::kluster:state_backend:StateBackend${ADDRESS_TYPE}::state-backend-ip'
)
#: The box's bill of materials before a change and after it, one digest moved.
BEFORE = {'butane': 'aaaa', 'operator_keys': 'bbbb', 'postgres_image': 'cccc'}
AFTER = {'butane': 'aaaa', 'operator_keys': 'bbbb', 'postgres_image': 'dddd'}


def _box(op: str, *, before: dict[str, str] | None = BEFORE, after: dict[str, str] = AFTER) -> dict[str, Any]:
    """One step of the instance: `op`, with the bill of materials it starts from and the one it ends at."""
    metadata: dict[str, Any] = {
        'op': op,
        'urn': INSTANCE_URN,
        'type': INSTANCE_TYPE,
        'new': {'inputs': {appliance.BILL_OF_MATERIALS: after}},
        'diffs': ['metadata', appliance.BILL_OF_MATERIALS],
    }
    if before is not None:
        metadata['old'] = {'inputs': {appliance.BILL_OF_MATERIALS: before}}
    return {'resourcePreEvent': {'metadata': metadata}}


def _replacement(*, before: dict[str, str] = BEFORE, after: dict[str, str] = AFTER) -> list[dict[str, Any]]:
    """A replacement of the instance as the engine emits it under `delete_before_replace`.

    `delete-replaced` first, carrying the old state alone, then `replace` and
    `create-replacement` with both: the shapes the pinned CLI emits, which
    `test_a_real_replacement_of_the_box_names_only_the_digest_that_moved_and_waits_for_force`
    reads off the engine itself.
    """
    gone = {
        'op': 'delete-replaced',
        'urn': INSTANCE_URN,
        'type': INSTANCE_TYPE,
        'old': {'inputs': {appliance.BILL_OF_MATERIALS: before}},
        'new': None,
        'diffs': None,
    }
    return [
        {'resourcePreEvent': {'metadata': gone}},
        _box('replace', before=before, after=after),
        _box('create-replacement', before=before, after=after),
    ]


def _address_outputs(state: str | None, assigned: str | None) -> dict[str, Any]:
    """The reserved address's outputs as a read of the provider leaves them, OCI answering `state`.

    `SetData` (`core_public_ip_resource.go`, terraform-provider-oci v9.12.0)
    writes `state` and `assignedEntityType` on every read, and each of the two
    ids only where OCI answers one. So `assigned` is what the address was last
    on wherever a state was read before, whether it is on it still or not, and
    None on an import of an address on nothing, which reads into no state.
    """
    outputs = {
        'ipAddress': settings.ADDRESS,
        'lifetime': 'RESERVED',
        'assignedEntityType': 'PRIVATE_IP' if state in ('ASSIGNED', 'ASSIGNING') else '',
    }
    if state is not None:
        outputs['state'] = state
    if assigned is not None:
        outputs |= {'assignedEntityId': assigned, 'privateIpId': assigned}
    return outputs


def _address(assigned: str, state: str | None = 'ASSIGNED') -> list[dict[str, Any]]:
    """The reserved address, refreshed: in `state`, its ids naming `assigned`."""
    outputs = _address_outputs(state, assigned)
    refreshed = {'op': 'refresh', 'urn': ADDRESS_URN, 'type': ADDRESS_TYPE, 'new': {'outputs': outputs}}
    same = {'op': 'same', 'urn': ADDRESS_URN, 'type': ADDRESS_TYPE, 'old': {'outputs': outputs}}
    return [{'resOutputsEvent': {'metadata': refreshed}}, {'resourcePreEvent': {'metadata': same}}]


def _expiring(at: dt.datetime) -> dict[str, Any]:
    """The stack's own outputs as the program computes them: the server certificate's expiry."""
    outputs = {settings.CERTIFICATE_EXPIRY_OUTPUT: at.isoformat()}
    metadata = {
        'op': 'same',
        'urn': 'urn:stack',
        'type': pulumi_engine.STACK_TYPE,
        'old': {'outputs': outputs},
        'new': {'outputs': outputs},
    }
    return {'resOutputsEvent': {'metadata': metadata}}


NOW = dt.datetime(2026, 10, 1, tzinfo=dt.UTC)
#: An expiry well outside the renewal margin, which nothing names.
LATER = NOW + settings.RENEWAL_MARGIN + dt.timedelta(days=400)


def _planned(*events: dict[str, Any], expiry: dt.datetime = LATER) -> str:
    """A preview's events: these steps, the stack's expiry, and a summary counting the steps."""
    counts: dict[str, int] = {'same': 1}
    for event in events:
        if (pre := event.get('resourcePreEvent')) is not None:
            op = pre['metadata']['op']
            counts[op] = counts.get(op, 0) + 1
    return _events(*events, _expiring(expiry), {'summaryEvent': {'resourceChanges': counts}})


@dataclass
class Backend:
    """The estate's backend as the gate asks it: the stacks it serves, or no answer at all."""

    stacks: list[str] = field(default_factory=lambda: sorted(appliance.kept()))
    answers: bool = True
    asked: int = 0

    def served(self) -> list[str]:
        self.asked += 1
        if not self.answers:
            raise appliance.Silent('postgres://operator@192.0.2.10:5432/pulumi_state did not answer')
        return list(self.stacks)


def _appliance(repository: Repository, fake: FakePulumi, backend: Backend | None = None) -> driver.Run:
    gate = appliance.Gate(served=(backend or Backend()).served, now=lambda: NOW)
    return _open(STATE_BACKEND, repository.checkout, pulumi=fake, base=AMBIENT, gate=gate)


def test_a_pending_replacement_without_force_makes_no_up_and_names_what_moved(
    repository: Repository, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')))

    assert _appliance(repository, fake).up(yes=True) == driver.PLANNED

    assert fake.ups() == []
    (refusal,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]
    # The component whose digest moved and not the one that did not, and the
    # run that replaces the box.
    assert 'postgres_image' in refusal
    assert 'butane' not in refusal
    assert permission.REMEDY in refusal


def test_force_grants_the_permission_on_the_up_alone(repository: Repository) -> None:
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')))

    assert _appliance(repository, fake).up(yes=True, force=True) == driver.NOTHING_PLANNED

    (up,) = fake.ups()
    assert _stack_of(up) == STATE_BACKEND
    granted = [env.get(permission.ENV) for env in fake.envs]
    # The preview carries none: it runs no hook, and grants nothing to anyone.
    assert granted == [None, permission.GRANTED]


def _dump_bundle(directory: Path) -> Path:
    """A client bundle in `directory`, as far as the driver reads one: its URL file."""
    directory.mkdir(parents=True)
    _ = (directory / bundle.URL_FILE).write_text(SLOT_URL + '\n')
    return directory


def test_the_dump_bundle_rides_the_up_alone_beside_the_permission(repository: Repository, tmp_path: Path) -> None:
    outgoing = _dump_bundle(tmp_path / 'outgoing')
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')))

    assert _appliance(repository, fake).up(yes=True, force=True, dump_bundle=outgoing) == driver.NOTHING_PLANNED

    assert [env.get(permission.DUMP_BUNDLE_ENV) for env in fake.envs] == [None, str(outgoing.resolve())]
    assert fake.envs[-1][permission.ENV] == permission.GRANTED


@pytest.mark.parametrize(
    ('holds', 'flags', 'refusal'),
    [(False, {'force': True}, table.StateError), (True, {}, Refused)],
    ids=['no-bundle', 'no-replacement'],
)
def test_a_dump_bundle_is_refused_without_a_bundle_in_it_or_a_replacement_to_dump_for(
    repository: Repository,
    tmp_path: Path,
    holds: bool,
    flags: dict[str, bool],
    refusal: type[Exception],
) -> None:
    named = _dump_bundle(tmp_path / 'outgoing') if holds else tmp_path
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')))

    with pytest.raises(refusal):
        _ = _appliance(repository, fake).up(yes=True, dump_bundle=named, **flags)
    assert fake.streamed == []


def test_replace_passes_the_instance_urn_and_grants_the_permission(repository: Repository) -> None:
    # Nothing moved: `--replace` is the replacement asked for regardless.
    fake = FakePulumi(
        printed=_planned(_box('same', after=BEFORE), *_address('ocid1.privateip.box')),
        replacing=_planned(*_replacement(after=BEFORE), *_address('ocid1.privateip.box')),
    )

    assert _appliance(repository, fake).up(yes=True, replace=True) == driver.NOTHING_PLANNED

    first, again, up = fake.streamed
    assert '--replace' not in first
    assert again[again.index('--replace') + 1] == INSTANCE_URN
    assert up[up.index('--replace') + 1] == INSTANCE_URN
    assert fake.envs[-1][permission.ENV] == permission.GRANTED
    # The preview `--replace` makes again plans the replacement, so no
    # preview without a refresh is made, before it or after it.
    assert fake.previewed_without_refresh == []


#: Two `deploy` runs that are not over: one at an approval, and one behind it.
GOING = [
    landing.DeployRun(url='https://github.com/Aetf/kluster/actions/runs/2', status='pending'),
    landing.DeployRun(url='https://github.com/Aetf/kluster/actions/runs/1', status='waiting'),
]


def _beside(repository: Repository, fake: FakePulumi, going: list[landing.DeployRun] | None) -> driver.Run:
    """A run of the appliance's stack while the forge answers `going` for the `deploy` runs."""
    run = _appliance(repository, fake)
    run.forge = FakeForge(going=going)
    return run


@pytest.mark.parametrize('going', [GOING, None], ids=['going', 'unread'])
@pytest.mark.parametrize('flag', ['force', 'replace'])
def test_a_replacement_beside_a_deploy_or_with_none_to_say_is_refused_before_anything_is_planned(
    repository: Repository, flag: str, going: list[landing.DeployRun] | None
) -> None:
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')))

    with pytest.raises(manual_run.CheckRefused) as refusal:
        _ = _beside(repository, fake, going).up(yes=True, force=flag == 'force', replace=flag == 'replace')

    assert fake.streamed == []
    # Each run by its page; and a forge that says nothing names none.
    assert re.findall(r'https://\S+/actions/runs/\d+', str(refusal.value)) == [run.url for run in going or []]


def test_an_up_that_replaces_no_box_goes_ahead_beside_a_deploy(repository: Repository) -> None:
    fake = FakePulumi(changes={'same': 1, 'update': 1})

    assert _beside(repository, fake, GOING).up(yes=True) == driver.NOTHING_PLANNED
    assert len(fake.ups()) == 1


class ListedGh(landing.Gh):
    """The real reading of the runs, over pages a case writes: each run's id, its status and its age in days."""

    pages: tuple[list[tuple[int, str, int]], ...]

    def __init__(self, *pages: list[tuple[int, str, int]]) -> None:
        super().__init__(wait=dispatch_forge.Wait(now=lambda: NOW))
        object.__setattr__(self, 'pages', pages)

    def _json(self, args: Sequence[str]) -> Any:
        (page,) = re.findall(r'[?&]page=(\d+)', args[-1])
        listed = self.pages[int(page) - 1] if int(page) <= len(self.pages) else []
        return {
            'workflow_runs': [
                {
                    'id': id_,
                    'status': status,
                    'html_url': f'runs/{id_}',
                    'created_at': (NOW - dt.timedelta(days=age)).isoformat(),
                }
                for id_, status, age in listed
            ]
        }


def test_every_run_going_is_named_as_far_back_as_a_run_can_last() -> None:
    # The run beyond the first page is one a full page of newer ones sank.
    # `unheard-of` is no status GitHub documents: a run is over by one alone.
    listed = ListedGh(
        [(6, 'queued', 0), (5, 'completed', 1), (4, 'in_progress', 2)],
        [(3, 'waiting', 20), (2, 'unheard-of', 21), (1, 'completed', 40)],
    )

    assert [run.url for run in listed.deploys()] == ['runs/6', 'runs/4', 'runs/3', 'runs/2']


@pytest.mark.parametrize('listed', [ListedGh([(1, 'completed', 20)]), ListedGh()], ids=['short', 'empty'])
def test_a_listing_that_ends_before_that_is_no_answer(listed: ListedGh) -> None:
    with pytest.raises(dispatch_forge.ForgeError):
        _ = listed.deploys()


def _another_box() -> dict[str, Any]:
    """A step of a second instance, beside the one the stack declares."""
    step = _box('same', after=BEFORE)
    step['resourcePreEvent']['metadata']['urn'] = INSTANCE_URN + '-2'
    return step


@pytest.mark.parametrize(
    'boxes', [[], [_box('same', after=BEFORE), _another_box()]], ids=['no-instance', 'two-instances']
)
def test_replace_with_no_one_instance_to_name_is_refused_before_any_up(
    repository: Repository, boxes: list[dict[str, Any]]
) -> None:
    fake = FakePulumi(printed=_planned(*boxes, *_address('ocid1.privateip.box')))

    with pytest.raises(Refused):
        _ = _appliance(repository, fake).up(yes=True, replace=True)
    assert fake.ups() == []


@pytest.mark.parametrize('force', [False, True], ids=['plain', 'force'])
def test_a_create_beside_a_held_address_is_refused_whatever_the_flags(repository: Repository, force: bool) -> None:
    # The refreshed state holds no box, and the refreshed address points at
    # one: another workstation's launch, or a box the stack never declared.
    fake = FakePulumi(printed=_planned(_box('create', before=None), *_address('ocid1.privateip.elsewhere')))

    with pytest.raises(Refused) as refused:
        _ = _appliance(repository, fake).up(yes=True, force=force)
    assert 'ocid1.privateip.elsewhere' in str(refused.value)

    assert fake.ups() == []


#: The address as a first launch plans it: no state holds it, so nothing is
#: read of it and the run reserves it.
RESERVING = {
    'resourcePreEvent': {
        'metadata': {
            'op': 'create',
            'urn': ADDRESS_URN,
            'type': ADDRESS_TYPE,
            'old': None,
            'new': {'inputs': {'lifetime': 'RESERVED'}},
        }
    }
}
#: The address as the refresh drops it from the state, and the run reserving
#: another: the refresh's `resOutputsEvent` carries no new side
#: (`RefreshStep.New`, pkg/resource/deploy/step.go at 3.281.0).
DROPPED = [
    {'resOutputsEvent': {'metadata': {'op': 'refresh', 'urn': ADDRESS_URN, 'type': ADDRESS_TYPE, 'new': None}}},
    RESERVING,
]


@pytest.mark.parametrize(
    'address',
    # The lost box's address is on nothing, and its ids still name the box.
    [_address('ocid1.privateip.lost', 'AVAILABLE'), [RESERVING]],
    ids=['lost-box', 'first-launch'],
)
def test_a_create_while_the_address_is_on_nothing_waits_for_force_and_goes_ahead_with_it(
    repository: Repository, address: list[dict[str, Any]]
) -> None:
    fake = FakePulumi(printed=_planned(_box('create', before=None), *address))
    run = _appliance(repository, fake)

    assert run.up(yes=True) == driver.PLANNED
    assert fake.ups() == []

    assert run.up(yes=True, force=True) == driver.NOTHING_PLANNED
    assert len(fake.ups()) == 1


@pytest.mark.parametrize(
    ('address', 'said'),
    [
        # Being moved onto a box: OCI names the one it is moved to.
        (_address('ocid1.privateip.target', 'ASSIGNING'), 'ocid1.privateip.target'),
        (_address('ocid1.privateip.box', 'PROVISIONING'), 'PROVISIONING'),
        (_address('ocid1.privateip.box', 'UNASSIGNING'), 'UNASSIGNING'),
        (_address('ocid1.privateip.box', 'TERMINATING'), 'TERMINATING'),
        # OCI answered no state, which the provider writes as an empty one.
        (_address('ocid1.privateip.box', ''), None),
        (_address('ocid1.privateip.box', None), None),
        (DROPPED, None),
    ],
    ids=['assigning', 'provisioning', 'unassigning', 'terminating', 'empty', 'missing', 'dropped-by-the-refresh'],
)
def test_a_create_while_the_address_does_not_read_as_on_nothing_is_refused_with_force(
    repository: Repository, address: list[dict[str, Any]], said: str | None
) -> None:
    fake = FakePulumi(printed=_planned(_box('create', before=None), *address))

    with pytest.raises(Refused) as refused:
        _ = _appliance(repository, fake).up(yes=True, force=True)
    if said is not None:
        assert said in str(refused.value)

    assert fake.ups() == []


def test_plan_names_a_create_beside_a_held_address_and_applies_nothing(
    repository: Repository, caplog: pytest.LogCaptureFixture
) -> None:
    fake = FakePulumi(printed=_planned(_box('create', before=None), *_address('ocid1.privateip.elsewhere')))

    assert _appliance(repository, fake).plan() == driver.PLANNED

    assert any('ocid1.privateip.elsewhere' in message for message in caplog.messages)
    assert fake.ups() == []


#: What an unknown value serializes as in an event's properties
#: (`computedValuePlaceholder`, pkg/resource/stack/deployment.go at 3.267.0).
UNKNOWN = '04da6b54-80e4-46f7-96ec-b56ff0331ba9'


def _imported_address(state: str, assigned: str | None, *, repointed: bool) -> list[dict[str, Any]]:
    """The reserved address imported rather than refreshed, in the events the pinned engine emits for it.

    The state holds no address, so the refresh reads none, and the preview
    imports it (Pulumi 3.267.0):

    -   The import's `resourcePreEvent` comes before the step applies: `old`
        is null, and `new` is the program's goal, with no outputs yet
        (`NewImportStep`, pkg/resource/deploy/step.go; `makeStepEventMetadata`,
        pkg/engine/events.go).
    -   Its `resOutputsEvent` comes after: the step's Read has set `new`'s
        outputs, and an `old` made up with the same ones (`ImportStep.Apply`),
        and a preview emits that event for every step it applies
        (`previewActions.OnResourceStepPost`, pkg/engine/update.go).
    -   Where the program's inputs differ from what was read, an `update`
        follows, from the imported state to the goal
        (`continueResourceImportEvent`, pkg/resource/deploy/step_generator.go):
        re-pointing `privateIpId` at a box being created, which is unknown.
    """
    outputs = _address_outputs(state, assigned)
    inputs = {'lifetime': 'RESERVED', 'privateIpId': assigned}
    goal = {'lifetime': 'RESERVED', 'privateIpId': UNKNOWN if repointed else assigned}
    imported = {'inputs': inputs, 'outputs': outputs}
    events: list[dict[str, Any]] = [
        {
            'resourcePreEvent': {
                'metadata': {
                    'op': 'import',
                    'urn': ADDRESS_URN,
                    'type': ADDRESS_TYPE,
                    'old': None,
                    'new': {'inputs': goal, 'outputs': None},
                }
            }
        },
        {
            'resOutputsEvent': {
                'metadata': {'op': 'import', 'urn': ADDRESS_URN, 'type': ADDRESS_TYPE, 'old': imported, 'new': imported}
            }
        },
    ]
    if repointed:
        update = {
            'op': 'update',
            'urn': ADDRESS_URN,
            'type': ADDRESS_TYPE,
            'old': imported,
            'new': {'inputs': goal, 'outputs': outputs | {'privateIpId': UNKNOWN}},
            'diffs': ['privateIpId'],
        }
        events += [{'resourcePreEvent': {'metadata': update}}, {'resOutputsEvent': {'metadata': update}}]
    return events


@pytest.mark.parametrize('repointed', [True, False], ids=['import-then-update', 'import-alone'])
def test_a_create_beside_an_imported_held_address_is_named_by_plan_and_refused_by_up_force(
    repository: Repository, caplog: pytest.LogCaptureFixture, repointed: bool
) -> None:
    # The address is adopted on the run that creates the box: what the import
    # read is all that says the old box still holds it.
    events = (
        _box('create', before=None),
        *_imported_address('ASSIGNED', 'ocid1.privateip.elsewhere', repointed=repointed),
    )
    fake = FakePulumi(printed=_planned(*events))
    run = _appliance(repository, fake)

    assert run.plan() == driver.PLANNED
    assert any('ocid1.privateip.elsewhere' in message for message in caplog.messages)
    with pytest.raises(Refused) as refused:
        _ = run.up(yes=True, force=True)
    assert 'ocid1.privateip.elsewhere' in str(refused.value)

    assert fake.ups() == []


def _moved(printed: str) -> list[appliance.Moved]:
    """What the box would move for, as the hold reads it off the preview `printed`."""
    return [movement.kind for movement in appliance.moved(appliance.box_steps(preview.read_preview(printed)))]


def test_a_create_beside_an_imported_address_assigned_to_nothing_is_a_launch(repository: Repository) -> None:
    fake = FakePulumi(
        printed=_planned(_box('create', before=None), *_imported_address('AVAILABLE', None, repointed=True))
    )

    assert _appliance(repository, fake).up(yes=True, force=True) == driver.NOTHING_PLANNED

    assert len(fake.ups()) == 1


@pytest.mark.parametrize(
    ('expiry', 'due'),
    [
        (NOW + settings.RENEWAL_MARGIN - dt.timedelta(days=1), True),
        (NOW - dt.timedelta(days=1), True),
        (LATER, False),
    ],
    ids=['inside-the-margin', 'expired', 'outside-the-margin'],
)
def test_an_expiry_inside_the_margin_is_named(expiry: dt.datetime, due: bool) -> None:
    renewal = appliance.renewal(preview.read_preview(_planned(*_address('ocid1.privateip.box'), expiry=expiry)), NOW)

    if not due:
        assert renewal is None
    else:
        assert renewal is not None
        assert expiry.date().isoformat() in renewal
        assert ('derived', derived.STATE_BACKEND_SERVER_ROW, 'issue') in named_leaves(renewal)


@pytest.mark.parametrize(
    ('backend', 'expected'),
    [
        (Backend(), driver.NOTHING_PLANNED),
        (Backend(stacks=[]), driver.RESTORE_OWED),
        (Backend(answers=False), driver.BACKEND_SILENT),
    ],
    ids=['serving', 'empty', 'silent'],
)
def test_plan_answers_from_the_estate_backend(repository: Repository, backend: Backend, expected: int) -> None:
    fake = FakePulumi(printed=_planned(*_address('ocid1.privateip.box')))

    assert _appliance(repository, fake, backend).plan() == expected

    assert backend.asked == 1
    assert fake.ups() == []


def test_an_up_whose_restore_hook_failed_exits_3_over_an_empty_backend(repository: Repository) -> None:
    # The readiness hook found no dump of its own and a backend holding no
    # stack, failed, and `pulumi` exited non-zero: the run's answer is the
    # restore owed, not the failure.
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')), code=255)

    assert _appliance(repository, fake, Backend(stacks=[])).up(yes=True, force=True) == driver.RESTORE_OWED


def test_an_up_over_a_backend_that_lacks_one_stack_exits_3_and_names_it(
    repository: Repository, caplog: pytest.LogCaptureFixture
) -> None:
    # An `up` that itself succeeded: the backend served a stack, so the
    # readiness hook found nothing to refuse.
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')))
    lacking, *others = sorted(appliance.kept())

    assert _appliance(repository, fake, Backend(stacks=others)).up(yes=True, force=True) == driver.RESTORE_OWED

    (owed,) = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert lacking in owed


def test_a_failed_up_keeps_its_status_over_a_backend_that_lacks_one_stack(repository: Repository) -> None:
    # 1 is what `pulumi` answers for a failed `up`, and what the driver
    # answers for something planned: the first is not to pass for the second,
    # which 3 stands in for.
    fake = FakePulumi(printed=_planned(*_replacement(), *_address('ocid1.privateip.box')), code=1)
    _, *others = sorted(appliance.kept())

    assert _appliance(repository, fake, Backend(stacks=others)).up(yes=True, force=True) == 1


def test_the_callers_permission_never_reaches_a_run(repository: Repository) -> None:
    # A shell that exported the permission grants nothing: not to the preview,
    # not to an `up` with no `--force`, not to a passed-through `up`, which the
    # instance's hooks then refuse.
    fake = FakePulumi(
        printed=_planned(
            *_address('ocid1.privateip.box'),
            {
                'resourcePreEvent': {
                    'metadata': {'op': 'update', 'urn': 'urn:list', 'type': 'oci:Core/securityList:SecurityList'}
                }
            },
        )
    )
    gate = appliance.Gate(served=Backend().served, now=lambda: NOW)
    run = _open(
        STATE_BACKEND,
        repository.checkout,
        pulumi=fake,
        base=AMBIENT | {permission.ENV: permission.GRANTED, permission.DUMP_BUNDLE_ENV: '/elsewhere'},
        gate=gate,
    )

    _ = run.plan()
    _ = run.up(yes=True)
    _ = run.passthrough(['up', '--yes'])

    assert len(fake.ups()) == 2
    assert [env.get(permission.ENV) for env in fake.envs] == [None] * len(fake.envs)
    assert [env.get(permission.DUMP_BUNDLE_ENV) for env in fake.envs] == [None] * len(fake.envs)


def test_force_and_replace_are_the_appliances_alone(tmp_path: Path) -> None:
    checkout = tmp_path / 'kluster'
    _fill_slots(checkout)
    fake = FakePulumi()
    run = _open('github', checkout, pulumi=fake, base=AMBIENT)

    flagged: list[dict[str, Any]] = [{'force': True}, {'replace': True}]
    for flags in flagged:
        with pytest.raises(Refused) as refused:
            _ = run.up(yes=True, **flags)
        assert 'github' in str(refused.value)
    assert fake.streamed == []


def test_the_gate_reads_a_silent_backend_apart_from_a_missing_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / 'kluster'
    gate = appliance.Gate.for_checkout(checkout)

    # No bundle in the slot is this checkout's to repair, and the run refuses.
    with pytest.raises(table.StateError) as refusal:
        _ = gate.backend()
    assert _writes_the_operator_bundle(refusal.value)

    _fill_slots(checkout)

    def unanswered(_target: table.Connection) -> list[str]:
        raise table.StateError('`pulumi stack ls` failed: connection refused')

    monkeypatch.setattr(state, 'stacks', unanswered)
    assert gate.backend() is appliance.Backend.SILENT
    monkeypatch.setattr(state, 'stacks', _served([]))
    assert gate.backend() is appliance.Backend.EMPTY
    monkeypatch.setattr(state, 'stacks', _served(sorted(appliance.kept())))
    assert gate.backend() is appliance.Backend.SERVING


def _served(stacks: list[str]) -> Callable[[table.Connection], list[str]]:
    def answer(target: table.Connection) -> list[str]:
        assert target.url == SLOT_URL
        return stacks

    return answer


def test_the_command_line_carries_its_flags_and_the_issue_to_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}

    class Recorded:
        def up(self, *, yes: bool, force: bool, replace: bool, dump_bundle: Path | None) -> int:
            seen.update(yes=yes, force=force, replace=replace, dump_bundle=dump_bundle)
            return 0

        def passthrough(self, args: Sequence[str]) -> int:
            seen.update(args=list(args))
            return 0

        def land(self) -> int:
            seen.update(landed=True)
            return 0

    def opened(_cls: type[driver.Run], *_args: object, **kwargs: object) -> Recorded:
        seen.clear()
        seen.update(issue=kwargs.get('issue'))
        return Recorded()

    monkeypatch.setattr(workstation, 'repo_root', lambda: tmp_path)
    monkeypatch.setattr(driver.Run, 'open', classmethod(opened))

    assert cli.main([STATE_BACKEND, 'up', '--force']) == 0
    assert seen == {'issue': None, 'yes': False, 'force': True, 'replace': False, 'dump_bundle': None}
    assert cli.main([STATE_BACKEND, 'up', '--replace', '--yes', '--issue', str(ISSUE)]) == 0
    assert seen == {'issue': ISSUE, 'yes': True, 'force': False, 'replace': True, 'dump_bundle': None}
    assert cli.main([STATE_BACKEND, 'up', '--force', '--dump-bundle', 'outgoing']) == 0
    assert seen == {'issue': None, 'yes': False, 'force': True, 'replace': False, 'dump_bundle': Path('outgoing')}
    assert cli.main([STATE_BACKEND, 'pulumi', '--issue', str(ISSUE), 'state', 'unprotect', 'urn:box']) == 0
    assert seen == {'issue': ISSUE, 'args': ['state', 'unprotect', 'urn:box']}
    assert cli.main([STATE_BACKEND, 'land', '--issue', str(ISSUE)]) == 0
    assert seen == {'issue': ISSUE, 'landed': True}
    # An `--issue` among the words passed to `pulumi` would reach `pulumi`,
    # and the run would be refused for the issue it was given: no run opens.
    seen.clear()
    for misplaced in (['--issue', str(ISSUE)], [f'--issue={ISSUE}']):
        assert cli.main([STATE_BACKEND, 'pulumi', 'stack', 'export', *misplaced]) == driver.FAILED
    assert seen == {}
    assert cli.main([STATE_BACKEND, 'pulumi', '--issue', str(ISSUE), 'stack', 'export', '--', '--issue']) == 0
    assert seen == {'issue': ISSUE, 'args': ['stack', 'export', '--', '--issue']}


#: A program whose one resource stands in for the appliance's box: a dynamic
#: resource declared as the instance is, `delete_before_replace` with a change
#: of its bill of materials replacing it, so the engine emits the step events a
#: replacement of the box carries.
BOXES = """\
import json
import pathlib

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider


class Box(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='box-' + props['extendedMetadata']['image'], outs=dict(props))

    def diff(self, _id, olds, news):
        replaces = ['extendedMetadata'] if olds.get('extendedMetadata') != news.get('extendedMetadata') else []
        return DiffResult(changes=bool(replaces), replaces=replaces)

    def delete(self, _id, _props):
        pass


class BoxResource(Resource):
    def __init__(self, name, props, opts):
        super().__init__(Box(), name, props, opts)


settings = json.loads(pathlib.Path('settings.json').read_text())
BoxResource(
    'box',
    {'extendedMetadata': settings['bom']},
    pulumi.ResourceOptions(delete_before_replace=True, replace_on_changes=['extendedMetadata']),
)
"""


@dataclass
class AsTheBox:
    """The pinned `pulumi`, whose preview events name the stand-in `box` as the appliance's instance.

    The type is the one thing the stand-in cannot carry: it is a dynamic
    resource. Every other field of every event is the engine's own.
    """

    cli: driver.Pulumi = field(default_factory=Bounded)
    printed: list[str] = field(default_factory=list[str])

    def stream(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None) -> int:
        return self.cli.stream(args, cwd=cwd, env=env, doing=doing)

    def capture(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> str:
        return self.cli.capture(args, cwd=cwd, env=env)

    def events(
        self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], doing: str | None = None
    ) -> tuple[int, str]:
        code, printed = self.cli.events(args, cwd=cwd, env=env, doing=doing)
        if env.get(driver.STREAMING_JSON_ENV) != 'true':
            # One document rather than events: the preview without a refresh.
            return code, printed
        lines: list[str] = []
        for line in printed.splitlines():
            event = cast('dict[str, Any]', json.loads(line)) if line.strip() else None
            for kind in ('resourcePreEvent', 'resOutputsEvent'):
                metadata = cast('dict[str, Any]', (event or {}).get(kind, {}).get('metadata') or {})
                if str(metadata.get('urn', '')).endswith('::box'):
                    metadata['type'] = INSTANCE_TYPE
            lines.append(json.dumps(event) if event is not None else line)
        self.printed.append('\n'.join(lines))
        return code, '\n'.join(lines) + '\n'


@pytest.fixture
def boxes(repository: Repository, committed: str, tmp_path: Path) -> Scratch:
    made = _initialized(repository, committed, tmp_path, BOXES)
    _ = (made.checkout / 'settings.json').write_text(json.dumps({'bom': {'butane': 'a', 'image': 'c'}}))
    assert made.run.passthrough(['up', '--yes', '--skip-preview']) == 0
    return made


@needs_pulumi
@engine_bound
def test_a_real_replacement_of_the_box_names_only_the_digest_that_moved_and_waits_for_force(
    boxes: Scratch, caplog: pytest.LogCaptureFixture
) -> None:
    """The engine's own events for a `delete_before_replace` replacement: `delete-replaced` first, with no new state.

    Read through the gate as the appliance's instance, they hold the run for
    `--force`, name the one digest that moved and not the one that did not, and
    under `--force` apply.
    """
    _ = (boxes.checkout / 'settings.json').write_text(json.dumps({'bom': {'butane': 'a', 'image': 'd'}}))
    pulumi = AsTheBox()
    gate = appliance.Gate(served=Backend().served, now=lambda: NOW)
    run = _open(PROBE, boxes.checkout, base=boxes.base, pulumi=pulumi, gate=gate)

    assert run.up(yes=True) == driver.PLANNED

    planned = preview.read_preview(pulumi.printed[-1])
    assert [step.op for step in appliance.box_steps(planned)] == ['delete-replaced', 'replace', 'create-replacement']
    (refusal,) = [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]
    assert 'image' in refusal
    assert 'butane' not in refusal

    assert run.up(yes=True, force=True) == driver.NOTHING_PLANNED
    assert run.plan() == driver.NOTHING_PLANNED


#: A resource whose replacement is created before its old copy is deleted, and
#: whose delete fails where the run's environment says: the engine then keeps
#: the old copy in the state, marked for deletion.
REPLACED = """\
import json
import os
import pathlib

import pulumi
from pulumi.dynamic import CreateResult, DiffResult, Resource, ResourceProvider


class Box(ResourceProvider):
    def create(self, props):
        return CreateResult(id_='box-' + props['gen'], outs=dict(props))

    def diff(self, _id, olds, news):
        replaces = ['gen'] if olds.get('gen') != news.get('gen') else []
        return DiffResult(changes=bool(replaces), replaces=replaces, delete_before_replace=False)

    def delete(self, _id, _props):
        if os.environ.get('PROBE_REFUSE_DELETE'):
            raise Exception('the delete does not go through')


class BoxResource(Resource):
    def __init__(self, name, gen):
        super().__init__(Box(), name, {'gen': gen})


BoxResource('box', json.loads(pathlib.Path('settings.json').read_text())['gen'])
"""


@needs_pulumi
@engine_bound
def test_a_real_replacement_cut_before_its_old_copys_delete_is_finished_by_the_next_up(
    repository: Repository, committed: str, tmp_path: Path
) -> None:
    """The engine plans the old copy's delete alone and counts nothing for it, which is a plan and no disagreement.

    Where the old copy is the appliance's instance, the gate holds its delete for `--force`.
    """
    made = _initialized(repository, committed, tmp_path, REPLACED)

    def copies() -> dict[str, bool]:
        """Each copy of the box the state holds, by id, and whether it is marked for deletion."""
        held = checkpoint.resources(json.loads(made.path.read_text()))
        return {str(r['id']): bool(r.get('delete')) for r in held if str(r['urn']).endswith('::box')}

    made.settings(gen='g1')
    assert made.run.up(yes=True) == driver.NOTHING_PLANNED
    made.settings(gen='g2')
    cut = replace(made.run, base=made.base | {'PROBE_REFUSE_DELETE': '1'})
    assert cut.up(yes=True) != driver.NOTHING_PLANNED
    assert copies() == {'box-g1': True, 'box-g2': False}

    gate = appliance.Gate(served=Backend().served, now=lambda: NOW)
    pulumi = AsTheBox()
    gated = replace(made.run, pulumi=pulumi, gate=gate)
    assert gated.up(yes=True) == driver.PLANNED
    assert preview.read_preview(pulumi.printed[-1]).stepped
    # The program declares the box still, so this is no delete of it.
    assert _moved(pulumi.printed[-1]) == [appliance.Moved.OLD_COPY]
    assert copies() == {'box-g1': True, 'box-g2': False}

    assert made.run.plan() == driver.PLANNED
    assert made.run.up(yes=True) == driver.NOTHING_PLANNED
    assert copies() == {'box-g2': False}
    assert made.run.plan() == driver.NOTHING_PLANNED


def test_a_pending_delete_of_the_box_waits_for_force_and_says_so(repository: Repository) -> None:
    gone = {
        'op': 'delete',
        'urn': INSTANCE_URN,
        'type': INSTANCE_TYPE,
        'old': {'inputs': {appliance.BILL_OF_MATERIALS: BEFORE}},
        'new': None,
    }
    printed = _planned({'resourcePreEvent': {'metadata': gone}}, *_address('ocid1.privateip.box'))
    fake = FakePulumi(printed=printed)

    assert _appliance(repository, fake).up(yes=True) == driver.PLANNED

    assert fake.ups() == []
    assert _moved(printed) == [appliance.Moved.DELETE]


def test_an_up_over_nothing_planned_answers_from_the_estate_backend(repository: Repository) -> None:
    # The one path that would otherwise report 0 over a backend serving no
    # stack: nothing planned, so no `up` runs, and the backend is still read.
    fake = FakePulumi(printed=_planned(*_address('ocid1.privateip.box')))
    backend = Backend(stacks=[])

    assert _appliance(repository, fake, backend).up(yes=True) == driver.RESTORE_OWED

    assert fake.ups() == []
    assert backend.asked == 1


IMPORTED_URN = f'urn:pulumi:{STATE_BACKEND}::kluster-py::kluster:state_backend:StateBackend$oci:Core/image:Image::state-backend-image'


def _imported_then_replaced() -> list[dict[str, Any]]:
    """An adopted resource the plan would replace: imported, then replaced, as a preview shows it."""
    return [
        {'resourcePreEvent': {'metadata': {'op': op, 'urn': IMPORTED_URN, 'type': 'oci:Core/image:Image'}}}
        for op in ('import', 'create-replacement', 'replace')
    ]


#: What the pinned engine says in a preview of such a run (`step_generator.go`
#: at 3.257.0, L1975–L1999).
ENGINE_WARNING = (
    'previously-imported resources that still specify an ID may not be replaced; please remove the `import` '
    'declaration from your program;\nimageSourceDetails: {} => {objectName: fedora-coreos-1.qcow2}'
)


@pytest.mark.parametrize(
    'events',
    [
        _imported_then_replaced(),
        [
            {'resourcePreEvent': {'metadata': {'op': 'replace', 'urn': IMPORTED_URN, 'type': 'oci:Core/image:Image'}}},
            {'diagnosticEvent': {'urn': IMPORTED_URN, 'severity': 'warning', 'message': ENGINE_WARNING}},
        ],
    ],
    ids=['imported-in-this-run', 'imported-earlier'],
)
def test_a_replacement_of_an_adopted_resource_is_refused_before_up_naming_it(
    repository: Repository, events: list[dict[str, Any]]
) -> None:
    # The engine would fail the `up` at that step, after every step before it
    # -- the terminate of the box among them on the cutover's run.
    fake = FakePulumi(printed=_planned(*events, *_address('ocid1.privateip.box')))

    with pytest.raises(Refused) as refused:
        _ = _appliance(repository, fake).up(yes=True, force=True)
    assert IMPORTED_URN in str(refused.value)

    assert fake.ups() == []


@pytest.fixture
def unanswered(monkeypatch: pytest.MonkeyPatch) -> list[Mapping[str, str]]:
    """`pulumi stack ls` against a backend whose traffic is dropped: no connection opens within the connect timeout.

    Refused as the runner refuses such a run, in the CLI's own words.
    """
    asked: list[Mapping[str, str]] = []

    def run_pulumi(args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str:
        asked.append(env)
        raise pulumi_cli.BackendTimedOut(
            f'`pulumi {" ".join(args)}` failed: error: unable to open state database '
            f'"{env[pulumi_cli.BACKEND_URL_ENV]}": failed to ping PostgreSQL: dial tcp 192.0.2.10:5432: i/o timeout'
        )

    monkeypatch.setattr(state.pulumi_cli, 'run_pulumi', run_pulumi)
    return asked


def test_a_backend_whose_traffic_is_dropped_does_not_answer(
    repository: Repository, unanswered: list[Mapping[str, str]]
) -> None:
    fake = FakePulumi(printed=_planned(*_address('ocid1.privateip.box')))
    run = _open(STATE_BACKEND, repository.checkout, pulumi=fake, base=AMBIENT)

    assert run.plan() == driver.BACKEND_SILENT

    # The connection attempt is bounded inside the runner's own bound, so the
    # question ends at the connection's bound rather than when TCP gives up.
    # The variable is libpq's, which the driver behind Pulumi's Postgres
    # backend reads: its name is that contract's, not this repository's.
    (env,) = unanswered
    assert env['PGCONNECT_TIMEOUT'] == str(table.CONNECT_TIMEOUT)
    assert table.CONNECT_TIMEOUT < pulumi_cli.TIMEOUT


def test_a_checkout_with_no_bundle_is_refused_before_anything_runs(repository: Repository) -> None:
    # The run's hooks connect with the bundle and the driver reads the backend
    # through it, so a run without one would fail only after it had written.
    shutil.rmtree(workstation.slots(repository.checkout) / stack_environment.BUNDLE_SLOT)
    fake = FakePulumi(printed=_planned(*_address('ocid1.privateip.box')))
    run = _open(STATE_BACKEND, repository.checkout, pulumi=fake, base=AMBIENT)

    for act in (run.plan, lambda: run.up(yes=True)):
        with pytest.raises(table.StateError) as refusal:
            _ = act()
        assert _writes_the_operator_bundle(refusal.value)
    assert fake.streamed == []


def test_a_replacement_that_names_nothing_moved_says_so_rather_than_inventing_a_reason(repository: Repository) -> None:
    # The provider replaces the box and the events name no digest and no
    # input: the refusal says that, and sends the operator to the plan.
    steps = [
        {
            'resourcePreEvent': {
                'metadata': {
                    'op': op,
                    'urn': INSTANCE_URN,
                    'type': INSTANCE_TYPE,
                    'old': {'inputs': {appliance.BILL_OF_MATERIALS: BEFORE}},
                    'new': None if op == 'delete-replaced' else {'inputs': {appliance.BILL_OF_MATERIALS: BEFORE}},
                }
            }
        }
        for op in ('delete-replaced', 'replace', 'create-replacement')
    ]
    printed = _planned(*steps, *_address('ocid1.privateip.box'))
    fake = FakePulumi(printed=printed)

    assert _appliance(repository, fake).up(yes=True) == driver.PLANNED

    assert fake.ups() == []
    assert _moved(printed) == [appliance.Moved.UNNAMED]


# --------------------------------------------------------------------------
# A committed checkpoint lands.
# --------------------------------------------------------------------------

#: The box a case's `main` records, and the box its write records instead: a
#: replacement, whose id moved.
BOX_ID = 'box-1'
BOX = {'urn': 'urn:box', 'id': BOX_ID, 'inputs': {}, 'outputs': {'plain': 'an identifier'}}
NEW_BOX = {**BOX, 'id': 'box-2'}
#: A passed-through command that writes, as a case runs it.
WRITE = ['up', '--yes', '--skip-preview']


def _writing(repository: Repository, committed: str) -> tuple[driver.Run, FakePulumi, FakeVcs, FakeForge]:
    """A run of `committed` whose write replaces the box `main` records, landing through fakes a case adjusts."""
    _ = _checkpoint(repository.checkout, [BOX])
    fake = FakePulumi(exports=[_export([BOX]), _export([NEW_BOX])])
    fake.effect = _write_run(repository.checkout, fake, [NEW_BOX])
    vcs = FakeVcs(repository.checkout)
    forge = FakeForge()
    run = _open(committed, repository.checkout, pulumi=fake, base=AMBIENT, vcs=vcs, forge=forge)
    return run, fake, vcs, forge


def _land_named(refusal: str, stack: str) -> bool:
    """Whether a refusal names, as a command the command line runs as written, the landing of `stack` under `ISSUE`."""
    for command in _named_commands(Exception(refusal)):
        if command[:1] == ['operator-stack']:
            parsed = cli.build_parser().parse_args(command[1:])
            if (parsed.stack, parsed.command, parsed.issue) == (stack, 'land', ISSUE):
                return True
    return False


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


def test_a_write_lands_its_checkpoint_on_main_and_prints_the_pull_request(
    repository: Repository, committed: str, capsys: pytest.CaptureFixture[str]
) -> None:
    run, _, vcs, forge = _writing(repository, committed)

    assert run.passthrough(WRITE) == driver.NOTHING_PLANNED

    # A commit on the forge's main, of the checkpoint alone, as the working
    # copy holds it.
    path = stack_environment.checkpoint(repository.checkout, committed)
    assert path is not None
    relative = path.relative_to(repository.checkout).as_posix()
    ((parent, paths, _),) = vcs.committed
    assert parent == _git('ls-remote', 'origin', 'refs/heads/main', cwd=repository.checkout).split()[0]
    assert paths == [relative]
    assert vcs.files[relative] == path.read_bytes()
    assert vcs.pushes == 1
    # Its pull request, from the stack's branch, in the form a pull request's
    # description takes, sweeping for the id that left the state.
    ((branch, _, body),) = forge.opened
    assert branch == stack_environment.landing_branch(committed)
    assert prbody.lint(body, issue=ISSUE, closes=False) == []
    (swept,) = prcheck.patterns(body)
    assert swept.control == BOX_ID
    assert swept.control is not None and re.search(swept.text, swept.control)
    printed = capsys.readouterr().out
    assert LANDED.commit in printed
    assert LANDED_URL in printed


@pytest.mark.parametrize('cannot', ['no issue', 'the issue is closed', 'no push rights', 'the dry run is refused'])
def test_a_write_whose_checkpoint_could_not_land_is_refused_before_pulumi_starts(
    repository: Repository, committed: str, cannot: str
) -> None:
    run, fake, vcs, forge = _writing(repository, committed)
    match cannot:
        case 'no issue':
            run.issue = None
        case 'the issue is closed':
            forge.open_issues = set()
        case 'no push rights':
            forge.pushes = False
        case _:
            vcs.failing.add('push_allowed')

    for write in (lambda: run.up(yes=True), lambda: run.passthrough(WRITE)):
        with pytest.raises(Refused):
            _ = write()
    assert fake.envs == [], 'pulumi started for a checkpoint that could not land'
    assert vcs.committed == []
    # `plan` writes nothing, and asks none of it.
    assert run.plan() == driver.NOTHING_PLANNED


@pytest.mark.parametrize('status', [0, 2, 255], ids=['applied', 'pulumi answered 2', 'failed'])
@pytest.mark.parametrize(('failing', 'made'), [('commit', False), ('push', True), ('pull request', True)])
def test_a_write_whose_checkpoint_does_not_land_exits_5_naming_how_it_lands(
    repository: Repository, committed: str, caplog: pytest.LogCaptureFixture, status: int, failing: str, made: bool
) -> None:
    run, fake, vcs, forge = _writing(repository, committed)
    fake.code = status
    if failing == 'pull request':
        forge.failing = True
    else:
        vcs.failing.add(failing)

    assert run.passthrough(WRITE) == driver.NOT_LANDED

    refusal = _errors(caplog)[-1]
    assert _land_named(refusal, committed), refusal
    # The commit, where it was made, by both its ids.
    assert (LANDED.change in refusal and LANDED.commit in refusal) is made
    assert not checkpoint.record(repository.checkout, committed).exists()


def test_a_restore_owed_is_the_answer_over_a_checkpoint_that_did_not_land(
    repository: Repository, caplog: pytest.LogCaptureFixture
) -> None:
    path = repository.checkout / stack_environment.CHECKPOINTS / '.pulumi' / 'stacks' / 'p' / f'{STATE_BACKEND}.json'
    path.parent.mkdir(parents=True)

    def recorded(resources: list[dict[str, Any]]) -> None:
        latest = {'manifest': {'time': 't0'}, 'resources': resources}
        _ = path.write_text(json.dumps({'version': 3, 'checkpoint': {'stack': STATE_BACKEND, 'latest': latest}}))

    recorded([])
    fake = FakePulumi(
        printed=_planned(*_replacement(), *_address('ocid1.privateip.box')), exports=[_export([]), _export([BOX])]
    )
    fake.effect = lambda _args: recorded([BOX])
    gate = appliance.Gate(served=Backend(stacks=[]).served, now=lambda: NOW)
    run = _open(STATE_BACKEND, repository.checkout, pulumi=fake, base=AMBIENT, gate=gate, forge=FakeForge(failing=True))

    assert run.up(yes=True, force=True) == driver.RESTORE_OWED
    # The landing's remedy is still the run's last line.
    assert _land_named(_errors(caplog)[-1], STATE_BACKEND)


@pytest.mark.parametrize('failing', ['commit', 'push', 'pull request'])
def test_land_finishes_a_landing_once_however_often_it_runs(
    repository: Repository, committed: str, capsys: pytest.CaptureFixture[str], failing: str
) -> None:
    run, _, vcs, forge = _writing(repository, committed)
    if failing == 'pull request':
        forge.failing = True
    else:
        vcs.failing.add(failing)
    assert run.passthrough(WRITE) == driver.NOT_LANDED
    vcs.failing.clear()
    forge.failing = False

    assert run.land() == driver.NOTHING_PLANNED
    assert run.land() == driver.NOTHING_PLANNED

    assert len(vcs.committed) == 1
    assert vcs.pushes == 1
    ((_, _, body),) = forge.opened
    assert prbody.lint(body, issue=ISSUE, closes=False) == []
    assert capsys.readouterr().out.count(LANDED_URL) == 2


@pytest.mark.parametrize('found', ['a failed check stands', 'the checks find a secret'])
def test_land_publishes_nothing_the_checks_would_refuse(repository: Repository, committed: str, found: str) -> None:
    run, fake, vcs, forge = _writing(repository, committed)
    # main holds the box, and the working copy a checkpoint no run of this
    # case wrote.
    leaked = {**NEW_BOX, 'outputs': {'plain': TOKEN}}
    _ = _checkpoint(repository.checkout, [leaked])
    fake.exports = [_export([leaked])]
    if found == 'a failed check stands':
        _ = checkpoint.record(repository.checkout, committed).write_text('urn:box outputs.plain: in the clear\n')
    else:
        fake.config = {'probe:token': {'value': TOKEN, 'secret': True}}

    with pytest.raises(Refused):
        _ = run.land()

    assert vcs.committed == []
    assert vcs.pushes == 0
    assert forge.opened == []


@pytest.mark.parametrize('stands', ['a bookmark the forge lacks', 'a branch on the forge', 'a checkpoint main lacks'])
def test_a_write_while_a_landing_stands_is_refused_and_plan_names_it(
    repository: Repository, committed: str, caplog: pytest.LogCaptureFixture, stands: str
) -> None:
    run, fake, vcs, forge = _writing(repository, committed)
    match stands:
        case 'a bookmark the forge lacks':
            vcs.local = LANDED
        case 'a branch on the forge':
            vcs.forge = LANDED.commit
            forge.pulls[stack_environment.landing_branch(committed)] = LANDED_URL
        case _:
            _ = _checkpoint(repository.checkout, [NEW_BOX])

    for write in (lambda: run.up(yes=True), lambda: run.passthrough(WRITE)):
        with pytest.raises(manual_run.CheckRefused) as refused:
            _ = write()
        if stands == 'a branch on the forge':
            assert LANDED_URL in str(refused.value)
        else:
            assert _land_named(str(refused.value), committed), str(refused.value)
    assert fake.envs == [], 'pulumi started while a landing stood'

    caplog.clear()
    assert run.plan() == driver.NOTHING_PLANNED
    assert [record for record in caplog.records if record.levelno == logging.WARNING]


@needs_jj
@pytest.mark.parametrize('first', [False, True], ids=['main holds a checkpoint', 'the first landing'])
def test_the_real_landing_is_a_commit_on_main_beside_the_working_copy(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch, first: bool
) -> None:
    monkeypatch.setenv('JJ_USER', 'probe')
    monkeypatch.setenv('JJ_EMAIL', 'probe@example.invalid')
    checkout = repository.checkout
    meta = checkout / landing.META
    if not first:
        _ = _checkpoint(checkout, [BOX])
        meta.parent.mkdir(parents=True, exist_ok=True)
        _ = meta.write_text('version: 1\n')
        _ = _git('add', stack_environment.CHECKPOINTS, cwd=checkout)
        _ = _git('commit', '-q', '-m', 'a checkpoint on main', cwd=checkout)
        _ = _git('push', '-q', 'origin', 'main', cwd=checkout)
    _ = _jj('git', 'init', '--colocate', cwd=checkout)
    main = _git('ls-remote', 'origin', 'refs/heads/main', cwd=checkout).split()[0]
    # The operator's own work, described in `@-`, and the run's checkpoint in `@`.
    _ = (checkout / 'work.txt').write_text("the operator's own work\n")
    _ = _jj('describe', '-m', 'work of the operator', cwd=checkout)
    _ = _jj('new', cwd=checkout)
    path = _checkpoint(checkout, [NEW_BOX])
    meta.parent.mkdir(parents=True, exist_ok=True)
    _ = meta.write_text('version: 1\n')
    written = path.read_bytes()
    relative = path.relative_to(checkout).as_posix()
    forge = FakeForge()
    lands = landing.Landing(committed, checkout, landing.Jj(checkout), forge)

    landed = lands.publish(main, ISSUE, command='up', status=0)

    assert landed is not None
    branch = stack_environment.landing_branch(committed)
    assert _git('ls-remote', 'origin', f'refs/heads/{branch}', cwd=checkout).split()[0] == landed.commit
    assert _git('rev-parse', f'{landed.commit}^', cwd=checkout).strip() == main
    changed = _git('diff', '--name-only', main, landed.commit, cwd=checkout).split()
    assert sorted(changed) == sorted([relative, *([landing.META] if first else [])])
    assert _git('show', f'{landed.commit}:{relative}', cwd=checkout).encode() == written
    # The working copy keeps its files, and the operator's work stays off the branch.
    assert path.read_bytes() == written
    assert (checkout / 'work.txt').is_file()
    ((_, _, body),) = forge.opened
    assert prbody.lint(body, issue=ISSUE, closes=False) == []

    # Landing again finds the landing there: no second commit, push or pull request.
    assert lands.land(main, ISSUE, check=lambda: None) == landed
    assert lands.vcs.bookmark(branch) == landing.Commit(
        change=_jj('log', '--no-graph', '-r', landed.commit, '-T', 'change_id', cwd=checkout), commit=landed.commit
    )
    assert len(forge.opened) == 1


@needs_jj
def test_the_real_push_of_a_branch_the_forge_holds_is_refused_naming_the_other_commit(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('JJ_USER', 'probe')
    monkeypatch.setenv('JJ_EMAIL', 'probe@example.invalid')
    checkout = repository.checkout
    branch = stack_environment.landing_branch(committed)
    # Another run's landing reached the forge first, from the other clone.
    _ = (repository.other / 'theirs.txt').write_text('another run\n')
    _ = _git('add', 'theirs.txt', cwd=repository.other)
    _ = _git('commit', '-q', '-m', 'another run', cwd=repository.other)
    _ = _git('push', '-q', 'origin', f'HEAD:refs/heads/{branch}', cwd=repository.other)
    theirs = _git('rev-parse', 'HEAD', cwd=repository.other).strip()
    _ = _jj('git', 'init', '--colocate', cwd=checkout)
    main = _git('ls-remote', 'origin', 'refs/heads/main', cwd=checkout).split()[0]
    _ = _checkpoint(checkout, [NEW_BOX])

    with pytest.raises(landing.NotLanded) as refused:
        _ = landing.Landing(committed, checkout, landing.Jj(checkout), FakeForge()).publish(
            main, ISSUE, command='up', status=0
        )

    assert theirs in str(refused.value)
    assert _git('ls-remote', 'origin', f'refs/heads/{branch}', cwd=checkout).split()[0] == theirs


def test_a_forge_the_real_dry_run_cannot_push_to_is_refused(repository: Repository) -> None:
    checkout = repository.checkout
    main = _git('rev-parse', 'HEAD', cwd=checkout).strip()
    vcs = landing.Jj(checkout)
    vcs.push_allowed(main, 'checkpoint-probe')

    _ = _git('remote', 'set-url', 'origin', str(checkout.parent / 'no-such-forge.git'), cwd=checkout)
    with pytest.raises(landing.VcsError):
        vcs.push_allowed(main, 'checkpoint-probe')


@pytest.mark.parametrize('path', ['the checks failed', 'the run stopped before its checks'])
def test_a_write_over_an_unchecked_write_runs_checks_again_and_lands(
    repository: Repository, committed: str, path: str
) -> None:
    run, fake, vcs, _ = _writing(repository, committed)
    written = stack_environment.checkpoint(repository.checkout, committed)
    assert written is not None
    if path == 'the checks failed':
        leaked = {**NEW_BOX, 'outputs': {'plain': TOKEN}}
        fake.effect = _write_run(repository.checkout, fake, [leaked])
        fake.config = {'probe:token': {'value': TOKEN, 'secret': True}}
        assert run.passthrough(WRITE) == driver.FAILED
        fake.config = {}
        fake.effect = _write_run(repository.checkout, fake, [NEW_BOX])
    else:
        fake.failing_export = 2
        with pytest.raises(pulumi_cli.PulumiRefused):
            _ = run.passthrough(WRITE)
        fake.failing_export = None
    record = checkpoint.record(repository.checkout, committed)
    assert record.is_file()
    assert written.read_bytes() != vcs.main[written.relative_to(repository.checkout).as_posix()]
    fake.exports = [_export([NEW_BOX])]

    assert run.up(yes=True) == driver.NOTHING_PLANNED

    assert not record.exists()
    assert len(vcs.committed) == 1


@dataclass(frozen=True)
class Interleaved(landing.Jj):
    """The real repository, with another run's step made once, right after this run's `jj new` returns."""

    between: Callable[[list[str]], None] = field(default=lambda _command: None)
    fired: list[bool] = field(default_factory=list[bool])

    def _run(self, command: Sequence[str], *, text: bool = True) -> sp.CompletedProcess[Any]:
        done = super()._run(command, text=text)
        if 'new' in command and '--no-edit' in command and not self.fired:
            self.fired.append(True)
            self.between(list(command))
        return done


def _jj_landing(repository: Repository, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    """A colocated checkout whose working copy holds a checkpoint main does not, and the forge's main."""
    monkeypatch.setenv('JJ_USER', 'probe')
    monkeypatch.setenv('JJ_EMAIL', 'probe@example.invalid')
    checkout = repository.checkout
    _ = _jj('git', 'init', '--colocate', cwd=checkout)
    _ = _checkpoint(checkout, [NEW_BOX])
    return checkout, _git('ls-remote', 'origin', 'refs/heads/main', cwd=checkout).split()[0]


def _empty_children(checkout: Path, main: str) -> list[str]:
    return _jj(
        'log', '--no-graph', '-r', f'children({main}) & empty()', '-T', 'change_id ++ "\\n"', cwd=checkout
    ).split()


@needs_jj
def test_a_real_landing_takes_the_change_its_own_jj_new_made(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another run of the same stack, on the same day, with the same
    # difference, makes a change with the same message between this run's
    # `jj new` and its restore.
    checkout, main = _jj_landing(repository, monkeypatch)
    theirs: list[str] = []

    def another_jj_new(command: list[str]) -> None:
        message = command[command.index('-m') + 1]
        before = set(_empty_children(checkout, main))
        _ = _jj('new', main, '--no-edit', '-m', message, cwd=checkout)
        theirs.extend(set(_empty_children(checkout, main)) - before)

    vcs = Interleaved(checkout, between=another_jj_new)

    landed = landing.Landing(committed, checkout, vcs, FakeForge()).publish(main, ISSUE, command='up', status=0)

    assert landed is not None
    (other,) = theirs
    # The other run's change is still its own: empty, and not the one landed.
    assert other in _empty_children(checkout, main)
    assert _jj('log', '--no-graph', '-r', other, '-T', 'commit_id', cwd=checkout) != landed.commit


@dataclass
class Together:
    """Two landings held to running together: neither creates its bookmark until the other is about to, or waits for its end."""

    #: Each landing's `jj bookmark create`, each pull request opened, and each
    #: lock taken after a wait for it, in the order they came.
    steps: list[str] = field(default_factory=list[str])
    met: threading.Event = field(default_factory=threading.Event)

    def creates(self) -> None:
        self.steps.append('create')
        if self.steps.count('create') == 2:
            self.met.set()
        assert self.met.wait(timeout=30), 'the other landing neither reached its bookmark nor waited for this one'

    def flock(self, held: int, operation: int, *, real: Callable[[int, int], None] = fcntl.flock) -> None:
        """`fcntl.flock`, which a landing calls without `LOCK_NB` only once it found the lock taken."""
        if not operation & fcntl.LOCK_NB:
            self.met.set()
        real(held, operation)
        if not operation & fcntl.LOCK_NB:
            self.steps.append('locked')


@dataclass(frozen=True)
class MeetingJj(landing.Jj):
    """The real repository, whose `jj bookmark create` waits for the other landing (`Together`)."""

    together: Together = field(kw_only=True)

    def _run(self, command: Sequence[str], *, text: bool = True) -> sp.CompletedProcess[Any]:
        if 'bookmark' in command:
            self.together.creates()
        return super()._run(command, text=text)


@dataclass
class MeetingForge(FakeForge):
    """The forge both landings open their pull request on, each still holding `lock` as it does."""

    together: Together = field(kw_only=True)
    lock: Path = field(kw_only=True)

    def open_pull_request(self, *, branch: str, title: str, body: Path) -> str:
        self.together.steps.append('pull request')
        with self.lock.open() as another, pytest.raises(BlockingIOError):
            fcntl.flock(another.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return super().open_pull_request(branch=branch, title=title, body=body)


@needs_jj
def test_of_two_real_landings_started_together_one_lands_and_the_other_is_refused_naming_it(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, main = _jj_landing(repository, monkeypatch)
    branch = stack_environment.landing_branch(committed)
    together = Together()
    monkeypatch.setattr(fcntl, 'flock', together.flock)
    lock = Path(_jj('git', 'root', cwd=checkout).strip()) / landing.LOCK
    forge = MeetingForge(together=together, lock=lock)
    lands = landing.Landing(committed, checkout, MeetingJj(checkout, together=together), forge)

    def run() -> landing.Landed | landing.NotLanded | None:
        try:
            return lands.publish(main, ISSUE, command='up', status=0)
        except landing.NotLanded as refusal:
            return refusal

    with ThreadPoolExecutor(2) as pool:
        ended = [started.result() for started in [pool.submit(run), pool.submit(run)]]

    # Whichever was first was done before the other had the lock.
    assert together.steps == ['create', 'pull request', 'locked', 'create']
    (landed,) = [end for end in ended if isinstance(end, landing.Landed)]
    (refused,) = [end for end in ended if isinstance(end, landing.NotLanded)]
    assert landed.commit in str(refused)
    # The bookmark and the forge's branch are the one that landed. The other's
    # change, which its restore had already filled, is abandoned: main has no
    # child but the landed commit and `@`.
    assert _git('ls-remote', 'origin', f'refs/heads/{branch}', cwd=checkout).split()[0] == landed.commit
    assert landing.Jj(checkout).bookmark(branch) == landing.Commit(
        change=_jj('log', '--no-graph', '-r', landed.commit, '-T', 'change_id', cwd=checkout), commit=landed.commit
    )
    assert (
        _jj('log', '--no-graph', '-r', f'children({main}) ~ {landed.commit} ~ @', '-T', 'change_id', cwd=checkout) == ''
    )
    # What the refusal names, `land`, finds the one that landed.
    assert _land_named(str(refused), committed)
    assert lands.land(main, ISSUE, check=lambda: None) == landed


@needs_jj
def test_a_landing_in_another_workspace_of_the_repository_waits_for_the_lock(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    checkout, _ = _jj_landing(repository, monkeypatch)
    other = checkout.parent / 'second-workspace'
    _ = _jj('workspace', 'add', '-r', 'main', str(other), cwd=checkout)
    caplog.set_level(logging.INFO)
    first = ExitStack()
    first.enter_context(landing.Jj(checkout).alone())
    waited: list[str] = []

    def flock(held: int, operation: int, *, real: Callable[[int, int], None] = fcntl.flock) -> None:
        if not operation & fcntl.LOCK_NB:
            waited.append(caplog.messages[-1])
            first.close()
        real(held, operation)

    monkeypatch.setattr(fcntl, 'flock', flock)
    with landing.Jj(other).alone():
        pass
    assert waited, 'a landing in a second workspace took the lock while one in the first held it'
    # What the operator is told names the process to look for.
    assert str(os.getpid()) in waited[0]


@needs_jj
@pytest.mark.parametrize('pushed', [True, False], ids=['on the forge', 'on the bookmark alone'])
def test_a_real_landing_of_another_checkpoint_than_the_one_landing_is_refused_naming_the_reconcile(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch, pushed: bool
) -> None:
    # Two runs from one base, in two workspaces, that both passed the check a
    # run makes before it writes. The first one's push may have failed.
    checkout, main = _jj_landing(repository, monkeypatch)
    other = checkout.parent / 'second-workspace'
    _ = _jj('workspace', 'add', '-r', 'main', str(other), cwd=checkout)
    path = _checkpoint(other, [NEW_BOX], time='t1')
    forge = FakeForge()
    landed = landing.Landing(committed, checkout, landing.Jj(checkout), forge).publish(
        main, ISSUE, command='up', status=0
    )
    assert landed is not None
    if not pushed:
        _ = _git('push', '-q', 'origin', f':refs/heads/{landed.branch}', cwd=repository.other)
        forge.pulls.clear()
    second = landing.Landing(committed, other, landing.Jj(other), forge)

    for lands in (
        lambda: second.publish(main, ISSUE, command='up', status=0),
        lambda: second.land(main, ISSUE, check=lambda: None),
    ):
        with pytest.raises(landing.NotLanded) as refused:
            _ = lands()
        assert landed.commit in str(refused.value)
        assert (LANDED_URL in str(refused.value)) == pushed
        assert ['jj', 'restore', '--from', 'main@origin', str(path.relative_to(other))] in _named_commands(
            refused.value
        )
        assert not _land_named(str(refused.value), committed)


@needs_jj
@pytest.mark.parametrize('merged', ['another run', 'another change', 'another change before the first landing'])
def test_a_real_bookmark_that_land_refuses_over_is_cleared_by_what_the_refusal_names(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch, merged: str
) -> None:
    # A run's commit never reached the forge, `main` moved past the base it
    # stands on, and the working copy holds `main`'s checkpoint, or none where
    # the run's is the stack's first.
    def merge(resources: list[dict[str, Any]], time: str) -> None:
        theirs = _checkpoint(repository.other, resources, time=time)
        _ = _git('add', '-f', str(theirs), cwd=repository.other)
        _ = _git('commit', '-q', '-m', 'a landed checkpoint', cwd=repository.other)
        _ = _git('push', '-q', 'origin', 'main', cwd=repository.other)

    if merged != 'another change before the first landing':
        merge([BOX], 't0')
        repository.fetch()
        _ = _git('reset', '-q', '--hard', 'origin/main', cwd=repository.checkout)
    checkout, main = _jj_landing(repository, monkeypatch)
    lands = landing.Landing(committed, checkout, landing.Jj(checkout), FakeForge())
    url = _git('remote', 'get-url', 'origin', cwd=checkout).strip()
    _ = _git('remote', 'set-url', 'origin', str(checkout.parent / 'no-such-forge.git'), cwd=checkout)
    with pytest.raises(landing.NotLanded):
        _ = lands.publish(main, ISSUE, command='up', status=0)
    _ = _git('remote', 'set-url', 'origin', url, cwd=checkout)
    if merged == 'another run':
        merge([BOX], 't1')
    else:
        repository.advance_the_forge()
    _ = _jj('git', 'fetch', cwd=checkout)
    _ = _jj('new', 'main@origin', cwd=checkout)
    main = manual_run.forge_main(checkout)

    with pytest.raises(Refused) as refused:
        _ = lands.land(main, ISSUE, check=lambda: None)
    named = {tuple(command[:2]): command[1:] for command in _named_commands(refused.value)}

    if merged == 'another run':
        # The commit cannot merge beside the one that landed, so it is not
        # pushed with its own checkpoint in the working copy either.
        ours = landing.Jj(checkout).bookmark(lands.branch)
        assert ours is not None
        keep_ours = ('restore', '--from', ours.commit, *named['jj', 'restore'][3:])
        _ = _jj(*keep_ours, cwd=checkout)
        with pytest.raises(Refused):
            _ = lands.land(main, ISSUE, check=lambda: None)
        # Off the bookmark, `main`'s side leaves nothing to land and lets the
        # next write start, and the commit's lands on the `main` that moved.
        _ = _jj(*named['jj', 'bookmark'], cwd=checkout)
        _ = _jj(*named['jj', 'restore'], cwd=checkout)
        assert lands.land(main, ISSUE, check=lambda: None) is None
        assert lands.standing(main, ISSUE, unchecked=False) is None
        _ = _jj(*keep_ours, cwd=checkout)
        landed = lands.land(main, ISSUE, check=lambda: None)
        assert landed is not None
        assert _git('rev-parse', f'{landed.commit}^', cwd=checkout).strip() == main
    else:
        _ = _jj(*named['jj', 'restore'], cwd=checkout)
        landed = lands.land(main, ISSUE, check=lambda: None)
        assert landed is not None
        assert _git('ls-remote', 'origin', f'refs/heads/{landed.branch}', cwd=checkout).split()[0] == landed.commit


@needs_jj
def test_a_real_landing_over_a_stale_remote_bookmark_names_the_fetch_that_clears_it(
    repository: Repository, committed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An earlier landing is pushed, its bookmark goes with its abandoned
    # commit, and the forge deletes the branch, none of it fetched.
    checkout, main = _jj_landing(repository, monkeypatch)
    branch = stack_environment.landing_branch(committed)
    earlier = landing.Landing(committed, checkout, landing.Jj(checkout), FakeForge()).publish(
        main, ISSUE, command='up', status=0
    )
    assert earlier is not None
    _ = _jj('abandon', earlier.commit, cwd=checkout)
    _ = _git('push', '-q', 'origin', f':refs/heads/{branch}', cwd=repository.other)
    lands = landing.Landing(committed, checkout, landing.Jj(checkout), FakeForge())
    assert lands.standing(main, ISSUE, unchecked=True) is None

    with pytest.raises(landing.NotLanded) as refused:
        _ = lands.publish(main, ISSUE, command='up', status=0)

    assert ['jj', 'git', 'fetch'] in _named_commands(refused.value)
    assert _land_named(str(refused.value), committed)
    # What it names is what clears it.
    _ = _jj('git', 'fetch', cwd=checkout)
    landed = lands.land(main, ISSUE, check=lambda: None)
    assert landed is not None
    assert _git('ls-remote', 'origin', f'refs/heads/{branch}', cwd=checkout).split()[0] == landed.commit
