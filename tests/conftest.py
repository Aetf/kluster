"""What every suite in this process shares: no credential channel open, and a cheap KDF.

The first is `root_credentials.strip`, called below rather than offered as a
fixture, so that no suite can be the one that forgot to ask. What it takes is
that module. The two channels it leaves open are closed here as well, each
where it is first reached. The credential file layer is closed for the whole
process from `pytest_configure`, before any test module is collected
(`file_layer.close`), the workstation's two client files outside the checkout
with it, and a case that needs a layer asks for `credential_files`. The desktop
secret store is closed for the whole session (`secret_store_closed`): the store
is read and written at test time, never at import or collection, so a fixture
reaches it.

The kit several suites share is `memory_kit.MemoryKit`, a kit that is not a
file; it lives in its own module because test modules import the class
directly, and `conftest` is not a name an import can aim at.

The date the sealing commands read is the session's as well, one inside the
committed certificate's validity (`sealing_date`).

The other thing shared here is the cost of a key derivation. Several suites do
want a real KeePass file rather than the in-memory stand-in -- the row shape is
half of what they check -- and a KDBX4 file is guarded by Argon2 at settings
chosen to be slow. `cheap_kdbx_kdf` moves that cost to the algorithm's floor
for the whole session. The same holds for RSA: the keys the suite draws are
small ones (`small_rsa_keys`), and as the credential suites mint OCI
keys hundreds of times over, `keys_from_the_pool` hands each case keys
generated once per process rather than once per call.

Next is a watch on a process-global the suites share without meaning to:
`pickler_left_as_found` names the case that changes the pickler, and two hooks
name a fixture wider than a case that does, so that the residue fails what made
it rather than whichever case happens to run after it.

The thread's current event loop is another such global. `pytest_runtest_setup`
unsets it before each case's set-up, and `pytest_fixture_setup` keeps the set-up
of a fixture wider than a case from changing it, so a plain case never finds the
loop of another case or one its module shares, and one that makes a Pulumi
output with no loop of its own is refused in every order.

Then a watch on the mocked runs a case declares on: the `pytest_runtest_setup`
hook marks where the case begins on each, and the `pytest_runtest_call` hook
fails a case whose run met a failure since then -- in an RPC, a registration
refused or a duplicate URN among them, or in an output nothing declared reads
-- that nothing the case awaited received
(`mock_monitor.fail_on_unreceived_failures`).

The committed stack files are read through one fixture, which a plugin
module of its own carries (`committed_stack_files`); this file loads it for
every suite.

`pytest --pull-images` runs no suite: it pulls every image the suite runs, or
with `--part` that part's, and exits before collecting anything, as
`--fixtures` exits after listing them (`pinned_image.pull_images`). The option
is here, in the `pytest` process, because the census it pulls is test code,
which no console script under `src/` can import.

`pytest --part I/N` runs one of the `N` parts the suite is split into, so that
`N` runners share it, and prints what each of its modules took.
`pytest --record-modules=LOG` runs no suite either: it writes the record
the split goes by from those lines. Within a run, the workers take the modules
longest first (`pytest_xdist_make_scheduler`). The split, the record and that
order are `tests/suite_parts.py` (framework/testing.md §1).

A run with workers takes its room on the machine before it starts them, and what
a case starts runs in the room of its run (`pytest_xdist_setupnodes`,
`cases_run_in_the_runs_room`).

The last two are workarounds for the Pulumi SDK, each kept apart so that it
can be deleted whole: `mocked_runs_release_their_tasks` drops from the SDK's
set of tracked outputs every task whose event loop has closed; and the last
section closes each event loop the SDK's mocks gave a thread once that thread
has finished.
"""

# `pykeepass` ships no type information; the store module carries the same
# waiver for the same reason.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import asyncio
import gc
import os
import pickle
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import file_layer
import mock_monitor
import pinned_image
import pykeepass.pykeepass as pykeepass_module
import pytest
import root_credentials
import sealing_clock
import suite_parts
from keyring.backends import fail as fail_keyring
from memory_keyring import installed
from memory_kit import MemoryKit
from pulumi.runtime import mocks
from pulumi.runtime.settings import SETTINGS
from pykeepass import PyKeePass

from kluster.lib import versions, workstation
from kluster.scripts import room
from kluster.scripts.credentials import oci_iam, sealing
from kluster.scripts.credentials.kdbx import KdbxStore

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator, Sequence
    from contextlib import AbstractContextManager

    import execnet
    from _pytest.terminal import TerminalReporter
    from aws_account import AwsAccount
    from xdist.remote import Producer

# At import rather than in a fixture, even a session-scoped autouse one: the
# root `conftest` is imported before any test module, whereas the first
# fixture runs after all of them have been imported, so a suite that read a
# variable while being collected would still have seen the operator's value.
# Nothing is put back afterwards, because the process this strips is the test
# run itself.
#
# This file is what makes it reach a suite, so it reaches the suites under
# `tests/` and no others. That is the whole of the suite today and there is no
# conftest above this one; a test module added outside this tree would be
# outside this too.
root_credentials.strip(os.environ)

# No translation is looked for. `argparse` asks `gettext` for one of each of
# its own words at every parser it makes, and under a locale that names a
# language each answer is a search of the file system, half of what the
# `credentials` parser costs to build.
os.environ['LANGUAGE'] = 'C'

# The collection leaves over a million objects that live as long as the
# process, and a full pass of the garbage collector walks them all, a third of
# a second each time. At Python's own threshold a worker makes some thirty in a
# run, since one mocked program makes a hundred thousand objects and keeps most
# until its case ends. At this one, it makes one or two.
gc.set_threshold(50_000)

pytest_plugins = ('committed_stack_files',)

#: Argon2 at its cheapest, in the names KDBX gives the parameters: one pass
#: (`I`), one lane (`P`), and the least memory the algorithm accepts for one
#: lane -- 8 KiB, written as the byte count the format stores (`M`). The
#: library's own template asks for 14 passes over 64 MiB in 2 lanes, which is
#: a fifth of a second per derivation.
FLOOR = {'I': 1, 'M': 8192, 'P': 1}


#: The option that runs one part of the suite.
PART = '--part'
#: The option that writes the record of what the modules take from CI's logs, and exits. Its value goes behind a
#: `=`: as a word of its own `pytest` reads it for a test path before it has loaded this file, which it then does not.
RECORD_MODULES = '--record-modules'
#: The report property that carries the repositories of the images a case asked for to the process that counts them.
IMAGES = 'images'


def _part(text: str) -> tuple[int, int]:
    """`I/N` as the part and how many there are; a part that is not one of them is refused as a usage error."""
    part, _, parts = text.partition('/')
    if not 0 <= int(part) < int(parts):
        raise ValueError(text)
    return int(part), int(parts)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        pinned_image.PULL_IMAGES,
        action='store_true',
        help='pull every image the suite, or its --part, runs (pinned_image.census) and exit without collecting',
    )
    parser.addoption(
        PART, type=_part, metavar='I/N', help='run part I of the N the suite is split into, counted from 0'
    )
    parser.addoption(
        RECORD_MODULES,
        type=Path,
        metavar='LOG',
        help="write tests/module-record.json from the logs of CI's parts in LOG and exit without collecting",
    )


def pytest_cmdline_main(config: pytest.Config) -> int | None:
    """What `--pull-images` or `--record-modules` asks for done, and the run's exit status; otherwise the run goes on."""
    if config.getoption(pinned_image.PULL_IMAGES):
        by_repository: defaultdict[str, list[pinned_image.ImagePin]] = defaultdict(list)
        for image in sorted(pinned_image.census()):
            by_repository[image.repository].append(image)
        elsewhere = {path.relative_to(suite_parts.ROOT).as_posix() for path in _other_parts(config)}
        always = {image.repository for image in pinned_image.APPLIANCE_SERVERS}
        needed = suite_parts.images_of(by_repository, elsewhere, always)
        return pinned_image.pull_images([image for repository in needed for image in by_repository[repository]])
    log: Path | None = config.getoption(RECORD_MODULES)
    if log is not None:
        parts = suite_parts.record(log.read_text())
        print(f'{log} holds what the modules of {parts} parts took')
        return 0 if parts else 1
    return None


#: The modules `--part` leaves to the other parts.
OTHER_PARTS = pytest.StashKey[frozenset[Path]]()


def _modules(config: pytest.Config) -> set[str]:
    """Every module of the suite, by its path from the root of the checkout."""
    patterns: list[str] = config.getini('python_files')
    return {
        path.relative_to(suite_parts.ROOT).as_posix()
        for pattern in patterns
        for path in (suite_parts.ROOT / 'tests').rglob(pattern)
    }


def _other_parts(config: pytest.Config) -> frozenset[Path]:
    """Every module of the suite but those of the part this run is.

    A function of the checkout alone, so every process and every machine
    splits the suite alike. What is left out is what falls to another part,
    so a file this does not find runs in every part rather than in none.
    """
    chosen: tuple[int, int] | None = config.getoption(PART)
    if chosen is None:
        return frozenset()
    part, parts = chosen
    falls_to = suite_parts.falls_to(_modules(config), parts)
    return frozenset(suite_parts.ROOT / module for module, its in falls_to.items() if its != part)


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Whether `--part` leaves this module to another part, which it does before the module is imported.

    A part no module falls to collects nothing, which `pytest` exits non-zero
    on. A module named on the command line runs whatever its part: `pytest`
    asks nothing about a path it was given.
    """
    return True if collection_path in config.stash[OTHER_PARTS] else None


def pytest_xdist_make_scheduler(config: pytest.Config, log: Producer) -> suite_parts.LongestFirst | None:
    """The workers take the modules longest first, unless the command line names a `--dist` of its own."""
    return suite_parts.LongestFirst(config, log) if config.getoption('dist') == 'load' else None


def pytest_xdist_setupnodes(specs: Sequence[execnet.XSpec]) -> None:
    """A unit of the machine's room for each worker, before any starts; one worker is a run in one process, and none.

    `xdist` calls this in the process that starts the workers, which holds the room until it ends.
    """
    if len(specs) > 1:
        _ = room.take(len(specs))


@pytest.fixture(autouse=True, scope='session')
def cases_run_in_the_runs_room() -> Iterator[None]:
    """A heavy command that a case starts takes no room beside that of its run, whose end it would wait for."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(room.HELD, '')
        yield


#: What each module's cases have taken so far: the seconds, over their phases, and the images' repositories.
_seconds: defaultdict[str, float] = defaultdict(float)
_images: defaultdict[str, set[str]] = defaultdict(set)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    module = suite_parts.module_of(report.nodeid)
    _seconds[module] += report.duration
    for name, value in report.user_properties:
        if name == IMAGES:
            _images[module].update(cast('list[str]', value))


def pytest_terminal_summary(terminalreporter: TerminalReporter, config: pytest.Config) -> None:
    """A part ends by printing what each of its modules took, which `--record-modules` reads."""
    if config.getoption(PART) is not None:
        terminalreporter.write_line(suite_parts.taken(_seconds, _images))


#: Where the patch that closes the file layer is kept between the two hooks below.
FILE_LAYER = pytest.StashKey[pytest.MonkeyPatch]()


def pytest_configure(config: pytest.Config) -> None:
    """Close the credential file layer for the process, the workstation's two client files with it, before collection.

    In a hook rather than a fixture because collection resolves slots before
    any fixture exists: building the `credentials` parser, as a
    parametrization over its commands does, computes the client bundle's
    directory for an option's default. After the environment is stripped at
    import, so the path variables are removed from what that left.
    """
    config.stash[OTHER_PARTS] = _other_parts(config)
    patch = pytest.MonkeyPatch()
    config.stash[FILE_LAYER] = patch
    file_layer.close(patch)


def pytest_unconfigure(config: pytest.Config) -> None:
    """Open the file layer again, as the process was before `pytest_configure`."""
    patch = config.stash.get(FILE_LAYER, None)
    if patch is not None:
        patch.undo()


@pytest.fixture
def credential_files(tmp_path: Path) -> Iterator[Path]:
    """The running checkout's `.credentials/` as `tmp_path / '.credentials'`, for every reader, for the case.

    Not created by asking for it, as `workstation.directory()` creates
    nothing. A fixture wider than a case opens the same block,
    `file_layer.opened`, on a directory from `tmp_path_factory`.
    """
    with file_layer.opened(workstation.slots(tmp_path)) as directory:
        yield directory


@pytest.fixture
def memory_kit() -> KdbxStore:
    return MemoryKit()


@pytest.fixture
def fake_aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[AwsAccount]:
    """An empty AWS account in the process, the one `conventions` records for the case (`aws_account`)."""
    # Here and not above: it brings moto, which few of the suites need.
    from aws_account import account

    with account(monkeypatch) as standing:
        yield standing


@pytest.fixture(autouse=True, scope='session')
def secret_store_closed() -> Iterator[None]:
    """A desktop secret store that refuses every call, for the whole session.

    `keyring` resolves the operator's own store unless told otherwise, and a
    `credentials` command writes it (`generate` and `recover` of a row the
    acquisition chain reads, `root remember`, `kit password remember`), so a
    case that reaches one of those would replace a live value with a
    placeholder -- and a case that reads the chain would take whatever the
    operator keeps there. Refusing every call is what a machine with no store
    does, which every caller already handles. A case that needs a store
    installs the in-memory one from `memory_keyring` for its own length, over
    this one.

    Session-scoped and autouse, so it is in place before any other fixture of
    any scope is set up and taken away after the last is torn down: a module's
    fixture between two cases meets it as the cases do.
    """
    with installed(fail_keyring.Keyring()):
        yield


@pytest.fixture(autouse=True, scope='session')
def sealing_date() -> Iterator[None]:
    """`sealing` reads a date at which the committed sealing certificate is in force, for the whole session (`sealing_clock`)."""
    with pytest.MonkeyPatch.context() as patch:
        sealing_clock.install(patch)
        yield


@pytest.fixture(autouse=True, scope='session')
def small_rsa_keys() -> Iterator[None]:
    """A sealing key and an OCI key the suite draws are of 1024 bits, the fewest the tools take, for the whole session.

    A sealing key of the controller's own size takes half a second to draw,
    and either takes a thirtieth of one to read and a thousandth to sign a
    request with, which a case does up to thousands of times. No case is about
    how hard a key is to factor.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sealing, 'KEY_SIZE', 1024)
        patch.setattr(oci_iam, 'KEY_SIZE', 1024)
        yield


def _parameters(database: PyKeePass) -> Any:
    """The KDF parameters in a loaded database's header, as pykeepass parsed them."""
    kdbx = database.kdbx
    assert kdbx is not None, 'the database was constructed without being loaded'
    return kdbx.header.value.dynamic_header.kdf_parameters.data.dict


def _cost(database: PyKeePass) -> dict[str, int]:
    """The Argon2 cost this database's header declares."""
    parameters = _parameters(database)
    return {name: int(parameters[name].value) for name in FLOOR}


@pytest.fixture(scope='session', autouse=True)
def cheap_kdbx_kdf(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Every database the suite creates derives its key at floor cost.

    `pykeepass.create_database` copies a blank database shipped with the
    library, so that template's KDF settings become the settings of every kit
    the suite writes, and are paid again on every open and every save -- a
    write-heavy test derives a dozen keys, at a fifth of a second each.
    Rewriting the template once per session at the floor above makes each of
    those derivations take well under a millisecond.

    Self-consistent by construction: KDBX4 records the cost parameters in the
    file header, so a database created from this template is opened and saved
    with the parameters it was written with, by the same unpatched pykeepass
    every other caller uses. Nothing here weakens a database that exists
    outside the suite -- the tests create their kits in their own temporary
    directories and never open an operator's, and `KdbxStore.create` in
    production still reaches the library's own template.
    """
    template = PyKeePass(pykeepass_module.BLANK_DATABASE_LOCATION, pykeepass_module.BLANK_DATABASE_PASSWORD)
    parameters = _parameters(template)
    for name, value in FLOOR.items():
        parameters[name].value = value
    blank = tmp_path_factory.mktemp('kdbx-template') / 'blank.kdbx'
    template.save(str(blank))
    # The lines above reach into a parsed header, so the round trip is checked
    # rather than assumed: a pykeepass that rebuilt those bytes from anywhere
    # else would hand the suite production costs back without failing anything.
    written = _cost(PyKeePass(str(blank), pykeepass_module.BLANK_DATABASE_PASSWORD))
    assert written == FLOOR, f'the template kept {written} rather than {FLOOR}'
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pykeepass_module, 'BLANK_DATABASE_LOCATION', str(blank))
        yield


@pytest.fixture(scope='session')
def key_pool() -> list[oci_iam.KeyPair]:
    """The OCI key pairs this process has generated for its cases, in the order they were first drawn."""
    return []


def drawing(pool: list[oci_iam.KeyPair], generate: Callable[[], oci_iam.KeyPair]) -> Callable[[], oci_iam.KeyPair]:
    """A `generate_key` for one case: `pool`'s keys from the first, each once, then fresh ones added to it."""
    drawn = 0

    def draw() -> oci_iam.KeyPair:
        nonlocal drawn
        if drawn == len(pool):
            pool.append(generate())
        drawn += 1
        return pool[drawn - 1]

    return draw


#: The size of the OCI keys the program mints, read ahead of every fixture.
OCI_KEY_SIZE = oci_iam.KEY_SIZE


@pytest.fixture
def generated_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Asked for by a case about `oci_iam.generate_key` itself, which then mints for real, at the program's own size."""
    monkeypatch.setattr(oci_iam, 'KEY_SIZE', OCI_KEY_SIZE)


@pytest.fixture(autouse=True)
def keys_from_the_pool(key_pool: list[oci_iam.KeyPair], request: pytest.FixtureRequest) -> Iterator[None]:
    """`oci_iam.generate_key` draws from the process's pool of keys for the length of the case.

    A key takes milliseconds to generate, and what the cases
    that mint one are about is the order of the calls around a key rather than
    the arithmetic inside one. A case draws the pool's keys in order, each
    once, so every call within it is a key of its own -- the cases tell keys
    apart by fingerprint -- and a case that draws past the end generates the
    next key into the pool, so it stays correct and is only as slow as it was
    without one. The keys are `generate_key`'s own,
    so nothing downstream sees a different key shape; they are shared across
    cases and never across processes, and the tenancies, kits and stores they
    land in are each case's own. A case asking for `generated_keys` is left
    the real function.
    """
    if 'generated_keys' in request.fixturenames:
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(oci_iam, 'generate_key', drawing(key_pool, oci_iam.generate_key))
        yield


#: The pickler `dill` derives from and the one Pulumi's provider serialization
#: patches. Private to `pickle`, and typed as nothing but a class because what
#: is watched below is its whole attribute dict rather than any named method.
PICKLER: type[Any] = pickle._Pickler  # pyright: ignore[reportPrivateUsage]


class _Absent:
    """What an attribute the pickler does not carry compares as.

    Its own value rather than `None`, so that an attribute added holding `None`
    and one removed are each a change, and each reads as one in the message.
    """

    def __repr__(self) -> str:
        return 'absent'


ABSENT = _Absent()


def _pickler() -> dict[str, Any]:
    """The pickler's attributes, as they are now."""
    return dict(vars(PICKLER))


def _described(changed: list[str], before: dict[str, Any], after: dict[str, Any]) -> str:
    """A failure message's tail: which attributes changed, from what to what."""
    return f'left the pickler changed at {changed}: ' + '; '.join(
        f'{name}: was {before.get(name, ABSENT)!r}, now {after.get(name, ABSENT)!r}' for name in changed
    )


def _differ(before: dict[str, Any], after: dict[str, Any]) -> set[str]:
    """The attributes `after` holds something else under than `before` does, by identity."""
    return {name for name in before.keys() | after.keys() if before.get(name, ABSENT) is not after.get(name, ABSENT)}


@pytest.fixture(autouse=True)
def pickler_left_as_found() -> Iterator[None]:
    """A case that leaves the pickler changed fails by its own name.

    Pulumi's `serialize_provider` replaces methods on `pickle._Pickler` for
    the length of each call and puts them back in its `finally`, and a case
    may patch the class itself. A change that outlives its case is there for
    every case after it in the process, and fails some later case with text
    naming this one's leftovers, only in the collection orders where that case
    comes later. Checked after each case, it fails the case that left it,
    whatever the order, naming what changed. A fixture wider than a case is
    held across its own life by the two hooks below.

    The whole attribute dict rather than the names Pulumi patches today: what
    is held is that the class is as the case found it, so a method Pulumi
    starts patching in a later release, without putting it back, is caught
    here without anyone listing it. The comparison is by identity, which is
    what a leftover wrapper fails and what a case that restored the original
    satisfies.
    """
    before = _pickler()
    yield
    after = _pickler()
    changed = sorted(_differ(before, after))
    assert not changed, f'the case {_described(changed, before, after)}'


@dataclass
class _Life:
    """The pickler at the points of one wider fixture's life that tell its own changes from others'."""

    #: Before its set-up.
    found: dict[str, Any]
    #: After its set-up.
    left: dict[str, Any]
    #: As its teardown finds it.
    torn: dict[str, Any] | None = None


_LIVES: dict[pytest.FixtureDef[Any], _Life] = {}


def _current_loop() -> asyncio.AbstractEventLoop | None:
    """This thread's current event loop, or `None` where it has none."""
    try:
        return asyncio.get_event_loop()
    except RuntimeError:
        return None


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef: pytest.FixtureDef[Any]) -> Generator[None, object, object]:
    """Watch the pickler over the life of a fixture wider than a case, and keep the current loop over its set-up.

    The pickler is taken around the set-up, and again as the teardown begins.
    Such a fixture is set up before the first case that asks for it, so a
    serialization it runs then is outside every case's own watch. The
    finalizer added here runs before the fixture's own teardown, which pytest
    registered during the set-up, since finalizers run last-added first.

    The thread's current event loop is put back after the set-up, which is
    where a loop several cases share is made: pytest-asyncio's runner of one
    is such a fixture, and leaves its loop current. Left so, a plain case
    beside the shared loop would find it current only where it is the first
    to need it. The runner holds the loop, and runs on it whatever is current.
    """
    if fixturedef.scope == 'function':
        return (yield)
    found = _pickler()
    current = _current_loop()
    try:
        result = yield
    finally:
        asyncio.set_event_loop(current)
    life = _Life(found=found, left=_pickler())
    _LIVES[fixturedef] = life

    def teardown_begins() -> None:
        life.torn = _pickler()

    fixturedef.addfinalizer(teardown_begins)
    return result


def pytest_fixture_post_finalizer(fixturedef: pytest.FixtureDef[Any]) -> None:
    """A fixture wider than a case that leaves the pickler changed fails by its own name, at its teardown.

    What is its own is what its set-up changed and still holds the value the
    set-up left, and what its teardown changed to anything but what the
    set-up found. So a fixture that patches for its life and restores at its
    teardown passes, and a change made inside its life by a case, a narrower
    fixture, or a wider fixture first set up meanwhile is that one's to answer
    for, not this one's.
    """
    life = _LIVES.pop(fixturedef, None)
    if life is None:
        return
    now = _pickler()
    torn = life.torn if life.torn is not None else now
    kept = {name for name in _differ(life.found, life.left) if now.get(name, ABSENT) is life.left.get(name, ABSENT)}
    torn_down = {name for name in _differ(torn, now) if now.get(name, ABSENT) is not life.found.get(name, ABSENT)}
    changed = sorted(kept | torn_down)
    assert not changed, (
        f'the {fixturedef.scope}-scoped fixture {fixturedef.argname!r} {_described(changed, life.found, now)}'
    )


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup() -> None:
    """Mark where the case begins on every mocked run, and leave it no current event loop, before any fixture is set up.

    A Pulumi output is a future on the loop running where it is made, and
    outside every running loop on the thread's current one. A plain case runs
    in no loop, and the current one it would get is whatever the process has
    come to: one an earlier case left, one asyncio makes at the first ask, or
    none once an async case has ended. Unset here, the loop a case can find
    current is one its own set-up made, which an async fixture on a loop of
    the case's own does in every order alike. A case with none that makes an
    output fails with asyncio's `There is no current event loop`
    (framework/testing.md §2).
    """
    asyncio.set_event_loop(None)
    versions.set_pins(None)
    mock_monitor.begin_case()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call() -> Generator[None, object, object]:
    """Fail a case whose mocked run met a failure in an RPC or an output that the case never received.

    A mocked run carries each registration out in a task of its own, and a
    failure there -- the recorder's refusal of a duplicate URN, a component's
    refusal reaching a resource's inputs -- reaches the case through the
    refused resource's outputs, which most cases never read, or through a
    wait for the run's RPCs and outputs, which most never write; the case
    would pass with the failure printed beside it. So would one in an output
    nothing declared reads, which no RPC carries at all.
    `mock_monitor.fail_on_unreceived_failures` is that wait, for every RPC
    begun and every output tracked since the case's mark on every run still
    open: the runs the case's setup or body started, and a wider fixture's
    -- a module's shared run -- at each case that declares on it.

    Here rather than in a fixture because of when it has to run: after the
    case has returned, so that its loop is idle and can finish what is still
    in flight, and before any fixture is torn down, so that what finishes
    does so under the case's arrangements -- a checkout patched in, a
    configuration set -- rather than after they are undone. A case that has
    failed already is not judged: its own failure is the one to read, and
    the next case's mark leaves what it started behind.
    """
    result = yield
    mock_monitor.fail_on_unreceived_failures()
    return result


def release_closed_loops_tasks(tracked: set[asyncio.Task[Any]], lock: AbstractContextManager[object]) -> None:
    """Drop from `tracked`, under `lock`, every task whose event loop has closed, and nothing else."""
    with lock:
        tracked.difference_update({task for task in tracked if task.get_loop().is_closed()})


@pytest.fixture(autouse=True)
def mocked_runs_release_their_tasks() -> Iterator[None]:
    """After each case, the SDK's tracked outputs hold no task of a loop that has closed.

    Every `pulumi.Output` adds the task computing it to `SETTINGS.outputs`,
    and takes it out again only when it succeeds: a cancelled or failed one
    is left there for `wait_for_rpcs` to collect when a program exits. A
    mocked run never exits that way -- its loop closes at the end of the case
    and cancels whatever was still pending -- and the property resolves to one
    set for the whole process, so every case's leftovers stay reachable from
    it for the rest of the run, and `asyncio.all_tasks()` walks them all on
    every call. A task of a closed loop can never be awaited again, so
    dropping it is invisible to the SDK, and to the judgment of a case's
    failures, which reads the set for the outputs of loops still open
    (`mock_monitor._tracked`); a task of a loop still open, a module's
    shared run included, is left where it is.

    The layer's boundary is this fixture and `release_closed_loops_tasks`;
    nothing else in the suite takes anything out of the set. It comes out
    whole -- both, and the import of `SETTINGS` -- when a locked `pulumi`
    stops leaving them there, which `tests/test_tracked_outputs.py` shows:
    its child run passes with this fixture deleted.
    """
    yield
    # Both are declared through the SDK's own `contextproperty` decorator,
    # which the checker cannot read as an attribute of `Settings`.
    tracked: set[asyncio.Task[Any]] = SETTINGS.outputs  # pyright: ignore[reportAttributeAccessIssue]
    lock: AbstractContextManager[object] = SETTINGS.lock  # pyright: ignore[reportAttributeAccessIssue]
    release_closed_loops_tasks(tracked, lock)


# -- the workaround for the SDK's per-thread loops -------------------------------
#
# Pulumi's mock monitor gives every thread that carries one of its RPCs an
# event loop of its own and never closes it. The SDK runs each RPC on its
# loop's default executor, and each monitor method that reaches `_sync_await`
# -- `MockMonitor.Invoke`, `ReadResource` and `RegisterResource` in
# `pulumi/runtime/mocks.py` today -- first calls `_ensure_event_loop`
# (`pulumi/runtime/sync_await.py`), which on a thread with no loop makes one
# with `new_event_loop` and `set_event_loop`. Once the executor shuts down
# its threads exit, and their loops are left to the garbage collector, which
# finalizes them whenever it next runs, in whichever case is running then;
# finalizing an unclosed loop whose self-pipe socket was finalized first
# raises `ValueError: Invalid file descriptor: -1` from `selectors`, which
# pytest reports as a `PytestUnraisableExceptionWarning` in that case.
#
# So the layer keeps every loop the mocks hand a thread, and once a case's
# teardown is over closes each one whose thread has finished: a finished
# thread cannot reach its loop again, and a loop held here is not the
# collector's to finalize. The loop of a thread still running -- an executor
# of a module's shared loop, between its cases -- is closed at the first
# teardown after that thread has finished. The layer is
# `_recorded_event_loop`, which stands in for the mocks' own binding of
# `_ensure_event_loop` -- the call each of those methods makes before any
# `_sync_await`, which then finds the thread's loop made already --
# `close_finished_threads_loops` and the `pytest_runtest_teardown` hook,
# with the imports of `threading` and `pulumi.runtime.mocks`. It comes out
# whole when a locked `pulumi` closes the loops its mocks give executor
# threads, or gives them none, which `tests/test_sdk_thread_loops.py` shows:
# its tripwire on the SDK fails.

#: Each event loop the mocks handed a thread, with that thread, until it is closed here.
_threads_loops: dict[asyncio.AbstractEventLoop, threading.Thread] = {}
#: Executor threads record their loops while a teardown reads the record.
_threads_loops_lock = threading.Lock()
_ensure_event_loop = mocks._ensure_event_loop  # pyright: ignore[reportPrivateUsage, reportPrivateImportUsage]


def _recorded_event_loop() -> asyncio.AbstractEventLoop:
    """The SDK's `_ensure_event_loop`, which also records the loop it hands back with the thread asking."""
    loop = _ensure_event_loop()
    with _threads_loops_lock:
        _ = _threads_loops.setdefault(loop, threading.current_thread())
    return loop


mocks._ensure_event_loop = _recorded_event_loop  # pyright: ignore[reportPrivateUsage, reportPrivateImportUsage]


def close_finished_threads_loops() -> None:
    """Close and forget every recorded loop whose thread has finished, and forget every one closed already.

    A loop recorded on a thread that is still running is left where it is,
    open: that thread can still be handed an RPC, and the monitor would run
    it on the loop. A loop closed already is its owner's, closed by it --
    the loop of a case that called the monitor on its own thread -- and is
    only forgotten.
    """
    with _threads_loops_lock:
        finished = [loop for loop, thread in _threads_loops.items() if loop.is_closed() or not thread.is_alive()]
        for loop in finished:
            del _threads_loops[loop]
    for loop in finished:
        loop.close()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item) -> Generator[None, object, object]:
    """Once a case's teardown is over, the images it asked for are on its report, and finished threads' loops are closed.

    After the teardown rather than in a fixture's: a case's loop shuts its
    executor down, and so finishes its threads, when the loop's own fixture
    is torn down, and a module's or a session's loop when the last case to
    use it is, which a fixture of the case's own outlives.
    """
    try:
        return (yield)
    finally:
        close_finished_threads_loops()
        if pinned_image.asked_for:
            item.user_properties.append((IMAGES, sorted(pinned_image.asked_for)))
            pinned_image.asked_for.clear()
