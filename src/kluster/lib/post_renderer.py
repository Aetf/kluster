"""The Helm post-renderer every chart `helm_chart` installs runs: a chart's render in, the render as it is installed out.

Helm hands it the whole rendered stream on stdin, the definitions from the
chart's `crds/` directory included, and reads the stream back from its stdout.
The chart's namespace is its one argument. Two rules act on the stream, each on
its text and each in the module that states it: the definitions lose the prose
of their schemas (`kluster.lib.definitions`), and the objects are given the
order they are created in (`kluster.lib.install_order`).

**It runs in Helm's place in the provider, not in the program.** `helm_chart`
names it as `sys.executable -I -m kluster.lib.post_renderer <namespace>`
(docs/style/pulumi.md, "Layering"), so it imports nothing of Pulumi's: it runs
once per render of every chart. What a rule takes out of a chart here is never
sent from the provider to the engine, nor to the program's transforms and back.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from ruamel.yaml.error import YAMLError

from kluster.lib.definitions import without_prose
from kluster.lib.install_order import Unordered, ordered

#: The module's own name, which `python -m` runs it under `__main__` instead of.
_MODULE = __spec__.name if __spec__ is not None else __name__


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f'python -m {_MODULE}',
        description="A Helm post-renderer: the chart's render on stdin, the same render as it is installed on stdout.",
    )
    parser.add_argument(
        'namespace', help="the chart's namespace, which the provider gives a namespaced object naming none"
    )
    arguments = parser.parse_args(argv)
    namespace: str = arguments.namespace
    if not namespace:
        parser.error("the chart's namespace is empty")
    try:
        result = ordered(without_prose(sys.stdin.buffer.read().decode()), namespace)
    except (Unordered, YAMLError) as refused:
        print(f'{_MODULE}: {refused}', file=sys.stderr)
        return 1
    _ = sys.stdout.buffer.write(result.encode())
    return 0


if __name__ == '__main__':
    sys.exit(_main())
