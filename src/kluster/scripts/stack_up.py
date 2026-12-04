"""`stack-up --stack <name> [<pulumi up option>...]`: a deploy's `pulumi up`, then the release of the lock it left.

    stack-up --stack physical --yes --diff

Every `up` job of `deploy.yml` runs it as its `Up` step. Its arguments are
`pulumi up`'s, `--stack` among them, and `pulumi up` runs with them in the
current directory, under the environment the command was started with.

**Once `pulumi` has exited by itself, failed or not, the lock it still
holds on the stack is deleted** (`kluster.scripts.state_backend.locks`). The
lock is there when the backend did not answer `pulumi`'s own delete, and
what proves it is that process's is what `pulumi` wrote into it: the
command reads the time before it starts `pulumi` and the pid of the process
it starts, which is `pulumi`'s own: the `pulumi` on `PATH` is the pinned CLI
itself, which the step's `mise x` puts there. The release deletes no lock
but one naming that pid and this machine, taken no earlier than that time. A release that could not finish fails
the command with an annotation naming the stack, because the next `up`
refuses on the lock it may have left (framework/ci.md §3.3).

**A `pulumi` that a signal ended keeps its lock.** `pulumi` traps SIGINT and
SIGTERM during an update, cancels and exits by itself, so the signal that
ends one is a signal it does not trap, in practice SIGKILL: a killed apply,
which never tried its own delete, and whose lock is left for the hand
procedure of framework/ci.md §3.3.

The command exits as `pulumi` did, as a shell reports it: its own status,
or 128 plus the number of the signal that ended it. A release that could
not finish turns a success into 1.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import signal
import socket
import subprocess as sp
import sys
from collections.abc import Sequence
from pathlib import Path

from kluster.lib import Refused
from kluster.lib.state_backend import state, table
from kluster.scripts.credentials import workstation
from kluster.scripts.state_backend import locks

log = logging.getLogger(__name__)

#: What a shell adds to the number of the signal that ended a command, which
#: is how the step reports such an end.
SIGNALLED = 128


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='stack-up',
        description=(
            'Run `pulumi up` with the arguments given, then delete the lock that run of `pulumi` left on the stack, '
            'and no other: the `Up` step of a deploy job. Every argument but `--stack` is passed on as it is given.'
        ),
        epilog=(
            'exit status: the status `pulumi up` exited with, or 128 plus the signal that ended it; 1 for a success '
            'whose lock may be left, because the release did not finish: the backend did not answer within '
            f'{locks.duration(locks.WAIT)}, this checkout holds no client bundle, or the release failed otherwise.'
        ),
        # Every option but `--stack` is `pulumi up`'s, so none may be read as
        # an abbreviation of it.
        allow_abbrev=False,
    )
    _ = parser.add_argument('-s', '--stack', required=True, help='the stack to apply, as `pulumi --stack` takes it')
    return parser


def up(stack: str, options: Sequence[str]) -> tuple[locks.Start, int]:
    """`pulumi up --stack <stack> <options>`: what proves the lock its process took, and its return code."""
    at = dt.datetime.now(dt.UTC)
    sys.stdout.flush()
    with sp.Popen(['pulumi', 'up', '--stack', stack, *options]) as child:
        returncode = child.wait()
    return locks.Start(pid=child.pid, at=at), returncode


def release(stack: str, start: locks.Start, bundle: Path) -> bool:
    """Delete the lock on `stack` that the process `start` names took on this machine; whether the backend answered, refused where the slot holds no connection."""
    target = state.connection(bundle)
    return locks.release(target, stack=stack, start=start, hostname=socket.gethostname()) == 0


def signal_name(signum: int) -> str:
    """`SIGKILL` for 9; the number itself for a signal Python names no member for, a real-time one."""
    try:
        return signal.Signals(signum).name
    except ValueError:
        return f'signal {signum}'


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args, options = build_parser().parse_known_args(argv)
    stack: str = args.stack
    start, returncode = up(stack, options)
    if returncode < 0:
        log.error(
            '`pulumi up` on %s was ended by %s, so the lock it holds is left for framework/ci.md §3.3',
            stack,
            signal_name(-returncode),
        )
        return SIGNALLED - returncode
    # Whatever stopped the release, the lock may be left, and the step says
    # so and keeps `pulumi`'s status rather than ending there: a refusal in
    # its one line, anything else with its traceback.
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
