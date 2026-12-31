"""The ZeroTier action installs, joins, installs the routes it is given and waits for its targets, each ending in its own error.

The action's install and waits run against one wall-clock deadline set by its
first step, so the install and the waits share one budget, and the deadline has
to pass early enough that a step's own error -- which names what it waited for
and how long -- prints before the caller's cap ends the step without one. The
first cases hold that relation between the deadline the action declares and
every cap a workflow puts on a step that uses it, both read out of the files
and neither restated.

The install and waits are `zt_reading`'s `install`, `join`, `install-routes`
and `wait`, and the cases run them against a host that stands in for the
runner: a clock that moves only when a wait sleeps or a drop times out, HTTP
fetches answered from in-memory bytes, commands answered as GPG, `dpkg-deb`,
the ZeroTier service and the kernel answer them, and targets that accept a
connection from a given attempt on.

Every job that joins takes the join's reading again as its last step when it
fails, and the last cases find those jobs in the workflows and run that step
after the action's own reading, as the runner would.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import process_sessions
import pytest
from peer_listings import PEERS, addresses, peer, zerotier_stand_ins
from workflow_files import GITHUB, github_name, mapping, read_workflow, workflow_jobs, workflows_and_actions

from kluster import conventions
from kluster.lib import Refused
from kluster.scripts import zt_reading

ACTION = GITHUB / 'actions' / 'zerotier' / 'action.yml'
#: How a step names this action in `uses:`.
USES = './.github/actions/zerotier'
#: How far inside a caller's cap the deadline must pass: what the wait step
#: runs once the deadline has passed -- one last connect attempt and the
#: listings, each under its own `timeout` -- has to end in the step's error
#: before the cap ends the step.
HEADROOM_SECONDS = 60
#: GitHub's ceiling for a job on a hosted runner, and so the cap a step under a
#: job with no bound of its own runs to.
HOSTED_JOB_LIMIT_MINUTES = 360
#: The clock reference a waiting step's `DEADLINE` is written as.
CLOCK = re.compile(r'^\$\{\{\s*steps\.([\w-]+)\.outputs\.deadline\s*\}\}$')


def _steps() -> list[dict[str, object]]:
    runs = mapping(read_workflow(ACTION).get('runs'), 'zerotier runs:')
    return [mapping(step, 'zerotier step') for step in cast('list[object]', runs.get('steps'))]


def _step(name: str) -> tuple[dict[str, str], str]:
    """The environment and script of the step named `name`."""
    (step,) = (step for step in _steps() if step.get('name') == name)
    env = mapping(step.get('env', {}), f'the {name!r} step env:')
    return {key: str(value) for key, value in env.items()}, str(step.get('run'))


def _deadline() -> int:
    """The seconds the clock step gives the join, from its own start."""
    env, _ = _step("Start the join's clock")
    return int(env['JOIN_DEADLINE'])


def _caps() -> dict[str, int]:
    """Every step that uses the action, as `<file>: <job>: step <n>`, with the minutes it may run.

    The smaller of the step's own `timeout-minutes` and its job's, since either
    bound ends the step; the hosted runner's ceiling stands in for one that is
    not set.
    """
    caps: dict[str, int] = {}
    for path in workflows_and_actions():
        if path.parent.name != 'workflows':
            continue
        for name, job in workflow_jobs(read_workflow(path), github_name(path)).items():
            for index, step in enumerate(cast('list[object]', job.get('steps', []))):
                step = mapping(step, f'{github_name(path)}: {name} step {index}')
                if step.get('uses') != USES:
                    continue
                where = f'{github_name(path)}: {name}: step {index}'
                bounds = (
                    step.get('timeout-minutes', HOSTED_JOB_LIMIT_MINUTES),
                    job.get('timeout-minutes', HOSTED_JOB_LIMIT_MINUTES),
                )
                for bound in bounds:
                    assert isinstance(bound, int), f'{where}: timeout-minutes is {bound!r}'
                caps[where] = min(cast('tuple[int, int]', bounds))
    return caps


def test_the_wait_deadline_passes_inside_every_callers_cap() -> None:
    caps = _caps()
    deadline = _deadline()

    # A read that stopped finding callers would pass the loop below on nothing.
    assert caps, f'no workflow step uses {USES}'

    too_tight = {
        where: f'{cap} min, against a {deadline} s deadline and {HEADROOM_SECONDS} s of headroom'
        for where, cap in caps.items()
        if deadline + HEADROOM_SECONDS > cap * 60
    }
    assert too_tight == {}, too_tight


def test_no_composite_action_uses_the_zerotier_action() -> None:
    """The caps read above are a workflow step's; a composite step carries none, so a caller there goes unread."""
    nested = [
        github_name(path)
        for path in workflows_and_actions()
        if path.parent.name != 'workflows' and path != ACTION and USES in path.read_text()
    ]
    assert nested == []


def test_every_wait_reads_the_deadline_the_actions_first_step_sets() -> None:
    """The install and waits share the deadline only if the clock every bounded step reads starts before them."""
    waiting = [step for step in _steps() if 'DEADLINE' in mapping(step.get('env', {}), 'a step env:')]
    # A read that stopped finding the steps would pass the loop below on nothing.
    assert {step.get('name') for step in waiting} >= {
        'Install ZeroTier',
        'Install the member identity',
        "Install the run's routes",
        'Wait for the target',
    }
    for step in waiting:
        reference = str(mapping(step.get('env'), 'a step env:')['DEADLINE'])
        clock = CLOCK.match(reference)
        assert clock, f'{step.get("name")}: DEADLINE is {reference!r}, not a step output'
        assert _steps()[0].get('id') == clock.group(1), step.get('name')


#: An instant the fake clock starts at, in seconds since the epoch as the clock step writes one.
START = 1_800_000_000.0
#: A deadline the waits have the action's whole budget under.
AHEAD = START + 240
#: What a command the case has no answer for answers: an exit of 0 and no output.
SILENT = (0, '')


def _no_fetch(url: str, _bound: float) -> bytes:
    raise AssertionError(f'unexpected fetch of {url}')


@dataclass
class Host:
    """The runner the script runs on: a clock that moves only when a wait sleeps, and every command, fetch and connect made.

    `answer` answers each command, given as its words joined by spaces, with
    its exit and output, and `complaints` names the error output of any that
    prints one. `tee` echoes what it is handed, as the real one does. `fetch`
    answers each URL with its bytes (raising by default so tests that do not
    expect HTTP never touch the network). A target accepts a connection from
    the attempt `answers_from` names on, counting from 1; a target it does not
    name never does. A failed attempt at a target in `drops` takes its whole
    bound, as a connect to a host that drops the packets does, where a refused
    one ends at once.
    """

    answer: Callable[[str], tuple[int, str]] = lambda _: SILENT
    complaints: dict[str, str] = field(default_factory=dict[str, str])
    fetch: Callable[[str, float], bytes] = _no_fetch
    answers_from: dict[str, int] = field(default_factory=dict[str, int])
    drops: frozenset[str] = frozenset()
    now: float = START
    commands: list[str] = field(default_factory=list[str])
    urls: list[str] = field(default_factory=list[str])
    tried: Counter[str] = field(default_factory=Counter[str])
    probe_bounds: list[tuple[str, float]] = field(default_factory=list[tuple[str, float]])

    def runner(self) -> zt_reading.Runner:
        def run(argv: Sequence[str], *, bound: float, stdin: str = '') -> subprocess.CompletedProcess[str]:
            command = ' '.join(argv)
            self.commands.append(command)
            code, output = self.answer(command)
            echoed = stdin if argv[1:2] == ['tee'] else ''
            return subprocess.CompletedProcess(list(argv), code, echoed + output, self.complaints.get(command, ''))

        def connects(target: str, bound: float) -> bool:
            self.tried[target] += 1
            self.probe_bounds.append((target, bound))
            first = self.answers_from.get(target)
            answered = first is not None and self.tried[target] >= first
            if not answered and target in self.drops:
                self.now += bound
            return answered

        def sleep(seconds: float) -> None:
            self.now += seconds

        def fetch(url: str, bound: float) -> bytes:
            self.urls.append(url)
            return self.fetch(url, bound)

        return zt_reading.Runner(run=run, connects=connects, now=lambda: self.now, sleep=sleep, fetch=fetch)


def _error(unmet: pytest.ExceptionInfo[Refused]) -> str:
    return str(unmet.value)


@pytest.mark.parametrize(
    'argv',
    [
        [
            'install',
            '--version',
            '1.16.2',
            '--suite',
            'resolute',
            '--fingerprint',
            '74A5E9C458E1A431F1DA57A71657198823E52A61',
            '--repo',
            'https://download.zerotier.com/debian/resolute',
        ],
        ['join', '0123456789abcdef'],
        ['install-routes', '--routes', '192.0.2.3/32 via 198.51.100.1'],
        ['wait', '--every', '192.0.2.3:22', '--any', '192.0.2.4:80'],
    ],
    ids=['install', 'join', 'install-routes', 'wait'],
)
def test_a_wait_with_no_deadline_refuses_by_name_before_it_touches_the_host(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A skipped clock step, or one writing another output name, hands each bounded step an empty `DEADLINE`.

    Read as the epoch it would fail the step at once and blame what it waited
    for: the install, the service, a next hop, a target.
    """
    host = Host()

    status = zt_reading.main([*argv, '--deadline', ''], host.runner())

    assert status == 1
    assert re.fullmatch(r'::error::.*\bclock\b.*\n', capsys.readouterr().out)
    assert host.commands == []
    assert host.urls == []
    assert host.tried == {}


##
## The install
##

INSTALL_FINGERPRINT = '74A5E9C458E1A431F1DA57A71657198823E52A61'
INSTALL_SUBKEY = '41CA9BC62B9FBDC669DB74225A4011580999FBE0'
INSTALL_OTHER_FINGERPRINT = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
INSTALL_SUITE = 'resolute'
INSTALL_VERSION = '1.16.2'
INSTALL_REPO = f'https://download.zerotier.com/debian/{INSTALL_SUITE}'
INSTALL_KEY_URL = zt_reading.ZEROTIER_KEY_URL
INSTALL_DEB_FILENAME = f'pool/main/z/zerotier-one/zerotier-one_{INSTALL_VERSION}_amd64.deb'


def _colons(primaries: Sequence[str], *, subkey: str = INSTALL_SUBKEY) -> str:
    """Synthetic `gpg --show-keys --with-colons` output for `primaries`."""
    lines: list[str] = []
    for fpr in primaries:
        lines.extend(
            [
                f'pub:-:4096:1:{fpr[-16:]}:1464904634:::-:::scESC::::::23::0:',
                f'fpr:::::::::{fpr}:',
                'uid:-::::1464904634::::ZeroTier <contact@zerotier.com>::::::::::0:',
            ]
        )
    if primaries and subkey:
        lines.extend([f'sub:-:4096:1:{subkey[-16:]}:1464904634::::::e::::::23:', f'fpr:::::::::{subkey}:'])
    return '\n'.join(lines) + '\n'


def _validsig(signing_fpr: str, primary_fpr: str) -> str:
    return (
        '[GNUPG:] PLAINTEXT 74 0 \n'
        '[GNUPG:] NEWSIG contact@zerotier.com\n'
        f'[GNUPG:] KEY_CONSIDERED {primary_fpr} 0\n'
        f'[GNUPG:] GOODSIG {primary_fpr[-16:]} ZeroTier <contact@zerotier.com>\n'
        f'[GNUPG:] VALIDSIG {signing_fpr} 2026-05-27 1779899142 0 4 0 1 8 01 {primary_fpr}\n'
    )


def _packages_text(*, version: str = INSTALL_VERSION, filename: str = INSTALL_DEB_FILENAME, deb_sha256: str) -> str:
    other_sha = hashlib.sha256(b'other').hexdigest()
    return (
        'Package: zerotier-one\n'
        'Version: 1.14.2\n'
        'Filename: pool/main/z/zerotier-one/zerotier-one_1.14.2_amd64.deb\n'
        f'SHA256: {other_sha}\n'
        'Description: ZeroTier network service\n'
        ' Continuation line with a colon: https://example.invalid/\n'
        '\n'
        'Package: zerotier-one\n'
        f'Version: {version}\n'
        f'Filename: {filename}\n'
        f'SHA256: {deb_sha256}\n'
        'Description: ZeroTier network service\n'
        ' See https://example.invalid/ for details.\n'
    )


def _inrelease_plain(packages_sha256: str, packages_size: int) -> str:
    other = hashlib.sha256(b'other-index').hexdigest()
    return (
        f'Suite: {INSTALL_SUITE}\n'
        f'Codename: {INSTALL_SUITE}\n'
        'SHA1:\n'
        f' {"0" * 40} {packages_size} {zt_reading.PACKAGES_INDEX}\n'
        'SHA256:\n'
        f' {packages_sha256} {packages_size} {zt_reading.PACKAGES_INDEX}\n'
        f' {other} 620 {zt_reading.PACKAGES_INDEX}.gz\n'
    )


@dataclass
class _InstallScenario:
    host: Host
    extracted_paths: list[Path]
    extracted_bytes: list[bytes]


def _install_scenario(
    *,
    deb_bytes: bytes = b'!<arch>\nfake-deb-payload',
    served_deb_bytes: bytes | None = None,
    deb_filename: str = INSTALL_DEB_FILENAME,
    packages_version: str = INSTALL_VERSION,
    served_packages_bytes: bytes | None = None,
    shown_primaries: Sequence[str] = (INSTALL_FINGERPRINT,),
    decrypt_rc: int = 0,
    decrypt_status: str | None = None,
    inrelease_raw_override: bytes | None = None,
    dpkg_rc: int = 0,
    fetch_override: Callable[[str, float, dict[str, bytes]], bytes] | None = None,
) -> _InstallScenario:
    """Build a pure-memory host for `zt_reading.install`, with consistent hashes unless a case mutates one."""
    deb_sha = hashlib.sha256(deb_bytes).hexdigest()
    packages_bytes = _packages_text(version=packages_version, filename=deb_filename, deb_sha256=deb_sha).encode()
    packages_sha = hashlib.sha256(packages_bytes).hexdigest()
    plain = _inrelease_plain(packages_sha, len(packages_bytes))
    raw_inrelease = (
        f'-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n{plain}'
        '-----BEGIN PGP SIGNATURE-----\nfake-sig\n-----END PGP SIGNATURE-----\n'
    ).encode()
    files: dict[str, bytes] = {
        INSTALL_KEY_URL: b'fake-published-key',
        f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/InRelease': (
            raw_inrelease if inrelease_raw_override is None else inrelease_raw_override
        ),
        f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/{zt_reading.PACKAGES_INDEX}': (
            packages_bytes if served_packages_bytes is None else served_packages_bytes
        ),
        f'{INSTALL_REPO}/{deb_filename}': deb_bytes if served_deb_bytes is None else served_deb_bytes,
    }
    status_output = _validsig(INSTALL_FINGERPRINT, INSTALL_FINGERPRINT) if decrypt_status is None else decrypt_status
    extracted_paths: list[Path] = []
    extracted_bytes: list[bytes] = []

    def answer(command: str) -> tuple[int, str]:
        words = command.split()
        if words[0] == 'gpg':
            if '--show-keys' in words:
                return 0, _colons(shown_primaries)
            if '--decrypt' in words:
                if decrypt_rc == 0:
                    output_path = Path(words[words.index('--output') + 1])
                    output_path.write_text(plain, encoding='utf-8')
                return decrypt_rc, status_output
            return SILENT
        if words[:3] == ['sudo', 'dpkg-deb', '-x']:
            deb_path = Path(words[3])
            extracted_paths.append(deb_path)
            if deb_path.is_file():
                extracted_bytes.append(deb_path.read_bytes())
            return dpkg_rc, ''
        return SILENT

    def fetch(url: str, bound: float) -> bytes:
        if fetch_override is not None:
            return fetch_override(url, bound, files)
        if url not in files:
            raise OSError(f'404 {url}')
        return files[url]

    return _InstallScenario(
        host=Host(answer=answer, fetch=fetch),
        extracted_paths=extracted_paths,
        extracted_bytes=extracted_bytes,
    )


def _run_install(host: Host, *, until: float = AHEAD) -> None:
    zt_reading.install(
        host.runner(),
        version=INSTALL_VERSION,
        suite=INSTALL_SUITE,
        fingerprint=INSTALL_FINGERPRINT,
        repo=INSTALL_REPO,
        until=until,
    )


@pytest.mark.parametrize(
    'signing_fpr',
    [INSTALL_FINGERPRINT, INSTALL_SUBKEY],
    ids=['primary-key-sig', 'subkey-sig-bound-to-primary'],
)
def test_install_verifies_the_chain_extracts_the_deb_and_reloads_systemd(
    signing_fpr: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Valid key, GPG-verified InRelease (primary or subkey), SHA-256 Packages and .deb extract and reload systemd."""
    payload = b'!<arch>\nverified-zerotier-deb'
    scenario = _install_scenario(
        deb_bytes=payload,
        decrypt_status=_validsig(signing_fpr, INSTALL_FINGERPRINT),
    )

    _run_install(scenario.host)

    assert scenario.host.urls == [
        INSTALL_KEY_URL,
        f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/InRelease',
        f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/{zt_reading.PACKAGES_INDEX}',
        f'{INSTALL_REPO}/{INSTALL_DEB_FILENAME}',
    ]
    assert scenario.extracted_bytes == [payload]
    assert len(scenario.extracted_paths) == 1
    assert not scenario.extracted_paths[0].parent.exists(), 'scratch directory was not removed'
    assert scenario.host.commands[-2:] == [
        f'sudo dpkg-deb -x {scenario.extracted_paths[0]} /',
        'sudo systemctl daemon-reload',
    ]
    output = capsys.readouterr().out
    assert f'installing zerotier-one {INSTALL_VERSION}' in output
    assert f'installed zerotier-one {INSTALL_VERSION}' in output


@pytest.mark.parametrize(
    'primaries',
    [(), (INSTALL_OTHER_FINGERPRINT,), (INSTALL_FINGERPRINT, INSTALL_OTHER_FINGERPRINT)],
    ids=['none', 'wrong-key', 'multiple-keys'],
)
def test_install_refuses_a_published_key_whose_primary_fingerprint_does_not_match(
    primaries: tuple[str, ...],
) -> None:
    """Exporting anything other than the one pinned primary fingerprint aborts before fetching InRelease."""
    scenario = _install_scenario(shown_primaries=primaries)

    with pytest.raises(Refused) as unmet:
        _run_install(scenario.host)

    assert INSTALL_FINGERPRINT in _error(unmet), _error(unmet)
    assert scenario.host.urls == [INSTALL_KEY_URL]
    assert scenario.extracted_paths == []


@pytest.mark.parametrize(
    ('decrypt_rc', 'status'),
    [
        (1, '[GNUPG:] BADSIG 1657198823E52A61 ZeroTier\n[GNUPG:] FAILURE gpg-exit 33554433\n'),
        (0, _validsig(INSTALL_OTHER_FINGERPRINT, INSTALL_OTHER_FINGERPRINT)),
        (0, '[GNUPG:] PLAINTEXT 74 0 \n'),
        (0, f'[GNUPG:] EXPSIG 1657198823E52A61 ZeroTier\n{_validsig(INSTALL_FINGERPRINT, INSTALL_FINGERPRINT)}'),
    ],
    ids=['badsig', 'wrong-primary', 'no-validsig', 'expired-sig'],
)
def test_install_refuses_an_invalid_or_wrong_key_inrelease_signature(decrypt_rc: int, status: str) -> None:
    """An invalid, unsigned, expired, or wrong-key InRelease is refused before fetching Packages."""
    scenario = _install_scenario(decrypt_rc=decrypt_rc, decrypt_status=status)

    with pytest.raises(Refused):
        _run_install(scenario.host)

    assert scenario.host.urls == [INSTALL_KEY_URL, f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/InRelease']
    assert scenario.extracted_paths == []


def test_install_parses_only_the_gpg_verified_inrelease_plaintext_ignoring_unsigned_text() -> None:
    """Unsigned SHA256 text wrapped around a signed InRelease is ignored in favor of GPG's verified output."""
    attacker_packages = b'Package: zerotier-one\nVersion: 1.16.2\nFilename: pool/evil.deb\n'
    attacker_sha = hashlib.sha256(attacker_packages).hexdigest()
    injected_raw = (
        f'SHA256:\n {attacker_sha} {len(attacker_packages)} {zt_reading.PACKAGES_INDEX}\n'
        '-----BEGIN PGP SIGNED MESSAGE-----\n'
        'fake-signed-block\n'
        '-----END PGP SIGNATURE-----\n'
        f'SHA256:\n {attacker_sha} {len(attacker_packages)} {zt_reading.PACKAGES_INDEX}\n'
    ).encode()
    # Serving the attacker's Packages must fail because only GPG's verified plaintext is consulted.
    refused = _install_scenario(inrelease_raw_override=injected_raw, served_packages_bytes=attacker_packages)
    with pytest.raises(Refused) as unmet:
        _run_install(refused.host)
    assert 'SHA-256 mismatch' in _error(unmet), _error(unmet)
    assert refused.extracted_paths == []

    # Serving legitimate Packages succeeds despite the unsigned wrapper around InRelease.
    accepted = _install_scenario(inrelease_raw_override=injected_raw)
    _run_install(accepted.host)
    assert len(accepted.extracted_paths) == 1


def test_install_refuses_a_packages_index_whose_sha256_does_not_match_inrelease() -> None:
    scenario = _install_scenario(served_packages_bytes=b'tampered packages index\n')

    with pytest.raises(Refused) as unmet:
        _run_install(scenario.host)

    assert 'SHA-256 mismatch' in _error(unmet), _error(unmet)
    assert f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/{zt_reading.PACKAGES_INDEX}' in scenario.host.urls
    assert not any(url.endswith('.deb') for url in scenario.host.urls)
    assert scenario.extracted_paths == []


def test_install_refuses_when_the_pinned_version_is_absent_from_packages() -> None:
    scenario = _install_scenario(packages_version='1.15.0')

    with pytest.raises(Refused) as unmet:
        _run_install(scenario.host)

    assert f'zerotier-one={INSTALL_VERSION}' in _error(unmet), _error(unmet)
    assert f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/{zt_reading.PACKAGES_INDEX}' in scenario.host.urls
    assert not any(url.endswith('.deb') for url in scenario.host.urls)
    assert scenario.extracted_paths == []


def test_install_refuses_a_deb_whose_sha256_does_not_match_packages() -> None:
    scenario = _install_scenario(served_deb_bytes=b'tampered-deb-bytes')

    with pytest.raises(Refused) as unmet:
        _run_install(scenario.host)

    assert 'SHA-256 mismatch' in _error(unmet), _error(unmet)
    assert scenario.extracted_paths == []


@pytest.mark.parametrize(
    'unsafe_filename',
    [
        '../evil.deb',
        'pool/../../evil.deb',
        '/etc/evil.deb',
        'pool/%2e%2e/evil.deb',
        'https://evil.invalid/a.deb',
    ],
)
def test_install_refuses_unsafe_package_filenames(unsafe_filename: str) -> None:
    """Path traversal or absolute/URL filenames in Packages are refused before fetching or extracting."""
    scenario = _install_scenario(deb_filename=unsafe_filename)

    with pytest.raises(Refused) as unmet:
        _run_install(scenario.host)

    assert 'unsafe package Filename' in _error(unmet), _error(unmet)
    assert f'{INSTALL_REPO}/dists/{INSTALL_SUITE}/{zt_reading.PACKAGES_INDEX}' in scenario.host.urls
    assert not any(url.endswith('.deb') for url in scenario.host.urls)
    assert scenario.extracted_paths == []


def test_install_respects_the_deadline_across_fetches_and_commands() -> None:
    """A spent deadline, a timed-out fetch, or a hung `dpkg-deb` all abort naming the deadline."""
    spent = _install_scenario()
    with pytest.raises(Refused) as unmet:
        _run_install(spent.host, until=START)
    assert 'deadline' in _error(unmet), _error(unmet)
    assert spent.host.urls == []
    assert spent.host.commands == []

    def timeout_on_deb(url: str, _bound: float, files: dict[str, bytes]) -> bytes:
        if url.endswith('.deb'):
            raise TimeoutError('timed out')
        return files[url]

    slow = _install_scenario(fetch_override=timeout_on_deb)
    with pytest.raises(Refused) as unmet:
        _run_install(slow.host)
    assert 'deadline' in _error(unmet), _error(unmet)
    assert slow.extracted_paths == []

    hung = _install_scenario(dpkg_rc=zt_reading.ENDED[0])
    with pytest.raises(Refused) as unmet:
        _run_install(hung.host)
    assert 'dpkg-deb' in _error(unmet), _error(unmet)
    assert 'deadline' in _error(unmet), _error(unmet)
    assert not any('daemon-reload' in cmd for cmd in hung.host.commands)


##
## The join
##

NETWORK_ID = '0123456789abcdef'
#: What `zerotier-cli join` prints when the service accepts the join.
JOIN_OK = '200 join OK'


def _service(*, answers_from: int | None, join_answer: str = JOIN_OK) -> Callable[[str], tuple[int, str]]:
    """The ZeroTier service behind `zerotier-cli`, which answers from its `answers_from`th contact on, counting from 1.

    Before that it refuses every command the way the real CLI does when nothing
    listens: a message and status 1. `None` is a service that never answers.
    Once it answers, a join prints `join_answer` and succeeds only if that is
    `200 join OK`.
    """
    contacts = 0

    def answer(command: str) -> tuple[int, str]:
        nonlocal contacts
        words = command.split()
        if words[:2] != ['sudo', 'zerotier-cli']:
            return SILENT
        contacts += 1
        if answers_from is None or contacts < answers_from:
            return 1, f'0 {words[2]} connection failed\n'
        if words[2] == 'join':
            return (0 if join_answer == JOIN_OK else 1), f'{join_answer}\n'
        return 0, '200 info 0123456789 1.16.2 OFFLINE\n'

    return answer


def test_the_join_waits_for_the_service_to_answer_its_control_port(capsys: pytest.CaptureFixture[str]) -> None:
    """A service that refuses its first contacts after its start is joined once it answers, and not before."""
    host = Host(answer=_service(answers_from=3))

    zt_reading.join(host.runner(), NETWORK_ID, 'an identity', AHEAD)

    started = host.commands.index('sudo systemctl start zerotier-one')
    assert host.commands[started + 1 :] == [
        'sudo zerotier-cli info',
        'sudo zerotier-cli info',
        'sudo zerotier-cli info',
        f'sudo zerotier-cli join {NETWORK_ID}',
    ]
    # The join says what it waits for before it waits, and how long the wait
    # took once it is over; how it words either is the script's.
    lines = capsys.readouterr().out.splitlines()
    assert re.search(r'\bwaiting\b.*\bcontrol port\b', lines[0]), lines
    assert re.search(r'\bcontrol port\b.*\b3 attempts, \d+ s\b', lines[1]), lines
    assert lines[2:] == [JOIN_OK]


def test_a_service_that_never_answers_fails_the_join_naming_it_and_is_never_joined() -> None:
    """The install having used the whole budget, the wait tries once and fails rather than starting over."""
    host = Host(answer=_service(answers_from=None))

    with pytest.raises(Refused) as unmet:
        zt_reading.join(host.runner(), NETWORK_ID, 'an identity', START)

    assert re.search(r'\bZeroTier service\b.*\bcontrol port\b', _error(unmet)), _error(unmet)
    assert re.search(r'\b1 attempts\b', _error(unmet)), _error(unmet)
    assert re.search(r'\b\d+ s\b', _error(unmet)), _error(unmet)
    assert not [command for command in host.commands if command.startswith('sudo zerotier-cli join')], host.commands


def test_a_failed_step_of_the_join_names_its_error_output_and_never_the_identity() -> None:
    """`tee`, handed the member's secret identity, echoes it to its standard output, which the error leaves out."""
    secret = 'a-secret-identity'
    written = 'sudo tee /var/lib/zerotier-one/identity.secret'
    host = Host(
        answer=lambda command: (1, '') if command == written else SILENT,
        complaints={written: 'tee: read-only file system\n'},
    )

    with pytest.raises(Refused) as unmet:
        zt_reading.join(host.runner(), NETWORK_ID, secret, AHEAD)

    assert 'read-only file system' in _error(unmet), _error(unmet)
    assert secret not in _error(unmet), _error(unmet)


def test_a_join_the_service_refuses_fails_with_its_answer() -> None:
    refusal = '400 join invalid network id'
    host = Host(answer=_service(answers_from=1, join_answer=refusal))

    with pytest.raises(Refused) as unmet:
        zt_reading.join(host.runner(), NETWORK_ID, 'an identity', AHEAD)

    assert refusal in _error(unmet), _error(unmet)


@pytest.mark.parametrize('hung', ['sudo systemctl stop zerotier-one', f'sudo zerotier-cli join {NETWORK_ID}'])
def test_a_step_of_the_join_the_deadline_ended_is_named_with_the_deadline_and_its_seconds(hung: str) -> None:
    """A command that hangs is told from one that failed, and a service that never answered from one that refused."""
    service = _service(answers_from=1)
    host = Host(answer=lambda command: (zt_reading.ENDED[0], '') if command == hung else service(command))

    with pytest.raises(Refused) as unmet:
        zt_reading.join(host.runner(), NETWORK_ID, 'an identity', AHEAD)

    assert hung in _error(unmet), _error(unmet)
    assert re.search(r'\b240 s\b.*\bdeadline\b', _error(unmet)), _error(unmet)


##
## The targets
##

#: Targets as a caller writes them, `host:port`, in documentation ranges (RFC 5737).
FIRST, SECOND, THIRD = '192.0.2.1:22', '192.0.2.2:22', '192.0.2.3:80'


def _reached(output: str) -> list[str]:
    """The lines a wait printed for the targets that answered, with the seconds as `S`."""
    return [re.sub(r', \d+ s$', ', S s', line) for line in output.splitlines() if ' reachable after ' in line]


def test_a_target_that_answers_is_reported_with_its_attempts_and_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    """The success line is read by physical/gateway-cutover.md §8.3, so its whole form is held."""
    host = Host(answers_from={FIRST: 1})

    zt_reading.wait(host.runner(), FIRST, '', AHEAD)

    assert _reached(capsys.readouterr().out) == [f'{FIRST} reachable after 1 attempts, S s']


def test_the_wait_passes_only_once_the_last_target_has_answered(capsys: pytest.CaptureFixture[str]) -> None:
    """A `physical` run dials the gateway and the homelab host, and the join returns only once both answer.

    The second target answers from its second attempt on. A wait that ended on
    the first target to answer, or tried only the first, returns after one
    round; one that stopped trying a target once it had answered is what
    reports each line once. The first target's line is the one §8.3 reads,
    and it still prints.
    """
    host = Host(answers_from={FIRST: 1, SECOND: 2})

    zt_reading.wait(host.runner(), f'{FIRST} {SECOND}', '', AHEAD)

    assert _reached(capsys.readouterr().out) == [
        f'{FIRST} reachable after 1 attempts, S s',
        f'{SECOND} reachable after 2 attempts, S s',
    ]
    assert host.tried == {FIRST: 1, SECOND: 2}
    assert host.commands == []


def test_the_first_of_several_any_targets_to_answer_ends_the_wait(capsys: pytest.CaptureFixture[str]) -> None:
    """A caller names equivalent services, the two resolvers, so one that refuses does not fail the join.

    The refusing target is listed first, so a wait that tried only the first,
    or required every one, fails here.
    """
    host = Host(answers_from={SECOND: 1})

    zt_reading.wait(host.runner(), '', f'{FIRST} {SECOND}', AHEAD)

    assert _reached(capsys.readouterr().out) == [f'{SECOND} reachable after 1 attempts, S s']


def test_a_target_that_drops_packets_costs_one_attempt_and_not_the_budget(capsys: pytest.CaptureFixture[str]) -> None:
    """Each attempt is bounded, so a target whose path drops the first packets is tried again and answers in time.

    A connect to a host that drops the packets waits out its bound, where a
    refused one ends at once. The target drops the first attempt and answers
    the second, so a wait that let one attempt take what is left of the
    deadline spends the whole budget on the first and fails.
    """
    host = Host(answers_from={FIRST: 2}, drops=frozenset({FIRST}))

    zt_reading.wait(host.runner(), FIRST, '', AHEAD)

    assert _reached(capsys.readouterr().out) == [f'{FIRST} reachable after 2 attempts, S s']


def test_wait_widens_probe_timeout_after_opening_rounds(capsys: pytest.CaptureFixture[str]) -> None:
    """Opening rounds use a shorter probe timeout while `zt0` acquires its IP, then widen for slower relayed links."""
    host = Host(answers_from={FIRST: 5}, drops=frozenset({FIRST}))

    zt_reading.wait(host.runner(), FIRST, '', AHEAD)

    bounds = [bound for _target, bound in host.probe_bounds]
    opening = bounds[: zt_reading.INITIAL_PROBE_ROUNDS]
    later = bounds[zt_reading.INITIAL_PROBE_ROUNDS :]
    assert len(opening) == zt_reading.INITIAL_PROBE_ROUNDS
    assert all(bound == zt_reading.INITIAL_PROBE_SECONDS for bound in opening), bounds
    assert later == [zt_reading.STEP_SECONDS, zt_reading.STEP_SECONDS], bounds
    assert opening[0] < later[0]
    assert host.now - START == pytest.approx(
        zt_reading.INITIAL_PROBE_ROUNDS * zt_reading.INITIAL_PROBE_SECONDS
        + zt_reading.STEP_SECONDS
        + 4 * zt_reading.WAIT_POLL_SECONDS
    )
    assert _reached(capsys.readouterr().out) == [f'{FIRST} reachable after 5 attempts, S s']
    assert host.commands == []


@pytest.mark.parametrize('variable', ['every', 'any_of'])
def test_targets_written_one_per_line_are_all_read(variable: str, capsys: pytest.CaptureFixture[str]) -> None:
    """A caller that writes either input as a block, one target per line, as it writes `routes`, loses none of them.

    For `wait_for`, two answering targets on two lines are both reported, so a
    wait that read only the first line reports one. For `wait_for_any`, the
    refusing target is on the first line and the answering one on the
    second, so a wait that read only the first line waits out its deadline on
    a target that never answers.
    """
    host = Host(answers_from={SECOND: 1, THIRD: 1})
    if variable == 'every':
        zt_reading.wait(host.runner(), f'{SECOND}\n{THIRD}\n', '', AHEAD)
    else:
        zt_reading.wait(host.runner(), '', f'{FIRST}\n{SECOND}\n', AHEAD)

    expected = [SECOND, THIRD] if variable == 'every' else [SECOND]
    assert _reached(capsys.readouterr().out) == [f'{target} reachable after 1 attempts, S s' for target in expected]


@pytest.mark.parametrize('variable', ['every', 'any_of'])
def test_a_spent_deadline_ends_the_wait_in_an_error_naming_the_targets_and_the_seconds(variable: str) -> None:
    """The install having used the whole budget, the wait tries once and fails rather than starting over."""
    host = Host()
    targets = f'{FIRST} {SECOND}'

    with pytest.raises(Refused) as unmet:
        if variable == 'every':
            zt_reading.wait(host.runner(), targets, '', START)
        else:
            zt_reading.wait(host.runner(), '', targets, START)

    # The error has to carry every target, the attempts and the seconds
    # waited; how it words them is the script's.
    assert re.search(rf'{re.escape(FIRST)}\b', _error(unmet)), _error(unmet)
    assert re.search(rf'{re.escape(SECOND)}\b', _error(unmet)), _error(unmet)
    assert re.search(r'\b1 attempts\b', _error(unmet)), _error(unmet)
    assert re.search(r'\b\d+ s\b', _error(unmet)), _error(unmet)
    assert host.commands == ['sudo zerotier-cli listnetworks']


def test_the_error_names_the_target_that_never_answered_and_not_the_one_that_did(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Under `physical`'s two shells, the error is what tells a gateway with no path from a homelab host with none.

    The answering target is listed first and reported as it answers; the
    error that follows names the refusing one alone.
    """
    host = Host(answers_from={FIRST: 1})

    with pytest.raises(Refused) as unmet:
        zt_reading.wait(host.runner(), f'{FIRST} {SECOND}', '', START)

    assert _reached(capsys.readouterr().out) == [f'{FIRST} reachable after 1 attempts, S s']
    assert re.search(rf'{re.escape(SECOND)}\b', _error(unmet)), _error(unmet)
    assert FIRST not in _error(unmet), _error(unmet)


def test_the_waits_peer_listing_goes_through_the_filter(capsys: pytest.CaptureFixture[str]) -> None:
    """The wait prints the listing every ten rounds while a target has not answered, and the log shows none of it raw."""
    host = Host(answer=lambda command: (0, PEERS) if command == 'sudo zerotier-cli peers' else SILENT)

    with pytest.raises(Refused):
        zt_reading.wait(host.runner(), FIRST, '', START + 40)

    # The target's own address is the run's to print; the listing's are not.
    _, _, listed = capsys.readouterr().out.partition('200 peers\n')
    assert '<ztaddr>' in listed, listed
    assert addresses(listed) == [], listed
    assert '<ipv4>' in listed, listed


def test_a_wait_that_lasts_prints_each_change_of_the_paths_it_waits_on_and_nothing_between_them(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The line says what the wait saw while it lasted, which the reading after the target's answer cannot.

    The target is one no member holds, reached through the gateway by a route
    of the run's own, and the gateway is what the line reads. It is relayed
    and has no hardware address here until 25 s into the wait, then direct with
    one, and its latency differs in every reading.
    """
    udm = conventions.overlay.member(conventions.overlay.MEMBER_UDM)
    assert isinstance(udm, conventions.overlay.EnrolledMember)
    host = Host(answers_from={FIRST: 40})

    def answer(command: str) -> tuple[int, str]:
        waited = int(host.now - START)
        if command == 'sudo zerotier-cli -j peers':
            address = None if waited < 25 else '192.0.2.1/21032'
            return 0, json.dumps([peer(udm.node_id, 'LEAF', waited, address)])
        if command == f'ip -j neigh show {udm.address}':
            return 0, json.dumps(
                [{'dst': str(udm.address), **({} if waited < 25 else {'lladdr': '02:00:00:00:00:01'})}]
            )
        return SILENT

    host.answer = answer
    host.drops = frozenset({FIRST})
    routes = f'{FIRST.rpartition(":")[0]}/32 via {udm.address}'

    status = zt_reading.main(
        ['wait', '--every', FIRST, '--routes', routes, '--deadline', str(int(AHEAD))], host.runner()
    )

    printed = capsys.readouterr().out
    assert status == 0, printed
    lines = [line for line in printed.splitlines() if line.startswith('zt-reading(waiting):')]
    seen = [(dict(field.split('=', 1) for field in line.split()[1:])) for line in lines]
    name = zt_reading.key(udm.name)
    assert [(fields[name].split('/')[0], fields[f'{name}.mac']) for fields in seen] == [
        ('RELAY', 'unknown'),
        ('DIRECT', 'known'),
    ], printed
    assert addresses('\n'.join(lines)) == [], lines


def test_a_wait_that_is_soon_over_reads_no_path(capsys: pytest.CaptureFixture[str]) -> None:
    host = Host(answers_from={FIRST: 3})

    zt_reading.wait(host.runner(), FIRST, '', AHEAD)

    assert host.commands == []
    assert 'zt-reading' not in capsys.readouterr().out


##
## The run's own routes
##

#: The two routes the cases hand the step, written as a caller writes them.
ROUTES = '192.0.2.3/32 via 198.51.100.1\n192.0.2.4/32 via 198.51.100.1\n'
#: The installs the kernel is asked for, one per route, in order.
INSTALLS = [
    'sudo ip route replace 192.0.2.3/32 via 198.51.100.1',
    'sudo ip route replace 192.0.2.4/32 via 198.51.100.1',
]


def _kernel(*, off_link: int | None) -> Callable[[str], tuple[int, str]]:
    """`ip -4 route get <hop>`, answering as the kernel does for the hop it is asked about.

    It says the hop is reached through a gateway of the host's own for its
    first `off_link` calls, and on a connected link after that -- with the
    trailing `cache` line the real command prints -- or, with `off_link=None`,
    that the host has no route to it at all. Every other command passes.
    """
    calls = 0

    def answer(command: str) -> tuple[int, str]:
        nonlocal calls
        if not command.startswith('ip -4 route get '):
            return SILENT
        hop = command.split()[-1]
        calls += 1
        if off_link is None:
            return 2, ''
        if calls <= off_link:
            return 0, f'{hop} via 192.0.2.254 dev eth0 src 192.0.2.10 uid 1000\n    cache\n'
        return 0, f'{hop} dev zt0 src 10.144.2.2 uid 1000\n    cache\n'

    return answer


def _installs(host: Host) -> list[str]:
    return [command for command in host.commands if command.startswith('sudo ip route replace ')]


def test_every_route_given_is_installed_through_its_next_hop() -> None:
    """What the kernel is asked for is each route handed in, target and next hop, in order."""
    host = Host(answer=_kernel(off_link=0))

    zt_reading.install_routes(host.runner(), ROUTES, AHEAD)

    assert _installs(host) == INSTALLS


def test_a_route_waits_for_its_next_hop_to_be_on_a_link_of_this_host() -> None:
    """The member holds no overlay address for a while after the join, and the kernel takes a `via` only on-link.

    The kernel reports the next hop as reached through the host's own gateway
    twice before it is on a link, so a wait that installed at once, or read
    the trailing `cache` line as an answer, would install while the hop was
    still off-link.
    """
    host = Host(answer=_kernel(off_link=2))

    zt_reading.install_routes(host.runner(), ROUTES, AHEAD)

    asked = 'ip -4 route get 198.51.100.1'
    assert host.commands[:4] == [asked, asked, asked, INSTALLS[0]]


@pytest.mark.parametrize('off_link', [10_000, None], ids=['through-a-gateway', 'no-route'])
def test_a_next_hop_on_no_link_by_the_deadline_fails_the_join_naming_it(off_link: int | None) -> None:
    """The join fails at this step, before the stack runs, and installs nothing."""
    host = Host(answer=_kernel(off_link=off_link))

    with pytest.raises(Refused) as unmet:
        zt_reading.install_routes(host.runner(), ROUTES, START)

    assert '198.51.100.1' in _error(unmet), _error(unmet)
    assert '192.0.2.3/32' in _error(unmet), _error(unmet)
    assert [command for command in host.commands if command.startswith('sudo ')] == ['sudo zerotier-cli listnetworks']


def test_a_line_that_is_not_a_route_is_refused_by_its_text_before_any_route_is_installed() -> None:
    """A malformed second line would otherwise leave the first installed and the second silently dropped."""
    host = Host(answer=_kernel(off_link=0))

    with pytest.raises(Refused) as unmet:
        zt_reading.install_routes(host.runner(), '192.0.2.3/32 via 198.51.100.1\n192.0.2.4/32 198.51.100.1\n', AHEAD)

    assert '192.0.2.4/32 198.51.100.1' in _error(unmet), _error(unmet)
    assert host.commands == []


##
## The join's reading
##


def test_the_reading_ends_inside_the_headroom_and_leaves_the_wait_half_of_it() -> None:
    """The reading runs after the wait's own error, inside the minute every caller's cap leaves past the deadline."""
    _, script = _step("Take the join's reading")
    bound = re.search(r'\btimeout (\d+) ', script)
    assert bound, script

    assert int(bound.group(1)) <= HEADROOM_SECONDS // 2


@pytest.mark.parametrize('ended', zt_reading.ENDED)
def test_a_listing_its_bound_ended_reads_as_one_that_ran_out_of_time_and_the_rest_is_read(ended: int) -> None:
    """A `zerotier-cli` that hangs says so in its own fields, apart from one that refuses, and costs the line no other."""
    network = {
        'nwid': NETWORK_ID,
        'mtu': 2800,
        'portDeviceName': 'zt0',
        'assignedAddresses': [f'{conventions.overlay.CI_DNS}/16'],
    }
    answers = {
        'sudo zerotier-cli -j peers': (ended, ''),
        'sudo zerotier-cli -j listnetworks': (0, json.dumps([network])),
        'ip -j link show dev zt0': (0, json.dumps([{'mtu': 1280}])),
    }
    host = Host(answer=answers.__getitem__)
    taken = zt_reading.Reading()

    zt_reading.reading(host.runner(), zt_reading.Inputs(NETWORK_ID, every=f'{conventions.overlay.UDM}:22'), taken)

    assert taken.fields == {
        'member': conventions.overlay.MEMBER_CI_DNS,
        'roots': 'timeoutexpired',
        conventions.overlay.MEMBER_UDM: 'timeoutexpired',
        'mtu': '1280',
        'netconf': '2800',
    }


#: The checkout the action and the workflows run from.
CHECKOUT = GITHUB.parent


def _joining_jobs() -> dict[str, list[dict[str, object]]]:
    """Every workflow job a step of which uses the action, as `<file>: <job>`, with its steps."""
    jobs: dict[str, list[dict[str, object]]] = {}
    for path in workflows_and_actions():
        if path.parent.name != 'workflows':
            continue
        for name, job in workflow_jobs(read_workflow(path), github_name(path)).items():
            where = f'{github_name(path)}: {name}'
            steps = [mapping(step, f'{where} step') for step in cast('list[object]', job.get('steps', []))]
            if any(step.get('uses') == USES for step in steps):
                jobs[where] = steps
    return jobs


def _reading_step(
    tmp_path: Path, inputs: dict[str, str], *, runner: str, mtu: int | None
) -> tuple[str, dict[str, str], Path]:
    """Run the action's reading step as the runner runs it, over a join's `inputs` as the step's environment names them.

    The stand-in daemon lists the gateway's member and gives the runner the
    address `runner`. What it returns is the line the step printed, the
    variables it exported to the job's later steps, and `PATH`'s stand-ins.
    """
    udm = conventions.overlay.member(conventions.overlay.MEMBER_UDM)
    assert isinstance(udm, conventions.overlay.EnrolledMember)
    bin_dir = zerotier_stand_ins(
        tmp_path,
        peers=[peer(udm.node_id, 'LEAF', 23, '192.0.2.1/21032')],
        network={'nwid': conventions.overlay.NETWORK_ID, 'mtu': 1280, 'assignedAddresses': [f'{runner}/16']},
        mtu=mtu,
    )
    exported = tmp_path / 'github_env'
    declared, script = _step("Take the join's reading")
    declared = {key: value.replace('${{ github.action_path }}', str(ACTION.parent)) for key, value in declared.items()}
    done = process_sessions.run(
        ['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', script],
        env={
            **declared,
            'NETWORK_ID': conventions.overlay.NETWORK_ID,
            'TARGETS': '',
            'ANY_TARGETS': '',
            'ROUTES': '',
            **inputs,
            'GITHUB_ENV': str(exported),
            'RUNNER_TEMP': str(tmp_path),
            'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
        },
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stdout
    variables = dict(line.split('=', 1) for line in exported.read_text().splitlines())
    return cast('str', done.stdout), variables, bin_dir


def _joined(tmp_path: Path) -> tuple[dict[str, str], Path]:
    """What a `physical`-shaped join's reading leaves the rest of its job: the variables it exports, and `PATH`'s stand-ins."""
    line, variables, bin_dir = _reading_step(
        tmp_path, {'TARGETS': f'{conventions.overlay.UDM}:22'}, runner='192.0.2.200', mtu=1280
    )
    assert re.match(r'zt-reading: member=none .*\budm=DIRECT/23ms/ipv4\b', line), line
    return variables, bin_dir


def test_a_dns_joins_reading_reads_the_gateway_its_routes_go_through(tmp_path: Path) -> None:
    """A `dns` join names its targets in `wait_for_any` and reaches them by `routes`, and the step hands the reading both.

    The inputs are a `dns` join's shape: resolvers no member holds, each
    routed through the gateway's overlay address. The gateway's path is read
    only through the route, and the resolvers, which are no member, add no
    field of their own.
    """
    resolvers = conventions.gateway.RESOLVERS
    port = conventions.gateway.ADGUARD_API_PORT
    inputs = {
        'ANY_TARGETS': ' '.join(f'{resolver.address}:{port}' for resolver in resolvers),
        'ROUTES': ''.join(f'{resolver.address}/32 via {conventions.overlay.UDM}\n' for resolver in resolvers),
    }

    line, _, _ = _reading_step(tmp_path, inputs, runner=str(conventions.overlay.CI_DNS), mtu=1280)

    fields = dict(field.split('=', 1) for field in line.split()[1:])
    assert fields['member'] == conventions.overlay.MEMBER_CI_DNS, line
    assert fields[conventions.overlay.MEMBER_UDM] == 'DIRECT/23ms/ipv4', line
    assert not {zt_reading.key(resolver.name) for resolver in resolvers} & set(fields), line


def test_every_job_that_joins_takes_the_reading_again_as_its_last_step_once_it_has_failed(tmp_path: Path) -> None:
    """The join's reading shows the paths at the join; a job that failed later shows them again at its end.

    The jobs are every one a step of which uses the action, found in the
    workflows. Each one's last step runs only on a failure, and only where
    the join exported what it read with; run as written after the action's
    own reading, it prints the same members under its own label, and a
    reading with nothing to read from still prints and passes.
    """
    variables, bin_dir = _joined(tmp_path)
    (variable,) = variables
    jobs = _joining_jobs()
    # A read that stopped finding the jobs would pass the loop below on nothing.
    assert jobs, f'no workflow step uses {USES}'

    findings: dict[str, str] = {}
    for where, steps in jobs.items():
        last = steps[-1]
        condition = str(last.get('if', ''))
        if 'failure()' not in condition or f'env.{variable}' not in condition:
            findings[where] = f'its last step runs under {condition!r}, not on a failure after a join'
            continue
        for kept, expected in ((variables[variable], r'.*\budm=DIRECT/23ms/ipv4\b.*'), (str(tmp_path / 'none'), r'.*')):
            done = process_sessions.run(
                ['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', str(last.get('run'))],
                env={
                    variable: kept,
                    'GITHUB_WORKSPACE': str(CHECKOUT),
                    'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
                },
                text=True,
                timeout=120,
            )
            line = cast('str', done.stdout)
            if done.returncode != 0 or not re.fullmatch(rf'zt-reading\(at-failure\): {expected}\n', line):
                findings[where] = f'with {kept}, exit {done.returncode}: {line!r}'
    assert findings == {}, findings


def test_the_reading_a_failing_job_takes_again_ends_inside_its_step() -> None:
    """The step's `timeout` ends the reading before the step's cap does, so the line it prints when cut still prints."""
    for where, steps in _joining_jobs().items():
        last = steps[-1]
        bound = re.search(r'\btimeout (\d+) ', str(last.get('run')))
        assert bound, f'{where}: {last.get("run")!r}'
        cap = last.get('timeout-minutes')
        assert isinstance(cap, int), where
        assert int(bound.group(1)) < cap * 60, where
