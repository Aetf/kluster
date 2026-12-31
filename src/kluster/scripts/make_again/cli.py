"""`make-again` -- what is gone of the claims and databases of `apps`, made again from its copies, and each database read before its application returns.

Run it after a loss, and at the close of a rebuild. A person gives up what is
lost, by deleting the node, the claim or the database; this deletes nothing
that holds data. It is safe to run at any time, and a run that was stopped is
run again.

1.  It reads what `apps` declares, by a preview of it with a refresh, and
    which of it the cluster does not hold: the claims of the `local` class
    with their restores, and the databases. It says of each where it will
    start from, and how old that is.
2.  It scales the application of each database that is gone to zero, deletes
    what is left of what is gone, and waits until that is gone.
3.  It makes everything again in one apply of the `apps` stack, which shows
    its plan and asks. That is the only question.
4.  It reads each database once it answers: whether its recovery reached the
    end of its archive. Only then does it give the application its declared
    count back, and have a base backup taken where none is on the database's
    timeline.
5.  It waits for each claim, and prints the line of the copy it came from. A
    backed claim that came back empty is checked against the versions under
    its repository's `snapshots/` prefix in the backup bucket (failing closed
    if unread), its source's last run, and its `may_be_empty` declaration.

A recovery that stopped short leaves the application at zero, and the run
prints the two ways on. `--keep` is one of them, and holds for the timeline it
names: a recovery that stops short after it is asked about again.

A backed claim left unfinished as emptied prints what to do next, and its
running workload is not stopped. `--accept-empty <namespace>/<claim>@<uid>`
accepts that it starts empty. `--accept-unread <namespace>/<claim>@<uid>`
accepts a claim whose restore's log says nothing of a copy, once its
application shows what the claim should hold. Each is for the standing claim's
UID alone: a later making gets a new UID and is flagged anew. Neither accepts
what the other is for, and no acceptance is kept beyond its run.

`--rebuilt` says that the cluster was rebuilt, so that no claim stands empty
since its first land. After a rebuild every run is given it until one has ended
0. A claim without a copy from before is then unfinished although one was taken
since, as every claim is where the bucket or its path is wrong. After the loss
of a node, a claim or a database it is left out: it would report each claim
that landed empty and has been backed up since.

Each `make-again` the screen prints is the run's own command, with the one flag
added that the line is about.

It ends 0 when every claim of `local` and every database stands, no claim is
left as unfinished, and each database is read as whole or kept; and 1
otherwise, each thing left on a line of its own. A claim that this run did not
make and whose restore's log says nothing is named and passed, without
`--rebuilt`. It has no deadline.

It runs from the checkout at the forge's main, under `mise x`: the apply is
`ci-stack`'s. The kubeconfig and the writer keys of the archives and
repositories come out of the `physical` stack's state, and none is printed.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from kluster import conventions
from kluster.lib import Refused
from kluster.lib.secret import Secret
from kluster.lib.state_backend import table
from kluster.scripts import ci_stack, manual_run
from kluster.scripts.backup_bucket import archive, hide, rclone, repository
from kluster.scripts.credentials import oci_recovery, sealing, workstation

from .declared import Claim, Database, Declared, parse
from .live import Kubectl
from .objects import CLAIM, DATABASE, Ref, at, items
from .run import Run

log = logging.getLogger(__name__)

#: The stack whose program declares the claims and the databases.
APPS = conventions.STACK_NAMES.apps

#: The pause between two readings of the cluster, in seconds. Each reading is
#: one request for each kind, and a restore or a recovery takes minutes.
PAUSE = 10

#: Makes the provider's create of an object that stands take it over, as it is
#: (pulumi-kubernetes, `upsertExistingObjects`). Without it the create fails,
#: and so does the preview of one. An apply that was killed leaves such an
#: object: made, and not in the state. The preview always runs with it, since it
#: writes nothing. An apply runs with it only where there is such an object:
#: under it every create writes as a field manager of a name of its own, and an
#: object written by two of them refuses a later change (docs/operations.md §3.8).
TAKING_OVER = {'PULUMI_K8S_UPSERT_EXISTING_OBJECTS': 'true'}

KEPT = re.compile(r'(?P<namespace>[^/@]+)/(?P<name>[^/@]+)@(?P<timeline>[0-9A-F]{8})')
ACCEPTED = re.compile(r'(?P<namespace>[^/@\s]+)/(?P<name>[^/@\s]+)@(?P<uid>[^/@\s]+)')


def kept(value: str) -> tuple[Ref, str]:
    """The database `value` names and the timeline it is kept on, as `<namespace>/<name>@<timeline>`."""
    read = KEPT.fullmatch(value)
    if read is None:
        raise argparse.ArgumentTypeError(
            f'{value!r} names no database and the timeline it is kept on, as <namespace>/<name>@<timeline>'
        )
    return Ref(read['namespace'], DATABASE, read['name']), read['timeline']


def accepted(value: str) -> tuple[Ref, str]:
    """The claim `value` names and the uid of the making it is accepted for, as `<namespace>/<claim>@<uid>`."""
    read = ACCEPTED.fullmatch(value)
    if read is None:
        raise argparse.ArgumentTypeError(f'{value!r} names no claim and its making uid, as <namespace>/<claim>@<uid>')
    return Ref(read['namespace'], CLAIM, read['name']), read['uid']


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='make-again', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    _ = parser.add_argument(
        '--keep',
        action='append',
        type=kept,
        default=[],
        metavar='NAMESPACE/NAME@TIMELINE',
        help='give the application of this database back although a recovery stopped short of its archive and began '
        'this timeline, which keeps what was written since; may be given more than once',
    )
    _ = parser.add_argument(
        '--rebuilt',
        action='store_true',
        help='say that the cluster was rebuilt, so that a claim with no copy from before is unfinished although one '
        'was taken since; for every run after a rebuild until one has ended 0, and for none after the loss of a node, '
        'a claim or a database, where it would report each claim that landed empty and has been backed up since',
    )
    _ = parser.add_argument(
        '--accept-empty',
        action='append',
        type=accepted,
        default=[],
        metavar='NAMESPACE/CLAIM@UID',
        help='accept this backed claim starting empty for the making with this PVC uid; a later making gets a new '
        'uid and is flagged anew; may be given more than once',
    )
    _ = parser.add_argument(
        '--accept-unread',
        action='append',
        type=accepted,
        default=[],
        metavar='NAMESPACE/CLAIM@UID',
        help="accept this backed claim, whose restore's log says nothing of a copy, for the making with this PVC uid, "
        'once its application shows what it should hold, which may be nothing; may be given more than once',
    )
    _ = parser.add_argument(
        '--bundle',
        type=Path,
        default=workstation.bundle_dir(),
        help="the client bundle whose state backend holds the physical stack's state",
    )
    return parser


@dataclass(frozen=True)
class Buckets:
    """The database archives and claim repositories in their buckets, each read under its namespace's writer key out of `physical`'s outputs."""

    outputs: Annotated[Mapping[str, object], Secret] = field(repr=False, compare=False)
    stack: str

    def _reach(self, prefix: hide.Prefix) -> tuple[hide.Prefix, dict[str, str]]:
        return prefix, rclone.environment(rclone.scope_key(self.outputs, prefix.scope, stack=self.stack))

    def _archive(self, database: Database) -> tuple[hide.Prefix, dict[str, str]]:
        (prefix,) = hide.prefixes(database.ref.namespace, claims=(), databases=(database.server_name,))
        return self._reach(prefix)

    def read(self, database: Database) -> archive.Archive:
        return archive.read(*self._archive(database))

    def names_at(self, database: Database, timeline: str, moment: datetime) -> tuple[archive.WalName, ...]:
        return archive.names_at(*self._archive(database), timeline=timeline, moment=moment)

    def snapshots(self, claim: Claim) -> tuple[repository.Snapshot, ...]:
        if claim.repository is None:
            raise Refused(f'{claim.ref} declares no restic repository')
        (prefix,) = hide.prefixes(claim.ref.namespace, claims=(claim.repository,), databases=())
        return repository.snapshots(*self._reach(prefix))


def declared(checkout: Path, base: Mapping[str, str]) -> Declared:
    """What `apps` declares, from a preview that `ci-stack` runs, with what the cluster lost taken out of the state it compares with.

    The refresh is what lets the preview end at all: without it, a claim that
    was made again beside a restore that is gone plans an update of the
    restore, which the cluster refuses.
    """
    printed: list[str] = []

    def captured(argv: Sequence[str], *, env: Mapping[str, str], cwd: Path) -> int:
        done = subprocess.run(argv, env=dict(env), cwd=cwd, stdout=subprocess.PIPE, text=True, check=False)
        printed.append(done.stdout)
        return manual_run.exit_status(done.returncode)

    command = ['preview', '--refresh', '--run-program', '--json', '--show-sames']
    if code := ci_stack.run(APPS, command, checkout=checkout, base={**base, **TAKING_OVER}, start=captured):
        raise Refused('\n'.join((f'the preview of `{APPS}` exited {code}', *(_errors(printed[0]) if printed else ()))))
    return parse(printed[0])


def _errors(printed: str) -> Iterator[str]:
    """The errors a JSON preview records in its document, which it prints nowhere else."""
    try:
        document: object = json.loads(printed)
    except ValueError:
        return
    for it in items(document, 'diagnostics'):
        if at(it, 'severity') == 'error':
            yield str(at(it, 'message')).strip()


def make_again(args: argparse.Namespace) -> int:
    checkout, base = workstation.repo_root(), dict(os.environ)
    log.info('reading what %s declares: a preview of it, which refreshes every resource of the stack first', APPS)
    held = declared(checkout, base)
    keep = dict[Ref, str](args.keep)
    if unknown := keep.keys() - {it.ref for it in held.databases}:
        raise Refused(f'--keep names {", ".join(map(str, sorted(unknown)))}, which `{APPS}` does not declare')

    def apply(urns: Sequence[str], *, take_over: bool) -> int:
        # Without the program, a refresh finds no target that the state does not hold.
        command = ['up', '--refresh', '--run-program', *(f'--target={urn}' for urn in urns)]
        return ci_stack.run(APPS, command, checkout=checkout, base={**base, **(TAKING_OVER if take_over else {})})

    physical = oci_recovery.physical_stack(args.bundle)
    log.info("reading the cluster's kubeconfig and the writer keys out of the %s stack's state", physical.name)
    with sealing.private_file('kubeconfig', sealing.cluster_kubeconfig(physical)) as kubeconfig:
        return Run(
            declared=held,
            cluster=Kubectl(kubeconfig),
            buckets=Buckets(physical.outputs(), physical.name),
            apply=apply,
            keep=keep,
            say=lambda line: print(line, flush=True),
            pause=lambda: time.sleep(PAUSE),
            now=lambda: datetime.now(UTC),
            rebuilt=args.rebuilt,
            accept_empty=dict[Ref, str](args.accept_empty),
            accept_unread=dict[Ref, str](args.accept_unread),
        ).go()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    try:
        return make_again(args)
    except manual_run.NoBackend as exc:
        log.error('%s, with `mise x uv -- uv run` in front of the command as it was given', exc)
    except (Refused, table.StateError) as exc:
        log.error('%s', exc)
    except KeyboardInterrupt:
        log.error('stopped: a run again goes on from what stands')
    return 1


if __name__ == '__main__':
    sys.exit(main())
