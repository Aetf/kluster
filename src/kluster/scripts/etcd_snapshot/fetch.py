"""One etcd snapshot out of the backup bucket: chosen, downloaded, opened, checked, and its status read.

**Which object.** `talos-backup` names each snapshot
`etcd/<cluster>-<RFC 3339 UTC>.snap.age` (`components.backup.etcd`), a
fixed-width stamp, so name order is time order and the newest snapshot is the
last name. A name of another form would break that order, so the newest is
taken only from names of that form, and a run that finds none of them names
what it found instead. An object is named by the start of its name: the whole
name takes that object, and a stamp cut short the newest snapshot of that
hour, day or month.

**Where a current version is unreadable, the versions are listed.** The bucket
hides a snapshot `ETCD_SNAPSHOT_RETENTION_DAYS` after its upload and keeps it
stored for the bucket's version retention after that (cluster/storage.md §4).
A hidden name is missing from `b2_list_file_names`, and its newest version is
the `hide` marker, which holds no bytes; `b2_list_file_versions` still lists
the upload under it, and a download by that version's id returns it. So
where the current listing holds no snapshot of the name asked for, the
versions are listed, and the newest upload is downloaded by its id. The
snapshots' read-only key lists and reads, which covers both calls.

**What is checked before the file is called a snapshot.** It opens with the
identities given: the escrowed backup generations, which every snapshot is
encrypted to, or an identity file. Then `etcdutl snapshot restore` restores it
into a scratch directory, which refuses a snapshot whose sha256 trailer does
not match the bytes before it, or that carries none: the check Talos makes
when it restores the same file (operations.md §3.6, "The recovery is a
restore into a one-member cluster"). The scratch member is deleted. Then
`etcdutl snapshot status` reads the hash, revision, key count and size, the
four values `talosctl bootstrap --recover-from` prints for the file it is
handed, in that command's form.

**The file is the cluster's whole keyspace**, its Secrets among it. Its
destination is named, never defaulted, and refused where its directory lies
in a `jj` or git working copy, which would record it. Every step works in a
directory of its own, created beside the destination and readable by the
operator alone, and the file reaches the destination by a hard link only once
every check has passed, so a destination that exists is never overwritten and
a run that fails leaves no file there.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from kluster import conventions
from kluster.lib.state_backend import state
from kluster.scripts.credentials import b2, derived

log = logging.getLogger(__name__)

#: The prefix the snapshots are written under, with the separator B2 matches
#: a prefix on literally.
PREFIX = f'{conventions.ETCD_SNAPSHOT_PREFIX}/'

#: The name `talos-backup` gives a snapshot: the prefix, the cluster's name
#: and an RFC 3339 UTC stamp of fixed width (`components.backup.etcd`).
SNAPSHOT_NAME = re.compile(
    rf'{re.escape(PREFIX)}{re.escape(conventions.CLUSTER_NAME)}-'
    r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\.snap\.age'
)

#: What marks a working copy, a directory `jj` or git snapshots and tracks
#: files in: `.jj/` for a `jj` checkout, `.git` (a directory, or the file a
#: git worktree carries) for a git one (`manual_run.working_copy` reads a
#: checkout by the same markers).
WORKING_COPY_MARKERS = ('.jj', '.git')

#: The pinned tool that checks and reads a snapshot (`mise.toml`, the `etcd`
#: pin), at the etcd release the cluster runs.
ETCDUTL = 'etcdutl'

#: The bound on each local tool this runs: a decryption, a restore into a
#: scratch directory and a status read of a snapshot of tens of megabytes, each
#: done in seconds.
TOOL_TIMEOUT = 300

#: The output `physical` exports the backup bucket's keys under, and the
#: scope whose key this reads: the snapshots' read-only key.
BACKUP_KEYS = conventions.PHYSICAL_OUTPUTS.backup_keys
READER_SCOPE = conventions.ETCD_READER_SCOPE


class SnapshotRefused(RuntimeError):
    """A fetch that cannot go on, with what was found in its place; never a key or a byte of the snapshot."""


@dataclass(frozen=True)
class Status:
    """What `etcdutl snapshot status` reads off a snapshot.

    `hash` is etcd's hash of the keyspace, not the sha256 trailer: the value
    `talosctl` prints as the first of its four.
    """

    hash: int
    revision: int
    total_keys: int
    total_size: int

    def line(self) -> str:
        """The four values in the form `talosctl etcd snapshot` and `talosctl bootstrap --recover-from` print them."""
        return (
            f'hash {self.hash:08x}, revision {self.revision}, '
            f'total keys {self.total_keys}, total size {self.total_size}'
        )


@dataclass(frozen=True)
class Fetched:
    """A snapshot fetched: the version it came from, whether the bucket hides it, its status and where it is."""

    stored: b2.StoredFile
    hidden: bool
    status: Status
    path: Path


def uploaded(stored: b2.StoredFile) -> str:
    """When B2 took the version, in UTC, to the second."""
    return dt.datetime.fromtimestamp(stored.uploaded_ms / 1000, dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def reader_key(outputs: Mapping[str, object], *, stack: str) -> b2.AppKey:
    """The snapshots' read-only key out of `physical`'s outputs (`derived.bucket_key`), never refused by its content."""
    fields = derived.bucket_key(outputs.get(BACKUP_KEYS), READER_SCOPE, physical=stack)
    field_of = {half: name for name, half in derived.WRITER_KEY_HALVES.items()}
    return b2.AppKey(key_id=fields[field_of['id']], key=fields[field_of['secret']])


def _newest(stored: Sequence[b2.StoredFile], start: str) -> b2.StoredFile | None:
    """The newest upload of the last name of `talos-backup`'s form that begins with `start`, or None where there is none."""
    snapshots = [it for it in stored if it.stored and it.name.startswith(start) and SNAPSHOT_NAME.fullmatch(it.name)]
    if not snapshots:
        return None
    last = max(it.name for it in snapshots)
    return max((it for it in snapshots if it.name == last), key=lambda it: it.uploaded_ms)


def _others(stored: Sequence[b2.StoredFile]) -> str:
    """The names under the prefix that are no snapshot of `talos-backup`'s form, for a refusal."""
    names = sorted({it.name for it in stored if not SNAPSHOT_NAME.fullmatch(it.name)})
    return f': {", ".join(names[:5])}{", …" if len(names) > 5 else ""}' if names else ''


def choose(session: b2.BucketSession, start: str = PREFIX) -> tuple[b2.StoredFile, bool]:
    """The newest snapshot whose name begins with `start`, and whether the bucket hides it.

    `start` is the whole prefix by default; an object's whole name takes that
    object, and a stamp cut short takes the newest snapshot of that hour, day
    or month. It is looked for among the current files first, and among every
    version where they hold none.
    """
    if not start.startswith(PREFIX):
        raise SnapshotRefused(f'{start} is not under {PREFIX}, the one prefix the snapshots are written under')
    what = f'the newest snapshot named {start}…'

    log.info('listing the current files under %s, for %s', start, what)
    found = _newest(session.current(prefix=start), start)
    if found is not None:
        return found, False

    log.info('no current file is %s; listing every version under %s, hidden ones included', what, start)
    versions = session.versions(prefix=start)
    found = _newest(versions, start)
    if found is not None:
        log.info('%s is hidden: the version taken is the upload under its hide marker', found.name)
        return found, True
    raise SnapshotRefused(f'no version of any file under {start} is {what}{_others(versions)}')


def _tool(argv: Sequence[str], *, what: str) -> str:
    """One local tool, bounded; its standard output, or a refusal naming the tool and the last line it wrote."""
    try:
        done = subprocess.run(list(argv), capture_output=True, text=True, timeout=TOOL_TIMEOUT, check=False)
    except FileNotFoundError as exc:
        raise SnapshotRefused(f'{argv[0]} is not on PATH: mise.toml pins it, so run this under `mise x`') from exc
    except subprocess.TimeoutExpired as exc:
        raise SnapshotRefused(f'{what} did not finish within {TOOL_TIMEOUT} seconds') from exc
    if done.returncode != 0:
        said = [line for line in done.stderr.splitlines() if line.strip()]
        raise SnapshotRefused(f'{what} failed with exit {done.returncode}: {said[-1] if said else "no output"}')
    return done.stdout


def decrypt(source: Path, destination: Path, identities: Sequence[str]) -> None:
    """Open the ciphertext with whichever identity fits (`state.decrypt`, identities on standard input), at mode `0600`."""
    state.decrypt(source, destination, identities)
    destination.chmod(0o600)


def check_hash(snapshot: Path, scratch: Path) -> None:
    """Restore the snapshot into `scratch` with `etcdutl`, which refuses a sha256 trailer that does not match; then delete it."""
    member = scratch / 'member'
    try:
        _ = _tool(
            [ETCDUTL, 'snapshot', 'restore', str(snapshot), '--data-dir', str(member)],
            what=f"{ETCDUTL}'s restore, which checks the snapshot's hash",
        )
    finally:
        shutil.rmtree(member, ignore_errors=True)


def _whole(read: Mapping[str, object], field: str) -> int:
    value = read.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise SnapshotRefused(f'`{ETCDUTL} snapshot status -w json` printed no whole number under {field!r}')
    return value


def status(snapshot: Path) -> Status:
    """The snapshot's hash, revision, key count and size, as `etcdutl snapshot status` reads them."""
    printed = _tool([ETCDUTL, 'snapshot', 'status', str(snapshot), '-w', 'json'], what=f'{ETCDUTL} snapshot status')
    try:
        parsed: object = json.loads(printed)
    except json.JSONDecodeError as exc:
        raise SnapshotRefused(f'`{ETCDUTL} snapshot status -w json` printed no JSON') from exc
    if not isinstance(parsed, dict):
        raise SnapshotRefused(f'`{ETCDUTL} snapshot status -w json` printed a {type(parsed).__name__}, not an object')
    read = cast('dict[str, object]', parsed)
    return Status(
        hash=_whole(read, 'hash'),
        revision=_whole(read, 'revision'),
        total_keys=_whole(read, 'totalKey'),
        total_size=_whole(read, 'totalSize'),
    )


def working_copy(directory: Path) -> Path | None:
    """The working copy `directory` lies in, itself or an ancestor holding a marker, or None where it lies in none."""
    for candidate in (directory, *directory.parents):
        if any((candidate / marker).exists() for marker in WORKING_COPY_MARKERS):
            return candidate
    return None


def check_destination(destination: Path) -> Path:
    """`destination` made absolute, refused where it exists, where its directory does not, or where that lies in a working copy.

    The plaintext, the whole keyspace with every Secret in it, is written into
    that directory, and a working copy is where `jj` snapshots every file it
    is not told to ignore into a change of a public repository.
    """
    target = destination.absolute()
    if target.exists() or target.is_symlink():
        raise SnapshotRefused(f'{target} already exists; a fetch never overwrites a file')
    if not target.parent.is_dir():
        raise SnapshotRefused(f'{target.parent} is no directory to write the snapshot into')
    checkout = working_copy(target.parent)
    if checkout is not None:
        raise SnapshotRefused(
            f'{target} lies in the working copy {checkout}, where version control would record the decrypted '
            'snapshot and every Secret in it; name a file outside any checkout, such as '
            '~/.talos/kluster-etcd-recover.snapshot'
        )
    return target


def fetch(session: b2.BucketSession, *, start: str = PREFIX, destination: Path, identities: Sequence[str]) -> Fetched:
    """Choose (`choose`), download, open and check one snapshot, and link it to `destination` (`check_destination`)."""
    target = check_destination(destination)
    stored, hidden = choose(session, start)
    try:
        work = tempfile.mkdtemp(prefix='.etcd-snapshot-', dir=target.parent)
    except OSError as exc:
        raise SnapshotRefused(f'no private directory could be made in {target.parent}: {exc.strerror}') from exc
    try:
        ciphertext = Path(work) / 'snapshot.age'
        plaintext = Path(work) / 'snapshot.db'
        log.info('downloading %s, uploaded %s, by its version id', stored.name, uploaded(stored))
        session.download(stored.file_id, ciphertext)
        log.info('decrypting %s with %d identity/identities', stored.name, len(identities))
        decrypt(ciphertext, plaintext, identities)
        ciphertext.unlink()
        log.info("checking etcd's hash at the end of the snapshot, by restoring it into a scratch directory")
        check_hash(plaintext, Path(work))
        log.info("reading the snapshot's status")
        read = status(plaintext)
        try:
            os.link(plaintext, target)
        except FileExistsError as exc:
            raise SnapshotRefused(f'{target} already exists; a fetch never overwrites a file') from exc
        except OSError as exc:
            raise SnapshotRefused(f'the snapshot could not be linked to {target}: {exc.strerror}') from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return Fetched(stored=stored, hidden=hidden, status=read, path=target)
