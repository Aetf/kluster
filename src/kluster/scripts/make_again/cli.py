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
5.  It waits for each claim, and prints the line of the copy it came from.

A recovery that stopped short leaves the application at zero, and the run
prints the two ways on. `--keep` is one of them, and holds for the timeline it
names: a recovery that stops short after it is asked about again.

It ends 0 when every claim of `local` and every database stands and each
database is read as whole or kept, and 1 otherwise, each thing left on a line
of its own. It has no deadline.

It runs from the checkout at the forge's main, under `mise x`: the apply is
`ci-stack`'s. The kubeconfig and the writer keys of the archives come out of
the `physical` stack's state, and none is printed.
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
from kluster.scripts.backup_bucket import archive, hide, rclone
from kluster.scripts.credentials import oci_recovery, sealing, workstation

from .declared import Database, Declared, parse
from .live import Kubectl
from .objects import DATABASE, Ref, at, items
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


def kept(value: str) -> tuple[Ref, str]:
    """The database `value` names and the timeline it is kept on, as `<namespace>/<name>@<timeline>`."""
    read = KEPT.fullmatch(value)
    if read is None:
        raise argparse.ArgumentTypeError(
            f'{value!r} names no database and the timeline it is kept on, as <namespace>/<name>@<timeline>'
        )
    return Ref(read['namespace'], DATABASE, read['name']), read['timeline']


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
        '--bundle',
        type=Path,
        default=workstation.bundle_dir(),
        help="the client bundle whose state backend holds the physical stack's state",
    )
    return parser


@dataclass(frozen=True)
class Buckets:
    """The archives in their bucket, each read under its namespace's writer key out of `physical`'s outputs."""

    outputs: Annotated[Mapping[str, object], Secret] = field(repr=False, compare=False)
    stack: str

    def _reach(self, database: Database) -> tuple[hide.Prefix, dict[str, str]]:
        (prefix,) = hide.prefixes(database.ref.namespace, claims=(), databases=(database.server_name,))
        return prefix, rclone.environment(rclone.scope_key(self.outputs, prefix.scope, stack=self.stack))

    def read(self, database: Database) -> archive.Archive:
        return archive.read(*self._reach(database))

    def names_at(self, database: Database, timeline: str, moment: datetime) -> tuple[archive.WalName, ...]:
        return archive.names_at(*self._reach(database), timeline=timeline, moment=moment)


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
            archives=Buckets(physical.outputs(), physical.name),
            apply=apply,
            keep=keep,
            say=lambda line: print(line, flush=True),
            pause=lambda: time.sleep(PAUSE),
            now=lambda: datetime.now(UTC),
        ).go()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    try:
        return make_again(args)
    except manual_run.NoBackend as exc:
        log.error('%s, as `mise x uv -- uv run make-again`', exc)
    except (Refused, table.StateError) as exc:
        log.error('%s', exc)
    except KeyboardInterrupt:
        log.error('stopped: a run again goes on from what stands')
    return 1


if __name__ == '__main__':
    sys.exit(main())
