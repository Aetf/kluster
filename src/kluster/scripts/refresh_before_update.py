"""`refresh-before-update --stack <name> [<pulumi refresh option>...]`: a targeted refresh of what an update reads from state.

    refresh-before-update --stack physical --run-program --yes --skip-preview --diff

**The invariant it holds**: at the start of an `up` that can update a
resource of a type in `CENSUS`, the state holds what the provider holds for
that resource. Such a type's provider builds an update from a value it reads
from the stack's state, which the program does not declare and which goes
stale whenever something else changes it, so an update sent from a stale
state writes the stale value back. A written refresh records the provider's
answer, and the command is that refresh, run ahead of the `up` in the job
that applies (framework/ci.md §3).

**What it runs.** It reads the stack's state with `pulumi stack export` and
selects every resource whose type is a census entry's, printing their URNs
and their count and nothing else of the export. It then runs
`pulumi refresh --stack <stack> <options> --target <urn>...`, one literal
`--target` for each, in the current directory under the environment the
command was started with. A literal the stack does not hold fails the run,
where a pattern that matched nothing would not. Every option but `--stack`
is `pulumi refresh`'s and passes through; an option that selects resources
(`--target`, `--exclude` and their `-dependents` forms) is refused before
anything runs, because the selection is the census's. With nothing selected
it runs no `pulumi refresh`, since a refresh with no target acts on the
whole stack, and exits 0.

**The lock its `pulumi refresh` left is released** as `stack-up` releases
the lock of its `pulumi up`, with `stack_up.release` and on the same proof
(`kluster.scripts.stack_up`): the `Up` step that follows would refuse on a
lock left there. The command exits as `pulumi refresh` did, or as
`pulumi stack export` did where that failed and nothing was refreshed. A
release that could not finish turns a 0 into 1, with `stack-up`'s
annotation; a `pulumi` that a signal ended keeps its lock, and the command
exits 128 plus the signal's number.

**This module is a workaround layer** (style/README.md, "A workaround for an
upstream defect is a layer of its own"). It stands in for the engine's own
refresh-before-update, which refreshes, ahead of every `up` and preview, each
resource whose state carries `refreshBeforeUpdate`, a mark only the
resource's provider can set and the Terraform bridge does not. Its boundary:
this module and its entry in `pyproject.toml`'s `[project.scripts]`; the step
of `deploy.yml` that runs it, and the fifteen minutes that step adds to
`up-physical`'s `timeout-minutes`; `tests/test_refresh_before_update.py`,
`tests/test_refresh_before_update_engine.py`, and the read of the step in
`tests/test_workflow_shape.py`; the sentences on it in framework/ci.md §3,
framework/pulumi.md §3.4, declarative/physical.md §1 and at the
`BackendSet` declaration in `kluster.components.cloud.nodes`; the count of
`up-physical`'s `pulumi` commands in the description of
`.github/actions/stack-tools/action.yml`; the refresh named in the lock proof
of `kluster.scripts.state_backend.locks`; and the engine module's entry in
framework/testing.md §8. It is removed when either is
true:

-   the OCI provider's update of a network load balancer backend set no
    longer fills its `backends` from state
    (https://github.com/oracle/terraform-provider-oci/issues/2663 closed, in
    the upstream commit the pinned pulumi-oci bridges);
-   the bridge marks the type
    (https://github.com/pulumi/pulumi-terraform-bridge/issues/3140), after
    which every such resource's state carries `refreshBeforeUpdate` and the
    engine refreshes it itself.

**Its tripwire** is the second condition, read where the command already
looks: where every selected resource of an entry carries
`refreshBeforeUpdate` in the export, the command writes a `::warning::`
naming the entry as removable. It warns and does not fail, since failing
would stop a reviewed apply for a clean-up. The first condition is a third
party's alone, and nothing of this repository's observes it; its statement
here is its whole guard.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import subprocess as sp
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import cast

import pulumi
import pulumi_oci.networkloadbalancer

from kluster.lib import Refused
from kluster.lib.state_backend import table
from kluster.scripts.credentials import workstation
from kluster.scripts.stack_up import SIGNALLED, release, signal_name
from kluster.scripts.state_backend import locks

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entry:
    """A resource type whose provider builds an update from a value it reads from state, and where it reads it."""

    resource: type[pulumi.CustomResource]
    #: The provider source that reads the value, at the commit the pinned SDK
    #: bridges.
    reads: str

    @property
    def token(self) -> str:
        """The type token the state records the resource under, read off the SDK class."""
        token = pulumi.get_type_token(self.resource)
        if token is None:
            raise TypeError(f'{self.resource.__qualname__} carries no type token, so the census cannot select it')
        return token


#: **A resource type joins the census when its provider builds an update from
#: a value it reads from the stack's state and the program does not
#: declare.** Each entry names the provider source that reads it. A type here
#: that a stack's program declares brings this command's step to that stack's
#: applying job (framework/ci.md §3).
CENSUS: tuple[Entry, ...] = (
    Entry(
        resource=pulumi_oci.networkloadbalancer.BackendSet,
        # `Update` takes the number of backends from a `GetBackendSet` of its
        # own and fills each entry from the state's `backends.<i>.*`; OCI
        # takes the list as the set's membership.
        reads=(
            'oracle/terraform-provider-oci 64ee58abc128, '
            'internal/service/network_load_balancer/network_load_balancer_backend_set_resource.go, '
            '`Update` and `mapToNlbBackendDetails`'
        ),
    ),
)

#: Each census entry by the type token the state records it under. Read at
#: import, so an entry whose class carries no token refuses before anything
#: runs rather than selecting nothing.
BY_TOKEN: Mapping[str, Entry] = {entry.token: entry for entry in CENSUS}

#: The `pulumi refresh` options that select resources, long and short.
SELECTING_LONG = ('--target', '--target-dependents', '--exclude', '--exclude-dependents')
SELECTING_SHORT = ('t', 'x')


@dataclass(frozen=True)
class Selected:
    """The resources of the census a stack's state holds, and the entries whose every one the provider marks."""

    urns: tuple[str, ...]
    marked: tuple[Entry, ...]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='refresh-before-update',
        description=(
            'Refresh, with `pulumi refresh`, every resource of the stack whose type is one whose provider builds an '
            'update from state the program does not declare, then delete the lock that run of `pulumi` left on the '
            'stack. Every argument but `--stack` is passed on to `pulumi refresh` as it is given.'
        ),
        epilog=(
            'exit status: the status `pulumi refresh` exited with, or 128 plus the signal that ended it; 0 where the '
            'state holds no such resource; the status of `pulumi stack export` where the state could not be read; 2 '
            'for an option that selects resources; 1 for a success whose lock may be left.'
        ),
        # Every option but `--stack` is `pulumi refresh`'s, so none may be
        # read as an abbreviation of it.
        allow_abbrev=False,
    )
    _ = parser.add_argument('-s', '--stack', required=True, help='the stack to refresh, as `pulumi --stack` takes it')
    return parser


def selecting(options: Sequence[str]) -> str | None:
    """The first of `options` that selects resources, or may: a selecting long option, or a cluster with `-t` or `-x`."""
    for option in options:
        if any(option == name or option.startswith(f'{name}=') for name in SELECTING_LONG):
            return option
        if option.startswith('-') and not option.startswith('--') and any(s in option[1:] for s in SELECTING_SHORT):
            return option
    return None


def select(exported: Mapping[str, object]) -> Selected:
    """The census's resources in an export of the state, each URN once, in the order the state holds them."""
    deployment = cast('Mapping[str, object]', exported.get('deployment') or {})
    resources = cast('list[Mapping[str, object]]', deployment.get('resources') or [])
    urns: dict[str, None] = {}
    by_entry: dict[str, list[bool]] = {}
    for resource in resources:
        token = str(resource.get('type'))
        if token not in BY_TOKEN:
            continue
        urns[str(resource['urn'])] = None
        by_entry.setdefault(token, []).append(resource.get('refreshBeforeUpdate') is True)
    marked = tuple(BY_TOKEN[token] for token, marks in by_entry.items() if all(marks))
    return Selected(urns=tuple(urns), marked=marked)


def export(stack: str) -> tuple[dict[str, object] | None, int]:
    """The stack's state as `pulumi stack export` prints it, or None and that command's status where it failed."""
    done = sp.run(['pulumi', 'stack', 'export', '--stack', stack], stdout=sp.PIPE, text=True, check=False)
    if done.returncode != 0:
        return None, done.returncode
    return cast('dict[str, object]', json.loads(done.stdout)), 0


def refresh(stack: str, options: Sequence[str], urns: Sequence[str]) -> tuple[locks.Start, int]:
    """`pulumi refresh --stack <stack> <options> --target <urn>...`: what proves the lock its process took, and its return code."""
    targets = [argument for urn in urns for argument in ('--target', urn)]
    at = dt.datetime.now(dt.UTC)
    sys.stdout.flush()
    with sp.Popen(['pulumi', 'refresh', '--stack', stack, *options, *targets]) as child:
        returncode = child.wait()
    return locks.Start(pid=child.pid, at=at), returncode


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    parser = build_parser()
    args, options = parser.parse_known_args(argv)
    stack: str = args.stack
    if (option := selecting(options)) is not None:
        parser.error(f'{option} selects resources, and the selection is the census of {__name__}')
    log.info('reading the state of %s for the resources whose update reads state…', stack)
    exported, status = export(stack)
    if exported is None:
        log.error('`pulumi stack export` of %s exited %d, so nothing was refreshed', stack, status)
        return status
    selected = select(exported)
    for entry in selected.marked:
        print(
            f"::warning::every {entry.token} in {stack} is marked for the engine's own refresh before update, "
            f'so the census entry for it in {__name__} can be removed'
        )
    if not selected.urns:
        log.info('the state of %s holds no resource of the census, so nothing is refreshed', stack)
        return 0
    for urn in selected.urns:
        print(urn)
    print(f'{len(selected.urns)} resources selected')
    start, returncode = refresh(stack, options, selected.urns)
    if returncode < 0:
        log.error(
            '`pulumi refresh` on %s was ended by %s, so the lock it holds is left for framework/ci.md §3.3',
            stack,
            signal_name(-returncode),
        )
        return SIGNALLED - returncode
    # Whatever stopped the release, the lock may be left, as in `stack-up`.
    try:
        released = release(stack, start, workstation.bundle_dir())
    except (Refused, table.StateError) as refusal:
        log.error('%s', refusal)
        released = False
    except Exception:
        log.exception('the release of the lock on %s failed', stack)
        released = False
    if released:
        return returncode
    print(f'::error::the lock this run took on {stack} may be left, so the next up refuses: framework/ci.md §3.3')
    return returncode or 1


if __name__ == '__main__':
    sys.exit(main())
