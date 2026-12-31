"""The operator's two halves of the rebuild path, without a database.

What these tests replace is the Postgres client pair and the `pulumi` CLI;
what they keep is the encryption, which runs against the real `age` binary.
So the round trip is proven by the tool that will do it live, and only the
database is imagined.

The properties held here are the ones a silent change would cost on the day
the box is gone: a dump nobody can open is never written, a file that is not
an archive or holds no stack checkpoint is never called a dump nor restored,
a restore refuses to land on top of live state, and it finishes by asking
`pulumi` what the backend serves rather than by asserting that it must.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import shlex
import subprocess as sp
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import drill_recipient_redirect
import pinned_tools
import pytest
from credentials_command_tree import named_leaves
from memory_kit import MemoryKit
from state_dump_box import CHECKPOINT, CHECKPOINT_BAK, META, OPENED, SERVING, UNOPENED, rows

from kluster.lib.bundle import CA_FILE, CERT_FILE, KEY_FILE, URL_FILE, dump_url
from kluster.lib.state_backend import render, settings, state, table
from kluster.scripts.credentials import age, escrow, kdbx
from kluster.scripts.state_backend import cli
from kluster.scripts.state_backend import cli as state_backend_cli


@pytest.fixture
def pinned_age() -> None:
    """The pinned `age` and `age-keygen`, refused when either is missing rather than skipped."""
    pinned_tools.require(*pinned_tools.AGE)


needs_age = pytest.mark.usefixtures('pinned_age')

pytestmark = needs_age

#: A stand-in for a custom-format archive: the magic real `pg_restore` looks
#: for, and a payload that is neither text nor compressible. The tail is what
#: says the archive is whole: the listing never reaches it, which is why it is
#: no truncation check, and the rows read does (`Double._rows`).
TERMINATOR = b'-the-end-'
ARCHIVE = state.ARCHIVE_MAGIC + b'\x01\x0e\x00' + os.urandom(4096) + TERMINATOR

#: A `pg_restore --list` output, in the shape the tool prints: a comment
#: header, a table definition, its rows, and an entry that is neither.
LISTING = """;
; Archive created at 2026-08-26 02:30:00 UTC
;     dbname: pulumi_state
;
215; 1259 16385 TABLE public stacks ci
2891; 0 16385 TABLE DATA public stacks ci
216; 1259 16390 SEQUENCE public stacks_id_seq ci
"""

URL = 'postgres://operator@192.0.2.10:5432/pulumi_state?sslmode=verify-full'

#: What a bundle written before the certificate paths moved into the
#: environment holds. Still a working connection wherever those paths resolve:
#: a connection-string parameter beats the variable of the same meaning.
LEGACY_URL = f'{URL}&sslrootcert=/nowhere/ca.crt&sslcert=/nowhere/client.crt&sslkey=/nowhere/client.key'


def _completed(argv: Sequence[str], *, stdout: str = '', stderr: str = '', code: int = 0) -> sp.CompletedProcess[str]:
    return sp.CompletedProcess(args=list(argv), returncode=code, stdout=stdout, stderr=stderr)


class Double:
    """The Postgres client pair and the `pulumi` CLI, over a byte string.

    `age` is deliberately *not* doubled: it is passed through to the real
    binary, so what these tests exercise is the encryption that will run in
    production and a database that never has to exist.

    The listing refuses anything that is not the archive it dumped, which is
    what the real `pg_restore --list` does to a file whose table of contents
    is cut off; the archive's state rows are `holds`, as `pg_restore
    --data-only` prints them — and the stack listing changes only after a
    restore, because a backend that answers the same before and after would
    let a restore that did nothing pass its own verification.
    """

    def __init__(
        self,
        *,
        archive: bytes = ARCHIVE,
        holds: str = SERVING,
        before: Sequence[str] = (),
        after: Sequence[str] = ('dns', 'physical'),
        answers_before: bool = True,
    ) -> None:
        self.archive: bytes = archive
        self.holds: str = holds
        self.before: list[str] = list(before)
        self.after: list[str] = list(after)
        self.answers_before: bool = answers_before
        # The stand-in for the runner `state` calls, `subprocess.run` itself,
        # takes that runner's arguments and hands the calls it does not double
        # on to the real one.
        self.real: Any = sp.run  # noqa: TID251 -- a stand-in for the runner hands on to the runner
        self.calls: list[list[str]] = []
        self.environments: list[Mapping[str, str] | None] = []
        self.restored: bytes | None = None

    def programs(self) -> list[str]:
        """Which doubled tools ran, in order. `age` is left out: it is real,
        and the escrow opens it as many times as it has generations."""
        return [Path(argv[0]).name for argv in self.calls if Path(argv[0]).name != age.BINARY]

    def argv(self, program: str) -> list[str]:
        return next(argv for argv in self.calls if Path(argv[0]).name == program)

    def connections(self) -> list[tuple[str, Mapping[str, str]]]:
        """Every doubled call that opens one, with the environment it was handed.

        A `pg_restore --list` reads a local file and connects to nothing, so
        it is not one of these; what makes a call a connection is a `--dbname`
        or being the `pulumi` CLI, which is told the backend a different way.
        """
        return [
            (Path(argv[0]).name, env or {})
            for argv, env in zip(self.calls, self.environments, strict=True)
            if Path(argv[0]).name == 'pulumi' or any(value.startswith('--dbname=') for value in argv)
        ]

    def _listing(self, argv: Sequence[str]) -> sp.CompletedProcess[str]:
        """`pg_restore --list`, refusing what is not a custom-format archive.

        Only the header is read, which is what the real tool does and the
        reason it is no truncation check: the table of contents sits at the
        front of the archive, so a file cut short still lists what the whole
        one would have. What it does catch is a file that is not an archive —
        a decryption that produced something else, or a plain-text dump.
        """
        data = Path(argv[-1]).read_bytes()
        if not data.startswith(state.ARCHIVE_MAGIC):
            return _completed(argv, code=1, stderr='pg_restore: error: did not find magic string in file header')
        return _completed(argv, stdout=LISTING)

    def _rows(self, argv: Sequence[str]) -> sp.CompletedProcess[str]:
        """`pg_restore --data-only --table=<table> --file=-`: the state rows, as a script on standard output.

        Refusing an archive that is not whole, as the real tool does: the
        database has one data block, the state table's, so a cut anywhere
        past the table of contents runs into it. The archive's tail is what
        says it is whole.
        """
        assert f'--table={table.STATE_TABLE}' in argv and '--file=-' in argv, argv
        assert not any(value.startswith('--dbname=') for value in argv), 'reading rows connects to nothing'
        if not Path(argv[-1]).read_bytes().endswith(TERMINATOR):
            return _completed(argv, code=1, stderr='pg_restore: error: could not read from input file: end of file')
        return _completed(argv, stdout=self.holds)

    def _restore(self, argv: Sequence[str]) -> sp.CompletedProcess[str]:
        """The load, refusing to hand an object to a client role.

        The box's client roles are not superusers, and each session acts as
        the role that owns the state (physical/state-backend.md §2). Replaying
        an archive's `ALTER ... OWNER TO` takes being able to become the role
        it names, and that role cannot become a client role -- so an archive
        naming one as owner aborts the transaction with nothing loaded, unless
        the restore is told to leave ownership alone.
        """
        owners = {line.split()[-1] for line in LISTING.splitlines() if line and not line.startswith(';')}
        named = sorted(owners & {settings.CI_ROLE, settings.OPERATOR_ROLE})
        if named and '--no-owner' not in argv:
            return _completed(
                argv,
                code=1,
                stderr=(
                    'pg_restore: error: could not execute query: '
                    f'ERROR:  must be able to SET ROLE "{named[0]}"\n'
                    f'Command was: ALTER TABLE public.stacks OWNER TO {named[0]};\n'
                ),
            )
        self.restored = Path(argv[-1]).read_bytes()
        return _completed(argv)

    def _stacks(self, argv: Sequence[str]) -> sp.CompletedProcess[str]:
        if self.restored is None:
            if not self.answers_before:
                return _completed(argv, code=1, stderr='error: could not read stacks from the backend')
            return _completed(argv, stdout=json.dumps([{'name': name} for name in self.before]))
        return _completed(argv, stdout=json.dumps([{'name': name} for name in self.after]))

    def __call__(self, argv: Sequence[str], **kwargs: Any) -> Any:
        self.calls.append(list(argv))
        self.environments.append(kwargs.get('env'))
        match Path(argv[0]).name:
            case state.PG_DUMP:
                destination = next(value for value in argv if value.startswith('--file='))
                _ = Path(destination.removeprefix('--file=')).write_bytes(self.archive)
                return _completed(argv)
            case state.PG_RESTORE if '--list' in argv:
                return self._listing(argv)
            case state.PG_RESTORE if '--data-only' in argv:
                return self._rows(argv)
            case state.PG_RESTORE:
                return self._restore(argv)
            case 'pulumi':
                return self._stacks(argv)
            case _:
                return self.real(argv, **kwargs)


@pytest.fixture
def double(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Double]:
    def install(**kwargs: Any) -> Double:
        tools = Double(**kwargs)
        monkeypatch.setattr(table.sp, 'run', tools)
        return tools

    return install


@pytest.fixture(autouse=True)
def drill_recipient_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The drill recipient file, absent unless a case writes it.

    Pointed away from the checkout's own, so whether the operator has
    committed one there decides nothing about what a dump here encrypts to.
    """
    return drill_recipient_redirect.redirect(monkeypatch, tmp_path)


@pytest.fixture
def kit() -> kdbx.KdbxStore:
    return MemoryKit()


@pytest.fixture
def registry(kit: kdbx.KdbxStore, tmp_path: Path) -> escrow.Registry:
    """An escrow holding the backup identities and nothing else.

    The labels are read from `escrow.backup_labels()` rather than listed, so
    a test that moves the generation window gets the registry that window
    describes.
    """
    registry = escrow.Registry.open(tmp_path / 'escrow')
    _ = escrow.init(kit, registry)
    for label in escrow.backup_labels():
        _ = escrow.generate(escrow.Vault.open(kit, registry), label)
    return registry


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    directory = tmp_path / 'bundle'
    directory.mkdir()
    _ = (directory / URL_FILE).write_text(f'{URL}\n')
    return directory


def _identities(kit: kdbx.KdbxStore, registry: escrow.Registry) -> list[str]:
    vault = escrow.Vault.open(kit, registry)
    return [vault.recover(label) for label in escrow.backup_labels()]


def _dump(kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, output: Path | None = None) -> int:
    return cli._dump(kit, registry=registry, bundle_dir=bundle, output=output)  # pyright: ignore[reportPrivateUsage]


def _restore(
    kit: kdbx.KdbxStore | None,
    registry: escrow.Registry,
    bundle: Path,
    source: Path,
    *,
    identity: Path | None = None,
    force: bool = False,
) -> int:
    return cli._restore(  # pyright: ignore[reportPrivateUsage]
        kit,
        registry=registry,
        bundle_dir=bundle,
        source=source,
        identity=identity,
        force=force,
    )


def test_a_dump_is_the_archive_encrypted_to_the_escrow(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    """The one property the whole command exists for: it opens again.

    Encrypted to the identities the escrow holds — the same ones the box is
    built with — so a dump an operator takes by hand is recoverable by
    whoever holds the kit, exactly like a nightly one.
    """
    tools = double()
    output = tmp_path / 'taken.dump.age'

    assert _dump(kit, registry, bundle, output) == 0

    assert output.read_bytes().startswith(state.AGE_MAGIC)
    opened = tmp_path / 'opened.dump'
    state.decrypt(output, opened, _identities(kit, registry))
    assert opened.read_bytes() == ARCHIVE
    # The dump is taken over the bundle's connection string, which is the
    # same one `mise.toml` turns into PULUMI_BACKEND_URL, in the form that
    # names the pooler's session entry.
    assert f'--dbname={dump_url(URL)}' in tools.argv(state.PG_DUMP)


def test_the_plaintext_archive_does_not_survive_the_command(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    # The archive is the whole state in the clear. It exists for the two
    # steps that read it and nowhere else, least of all beside the file the
    # operator is about to carry somewhere.
    _ = double()
    output = tmp_path / 'dumps' / 'taken.dump.age'
    output.parent.mkdir()

    assert _dump(kit, registry, bundle, output) == 0

    assert [path.name for path in output.parent.iterdir()] == [output.name]


def test_a_dump_that_cannot_list_its_tables_is_not_written(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    """A file of a plausible size and name that is not an archive at all.

    `pg_restore` refuses it at the header, so the command that would otherwise
    hand the operator a file to trust fails instead — and leaves nothing
    behind that could later be mistaken for a dump.
    """
    _ = double(archive=b'this is not a custom-format archive')
    output = tmp_path / 'taken.dump.age'

    with pytest.raises(table.StateError, match='did not find magic string'):
        _ = _dump(kit, registry, bundle, output)

    assert not output.exists()


def test_a_truncated_archive_is_refused_by_its_rows_not_its_listing(
    double: Callable[..., Double], registry: escrow.Registry, kit: kdbx.KdbxStore, bundle: Path, tmp_path: Path
) -> None:
    """A file cut short is refused, by the read that reaches the cut.

    The listing reads the table of contents at the head and passes a file
    cut short; the rows read runs into the cut and fails. This database has
    one data block, the state table's, so every cut past the table of
    contents lands in it. A restore reads its archive the same way before it
    touches the database, so it refuses the same file.
    """
    tools = double(archive=ARCHIVE[: len(ARCHIVE) // 2])
    output = tmp_path / 'taken.dump.age'

    with pytest.raises(table.StateError, match=r'--data-only.*end of file'):
        _ = _dump(kit, registry, bundle, output)

    assert not output.exists()
    cut = tmp_path / 'cut.dump'
    _ = cut.write_bytes(ARCHIVE[: len(ARCHIVE) // 2])
    with pytest.raises(table.StateError, match=r'--data-only.*end of file'):
        _ = _restore(None, registry, bundle, cut, force=True)
    assert tools.restored is None


#: What a backend serving no stack dumps to, by whether anything has opened it.
NO_STACK = {
    'nothing has opened it': UNOPENED,
    'the backend has opened it': OPENED,
    'its stacks were removed': rows(META, CHECKPOINT_BAK),
}


@pytest.mark.parametrize('holds', list(NO_STACK.values()), ids=list(NO_STACK))
def test_a_dump_of_a_backend_serving_no_stack_is_not_written(
    double: Callable[..., Double],
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    bundle: Path,
    tmp_path: Path,
    holds: str,
) -> None:
    """`state-backend dump` of an empty box fails, and leaves no file to trust.

    The other half of the same check: a file `pg_restore` can read but whose
    state rows hold no stack checkpoint restores nothing -- the archive a box
    replaced and not yet restored produces, whether or not anything has
    opened it since.
    """
    _ = double(holds=holds)
    output = tmp_path / 'taken.dump.age'

    with pytest.raises(table.StateError, match='holds no stack checkpoint'):
        _ = _dump(kit, registry, bundle, output)

    assert not output.exists()


def test_the_archive_is_verified_by_its_stack_checkpoints(double: Callable[..., Double], tmp_path: Path) -> None:
    # What `verify_dump` answers is the keys, read out of the archive it was
    # handed and nothing else.
    tools = double(holds=SERVING)
    archive = tmp_path / 'state.dump'
    _ = archive.write_bytes(ARCHIVE)

    assert state.verify_dump(archive) == [CHECKPOINT]
    assert [argv[-1] for argv in tools.calls] == [str(archive), str(archive)]


def test_a_dump_never_overwrites_one(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    _ = double()
    output = tmp_path / 'taken.dump.age'
    _ = output.write_bytes(b'an earlier dump')

    with pytest.raises(table.StateError):
        _ = _dump(kit, registry, bundle, output)

    assert output.read_bytes() == b'an earlier dump'


def test_a_dump_opens_with_either_live_generation(
    double: Callable[..., Double], monkeypatch: pytest.MonkeyPatch, kit: kdbx.KdbxStore, tmp_path: Path, bundle: Path
) -> None:
    """The generational pair, which is what makes retention work (§5).

    Every object still in retention has to open with the current key or the
    previous one, because nothing about an object says which it was written
    under.
    """
    monkeypatch.setattr(settings, 'AGE_GENERATION', 2)
    registry = escrow.Registry.open(tmp_path / 'escrow')
    _ = escrow.init(kit, registry)
    labels = escrow.backup_labels()
    assert len(labels) == 2
    for label in labels:
        _ = escrow.generate(escrow.Vault.open(kit, registry), label)
    _ = double()
    output = tmp_path / 'taken.dump.age'

    assert _dump(kit, registry, bundle, output) == 0

    vault = escrow.Vault.open(kit, registry)
    for label in labels:
        opened = tmp_path / f'{label.replace("/", "-")}.dump'
        state.decrypt(output, opened, [vault.recover(label)])
        assert opened.read_bytes() == ARCHIVE


def test_a_restore_decrypts_verifies_and_lands_the_archive(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    tools = double()
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    tools.calls.clear()

    assert _restore(kit, registry, bundle, dump) == 0

    assert tools.restored == ARCHIVE
    # Listed and read before it is restored, and the backend is asked what
    # it serves both before and after: the verification is the last word,
    # not the log line above it.
    calls = [Path(argv[0]).name for argv in tools.calls if Path(argv[0]).name != age.BINARY]
    (landing,) = [
        i
        for i, argv in enumerate(argv for argv in tools.calls if Path(argv[0]).name != age.BINARY)
        if Path(argv[0]).name == state.PG_RESTORE and any(arg.startswith('--dbname') for arg in argv)
    ]
    assert 'pulumi' in calls[:landing]
    assert 'pulumi' in calls[landing + 1 :]
    assert state.PG_RESTORE in calls[:landing]
    # A provisioned box carries an empty pulumi_state table once anything
    # has opened the backend -- the restore's own first question to `pulumi`
    # included -- so the landing call must drop before it recreates, inside
    # the one transaction, or every restore onto a fresh appliance aborts.
    landing = next(argv for argv in tools.calls if any(value.startswith('--dbname=') for value in argv[1:]))
    assert '--single-transaction' in landing
    assert '--clean' in landing
    assert '--if-exists' in landing
    # An archive from a box whose client roles were superusers names `ci` or
    # `operator` as the owner of its tables (`LISTING` names `ci`), and the
    # operator's restore connects as a role that is no superuser and cannot
    # become either. The objects go to the owner the box's own roles act as,
    # so the archive's ownership is not replayed.
    assert '--no-owner' in landing


def _printing(printed: str, monkeypatch: pytest.MonkeyPatch) -> table.Connection:
    """A backend whose `pulumi stack ls --json` prints exactly this."""

    def run_pulumi(*_args: object, **_kwargs: object) -> str:
        return printed

    monkeypatch.setattr(state.pulumi_cli, 'run_pulumi', run_pulumi)
    return table.Connection(url=URL, env={})


def test_a_stack_listing_that_is_not_json_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    # A backend that answers with a diagnosis rather than a listing: the run
    # ends on a refusal that quotes it, not on the parser's traceback.
    target = _printing('error: could not read stacks from the backend', monkeypatch)

    with pytest.raises(table.StateError):
        _ = state.stacks(target)


def test_a_stack_listing_that_is_not_a_list_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    # An object would otherwise enumerate as no entries: a backend whose
    # answer could not be read would pass for one serving no stack.
    target = _printing('{}', monkeypatch)

    with pytest.raises(table.StateError):
        _ = state.stacks(target)


def test_a_stack_entry_without_a_name_is_named_rather_than_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    # This list is what a restore is verified by and what refuses to overwrite
    # a populated backend, so a nameless entry counted as the empty string
    # would be a stack that exists in one direction and not the other.
    target = _printing('[{"name": "dns"}, {"current": true}]', monkeypatch)

    with pytest.raises(table.StateError):
        _ = state.stacks(target)


def test_an_age_identity_file_holding_only_comments_is_refused(tmp_path: Path) -> None:
    # What `age-keygen`'s header alone looks like, and what a producer that
    # wrote no key leaves behind.
    path = tmp_path / 'drill.key'
    _ = path.write_text('# created: 2026-08-29\n\n')

    with pytest.raises(table.StateError):
        _ = state.identity_file(path, named_by='--identity-file')


def test_a_restore_refuses_a_backend_that_already_serves_stacks(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    """Restoring over live state is how the state is lost, not recovered.

    The rebuild playbooks all restore into a box that has none, so a
    populated backend means the operator is pointing at the wrong one.
    """
    tools = double(before=('dns', 'physical'))
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    tools.calls.clear()

    assert _restore(kit, registry, bundle, dump) == 1

    assert tools.restored is None
    assert tools.programs() == ['pulumi']


def test_force_restores_over_them(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    tools = double(before=('dns', 'physical'))
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0

    assert _restore(kit, registry, bundle, dump, force=True) == 0

    assert tools.restored == ARCHIVE


@pytest.mark.parametrize('holds', list(NO_STACK.values()), ids=list(NO_STACK))
def test_force_does_not_restore_an_archive_holding_no_stack(
    double: Callable[..., Double], registry: escrow.Registry, bundle: Path, tmp_path: Path, holds: str
) -> None:
    """The one restore that would wipe live state is refused before the database is touched.

    `--clean` drops the state table inside the restore's transaction, so an
    archive whose rows hold no stack, loaded over a backend serving stacks,
    exits 0 and leaves that backend serving none. The restore's closing
    `stack ls` would fail the command, but only after the state is gone.
    """
    tools = double(before=('dns', 'physical'), holds=holds)
    dump = tmp_path / 'state.dump'
    _ = dump.write_bytes(ARCHIVE)

    with pytest.raises(table.StateError, match='holds no stack checkpoint'):
        _ = _restore(None, registry, bundle, dump, force=True)

    assert tools.restored is None
    assert [program for program, _ in tools.connections()] == ['pulumi']


def test_a_backend_that_cannot_answer_yet_is_not_a_reason_to_refuse(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    """A backend that cannot answer the guard's question is not read as serving state.

    A box provisioned minutes ago answers with no stack; one that does not
    answer at all -- still coming up, or refusing the question -- has told
    the guard nothing, which must not be read as "there is state here", or
    no rebuild could ever finish while it lasted.
    """
    tools = double(answers_before=False)
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0

    assert _restore(kit, registry, bundle, dump) == 0

    assert tools.restored == ARCHIVE


def test_a_restore_that_lands_nothing_reports_failure(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    # `pg_restore` succeeded and the backend still serves nothing: the
    # command's own verification is what turns that into a failure.
    _ = double(after=())
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0

    assert _restore(kit, registry, bundle, dump) == 1


def test_a_plain_archive_needs_neither_kit_nor_key(
    double: Callable[..., Double], registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    # What a `pg_dump` taken by hand, or a dump already decrypted elsewhere,
    # looks like. Nothing about it needs opening, so nothing opens the kit.
    tools = double()
    dump = tmp_path / 'state.dump'
    _ = dump.write_bytes(ARCHIVE)

    assert _restore(None, registry, bundle, dump) == 0

    assert tools.restored == ARCHIVE


def test_a_dump_that_is_not_there_says_so(
    double: Callable[..., Double], registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    # A mistyped path is the most ordinary way to reach this command, and it
    # should read as one rather than as a traceback.
    _ = double()

    with pytest.raises(table.StateError):
        _ = _restore(None, registry, bundle, tmp_path / 'never-written.dump.age')


def test_a_truncated_ciphertext_never_becomes_an_archive(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    """A download that stopped early still starts with the age header.

    Nothing else about it is right, and `age` is what notices: the format is
    authenticated, so a restore never gets the chance to feed a half-file to
    a database.
    """
    tools = double()
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    _ = dump.write_bytes(dump.read_bytes()[:-64])

    with pytest.raises(table.StateError, match=age.BINARY):
        _ = _restore(kit, registry, bundle, dump)

    assert tools.restored is None


def test_a_restore_whose_kit_password_is_mistyped_says_so_and_calls_no_key_missing(
    double: Callable[..., Double],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    bundle: Path,
    tmp_path: Path,
) -> None:
    """The operator judges the dump by this line: a kit said to hold no recovery key sends them to an older dump."""
    tools = double()
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    # The kit on disk holds the key that opens the dump.
    path = tmp_path / 'kit.kdbx'
    kdbx.KdbxStore.create(path, 'the password').put(escrow.RECOVERY_ENTRY, 'an-id', kit.get(escrow.RECOVERY_ENTRY))

    def mistyped(_prompt: str) -> str:
        return 'the pasword'

    monkeypatch.setattr('getpass.getpass', mistyped)
    argv = ['--kdbx', str(path), '--escrow', str(registry.root), 'restore', str(dump), '--bundle', str(bundle)]

    assert cli.main(argv) == 1

    assert tools.restored is None
    (said,) = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    # The repair of a kit that has no recovery key is a command that makes one.
    assert named_leaves(said) == []


def test_an_armored_dump_is_recognized_as_one(tmp_path: Path) -> None:
    # The escrow's own ciphertexts are armored, and a dump someone opened
    # and re-encrypted by hand may be too. Both are age files.
    path = tmp_path / 'armored.age'
    _ = path.write_text(age.encrypt('not really an archive', [age.generate().public]))

    assert state.encrypted(path)


def test_the_drill_key_restores_without_a_kit(
    double: Callable[..., Double],
    monkeypatch: pytest.MonkeyPatch,
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    bundle: Path,
    tmp_path: Path,
) -> None:
    """The unattended drill (§7.3): one age key in a file, no offline database.

    Driven through `main`, because the property is about the command line:
    naming an identity has to be enough to keep the run from asking for a
    kit that the machine running the drill does not have.
    """
    tools = double()
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    key = tmp_path / 'drill.key'
    _ = key.write_text(f'# created by age-keygen\n{_identities(kit, registry)[0]}\n')
    monkeypatch.setenv(kdbx.PATH_ENV, str(tmp_path / 'there-is-no-kit-here.kdbx'))

    code = cli.main(['restore', str(dump), '--identity-file', str(key), '--bundle', str(bundle)])

    assert code == 0
    assert tools.restored == ARCHIVE


def test_a_dump_taken_with_the_drill_recipient_on_file_opens_with_the_drill_key_alone(
    double: Callable[..., Double],
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    bundle: Path,
    tmp_path: Path,
    drill_recipient_file: Path,
) -> None:
    """The round trip the drill runs: encrypted here to the recipient on file, opened there with no kit.

    The operator's dump reads the same recipient list as the box, so a hand-
    taken dump is one the drill can open exactly as a nightly one is; and the
    escrowed generations still open it, because the drill key is a third
    recipient and never a replacement.
    """
    tools = double()
    drill = age.generate()
    _ = drill_recipient_file.write_text(f'# the drill key, public half\n{drill.public}\n')
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    key = tmp_path / 'drill.key'
    _ = key.write_text(f'{drill.secret}\n')

    assert _restore(None, registry, bundle, dump, identity=key) == 0

    assert tools.restored == ARCHIVE
    opened = tmp_path / 'opened.dump'
    state.decrypt(dump, opened, _identities(kit, registry))
    assert opened.read_bytes() == ARCHIVE


def test_the_wrong_identity_is_a_refusal_rather_than_a_restore(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    tools = double()
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    key = tmp_path / 'stranger.key'
    _ = key.write_text(f'{age.generate().secret}\n')

    with pytest.raises(table.StateError, match=age.BINARY):
        _ = _restore(None, registry, bundle, dump, identity=key)

    assert tools.restored is None


@pytest.mark.parametrize(
    'held',
    [
        'AGE-SECRET-KEY-1MADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUP00',
        'AGE-SECRET-KEY-PQ-1MADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUPMADEUP00',
        'a-made-up-value-of-no-form',
    ],
    ids=['damaged', 'damaged-post-quantum', 'no-identity'],
)
def test_what_age_cannot_take_for_an_identity_is_not_in_the_refusal(
    double: Callable[..., Double],
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    bundle: Path,
    tmp_path: Path,
    held: str,
) -> None:
    """The refusal quotes `age`, so this is a property of the pinned `age` too."""
    _ = double()
    dump = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, dump) == 0
    key = tmp_path / 'damaged.key'
    _ = key.write_text(f'{held}\n')

    with pytest.raises(table.StateError) as refused:
        _ = _restore(None, registry, bundle, dump, identity=key)

    assert held not in str(refused.value)


def _step(argv: Sequence[str]) -> str | None:
    """Which slow step this invocation does, read off the tool and its arguments; `None` for any other call.

    The escrow opens its own ciphertexts with the same binary, so `age` alone
    does not identify a step: the file-to-file form is the one these commands
    make, and it is the one that names an output. `pg_restore` reads an
    archive with `--list` or `--data-only` and writes one otherwise.
    """
    program = Path(argv[0]).name
    if program == state.PG_DUMP:
        return 'dump'
    if program == state.PG_RESTORE:
        return 'verify' if {'--list', '--data-only'} & set(argv) else 'restore'
    if program == age.BINARY and '--output' in argv:
        return 'encrypt' if '--encrypt' in argv else 'decrypt'
    if program == 'pulumi':
        return 'list stacks'
    return None


def _steps(tools: Double) -> list[str]:
    return [step for step in map(_step, tools.calls) if step is not None]


def test_the_dump_and_the_restore_run_their_steps_in_order_and_each_once(
    double: Callable[..., Double], kit: kdbx.KdbxStore, registry: escrow.Registry, bundle: Path, tmp_path: Path
) -> None:
    """The archive is verified before it is encrypted, and before it lands.

    Verifying is two reads of the archive, its listing and then its stack
    rows. A restore asks the backend what it serves on both sides of the
    landing, because the answer after it is the restore's own verification.
    Any other step run twice is a second transfer of the whole state, or a
    second write.
    """
    tools = double()
    dump = tmp_path / 'taken.dump.age'

    assert _dump(kit, registry, bundle, dump) == 0
    assert _steps(tools) == ['dump', 'verify', 'verify', 'encrypt']

    tools.calls.clear()
    assert _restore(kit, registry, bundle, dump) == 0
    assert _steps(tools) == ['list stacks', 'decrypt', 'verify', 'verify', 'restore', 'list stacks']


def test_the_default_name_is_the_one_the_appliance_uses() -> None:
    """The stamp and the suffix are the appliance's own, read off the script that names its objects.

    `state-dump.sh` names each object `$B2_PREFIX/<stamp><suffix>`, with the
    stamp from `date -u +<format>`; a local dump keeps both so that the two
    sort and read the same way, and prefixes the appliance's name.
    """
    import datetime as dt

    script = render.machine_file(render.DUMP_SCRIPT)
    (stamp_format,) = re.findall(r'^\s*stamp=\$\(date -u \+(\S+)\)$', script, re.MULTILINE)
    (suffix,) = re.findall(r'^\s*name="\$B2_PREFIX/\$stamp([^"$]+)"$', script, re.MULTILINE)
    now = dt.datetime(2026, 8, 26, 2, 30, tzinfo=dt.UTC)

    assert state.dump_name(now) == f'{settings.NAME}-{now.strftime(stamp_format)}{suffix}'


def test_the_dump_and_the_kit_restore_hand_their_handlers_what_the_command_line_said(
    registry: escrow.Registry, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`main` reads each argument by its parser's name and hands it on under its handler's.

    Each handler is replaced by one that binds the call against the real
    handler's signature, so a name changed on one side and not the other
    fails here: a dest the parser no longer sets fails as `main` reads it, and
    a parameter the handler no longer takes fails the bind.
    """
    kit = MemoryKit()
    handed: dict[str, dict[str, object]] = {}

    def recording(name: str, real: Callable[..., int]) -> Callable[..., int]:
        def record(*args: object, **kwargs: object) -> int:
            handed[name] = dict(inspect.signature(real).bind(*args, **kwargs).arguments)
            return 0

        return record

    monkeypatch.setattr(cli, '_dump', recording('dump', cli._dump))  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(cli, '_restore', recording('restore', cli._restore))  # pyright: ignore[reportPrivateUsage]

    def the_kit(_path: Path | None = None) -> kdbx.KdbxStore:
        return kit

    def the_registry(_root: Path | None = None) -> escrow.Registry:
        return registry

    monkeypatch.setattr(kdbx.KdbxStore, 'from_env', the_kit)
    monkeypatch.setattr(cli.escrow.Registry, 'open', the_registry)
    bundle, output, dump = tmp_path / 'bundle', tmp_path / 'taken.dump.age', tmp_path / 'a.dump.age'

    assert cli.main(['dump', '--output', str(output), '--bundle', str(bundle)]) == 0
    assert cli.main(['restore', str(dump), '--force', '--bundle', str(bundle)]) == 0

    assert handed['dump'] == {'store': kit, 'registry': registry, 'bundle_dir': bundle, 'output': output}
    assert handed['restore'] == {
        'store': kit,
        'registry': registry,
        'bundle_dir': bundle,
        'source': dump,
        'identity': None,
        'force': True,
    }


def _writes_the_operator_bundle(message: str) -> bool:
    """Whether a message names one `state-backend` command, and it writes the operator's bundle.

    Parsed by that command's own parser, so the remedy is one an operator can
    run as written.
    """
    commands = re.findall(r'`state-backend ([^`]*)`', message)
    if len(commands) != 1:
        return False
    parsed = state_backend_cli.build_parser().parse_args(shlex.split(commands[0]))
    return (parsed.action, parsed.name) == ('bundle', 'operator')


def test_a_bundle_that_is_not_there_names_the_command_that_writes_one(tmp_path: Path) -> None:
    with pytest.raises(table.StateError) as refusal:
        _ = state.connection(tmp_path / 'nothing-here')

    assert _writes_the_operator_bundle(str(refusal.value))


def test_the_connection_is_the_url_plus_the_bundle_beside_it(bundle: Path) -> None:
    """Where the certificates are comes from where the URL was found.

    The URL says nothing about this machine, so a run that did not add the
    three variables would authenticate as nobody -- which the box refuses.
    """
    target = state.connection(bundle)

    assert target.url == URL
    assert target.env == {
        'PGSSLROOTCERT': str(bundle / CA_FILE),
        'PGSSLCERT': str(bundle / CERT_FILE),
        'PGSSLKEY': str(bundle / KEY_FILE),
    }


def test_every_tool_that_connects_is_handed_the_bundle(
    double: Callable[..., Double],
    monkeypatch: pytest.MonkeyPatch,
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    bundle: Path,
    tmp_path: Path,
) -> None:
    """`pg_dump`, `pg_restore` and `pulumi` all read the bundle's TLS variables and the connect timeout.

    They are three different clients of one connection -- libpq twice and the
    driver behind Pulumi's Postgres backend once -- and a path-free URL is
    unusable to any of them without the bundle's paths; an ambient
    `PGCONNECT_TIMEOUT` must not weaken or disable the connect bound either.
    """
    monkeypatch.setenv(table.CONNECT_TIMEOUT_ENV, '0')
    tools = double()
    taken = tmp_path / 'taken.dump.age'
    assert _dump(kit, registry, bundle, taken) == 0
    assert _restore(kit, registry, bundle, taken) == 0

    expected = {**state.connection(bundle).env, table.CONNECT_TIMEOUT_ENV: str(table.CONNECT_TIMEOUT)}
    opened = tools.connections()
    assert {program for program, _ in opened} == {state.PG_DUMP, state.PG_RESTORE, 'pulumi'}
    for program, environment in opened:
        assert expected.items() <= environment.items(), program


def test_a_url_that_still_carries_its_paths_works_and_says_what_to_re_run(
    double: Callable[..., Double],
    kit: kdbx.KdbxStore,
    registry: escrow.Registry,
    bundle: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A slot written before this split keeps working, loudly.

    Nothing has to be converted: a connection-string parameter overrides the
    variable of the same meaning, so the paths in an older URL are what libpq
    uses and the bundle they name is the bundle it connects with. What the
    operator is told is that this string is the one thing in the slot that a
    moved checkout invalidates, and which command rewrites it.
    """
    tools = double()
    _ = (bundle / URL_FILE).write_text(f'{LEGACY_URL}\n')

    with caplog.at_level(logging.WARNING):
        assert _dump(kit, registry, bundle, tmp_path / 'taken.dump.age') == 0

    assert f'--dbname={dump_url(LEGACY_URL)}' in tools.argv(state.PG_DUMP)
    assert any(_writes_the_operator_bundle(record.getMessage()) for record in caplog.records)
