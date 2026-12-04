"""`ci-bundle`: write the `ci` client bundle a job is handed into the checkout's state-backend slot.

    mise x uv -- uv run ci-bundle

The `state-backend` action's step (physical/state-backend.md §3). The four
values arrive in the environment, from the job's Environment secrets through
the action's inputs, as `BUNDLE_URL`, `BUNDLE_CA`, `BUNDLE_CERT` and
`BUNDLE_KEY`, and land in the slot `credentials.workstation.bundle_dir` names
under `kluster.lib.bundle`'s file names, each with
`kluster.lib.workstation.write`'s modes. That slot is where `mise.toml`
resolves `PULUMI_BACKEND_URL` and the three `PGSSL*` variables from, so a job
that has run this reaches the backend exactly as a workstation does.

A bundle with a hole in it is refused before anything is written, naming the
values that came through empty and the Environment secrets that fill them:
written, it would reach the box's pooler as a TLS handshake it rejects, which
reads like an outage rather than like an unfilled secret.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from kluster.lib import bundle, workstation
from kluster.scripts.credentials import workstation as slots

#: Each bundle file, the environment variable its value arrives in, and the
#: Environment secret that fills it.
FILES = (
    (bundle.URL_FILE, 'BUNDLE_URL', 'PULUMI_BACKEND_URL'),
    (bundle.CA_FILE, 'BUNDLE_CA', 'PULUMI_BACKEND_CA'),
    (bundle.CERT_FILE, 'BUNDLE_CERT', 'PULUMI_BACKEND_CERT'),
    (bundle.KEY_FILE, 'BUNDLE_KEY', 'PULUMI_BACKEND_KEY'),
)


class Incomplete(ValueError):
    """A value of the bundle came through empty; the message names each one and the secrets to fill."""


def write(environ: Mapping[str, str], directory: Path) -> None:
    """Write the bundle `environ` carries into `directory`, or raise `Incomplete` having written nothing."""
    if missing := [variable for _, variable, _ in FILES if not environ.get(variable)]:
        raise Incomplete(
            f'the ci client bundle is incomplete ({" ".join(missing)} empty): this Environment needs '
            + ', '.join(secret for _, _, secret in FILES)
        )
    for name, variable, _ in FILES:
        _ = workstation.write(directory / name, environ[variable])


def main(environ: Mapping[str, str] = os.environ) -> int:
    directory = slots.bundle_dir()
    try:
        write(environ, directory)
    except Incomplete as incomplete:
        print(f'::error::{incomplete}', flush=True)
        return 1
    print(f'wrote the ci client bundle to {directory}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
