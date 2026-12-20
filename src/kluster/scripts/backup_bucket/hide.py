"""A claim's restic repository or a database's barman archive hidden in its backup bucket, by name.

**What is hidden** is every name under one prefix: a claim's
`conventions.volsync_repo_path` or a database's
`conventions.barman_repo_path` in its namespace, each in its family's bucket
(`conventions.BackupFamily.bucket`) and addressed with its trailing `/`
(`kluster.lib.bucket`), so a name that is the prefix without its `/` is never
taken for it; rclone lists the prefix as a directory, which leaves out a name
that extends its last part. Claims and databases are taken by name, never a
whole namespace's prefix.

**The key** is the namespace's writer key of the family that wrote the
prefix, `conventions.writer_scope` of the namespace and the family: it
lists, reads and writes that family's prefix of the namespace and reaches no
other (cluster/storage.md §4).

**The hide is rclone's `delete`**, of the current names a listing finds,
each removed by its name and with no version id. B2 answers that with a
delete marker, a hide, which the writer key's `writeFiles` allows: every
version stays stored until the bucket's lifecycle rule removes it,
`BACKUP_VERSION_RETENTION_DAYS` later. Never `purge`, which on a versioned
bucket lists every version and deletes each by its id, and never
`--s3-versions`, which sends the version id a plain listing leaves out and
turns the removal into the deletion of that version. A B2 bucket is
always versioned, and the writer key holds no `deleteFiles`, so B2 would refuse
either; the hide still asks for the one operation it means.

**The guard: the namespace is gone.** A source that still runs writes to
its repository, and a repository hidden under it is lost with no sign: its
next sync finds no repository, initializes the path again and succeeds, and
the history leaves the bucket with the lifecycle rule. So the hide is
refused while `kubectl` reads the namespace in the cluster, and refused when
`kubectl` cannot read it, since an unread cluster says nothing about what
runs in it. `--live` skips the guard alone, for a namespace whose source
cannot open what its prefix holds and so writes nothing there. For a database
it hides the archive the running database writes to and starts from when it is
made again, which is meant where the database returned to a volume from before
a recovery (cluster/storage.md §5 item 3). One timeline of an archive is hidden
by `timeline`, behind a guard of its own (`cluster_gone`).

**After the hide the prefix is listed again**, and a name it still lists
refuses the run: something writes there.
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from kluster import conventions
from kluster.lib import Refused, bucket

from . import rclone

log = logging.getLogger(__name__)

#: The pinned client the guard reads the cluster with (`mise.toml`, the
#: `kubectl` pin).
KUBECTL = 'kubectl'

#: Long enough for a read across the internet to the cluster's endpoint,
#: short enough that a cluster that does not answer refuses the run rather
#: than holding it.
KUBECTL_TIMEOUT = 60


@dataclass(frozen=True)
class Prefix:
    """One prefix to hide: what it holds, its bucket, its path with the trailing `/`, and the scope of the key that wrote it."""

    what: str
    bucket: str
    path: str
    scope: str

    @property
    def address(self) -> str:
        """The bucket and the path, which is how a line the command prints names the prefix: a path alone names no bucket."""
        return f'{self.bucket}/{self.path}'

    @property
    def source(self) -> str:
        """The prefix as rclone addresses it: its address under the remote."""
        return f'{bucket.REMOTE}:{self.address}'


def prefixes(namespace: str, *, claims: Sequence[str], databases: Sequence[str]) -> tuple[Prefix, ...]:
    """The repository of each claim, by its base name, and the archive of each database, by its name, in `namespace`."""

    def prefix(what: str, path: str, family: conventions.BackupFamily) -> Prefix:
        return Prefix(what, family.bucket, f'{path}/', conventions.writer_scope(namespace, family))

    volsync, barman = conventions.BackupFamily.VOLSYNC, conventions.BackupFamily.BARMAN
    return (
        *(
            prefix(f'the repository of the claim {name}', conventions.volsync_repo_path(namespace, name), volsync)
            for name in claims
        ),
        *(
            prefix(f'the archive of the database {name}', conventions.barman_repo_path(namespace, name), barman)
            for name in databases
        ),
    )


@dataclass(frozen=True)
class Gone:
    """An object of the cluster that must be gone before a hide, and what a refusal says where it stands."""

    what: str
    arguments: tuple[str, ...]
    """What `kubectl get` reads it with."""
    printed: str
    """What `kubectl -o name` prints for it."""
    standing: str
    """Why a hide is refused while it stands, and what to do."""


def namespace_gone(namespace: str) -> Gone:
    """The guard of a whole prefix: what runs in the namespace writes to it."""
    return Gone(
        f'the namespace {namespace}',
        ('namespace', namespace),
        f'namespace/{namespace}',
        'what runs in it writes to the prefixes this would hide; '
        'hide once the apply that removes the application has deleted it. --live hides all the same, for a '
        'source that cannot open what its prefix holds; for a database it hides the archive the running '
        'database writes to and starts from when it is made again',
    )


def cluster_gone(namespace: str, name: str) -> Gone:
    """The guard of a timeline: the database that stands archives on the newest one.

    Its pod archives a last segment as it stops, and a delete in the
    foreground keeps the `Cluster` until the pod is gone.
    """
    return Gone(
        f'the Cluster {name} of {namespace}',
        ('clusters.postgresql.cnpg.io', name, '--namespace', namespace),
        f'cluster.postgresql.cnpg.io/{name}',
        'the database archives to the timeline this would hide; hide once it is gone, deleted with '
        '--cascade=foreground, which waits for its pod',
    )


def read_object(gone: Gone, kubeconfig: str) -> subprocess.CompletedProcess[str]:
    """`kubectl get` of `gone`'s object under `kubeconfig`, its not being found no error; refused where it does not run.

    The kubeconfig is a credential, so it is written to a file of its own in
    a directory only this user can enter, for the length of the one call.
    """
    with tempfile.TemporaryDirectory(prefix='kluster-hide-') as directory:
        path = Path(directory) / 'kubeconfig'
        _ = path.write_text(kubeconfig)
        path.chmod(0o600)
        argv = [KUBECTL, '--kubeconfig', str(path), 'get', *gone.arguments, '--ignore-not-found', '-o', 'name']
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=KUBECTL_TIMEOUT, check=False)
        except FileNotFoundError as exc:
            raise Refused(f'{KUBECTL} is not on PATH: mise.toml pins it, so run this under `mise x`') from exc
        except subprocess.TimeoutExpired as exc:
            raise Refused(
                f'{KUBECTL} did not read {gone.what} within {KUBECTL_TIMEOUT} seconds, so nothing says it is gone'
            ) from exc


def refuse_while_present(gone: Gone, read: subprocess.CompletedProcess[str]) -> None:
    """Refused unless `read`, `read_object`'s run, found no object of `gone`.

    A run that failed is refused as well as one that found it: an unread
    cluster says nothing about what still writes to the bucket.
    """
    if read.returncode != 0:
        said = [line for line in read.stderr.splitlines() if line.strip()]
        raise Refused(
            f'{KUBECTL} could not read {gone.what}, so nothing says it is gone: '
            f'exit {read.returncode}: {said[-1] if said else "no output"}'
        )
    found = read.stdout.strip()
    if found == gone.printed:
        raise Refused(f'{gone.what} still exists, and {gone.standing}')
    if found:
        raise Refused(f'{KUBECTL} read {gone.what} as {found!r}, so nothing says it is gone')


def _names(prefix: Prefix, environment: Mapping[str, str], *, what: str) -> tuple[str, ...]:
    """Every current name under `prefix`, relative to it."""
    printed = rclone.run(
        ['lsf', '-R', '--files-only', '--fast-list', prefix.source], environment, scope=prefix.scope, what=what
    )
    return tuple(line for line in printed.splitlines() if line)


def hide(prefix: Prefix, environment: Mapping[str, str]) -> int:
    """Hide every current name under `prefix`, and how many it hid; refused where a name is still listed after.

    `environment` is rclone's, with the key of `prefix.scope` in it
    (`rclone.environment`).
    """
    log.info('listing the names under %s, %s', prefix.address, prefix.what)
    held = _names(prefix, environment, what=f'the listing of {prefix.address}')
    log.info('%s lists %d name(s)', prefix.address, len(held))
    if held:
        log.info('hiding the %d name(s) under %s', len(held), prefix.address)
        _ = rclone.run(
            ['delete', '--fast-list', prefix.source],
            environment,
            scope=prefix.scope,
            what=f'the hide of {prefix.address}',
        )
    log.info('listing %s again, which the hide leaves listing nothing', prefix.address)
    left = _names(prefix, environment, what=f'the listing of {prefix.address} after the hide')
    if left:
        shown = ', '.join(left[:5]) + (', …' if len(left) > 5 else '')
        raise Refused(
            f'{prefix.address} still lists {len(left)} name(s) after the hide, so something writes there: {shown}'
        )
    return len(held)
