"""One etcd snapshot out of the backup bucket: chosen, downloaded, opened, checked, and its status read.

**Which object.** `talos-backup` names each snapshot
`etcd/<cluster>-<RFC 3339 UTC>.snap.age` (`components.backup.etcd`), a
fixed-width stamp, so name order is time order and the newest snapshot is the
last name. A name of another form would break that order, so the newest is
taken only from names of that form, and a run that finds none of them names
what it found instead. An object is named by the start of its name: the whole
name takes that object, and a stamp cut short the newest snapshot of that
hour, day or month.

**The bucket is read through rclone**, over B2's S3-compatible API, with the
remote `kluster.lib.bucket` configures in the environment of each run and the
snapshots' read-only key in the same environment, never in an argument.
Every listing sends one request a page and no HEAD per object: rclone would
otherwise read each object's modification time and MIME type off its
metadata, so it is told to take the time the bucket stored the object at
(`--use-server-modtime`) and to leave the type out (`--no-mimetype`). The
prefix is addressed with its trailing `/` (`kluster.lib.bucket`), and a
download carries `--error-on-no-transfer`, so a hidden version the bucket no
longer holds, which rclone looks up in a listing, exits 9 and is refused
naming it rather than ending in success and no file. A listing B2 answered
with 401 or 403, the statuses its S3-compatible API refuses a key with, is
refused as the key refused, whichever S3 code came with the status. A
download answered so has a refusal of its own naming both causes the status
covers: B2 answers the HEAD of a current name it no longer holds with 403
to a key without `listBuckets`, which this one is, as it answers a key that
may not read, and the same key listed the name moments before. Either way a
new run lists again. Each run is bounded by the remote's own retry bound
(`kluster.lib.bucket`); a download that keeps receiving bytes runs to its
end.

**Where a current version is unreadable, the versions are listed.** The bucket
hides a snapshot `ETCD_SNAPSHOT_RETENTION_DAYS` after its upload and keeps it
stored for the bucket's version retention after that (cluster/storage.md §4).
Over S3 the hide is a delete marker: a hidden name is missing from the
listing of the current files, and a listing with `--s3-versions` still
names its upload, as a non-current version, under its name with the moment
of its upload inserted before the extension
(`kluster-<stamp>.snap-vYYYY-MM-DD-HHMMSS-mmm.age`, "Versions" in rclone's S3
documentation). `copyto --s3-versions` of that name downloads that version.
So where the current listing holds no snapshot of the name asked for, the
versions are listed, and the newest upload is downloaded by its version's
name. The snapshots' read-only key lists and reads, which covers every call.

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
from kluster.lib import bucket
from kluster.lib.state_backend import state
from kluster.scripts.credentials import b2, derived

log = logging.getLogger(__name__)

#: The prefix the snapshots are written under, with the separator S3 matches
#: a prefix on literally.
PREFIX = f'{conventions.ETCD_SNAPSHOT_PREFIX}/'

#: The prefix as rclone addresses it: the bucket under the remote, and the
#: trailing `/` that spares the HEAD a key without `listBuckets` is refused.
SOURCE = f'{bucket.REMOTE}:{conventions.BUCKET_BACKUP}/{PREFIX}'

#: The name `talos-backup` gives a snapshot: the prefix, the cluster's name
#: and an RFC 3339 UTC stamp of fixed width (`components.backup.etcd`).
SNAPSHOT_NAME = re.compile(
    rf'{re.escape(PREFIX)}{re.escape(conventions.CLUSTER_NAME)}-'
    r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\.snap\.age'
)

#: What a listing with `--s3-versions` inserts before the extension of a
#: non-current version's name: the moment of its upload, in UTC, to the
#: millisecond.
VERSION_SUFFIX = re.compile(r'-v\d{4}-\d{2}-\d{2}-\d{6}-\d{3}(?=\.[^.]*$)')

#: What marks a working copy, a directory `jj` or git snapshots and tracks
#: files in: `.jj/` for a `jj` checkout, `.git` (a directory, or the file a
#: git worktree carries) for a git one (`manual_run.working_copy` reads a
#: checkout by the same markers).
WORKING_COPY_MARKERS = ('.jj', '.git')

#: The pinned tool that checks and reads a snapshot (`mise.toml`, the `etcd`
#: pin), at the etcd release the cluster runs.
ETCDUTL = 'etcdutl'

#: The pinned client that lists the bucket and downloads out of it
#: (`mise.toml`, the `rclone` pin).
RCLONE = 'rclone'

#: The bound on each local tool this runs: a decryption, a restore into a
#: scratch directory and a status read of a snapshot of tens of megabytes, each
#: done in seconds.
TOOL_TIMEOUT = 300

#: rclone's exit status for a run that read nothing under
#: `--error-on-no-transfer` ("List of exit codes" in rclone's documentation).
NOTHING_READ = 9

#: The HTTP statuses B2's S3-compatible API refuses a key with: 401 for a
#: credential it does not accept, 403 for a call the key may not make, which
#: covers a signature made with another secret. rclone prints each failed
#: request's status (`StatusCode: 403,`) beside the S3 code.
REFUSED_STATUSES = frozenset({401, 403})
STATUS_PRINTED = re.compile(r'StatusCode: (\d{3}),')

#: The output `physical` exports the backup bucket's keys under, and the
#: scope whose key this reads: the snapshots' read-only key.
BACKUP_KEYS = conventions.PHYSICAL_OUTPUTS.backup_keys
READER_SCOPE = conventions.ETCD_READER_SCOPE


class SnapshotRefused(RuntimeError):
    """A fetch that cannot go on, with what was found in its place; never a key or a byte of the snapshot."""


@dataclass(frozen=True)
class Stored:
    """One version of a file under the prefix, as a listing names it.

    `name` is the object's name. `listed` is what rclone addresses that
    version by under `SOURCE`: the name's last part, with the moment of the
    upload inserted where the version is not the current one, which is
    `hidden`. `uploaded` is when the bucket took the version.
    """

    name: str
    listed: str
    hidden: bool
    uploaded: dt.datetime

    def when(self) -> str:
        """`uploaded` in UTC, to the second."""
        return f'{self.uploaded.astimezone(dt.UTC):%Y-%m-%dT%H:%M:%SZ}'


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
    """A snapshot fetched: the version it came from, its status and where it is."""

    stored: Stored
    status: Status
    path: Path


def reader_key(outputs: Mapping[str, object], *, stack: str) -> b2.AppKey:
    """The snapshots' read-only key out of `physical`'s outputs (`derived.bucket_key`), never refused by its content."""
    fields = derived.bucket_key(outputs.get(BACKUP_KEYS), READER_SCOPE, physical=stack)
    field_of = {half: name for name, half in derived.WRITER_KEY_HALVES.items()}
    return b2.AppKey(key_id=fields[field_of['id']], key=fields[field_of['secret']])


def rclone_environment(key: b2.AppKey) -> dict[str, str]:
    """The environment rclone runs in: this process's, with the remote on the account and `key`, and no other rclone setting.

    A setting of rclone's own the caller's environment carries is left out,
    since one such as `RCLONE_DUMP` would print the signed requests.
    """
    inherited = {name: value for name, value in os.environ.items() if not name.startswith('RCLONE_')}
    halves = {bucket.ACCESS_KEY_ID: key.key_id, bucket.SECRET_ACCESS_KEY: key.key}
    return inherited | bucket.remote(conventions.B2_ACCOUNT) | halves


def _key_refused(what: str) -> str:
    """The refusal of a run B2 answered with a refusal status: the reader key refused for `what`."""
    return f"B2 refused the snapshots' read-only key, `{READER_SCOPE}` in `physical`'s `{BACKUP_KEYS}`, for {what}"


def _rclone(arguments: Sequence[str], environment: Mapping[str, str], *, what: str, refused: str) -> str:
    """One rclone run; its standard output, or a refusal naming `what` and the last line rclone wrote.

    A run that read nothing is refused as the bucket not holding `what`, and
    one B2 answered with a refusal status (`REFUSED_STATUSES`) with `refused`.
    """
    try:
        done = subprocess.run([RCLONE, *arguments], env=dict(environment), capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise SnapshotRefused(f'{RCLONE} is not on PATH: mise.toml pins it, so run this under `mise x`') from exc
    if done.returncode == 0:
        return done.stdout
    said = [line for line in done.stderr.splitlines() if line.strip()]
    last = said[-1] if said else 'no output'
    if done.returncode == NOTHING_READ:
        raise SnapshotRefused(f'the bucket no longer holds {what}: {RCLONE} read nothing')
    if {int(status) for status in STATUS_PRINTED.findall(done.stderr)} & REFUSED_STATUSES:
        raise SnapshotRefused(f'{refused}: {last}')
    raise SnapshotRefused(f'{what} failed with exit {done.returncode}: {last}')


def _listed(entry: object, *, versions: bool) -> Stored:
    """One entry of `rclone lsjson`: its path under the prefix and its modification time."""
    if not isinstance(entry, dict):
        raise SnapshotRefused(f'`{RCLONE} lsjson` listed a {type(entry).__name__}, not an object')
    fields = cast('dict[str, object]', entry)
    listed, modified = fields.get('Path'), fields.get('ModTime')
    if not isinstance(listed, str) or not isinstance(modified, str):
        raise SnapshotRefused(f'`{RCLONE} lsjson` listed an entry with no `Path` or no `ModTime`: {sorted(fields)}')
    current = VERSION_SUFFIX.sub('', listed, count=1) if versions else listed
    try:
        uploaded = dt.datetime.fromisoformat(modified)
    except ValueError as exc:
        raise SnapshotRefused(f'`{RCLONE} lsjson` listed {listed} with the time {modified!r}') from exc
    return Stored(name=f'{PREFIX}{current}', listed=listed, hidden=current != listed, uploaded=uploaded)


def _listing(environment: Mapping[str, str], *, versions: bool) -> tuple[Stored, ...]:
    """Every current file under the prefix, or every version of every file with `versions`, hidden ones included."""
    flags = ['--s3-versions'] if versions else []
    what = f'the listing of {"every version under " if versions else ""}{PREFIX}'
    printed = _rclone(
        ['lsjson', '--files-only', '--use-server-modtime', '--no-mimetype', *flags, SOURCE],
        environment,
        what=what,
        refused=_key_refused(what),
    )
    try:
        parsed: object = json.loads(printed)
    except json.JSONDecodeError as exc:
        raise SnapshotRefused(f'`{RCLONE} lsjson` printed no JSON for {what}') from exc
    if not isinstance(parsed, list):
        raise SnapshotRefused(f'`{RCLONE} lsjson` printed a {type(parsed).__name__}, not a list, for {what}')
    return tuple(_listed(entry, versions=versions) for entry in cast('list[object]', parsed))


def _newest(stored: Sequence[Stored], start: str) -> Stored | None:
    """The newest upload of the last name of `talos-backup`'s form that begins with `start`, or None where there is none."""
    snapshots = [it for it in stored if it.name.startswith(start) and SNAPSHOT_NAME.fullmatch(it.name)]
    if not snapshots:
        return None
    last = max(it.name for it in snapshots)
    return max((it for it in snapshots if it.name == last), key=lambda it: it.uploaded)


def _others(stored: Sequence[Stored]) -> str:
    """The names under the prefix that are no snapshot of `talos-backup`'s form, for a refusal."""
    names = sorted({it.name for it in stored if not SNAPSHOT_NAME.fullmatch(it.name)})
    return f': {", ".join(names[:5])}{", …" if len(names) > 5 else ""}' if names else ''


def choose(environment: Mapping[str, str], start: str = PREFIX) -> Stored:
    """The newest snapshot whose name begins with `start`.

    `start` is the whole prefix by default; an object's whole name takes that
    object, and a stamp cut short takes the newest snapshot of that hour, day
    or month. It is looked for among the current files first, and among every
    version where they hold none.
    """
    if not start.startswith(PREFIX):
        raise SnapshotRefused(f'{start} is not under {PREFIX}, the one prefix the snapshots are written under')
    what = f'the newest snapshot named {start}…'

    log.info('listing the current files under %s, for %s', PREFIX, what)
    found = _newest(_listing(environment, versions=False), start)
    if found is not None:
        return found

    log.info('no current file is %s; listing every version under %s, hidden ones included', what, PREFIX)
    versions = _listing(environment, versions=True)
    found = _newest(versions, start)
    if found is not None:
        if found.hidden:
            log.info('%s is hidden: the version taken is the upload under its delete marker', found.name)
        return found
    raise SnapshotRefused(f'no version of any file under {PREFIX} is {what}{_others(versions)}')


def download(environment: Mapping[str, str], stored: Stored, destination: Path) -> None:
    """The bytes of the version `stored` names, written to `destination`; refused naming it where B2 does not hand it over.

    A refusal status names both of its causes, since the same key listed the
    name moments before: the bucket no longer holding a current name, which
    B2 answers with 403 to a key without `listBuckets`, and the key refused.
    """
    version = ['--s3-versions'] if stored.hidden else []
    what = f'{stored.name}, the version uploaded {stored.when()}'
    refused = (
        f'B2 refused the download of {what}, which the same key listed: B2 answers 403 to a name it no longer '
        'holds for a key without `listBuckets`, as it does to a key that may not read; a new run lists again'
    )
    _ = _rclone(
        ['copyto', '--error-on-no-transfer', *version, f'{SOURCE}{stored.listed}', str(destination)],
        environment,
        what=what,
        refused=refused,
    )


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


def fetch(
    environment: Mapping[str, str], *, start: str = PREFIX, destination: Path, identities: Sequence[str]
) -> Fetched:
    """Choose (`choose`), download, open and check one snapshot, and link it to `destination` (`check_destination`).

    `environment` is rclone's, with the reader key in it (`rclone_environment`).
    """
    target = check_destination(destination)
    stored = choose(environment, start)
    try:
        work = tempfile.mkdtemp(prefix='.etcd-snapshot-', dir=target.parent)
    except OSError as exc:
        raise SnapshotRefused(f'no private directory could be made in {target.parent}: {exc.strerror}') from exc
    try:
        ciphertext = Path(work) / 'snapshot.age'
        plaintext = Path(work) / 'snapshot.db'
        log.info('downloading %s, uploaded %s', stored.name, stored.when())
        download(environment, stored, ciphertext)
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
    return Fetched(stored=stored, status=read, path=target)
