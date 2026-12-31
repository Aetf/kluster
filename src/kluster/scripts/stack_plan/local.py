"""`local-stack-plan <stack>`: a stack's plan under the workstation's slots, from any workspace.

    mise x uv -- uv run local-stack-plan physical

Two checkouts are involved, and in the primary they are one. **The program
is this checkout's**, the one the command's own source sits in: its code, its
`Pulumi.yaml` and its stack files. **The slots are the primary's**
(`manual_run.primary`), read by path: a workspace holds none, and
`mise.toml` gives it none (framework/testing.md §5.1).

The answer is `stack-plan`'s, its output and its exit both: the same preview
judged by the same code (`cli.plan`), so what is read here is what the deploy
chain's gate reads. The plan that the preview saves is in a temporary
directory and goes with the run. A refusal before the preview is no answer,
`cli.NO_ANSWER`.

**It previews and nothing else.** It takes a stack and no word for `pulumi`,
so no spelling of it applies, refreshes or keeps a plan.

**What it runs is as trusted as an `up`'s program**: the program runs with
every credential of the stack in reach. Who runs it, and over what, is
framework/testing.md §5.1.

Before the preview, in this order:

1.  the stack is one CI deploys (`ci_stack.require_deployed`);
2.  the temporary directory is in neither checkout
    (`manual_run.require_plain_temporary`), so what a run writes there lands
    in neither;
3.  the environment is the stack's own (`environment`), a slot it needs that
    holds nothing refused by its path;
4.  the working copy holds the forge's `main` (`manual_run.require_main`).
    The stack is as the last `up` from `main` left it, so a head behind
    `main` plans the deletes and the reversals of what `main` added since,
    beside its own change;
5.  a workspace holds no `.credentials/`, and is given one for the run
    (`working_files`).

**From a workspace, nothing of the primary is written, and no working file
stays.** The slots are read, and the primary's path is asked of the
repository both checkouts share, without a snapshot of either. What the
program writes under its own checkout's `.credentials/` goes with the run
(`working_files`). In the primary it stays, as after any run there.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import logging
import os
import shutil
import tempfile
from collections.abc import Callable, Generator, Mapping
from pathlib import Path

from kluster.lib import Refused, bundle, stack_environment, workstation
from kluster.scripts import ci_stack, manual_run
from kluster.scripts.credentials import lifecycle, pulumi_config
from kluster.scripts.credentials import workstation as credential_slots
from kluster.scripts.stack_plan import cli

log = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='local-stack-plan',
        description=(
            "Print the plan of a stack CI deploys, of this checkout's program under the primary checkout's slots, "
            "and exit by whether an `up` could change a resource, as stack-plan does. The program runs with the stack's "
            'credentials in reach: run it over a head you have read.'
        ),
        epilog=(
            f'exit status: {cli.HELD} an up would change no resource, whatever it writes to the state; '
            f'{cli.STEP} it could change one; anything else, no answer.'
        ),
    )
    _ = parser.add_argument('stack', help=f'the stack to preview: one of {", ".join(ci_stack.stacks())}')
    return parser


def environment(stack: str, *, slots: Path, base: Mapping[str, str], helm: Path) -> dict[str, str]:
    """The environment of a run against `stack` under the slots at `slots`, a checkout's `.credentials/`.

    `base` with what the slots hold in place of anything it said: the stack's
    own passphrase, and the estate's backend with the three files of its
    client bundle, as `mise.toml` gives them in the checkout that holds the
    slots. Helm's environment is CI's, with its homes under `helm`
    (`manual_run.ci_helm`). A slot the stack needs that holds nothing is
    refused rather than answered from `base`.
    """
    bundle_dir = slots / credential_slots.BUNDLE
    url, no_backend = lifecycle.backend(bundle_dir)
    if url is None:
        raise manual_run.NoBackend(f'{stack} keeps its state in the estate backend, and {no_backend}')
    own = pulumi_config.BackendEnvironment(
        url=url,
        passphrase=functools.partial(_held, slots / credential_slots.PASSPHRASE, row='pulumi-passphrase'),
        physical=functools.partial(
            _held, slots / credential_slots.PHYSICAL_PASSPHRASE, row=stack_environment.PHYSICAL_PASSPHRASE_ROW
        ),
    ).variables(stack)
    kept = {name: value for name, value in base.items() if name != manual_run.PASSPHRASE_FILE_ENV}
    return manual_run.ci_helm(kept | bundle.ssl_env(bundle_dir) | own, helm)


def _held(slot: Path, *, row: str) -> str:
    """The passphrase in `slot`, refused by its path where it holds none, with the command that fills it."""
    found = credential_slots.passphrase(slot)
    if found is None:
        raise stack_environment.EnvironmentRefused(
            f'{slot} holds no passphrase: `credentials derived {row} recover` writes it, from the checkout that '
            'holds .credentials/, on a machine that holds the kit'
        )
    return found


@contextlib.contextmanager
def working_files(checkout: Path, primary: Path) -> Generator[None]:
    """`checkout`'s `.credentials/` for the life of the run: made empty, and removed with what the program wrote in it.

    `physical`'s program writes its libvirt identity there and its worker's
    seed (credentials.md §4.4), and the paths are inputs in its state, so it
    writes them nowhere else. A workspace holds no `.credentials/` of its
    own, so one that is there is refused, not removed: it is another run's,
    or what a run killed outright left. The primary's holds the slots, and
    is left as it is.
    """
    if checkout.resolve() == primary.resolve():
        yield
        return
    own = workstation.slots(checkout)
    try:
        own.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise Refused(
            f'{own} is there already, and a workspace holds none: another run is going, or one was killed and left '
            'what its program wrote. Remove it once no run is going, then run again'
        ) from exc
    try:
        yield
    finally:
        shutil.rmtree(own)


def run(
    stack: str,
    *,
    checkout: Path,
    base: Mapping[str, str],
    require_main: Callable[[Path], None] = manual_run.require_main,
) -> int:
    """The plan of `stack` by the program in `checkout`, under the slots of its primary: `cli.plan`'s answer."""
    ci_stack.require_deployed(stack)
    primary = manual_run.primary(checkout)
    for place in (checkout, primary):
        manual_run.require_plain_temporary(place)
    with manual_run.helm_homes(prefix='local-stack-plan-helm-') as helm:
        env = environment(stack, slots=workstation.slots(primary), base=base, helm=helm)
        log.info("checking the working copy against the forge's main")
        require_main(checkout)
        log.info('previewing %s: the program of %s, under the slots of %s', stack, checkout, primary)
        with working_files(checkout, primary), tempfile.TemporaryDirectory(prefix='local-stack-plan-') as saved:
            return cli.plan(stack, Path(saved) / 'plan.json', env=env, cwd=checkout)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    stack: str = build_parser().parse_args(argv).stack
    return cli.answered(stack, lambda: run(stack, checkout=workstation.repo_root(), base=os.environ))
