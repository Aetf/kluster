"""How the suite is shared out by what its modules have taken: between CI's parts, and between a run's workers.

`tests/module-record.json` is the record: for each module, the seconds its
cases take on one worker of a hosted runner, their set-up and teardown
included, and the repositories of the images they run; and for each image, the
seconds its pull takes there. **It says how the work is shared out, and never
what runs**: every split below is of the modules, or the cases, that there
are. A module that takes less than `NAMED_FROM` seconds and runs no image has no
entry, and is expected to take what such modules take at the mean, as is one
the record has never seen. So a record that has fallen behind costs time.

**Between parts** (`falls_to`), a module goes whole, so what its cases share
is set up in one part. The longest is given out first, each to the part that
then has the least, which leaves the short ones to even the parts out. What a
module brings a part is its seconds and those of its images that the part has
not to pull already. The two count alike, since a runner has a pull on each of
its cores before the cases as it has a worker on each beside them.

**A part pulls every image but those that only other parts' modules run**
(`images_of`). So an image that is new to the suite is in every part until the
record names a module for it. A case that takes up an image that other modules
ran already pulls it itself, as every case does on a workstation, and can fail
at the bound of that pull (`pinned_image.pulled`).

**Between workers** (`LongestFirst`), a module goes to one worker as well,
longest first, so a run ends on short ones rather than with one worker in a
long one and the others idle. A module longer than a worker's whole share is
dealt out, case by case in turn, into pieces of half a share at most, since one
worker would still be in it when the others had nothing left. In turn, because
a module's slow cases stand together. No shorter module is, since each worker
that takes a piece sets the module's fixtures up for itself. A module with no
entry goes out before all others, because it can be a long one under a new
name, which would hold one worker long after the rest had ended.

**The record is written from the logs of CI's runs** (`record`): a part ends
by printing what its own modules took on one line (`taken`), and
`pytest --record-modules=<log>` reads every such line of a file, and the line
of each pull (`pulled_line`). A module's seconds are the median over the lines
that name it, and an image's likewise, so the logs of several runs even out
the speeds of the runners they ran on. A module the logs do not name keeps its
entry, and one the checkout does not have loses it. Whole seconds and no entry
for a short module keep a rewrite to the lines that say something new.
"""

# `xdist` ships neither stubs nor a `py.typed`, so its scheduler is untyped here.
# pyright: reportMissingTypeStubs=false

from __future__ import annotations

import json
import math
import re
import statistics
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TypedDict

from xdist.scheduler import LoadScopeScheduling
from xdist.workermanage import WorkerController

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / 'tests' / 'module-record.json'

#: What opens the line a part prints what its modules took on.
TAKEN = 'modules took: '
#: What opens the line of a pull.
PULLED = 'pulled '
#: The seconds from which a module has an entry of its own, an image or none.
NAMED_FROM = 5


class Taken(TypedDict):
    """What a module took: the seconds, and the repositories of the images."""

    seconds: float
    images: list[str]


class Record(TypedDict):
    """The record: what each module took, by its path, the seconds of each image's pull, by its repository, and the rest."""

    modules: dict[str, Taken]
    images: dict[str, float]
    #: What a module with no entry takes, at the mean.
    rest: float


def _recorded() -> Record:
    return json.loads(RECORD.read_text())


def module_of(nodeid: str) -> str:
    """The module a case is in, by its path from the root of the checkout, as the record names it."""
    return nodeid.partition('::')[0]


def expected(modules: Iterable[str]) -> dict[str, float]:
    """The seconds each of `modules` is expected to take: its entry's, or the `rest`'s."""
    recorded = _recorded()
    seconds = {module: taken['seconds'] for module, taken in recorded['modules'].items()}
    return {module: seconds.get(module, recorded['rest']) for module in modules}


def falls_to(modules: Iterable[str], parts: int) -> dict[str, int]:
    """The part each of `modules` falls to, out of `parts`."""
    recorded = _recorded()
    seconds = expected(modules)
    images = {
        module: recorded['modules'][module]['images'] if module in recorded['modules'] else [] for module in seconds
    }

    def brings(module: str, held: Collection[str] = ()) -> float:
        return seconds[module] + sum(recorded['images'].get(image, 0) for image in images[module] if image not in held)

    totals = [0.0] * parts
    pulls: list[set[str]] = [set() for _ in totals]
    part_of: dict[str, int] = {}
    for module in sorted(seconds, key=lambda module: (-brings(module), module)):
        then = [total + brings(module, held) for total, held in zip(totals, pulls, strict=True)]
        part = then.index(min(then))
        part_of[module], totals[part] = part, then[part]
        pulls[part].update(images[module])
    return part_of


def images_of(images: Iterable[str], elsewhere: Collection[str], always: Collection[str] = ()) -> list[str]:
    """Which of `images`, by repository, a run without the modules `elsewhere` needs local, `always` among them, the longest pull first."""
    recorded = _recorded()
    needed = [
        image
        for image in images
        if image in always
        or not (runs := {module for module, taken in recorded['modules'].items() if image in taken['images']})
        or not runs <= set(elsewhere)
    ]
    return sorted(needed, key=lambda image: (-recorded['images'].get(image, math.inf), image))


class LongestFirst(LoadScopeScheduling):
    """`xdist`'s scheduling by scope, where a scope is a module or a piece of a long one, and the longest left is next."""

    def schedule(self) -> None:
        if self.collection is None:
            self._share_out(next(iter(self.registered_collections.values())))
        super().schedule()

    def _share_out(self, nodeids: Sequence[str]) -> None:
        """Say which unit each case is in, and what the units are handed out by: the seconds expected, or first of all."""
        cases: defaultdict[str, list[str]] = defaultdict(list)
        for nodeid in nodeids:
            cases[module_of(nodeid)].append(nodeid)
        seconds, entries = expected(cases), _recorded()['modules']
        share = sum(seconds.values()) / self.numnodes
        self._unit_of: dict[str, str] = {}
        self._seconds: dict[str, float] = {}
        for module, its in cases.items():
            pieces = min(len(its), math.ceil(2 * seconds[module] / share)) if seconds[module] > share else 1
            for index, nodeid in enumerate(its):
                self._unit_of[nodeid] = f'{module}#{index % pieces}'
            for piece in range(pieces):
                self._seconds[f'{module}#{piece}'] = seconds[module] / pieces if module in entries else math.inf

    def remove_node(self, node: WorkerController) -> str | None:
        """The case the worker ended in, which counts as run: `xdist` reports it failed, and its unit goes on with the next.

        `LoadScopeScheduling` hands that case out again, so one that ends every
        worker it runs on would use up the restarts and the run with them.
        """
        units = self.assigned_work[node].values()
        ended_in = next((nodeid for unit in units for nodeid, done in unit.items() if not done), None)
        for unit in units:
            if ended_in in unit:
                unit[ended_in] = True
        _ = super().remove_node(node)
        return ended_in

    def _split_scope(self, nodeid: str) -> str:
        return self._unit_of[nodeid]

    def _assign_work_unit(self, node: WorkerController) -> None:
        self.workqueue.move_to_end(max(self.workqueue, key=self._seconds.__getitem__), last=False)
        super()._assign_work_unit(node)


def taken(seconds: Mapping[str, float], images: Mapping[str, Collection[str]]) -> str:
    """The line a run prints what its modules took on."""
    modules: dict[str, Taken] = {
        module: {'seconds': round(took, 1), 'images': sorted(images.get(module, ()))}
        for module, took in sorted(seconds.items())
    }
    return TAKEN + json.dumps(modules)


def pulled_line(repository: str, seconds: float) -> str:
    """The line a run prints how long the pull of an image took on."""
    return f'{PULLED}{repository} in {seconds:.1f} s'


def record(log: str) -> int:
    """Writes the record from every line `taken` and `pulled_line` made in `log`, and returns how many `taken` did."""
    lines: list[dict[str, Taken]] = [json.loads(found) for found in re.findall(rf'{re.escape(TAKEN)}(\{{.*\}})', log)]
    seconds: defaultdict[str, list[float]] = defaultdict(list)
    images: defaultdict[str, set[str]] = defaultdict(set)
    for line in lines:
        for module, took in line.items():
            seconds[module].append(took['seconds'])
            images[module].update(took['images'])
    pulls: defaultdict[str, list[float]] = defaultdict(list)
    for repository, took in re.findall(rf'{re.escape(PULLED)}(\S+) in ([\d.]+) s', log):
        pulls[repository].append(float(took))

    recorded = _recorded()
    ran = {
        module: Taken(seconds=round(statistics.median(each)), images=sorted(images[module]))
        for module, each in seconds.items()
    }
    named = {module: took for module, took in ran.items() if took['images'] or took['seconds'] >= NAMED_FROM}
    short = [statistics.median(seconds[module]) for module in ran.keys() - named.keys()]
    kept = {module: took for module, took in recorded['modules'].items() if module not in ran} | named
    kept = {module: took for module, took in sorted(kept.items()) if (ROOT / module).is_file()}
    run = {image for took in kept.values() for image in took['images']}
    times = recorded['images'] | {image: round(statistics.median(each)) for image, each in pulls.items()}
    written: Mapping[str, Mapping[str, object]] = {
        'modules': kept,
        'images': {image: took for image, took in sorted(times.items()) if image in run},
    }
    # An entry to a line, so that a change reads as the modules it is of.
    entries = (
        f'  {json.dumps(kind)}: {{\n'
        + ',\n'.join(f'    {json.dumps(name)}: {json.dumps(took)}' for name, took in of.items())
        + '\n  }'
        for kind, of in written.items()
    )
    rest = round(statistics.mean(short), 1) if short else recorded['rest']
    RECORD.write_text('{\n' + ',\n'.join(entries) + f',\n  "rest": {rest}\n}}\n')
    return len(lines)
