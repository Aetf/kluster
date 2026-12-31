"""`handed-down`: whether an apply of `physical` changed anything that the plan of a later stack reads.

    handed-down keep "$RUNNER_TEMP/outputs.json"
    stack-up --stack physical … --record-steps "$RUNNER_TEMP/steps.json"
    handed-down answer --outputs "$RUNNER_TEMP/outputs.json" --steps "$RUNNER_TEMP/steps.json" \\
        --kubernetes "$OUTCOME" --kubernetes-report "$REPORT"

Both commands run in the job that applies `physical`, in the checkout and under
the environment `pulumi` itself runs with. `keep` runs ahead of every step that
writes, the Kubernetes upgrade and the refresh included, since that refresh
writes the stack's outputs too (`kluster.scripts.refresh_before_update`).

**A later plan can read two things of `physical`'s making: its outputs, and
what the cluster's API answers.** `answer` says `handed-down=nothing` only when
all of these hold (`nothing`):

-   the Kubernetes step ended well and wrote no report, which it does whenever
    it found anything to do (`kluster.scripts.kubernetes_upgrade`);
-   every step the `up` made that can change a resource is under a component of
    `NO_CLUSTER`;
-   each output is known, and is what it was before the job wrote anything.

**On anything else it says why in the log, says nothing, and exits 0**: the
apply is done, and a later `up` runs for want of the word
(`kluster.scripts.stack_plan.words`).

**The log is public.** An output that changed is named by its key alone, and
the outputs are asked of `pulumi` without their secrets, each of which it
prints as one placeholder. No reader can open one of those (framework/pulumi.md
§3.1), so a secret that changed is nothing handed down.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from kluster import conventions
from kluster.lib import Refused, pulumi_cli
from kluster.lib.state_only import CHANGES_NO_RESOURCE
from kluster.scripts import stack_up
from kluster.scripts.stack_plan import words

log = logging.getLogger(__name__)

#: The components of `physical` that make nothing the cluster runs on, by the
#: type of each. Whatever is under no such component counts as handed down: a
#: node, its configuration, a provider, and a component added later.
NO_CLUSTER = frozenset({'kluster:gateway:Gateway', 'kluster:overlay:Overlay'})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='handed-down',
        description='Say whether an apply of `physical` changed anything that the plan of a later stack reads.',
        epilog='exit status: 0, with an answer or without one; 2 for a command line it does not know.',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    keep = commands.add_parser('keep', help='keep the outputs of `physical` in a file, ahead of all that writes')
    _ = keep.add_argument('file', type=Path)
    answer = commands.add_parser('answer', help='write `handed-down=nothing` as an output of the step, or say why not')
    _ = answer.add_argument('--outputs', type=Path, required=True, help='what `keep` wrote')
    _ = answer.add_argument('--steps', type=Path, required=True, help='what `stack-up --record-steps` wrote')
    _ = answer.add_argument('--kubernetes', required=True, help='the outcome of the Kubernetes step')
    _ = answer.add_argument('--kubernetes-report', required=True, help='the report of that step, empty for none')
    return parser


def published() -> str:
    """The outputs of `physical` as `pulumi stack output --json` prints them, each secret as a placeholder."""
    return pulumi_cli.run_pulumi(
        ['stack', 'output', '--json', '--stack', conventions.STACK_NAMES.physical],
        cwd=Path.cwd(),
        env=os.environ,
        stdin=None,
    )


def keep(file: Path) -> None:
    """Write the outputs to `file`; where they cannot be read, leave no file and log why."""
    try:
        file.unlink(missing_ok=True)
        _ = file.write_text(published())
    except (Refused, OSError) as exc:
        log.warning(
            'the outputs of physical are not kept, so the apply is taken to have handed something down: %s', exc
        )


def nothing(*, outputs: Path, steps: Path, kubernetes: str, report: str) -> str:
    """`nothing`, where the apply changed nothing that a later plan reads; refused, with the reason, otherwise."""
    if kubernetes != 'success':
        raise Refused(f'the Kubernetes step ended as {kubernetes!r}, not as a success')
    if report.strip():
        raise Refused('the Kubernetes step had something to do')
    changing = dict.fromkeys(urn for op, urn in stack_up.recorded(steps) if op not in CHANGES_NO_RESOURCE)
    if elsewhere := [urn for urn in changing if not _makes_no_cluster(urn)]:
        raise Refused(f'{len(elsewhere)} of the steps may reach the cluster, {elsewhere[0]} first')
    words.require_same(_read(outputs.read_text()), _read(published()))
    return 'nothing'


def _makes_no_cluster(urn: str) -> bool:
    types = urn.split('::')[2].split('$')
    return types[0] in NO_CLUSTER and not types[-1].startswith(words.PROVIDERS)


def _read(printed: str) -> Mapping[str, object]:
    document = json.loads(printed)
    if not isinstance(document, dict):
        raise Refused('`pulumi stack output` printed no object')
    return cast('dict[str, object]', document)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    args = build_parser().parse_args(argv)
    if args.command == 'keep':
        keep(args.file)
    else:
        words.say(
            'the apply of physical',
            'handed-down',
            lambda: nothing(
                outputs=args.outputs, steps=args.steps, kubernetes=args.kubernetes, report=args.kubernetes_report
            ),
        )
    return 0


if __name__ == '__main__':
    sys.exit(main())
