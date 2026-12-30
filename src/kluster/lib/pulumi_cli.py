"""Running the `pulumi` CLI as a tool, rather than as the engine of the program being run.

A run is one command of the pinned CLI (`mise.toml`), whose standard output
is its answer, started from the checkout that holds `Pulumi.yaml`
(`project_dir`) with the environment it is handed whole (`run_pulumi`).

A refusal is `PulumiRefused`, and one of a run whose backend gave no answer in
time is its own kind of it (`BackendTimedOut`). A refusal quotes the run's
standard error and never its standard output, which is the command's answer
and can carry secrets: a `--show-secrets` read, a stack export.
"""

from __future__ import annotations

import logging
import re
import subprocess as sp
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from kluster.lib import Refused, workstation

log = logging.getLogger(__name__)

#: How long any one `pulumi` invocation may take unless its caller says
#: otherwise. Every command talks to the state backend, so this is a network
#: timeout rather than a formality. The connect timeout a run is given
#: (`PGCONNECT_TIMEOUT`) bounds only the opening of a connection to a Postgres
#: backend, and it is this bound that ends a run whose backend falls silent
#: once the connection is open.
TIMEOUT = 120

#: The CLI's own variable naming the backend a run reads and writes.
BACKEND_URL_ENV = 'PULUMI_BACKEND_URL'

#: The last line the pinned CLI prints where no connection to its state
#: database opened within the connect timeout: `dial` where nothing answered at
#: the address, `read` where something took the connection and fell silent
#: before a query could be sent. Where there was an answer, such as a refused
#: connection, a certificate that does not verify or a name that resolves
#: nowhere, the line ends in that answer instead.
_CONNECT_TIMED_OUT = re.compile(
    r'error: unable to open state database ".*": failed to ping PostgreSQL: '
    r'(?:dial tcp \S+|read tcp \S+->\S+): i/o timeout'
)


class PulumiRefused(Refused):
    """A `pulumi` run failed, or the checkout it runs in could not be found."""


class BackendTimedOut(PulumiRefused):
    """A `pulumi` run whose backend gave no answer in time.

    A silent backend shows itself in two ways: no connection to it opens
    within the connect timeout, and the CLI gives up by itself; or the run is
    still going at its bound, and is stopped there. A backend whose traffic is
    dropped -- an unroutable address, a box that is down behind a firewall
    that does not reject -- is met in the first way, and one that falls silent
    once the run has connected to it in the second.

    Its own type because it says nothing about the stack the run asked about,
    and asking that backend anything else is another wait for the same
    silence.
    """


class Runner(Protocol):
    """How a `pulumi` invocation is made. Substituted in tests."""

    def __call__(self, args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None) -> str: ...


def run_pulumi(
    args: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin: str | None, timeout: float | None = None
) -> str:
    """Run one `pulumi` command, returning its standard output.

    **`env` is the run's whole environment**, started as it stands: `pulumi`
    needs a home directory and a PATH like any other tool, so a caller that
    adds the variables opening a stack's state lays them over its own
    environment at the call (`os.environ | {...}`), and one that keeps some
    of its own out hands over what it kept.
    A secret value travels on `stdin`: an argument would put it in the process
    table of a shared machine.

    **A run still going after `timeout` seconds is killed and refused**, as
    `BackendTimedOut` naming the command, the backend and the bound. The line
    logged before the run names the same three, so the wait has an explanation
    while it lasts. With no `timeout` the bound is `TIMEOUT`, read when the
    run starts, so a harness that replaces the constant bounds every run.

    **A run that fails is refused quoting the last line of its standard
    error**, or, where that is empty, naming its exit status. It is refused as
    `BackendTimedOut` too where that line says that no connection to the state
    database opened within the connect timeout. Its standard output is never
    quoted: it is the command's answer, a secret among it.
    """
    bound = TIMEOUT if timeout is None else timeout
    command = f'`pulumi {" ".join(args)}`'
    backend = backend_named(env.get(BACKEND_URL_ENV))
    log.info('running %s against %s, stopped if it has not finished in %gs', command, backend, bound)
    try:
        completed = sp.run(
            ['pulumi', *args, '--non-interactive'],
            cwd=cwd,
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=bound,
            check=False,
        )
    except sp.TimeoutExpired as exc:
        raise BackendTimedOut(
            f'{command} against {backend} did not finish within its bound of {bound:g}s and was stopped; a '
            'backend that falls silent once the run has connected to it ends a run this way'
        ) from exc
    if completed.returncode != 0:
        detail = completed.stderr.strip().splitlines()
        if not detail:
            raise PulumiRefused(
                f'{command} failed with exit status {completed.returncode} and nothing on its standard error'
            )
        kind = BackendTimedOut if _CONNECT_TIMED_OUT.fullmatch(detail[-1]) else PulumiRefused
        raise kind(f'{command} failed: {detail[-1]}')
    return completed.stdout


def backend_named(url: str | None) -> str:
    """The backend `url` names, as a log line or a refusal may say it.

    The scheme and the host, with its port: the parts that say which backend
    it was and that carry no credential. Everything else is left out, since
    a URL can carry a password beside its user and a query can carry one
    too (libpq reads `password=` there). A `file://` backend has no host, so
    it is named by the directory it is rooted at, a leading `~` or `.`
    included, which the URL reader takes for a host.

    **A URL whose host cannot be told apart from its user information is
    named by nothing in it.** The host ends at the first `/`, `?` or `#`, so
    a password holding one of them puts the `@` after it, and what reads as
    the host is the user and the start of the password. Any `@` past the
    host is taken for that, an `@` a query merely carries included. An empty
    value names no backend, which is how a shell leaves one unset as often
    as by leaving it out.
    """
    if not url:
        return f"the backend the CLI's own login names, no {BACKEND_URL_ENV} being set"
    try:
        parts = urlsplit(url)
    except ValueError:
        return f'a {BACKEND_URL_ENV} that does not parse as a URL'
    past_host = parts.path + parts.query + parts.fragment
    if '@' in past_host or (parts.scheme == 'file' and '@' in parts.netloc):
        return f'a {BACKEND_URL_ENV} whose host cannot be told apart from its user information'
    if parts.scheme == 'file':
        return f'file://{parts.netloc}{parts.path}'
    return f'{parts.scheme}://{parts.netloc.rpartition("@")[2]}'


def project_dir() -> Path:
    """The checkout holding `Pulumi.yaml` — where a stack's configuration lives.

    The checkout this package runs from (`workstation.repo_root`), so a command
    works from any working directory: the file it reads or writes is a file in
    *this* repository, not in whatever tree the operator happens to stand in.
    Refused as `PulumiRefused` whichever way it fails, the one refusal this
    module raises.
    """
    try:
        root = workstation.repo_root()
    except workstation.WorkstationError as exc:
        raise PulumiRefused(
            f'the config slots live in a checkout of this repository, and none was found: {exc}'
        ) from exc
    if not (root / 'Pulumi.yaml').is_file():
        raise PulumiRefused(f'no Pulumi.yaml in the checkout at {root}; the config slots live beside it')
    return root
