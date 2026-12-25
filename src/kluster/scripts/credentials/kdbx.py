"""Access to the KeePassXC databases the credential scripts read and write.

The seed kit is the canonical offline store (docs/credentials.md §2.1): §2's
rows live in it and nowhere else, and a rotation playbook's "update the offline
store" step writes it. Scripting that step is what keeps the store fresh
without upkeep — the write events *are* the rotation events.

Credentials are also *read* from here, so minting a key never needs its parent
secret in an environment variable or a shell history: the operator types the
master password once and the script takes it from there.

The database is manipulated in-process through `pykeepass` rather than by
shelling out to `keepassxc-cli`. Two reasons: `bootstrap` and `rotate` each
have to *create* a database (§4), which the CLI can do only interactively; and
a library call cannot leak a secret into an argv another process can read.
`pykeepass` ships no type information, so this module is the whole of its
untyped surface -- everything it exports is annotated.

A master password is taken from the desktop secret store (the freedesktop
Secret Service, or the platform equivalent) before anyone is prompted for it,
so a `bootstrap` that opens the kit and then runs for minutes is not guarded
by a password typed into a process nobody is watching. The store is reached
through `kluster.lib.acquisition`, because the account roots (`masters.py`)
and the operator passphrase live in the same store under their own keys and
there is to be one mechanism, not two. Nothing is written to the store as a
side effect of a run: each write is a command the operator ran by name --
`credentials kit password remember`, `credentials root <name> remember`, and
`credentials derived operator-passphrase generate` and `recover` -- so a
machine where none of them has run behaves as if it had no store.
"""

# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false

from __future__ import annotations

import getpass
import logging
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast
from uuid import uuid4

from pykeepass import PyKeePass, create_database
from pykeepass.exceptions import CredentialsError

from kluster.lib import Refused, acquisition
from kluster.lib.acquisition import remembered
from kluster.lib.secret import Secret

if TYPE_CHECKING:
    from pykeepass.entry import Entry
    from pykeepass.group import Group

log = logging.getLogger(__name__)

#: The variable naming the seed kit's path (credentials.md §2.1) where
#: `--kdbx` does not. The kit is one file in the operator's synced folder, at a
#: path that differs from one workstation to the next, so each workstation's
#: environment says where it is.
PATH_ENV = 'KLUSTER_KDBX'

#: Secret Service collection entries are keyed by (service, account), under
#: the one service `kluster.lib.acquisition` keeps every stored value in. A
#: kit's account is its file name (`KdbxStore.account`), so one file is one
#: entry by whatever path a machine reaches it and after it moves; an account
#: root's key holds a `/`, which no file name does, so the two never meet. Two
#: databases with one name share an entry, which costs a typed password and
#: not a run: a stored password that does not open the database falls through
#: to the prompt (`KdbxStore.unlock`).
#:
#: The name is held outside this program once a password has been remembered:
#: the secret store keeps it. Changing the key is therefore a migration for
#: every machine holding a password under the old one, not an edit; an entry
#: under the old key is no longer read, and the kit prompts as though nothing
#: had been remembered.
KEYRING_SERVICE = acquisition.KEYRING_SERVICE

#: The attributes an entry carries natively; anything else is a custom
#: property, which is how a seed records what it is without spending a field.
_NATIVE = ('Title', 'UserName', 'Password', 'URL', 'Notes')

#: What a successor kit's `DatabaseDescription` says, followed by the
#: predecessor's `uuid` (credentials.md §4.2). The description is the one
#: field of a KeePass database that is about the file rather than about a row,
#: which is what a statement of lineage is.
LINEAGE_PREFIX = 'kluster: successor of '


class KdbxError(Refused):
    pass


class NoPassword(Refused):
    """The prompt for a kit's password was ended and not answered.

    Not a `KdbxError`, which a caller may answer by asking again.
    """


def ask_password(name: str, *, what: str = 'master password') -> str:
    """The password typed for the kit `name`, unechoed; Ctrl-D refuses (`NoPassword`)."""
    try:
        return getpass.getpass(f'{what} for {name}: ')
    except EOFError as exc:
        raise NoPassword(f'no password was given for {name}, so it was neither opened nor made') from exc


def store(account: str, secret: str) -> None:
    """Put a secret in the desktop store under `account` (`acquisition.store`).

    The kit's master password goes there through this, as the command the
    operator ran by name, `credentials kit password remember`.
    """
    acquisition.store(account, secret)


def unstore(account: str) -> None:
    """Remove it again, refused where there is nothing to remove."""
    if not acquisition.unstore(account):
        raise KdbxError(f'nothing stored for {account}')


def locate(given: Path | None = None) -> Path:
    """The kit's path: `given` (`--kdbx`), else `$KLUSTER_KDBX`; refused where neither names one.

    The kit is one file in the operator's synced folder (credentials.md
    §2.1), and only these two say where, so the refusal comes before any
    file is looked for. A leading `~` is expanded in both, since a shell
    leaves the one in `--kdbx=~/…` as it is.
    """
    if given is not None:
        return given.expanduser()
    raw = os.environ.get(PATH_ENV)
    if not raw:
        raise KdbxError(f'no kit named: set {PATH_ENV} to its path, or pass --kdbx')
    return Path(raw).expanduser()


def kit_stands_at(path: Path) -> bool:
    """Whether a kit is at `path`: True for a file there, False where the place is free for a new one, else refused.

    Neither can be said of a link that leads nowhere, at `path` or on the way
    to it: the kit it names is somewhere this machine does not reach now, such
    as a stick that is not mounted, and a kit made in the link's place would
    have its name and other keys in it. Nor of a path below a directory the
    user may not enter, or one that leads to something other than a file.
    """
    try:
        found = path.stat()
    except FileNotFoundError:
        kit = path.absolute()
        nearest = next(level for level in (kit, *kit.parents) if os.path.lexists(level))
        if nearest.exists():
            return False
        why = (
            f'{nearest} is a link to {nearest.resolve()}, and nothing is there. Mount what holds the kit, or give '
            'another path'
        )
    except OSError as exc:
        why = f'the path cannot be followed ({exc.strerror}). Give another path, or clear what stops this one'
    else:
        if stat.S_ISREG(found.st_mode):
            return True
        why = 'what is there is not a file. Give the path of the kit itself'
    raise Refused(f'no kit can be opened or made at {path}: {why}')


def require_writable(path: Path) -> None:
    """Refuse a kit's path whose directory takes no file: a read-only medium, or a directory that is not the operator's.

    The directory and not the kit, because a save writes a file beside the
    kit and moves it over the kit. For a kit named by a link that is the
    directory of the kit the link leads to, where `KdbxStore` saves. Where the
    directory is not there yet the nearest one above it is asked, which is
    where the missing levels are made. A path `kit_stands_at` refuses is
    refused here too.

    What it does not see is a write that fails for another reason: a full
    medium, or one that goes away after the question.
    """
    kit = path.resolve() if kit_stands_at(path) else path.absolute()
    above = next(level for level in kit.parents if level.is_dir())
    if not os.access(above, os.W_OK | os.X_OK):
        raise Refused(f'{path} cannot be written: nothing can be put in {above}')


def _path(entry: str) -> list[str]:
    """An entry path as pykeepass addresses it: `'seeds/B2 seed key'` -> `['seeds', 'B2 seed key']`."""
    return [part for part in entry.strip('/').split('/') if part]


def _first[T](found: T | list[T] | None) -> T | None:
    """The one thing a path lookup found, whichever shape the library returned.

    `find_entries(path=...)` and `find_groups(path=...)` match at most one, but
    their signatures admit a list; collapsing both shapes here is what keeps
    every caller from doing it again.
    """
    if isinstance(found, list):
        return found[0] if found else None
    return found


@dataclass
class KdbxStore:
    """One KeePassXC database, unlocked at most once per process.

    The master password is asked for once, when the kit is first unlocked, and
    kept only in memory for the lifetime of the run, so a bring-up that touches the kit five times
    still asks once (§4.1).
    """

    path: Path
    #: The unlocked database, which holds the master password as `.password`.
    #: Out of the repr and out of comparison for that, whatever `PyKeePass`
    #: itself prints; `path` is what tells two stores apart.
    _db: Annotated[PyKeePass | None, Secret] = field(default=None, repr=False, compare=False)

    @classmethod
    def from_env(cls, path: Path | None = None) -> KdbxStore:
        path = locate(path)
        if not kit_stands_at(path):
            raise KdbxError(f'no database at {path}')
        return cls(path=path)

    @classmethod
    def create(cls, path: Path, password: str) -> KdbxStore:
        """A new, empty database — the output of `bootstrap` and of `rotate`.

        Refuses an existing file: rotation writes a *new* database and the old
        one stays until the rotation that wrote the successor has been
        verified (§4.2), so overwriting is never the intent.

        The database is given a root-group UUID of its own. `pykeepass` makes
        a new database by copying a blank one it ships, so without this every
        kit this program created would share that template's UUID and `uuid`
        could not tell one from another -- which is what the lineage marker
        (`mark_successor_of`) relies on it doing. A kit created before this
        rule carries the template's UUID; that costs nothing to a successor
        written from it, and only two such kits are indistinguishable.
        """
        from . import workstation

        if kit_stands_at(path):
            raise KdbxError(f'{path} already exists; rotation writes a new file rather than replacing one')
        require_writable(path)
        # A directory this makes is `0700`, the operator's alone; what is done
        # to one that already exists is `secret_dir`'s rule.
        _ = workstation.secret_dir(path.parent)
        db = create_database(str(path), password=password)
        cast('Group', db.root_group).uuid = uuid4()
        db.save()
        return cls(path=path, _db=db)

    def unlock(self) -> None:
        """Open the database, asking the secret store before asking the operator.

        Opening up front means a wrong password fails before a rotation has
        minted anything, not halfway through one. A stored password that no
        longer opens the database falls through to the prompt rather than
        failing: a stale entry should cost one typed password, not a run.
        """
        if self._db is not None:
            return
        stored = self._remembered()
        if stored is not None:
            try:
                self.unlock_with(stored)
            except KdbxError:
                log.warning('the stored password for %s no longer opens it', self.path.name)
            else:
                return
        else:
            # A ceremony is a dozen commands, and a machine that has never
            # opted in prompts on every one of them. Naming the command that
            # ends that is cheaper than the operator wondering whether the
            # store is broken.
            log.info('no password stored for %s; `credentials kit password remember` stops this prompt', self.path.name)
        self.unlock_with(ask_password(self.path.name))

    def open_for_writing(self) -> None:
        """Unlock the kit and hold that it can be saved, so that what is made to be stored in it has where to go.

        For a command to call before it asks a platform or the operator for
        anything: the kit is otherwise opened by its first use, which for a
        row that is only written is the write, after the credential exists.
        """
        self.unlock()
        require_writable(self.path)

    @property
    def account(self) -> str:
        """This kit's key in the desktop secret store: its file name.

        A kit's path is a fact of the machine rather than of the kit: one
        file is reached by a relative path, an absolute one and a symlinked
        folder, sits at a different path on each workstation that syncs it,
        and moves with the folder that holds it. The name is the part of the
        path every one of those shares, so each is one entry, and `forget`
        names that entry whether or not the file is still there.

        Two different databases with one name share the entry: a successor
        that `credentials kit rotate --into` writes under its predecessor's
        name is the case that makes one. That costs one typed password,
        since `unlock` falls through to the prompt when the stored password
        does not open the database. What would tell two databases apart, the
        root group's `uuid`, is inside the encrypted payload and cannot be
        read before the password is known, so it cannot be the key.

        The secret store remembers this name (`KEYRING_SERVICE`), so changing
        what it is is a migration rather than an edit.
        """
        return self.path.name

    def _remembered(self) -> str | None:
        """The stored master password, or None if there is no store at all."""
        return remembered(self.account)

    def remember(self, password: str) -> None:
        """Put the master password in the desktop secret store."""
        store(self.account, password)

    def forget(self) -> None:
        """Remove it again."""
        try:
            unstore(self.account)
        except KdbxError as exc:
            raise KdbxError(f'no stored password for {self.path}') from exc

    def unlock_with(self, password: str) -> None:
        """Open with a password already in hand.

        A caller that has prompted for itself -- `kit password remember` proves the
        password before storing it, `rotate` creates the successor -- should
        not be made to prompt again through this class.

        A password that does not open the database is a `KdbxError`, which a
        caller may answer by asking for another. A kit no password opens,
        absent, damaged or in a format `pykeepass` does not read, is a plain
        `Refused`, so that neither `unlock` nor a loop that asks again takes
        it for a mistyped password.
        """
        if self._db is not None:
            return
        try:
            # The kit itself where `path` is a link to it: a save moves a file
            # over the name the kit was opened by, which would replace the
            # link and leave the kit behind it without what was saved.
            db = PyKeePass(str(self.path.resolve()), password=password)
            # A format version the library does not know parses to no payload,
            # and raises only here.
            _ = db.tree
        except CredentialsError as exc:
            raise KdbxError(
                f'{self.path} did not open, and nothing in it was read: check the master password first, and then '
                'whether the kit is damaged'
            ) from exc
        except OSError as exc:
            raise Refused(f'{self.path} could not be read: {exc.strerror}') from exc
        # What a damaged kit raises is whatever the parser meets first, from
        # `pykeepass` and the libraries under it, so no list of types covers it.
        except Exception as exc:
            raise Refused(
                f'{self.path} did not open, and nothing in it was read: the kit is damaged, or is in no format this '
                f'program reads ({type(exc).__name__}), which no password answers. Use another copy of the kit'
            ) from exc
        self._db = db

    @property
    def _open(self) -> PyKeePass:
        self.unlock()
        assert self._db is not None
        return self._db

    @property
    def uuid(self) -> str:
        """The database's identity: its root group's UUID.

        A copy of the file carries the same one and a database `create` made
        does not, so two stores answering the same `uuid` are one database
        under two names, whichever paths they were opened by.
        """
        return str(cast('Group', self._open.root_group).uuid)

    def mark_successor_of(self, predecessor_uuid: str) -> None:
        """Record in the database's description that it is the successor of `predecessor_uuid`.

        Lineage, not progress: it says what the file *is*, which stays true
        whatever rows are later written into it or deleted from it, and
        `rotate` checks it against the predecessor in hand rather than
        believing it (§4.2).
        """
        self._open.database_description = f'{LINEAGE_PREFIX}{predecessor_uuid}'
        self._open.save()
        log.info('kdbx: marked %s as the successor of %s', self.path.name, predecessor_uuid)

    def predecessor_uuid(self) -> str | None:
        """The `uuid` this database was marked the successor of, or None where it was never marked."""
        description = str(self._open.database_description or '')
        if not description.startswith(LINEAGE_PREFIX):
            return None
        return description.removeprefix(LINEAGE_PREFIX).strip()

    def _find(self, entry: str) -> Entry | None:
        """The entry, or None where the opened database has none there."""
        return _first(cast('Entry | list[Entry] | None', self._open.find_entries(path=_path(entry))))

    def _entry(self, entry: str) -> Entry:
        found = self._find(entry)
        if found is None:
            raise KdbxError(f'no entry {entry!r} in {self.path} (try: credentials kit ls)')
        return found

    def entries(self, group: str = '/') -> list[str]:
        """Entry paths under `group`, so a caller can be told what exists."""
        prefix = _path(group)
        found = cast('list[Entry]', self._open.entries or [])
        paths = ('/'.join(part for part in entry.path if part) for entry in found if entry.path)
        return sorted(path for path in paths if _path(path)[: len(prefix)] == prefix)

    def describe(self, entry: str) -> dict[str, str]:
        """The entry's non-secret attributes — enough to diagnose a wrong field."""
        found = self._entry(entry)
        return {
            'Title': str(found.title or ''),
            'UserName': str(found.username or ''),
            'URL': str(found.url or ''),
            'Notes': str(found.notes or ''),
        }

    def get(self, entry: str, attribute: str = 'Password') -> str:
        found = self._entry(entry)
        match attribute:
            case 'Password':
                value = found.password
            case 'UserName':
                value = found.username
            case 'Title':
                value = found.title
            case 'URL':
                value = found.url
            case 'Notes':
                value = found.notes
            case custom:
                value = found.get_custom_property(custom)
        if value is None:
            raise KdbxError(f'entry {entry!r} has no {attribute}')
        return str(value)

    def _group(self, parts: list[str]) -> Group:
        """The group at `parts`, creating every level that is missing."""
        group = cast('Group', self._open.root_group)
        for depth in range(1, len(parts) + 1):
            existing = _first(cast('Group | list[Group] | None', self._open.find_groups(path=parts[:depth])))
            group = existing if existing is not None else self._open.add_group(group, parts[depth - 1])
        return group

    def attach(self, entry: str, filename: str, data: bytes) -> None:
        """Attach a file to an entry, replacing one of the same name.

        Where key material that is a file rather than a string lives (§2.1),
        because a password field holds one line.
        """
        found = self._entry(entry)
        for existing in list(found.attachments):
            if existing.filename == filename:
                found.delete_attachment(existing)
        binary_id = self._open.add_binary(data)
        _ = found.add_attachment(binary_id, filename)
        self._open.save()
        log.info('kdbx: attached %s to %s', filename, entry)

    def attachment(self, entry: str, filename: str) -> bytes:
        """One attachment's bytes."""
        found = self._entry(entry)
        for existing in found.attachments:
            if existing.filename == filename:
                return bytes(existing.data)
        raise KdbxError(f'entry {entry!r} has no attachment {filename!r}')

    def attachments(self, entry: str) -> list[str]:
        """The names of an entry's attachments."""
        return sorted(str(a.filename) for a in self._entry(entry).attachments)

    def set_attribute(self, entry: str, name: str, value: str, *, protect: bool = True) -> None:
        """Write a custom attribute, protected like the password field by default.

        Where a row whose credential is more than an identifier and a secret
        records the rest, `UserName` and `Password` being spoken for (§2).
        Protected by default because what lands here is account data, and a
        listing has no reason to hand it out.
        """
        found = self._entry(entry)
        found.set_custom_property(name, value, protect=protect)
        self._open.save()
        log.info('kdbx: set %s on %s', name, entry)

    def attribute(self, entry: str, name: str) -> str:
        """One custom attribute's value."""
        return self.get(entry, attribute=name)

    def attributes(self, entry: str) -> list[str]:
        """The names of an entry's custom attributes."""
        return sorted(str(name) for name in self._entry(entry).custom_properties)

    def has(self, entry: str) -> bool:
        """Whether the opened database has the entry; a kit that does not open is refused, never a no."""
        return self._find(entry) is not None

    def put(self, entry: str, username: str, secret: str) -> None:
        """Create `entry`, or replace both the username and the password of an existing one.

        Both halves, because the username is the row's identifier (§2) -- what
        an operator reading the row matches against a platform's listing --
        and a secret replaced under its predecessor's identifier would read as
        the predecessor.

        Idempotent by design: a rotation playbook re-runs the same call. The
        database is saved on every write, so an interrupted run leaves the
        writes that already succeeded on disk rather than in memory.
        """
        existing = self._find(entry)
        if existing is None:
            parts = _path(entry)
            _ = self._open.add_entry(self._group(parts[:-1]), parts[-1], username, secret)
            verb = 'added'
        else:
            existing.username = username
            existing.password = secret
            verb = 'edited'
        self._open.save()
        log.info('kdbx: %s %s', verb, entry)
