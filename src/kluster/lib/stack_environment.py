"""Which backend and which passphrase a `pulumi` run against a stack is given.

`pulumi` reads its backend and its passphrase from the environment, one of
each per process, while this installation has more than one of each. Every
stack CI deploys keeps its state in the appliance's backend, and is encrypted
under one of two passphrases: `physical` under a passphrase of its own, which
reaches only the Environments that take protected branches, and every other
such stack under the stack passphrase, which every Environment a pull request
can reach holds (framework/github.md §1). An **operator stack**
(`conventions.identity.OPERATOR_STACKS`) is encrypted under the operator
passphrase, which no CI job holds, and keeps its state where the census says —
the same backend, or a checkpoint committed to this repository
(framework/pulumi.md §3.3). So the environment is a function of the stack, and
this module is that function (`variables`): it chooses the stack's passphrase
and its backend, and a caller hands it where each passphrase is found and
what its machine knows of the backend.

**An operator stack's run starts from `process`**: the caller's own
environment, less every variable that can steer `pulumi` or its backend
(`steers`), plus the stack's. The ambient `PULUMI_CONFIG_PASSPHRASE` that
`mise.toml` exports is the stack passphrase, a `PULUMI_BACKEND_URL` a shell
exported names some other backend, and a `PULUMI_DIY_BACKEND_GZIP` would move
a committed checkpoint to a file the checks never read; none of them may
reach an operator stack's run, and none can once it is removed rather than
overridden. The runner starts a run with the environment it is handed and
nothing of its caller's besides (`pulumi_cli.run_pulumi`), so a switch
`mise.toml` or a shell exports reaches such a run by no path.

**Where a stack keeps its state decides how it is stored.** One in the
estate's backend is stored the way the stacks CI deploys are: the switches
`mise.toml` sets for every run it starts (`state_switches`), read from that
file rather than taken from the caller, so the operator's shell decides
nothing and the two kinds of stack are stored alike there. One whose state
is committed is stored plain, as `<stack>.json`, because git reads that file:
it is tracked, the checks before a push read it, and a reviewer reads its
diff. It is written with no `backups/` copy either, since such a copy never
leaves the machine (framework/pulumi.md §3.3).
"""

from __future__ import annotations

import getpass
import sys
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path

from kluster import conventions
from kluster.lib import acquisition, bundle, pulumi_cli, workstation
from kluster.lib.state_backend import table

#: The CLI's variable naming a run's backend, which the runner names in its own lines.
BACKEND_URL_ENV = pulumi_cli.BACKEND_URL_ENV
PASSPHRASE_ENV = 'PULUMI_CONFIG_PASSPHRASE'
#: Turns off the `backups/` copy a `file://` backend writes beside every update
#: (framework/pulumi.md §3.3); set for a committed stack.
DISABLE_BACKUPS_ENV = 'PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS'
#: The file, at the root of the checkout this package runs from, whose `[env]`
#: every `mise x` is started under: every CI job's `pulumi` run and a
#: workstation's.
MISE_TOML = 'mise.toml'

#: The prefixes of the variables that can steer `pulumi` or its backend.
#: `PULUMI_` is the CLI's own namespace, where every release can add a switch
#: that moves or rewrites the state — the checkpoint's compression, retained
#: copies, the backend layout, another backend's token. `PG` is libpq's, which
#: the estate's Postgres backend reads for its host, user, password, TLS and
#: connect timeout.
#: `AWS_`, `AZURE_STORAGE_` and `GOOGLE_APPLICATION_CREDENTIALS` are the
#: credentials of the cloud-bucket backends a `PULUMI_BACKEND_URL` can name.
#: An operator stack's run is started with none of these from its caller's
#: environment but `ALLOWED`, and the ones this module sets itself.
STEERING = ('PULUMI_', 'PG', 'AWS_', 'AZURE_STORAGE_', 'GOOGLE_APPLICATION_CREDENTIALS')

#: The caller's variables under `STEERING` a run keeps, each for a reason:
#: `PULUMI_HOME` is where the CLI keeps its plugins and its own credentials,
#: which a workstation and a test each put where they choose, and which holds
#: nothing of the stack's; `PULUMI_SKIP_UPDATE_CHECK` only quiets the CLI's
#: check for a newer release.
ALLOWED = frozenset({'PULUMI_HOME', 'PULUMI_SKIP_UPDATE_CHECK'})


def steers(name: str) -> bool:
    """Whether the caller's `name` is kept out of an operator stack's run."""
    return name.startswith(STEERING) and name not in ALLOWED


#: The **operator passphrase**, which every operator stack is encrypted under
#: and no CI job holds (credentials.md §2.2), is found through the acquisition
#: chain (`acquisition`), under these three names: its key in the desktop
#: secret store, its workstation slot (credentials.md §4.4), which
#: `kluster.scripts.credentials.workstation` takes from here, and the variable
#: a one-off shell hands it in. The register row whose `generate` and
#: `recover` put it in the store or the slot is named last; a case in
#: `tests/test_operator_stack.py` holds it to the escrow's own spelling.
OPERATOR_PASSPHRASE_ACCOUNT = 'operator-passphrase'
OPERATOR_PASSPHRASE_SLOT = 'operator.passphrase'
OPERATOR_PASSPHRASE_ENV = 'KLUSTER_OPERATOR_PASSPHRASE'
OPERATOR_PASSPHRASE_ROW = 'operator-passphrase'
#: The stack encrypted under a passphrase of its own, and the names that
#: passphrase goes by: its workstation slot (credentials.md §4.4), which
#: `kluster.scripts.credentials.workstation` takes from here, and the register
#: row whose `generate` and `recover` fill that slot, which a case holds to the
#: escrow's own spelling. CI hands it to `physical`'s jobs alone, as the
#: `PULUMI_CONFIG_PASSPHRASE` of the two Environments that take protected
#: branches only (credentials.md §3): what keeps `physical`'s provider
#: credentials out of a pull request's runs is that no Environment a pull
#: request can reach holds it (rfc-005 §5.1).
PHYSICAL_STACK = conventions.STACK_NAMES.physical
PHYSICAL_PASSPHRASE_SLOT = 'physical.passphrase'
PHYSICAL_PASSPHRASE_ROW = 'physical-passphrase'
#: The slot holding the `operator` client bundle, named likewise in
#: `kluster.scripts.credentials.workstation`.
BUNDLE_SLOT = 'state-backend'

#: The directory a committed stack's `file://` backend is rooted at, in the
#: checkout.
CHECKPOINTS = 'checkpoints'


class EnvironmentRefused(pulumi_cli.PulumiRefused):
    """This checkout cannot say what a run of the stack needs.

    A kind of `PulumiRefused`, the refusal of a `pulumi` run that cannot
    start, so a caller that already turns that one into its own terms turns
    this one too.
    """


def home(stack: str) -> conventions.StateHome | None:
    """Where `stack` keeps its state, if it is an operator stack; None for every other stack.

    Read from the census on every call rather than bound at import, so the
    census is the one place the answer comes from.
    """
    return conventions.OPERATOR_STACKS.get(stack)


def committed_url(checkout: Path) -> str:
    """The backend of a stack whose state is committed: `checkpoints/` in `checkout`.

    `metadata=skip` keeps the storage library from writing an `.attrs` file
    beside every file it writes, so the checkpoint is the one file in its
    directory that changes.
    """
    return f'{(checkout / CHECKPOINTS).absolute().as_uri()}?metadata=skip'


def checkpoint(checkout: Path, stack: str) -> Path | None:
    """The committed checkpoint of `stack` in `checkout`, or None before its first `stack init`.

    Found by the stack's name under whichever project directory holds it,
    which is the project's name in `Pulumi.yaml`: the one project this
    repository has. Two matches would mean two projects, which is refused
    rather than guessed between.
    """
    found = sorted((checkout / CHECKPOINTS / '.pulumi' / 'stacks').glob(f'*/{stack}.json'))
    if len(found) > 1:
        raise EnvironmentRefused(f'more than one checkpoint of the {stack} stack: {", ".join(map(str, found))}')
    return found[0] if found else None


def landing_branch(stack: str) -> str:
    """The forge branch a committed checkpoint of `stack` lands on (framework/pulumi.md §3.3).

    Named for the stack rather than for the run, so the forge holds at most
    one landing of a stack at a time: a landing pushes only where the forge
    holds no such branch, and one that finds it there with another commit is
    refused.
    """
    return f'checkpoint-{stack}'


def state_switches() -> dict[str, str]:
    """How every run `mise.toml` starts writes a stack's state: the `PULUMI_` variables its `[env]` sets to a literal value.

    Today the checkpoint compressed, as `<stack>.json.zst`, and no `backups/`
    copy (physical/state-backend.md §2). A literal renders to itself, so these
    are what every `mise x -- pulumi` is given, a CI job's included; the
    templates beside them name the backend and the passphrase, which a run
    against an operator stack takes from this module instead. Read from the
    `mise.toml` of the checkout this package runs from, which is the one
    definition: a switch added there, or a value changed, reaches an operator
    stack in the estate's backend as it reaches the stacks CI deploys.
    """
    entries: Mapping[str, object] = tomllib.loads((workstation.repo_root() / MISE_TOML).read_text())['env']
    return {
        name: value
        for name, value in entries.items()
        if name.startswith('PULUMI_') and isinstance(value, str) and '{{' not in value and '{%' not in value
    }


def backend_variables(stack: str, *, checkout: Path | None, estate_url: str | None) -> dict[str, str]:
    """The backend a run against `stack` is pointed at, and how the run stores the state there.

    `estate_url` is the appliance's connection string where the caller has
    one, read from its client bundle, and the run is given it in the form
    meant for `pulumi` alone (`bundle.Purpose.PULUMI`), which a URL read in
    that form already is. Whenever `estate_url` targets `postgres://`
    (`bundle.POSTGRES_SCHEME`), `table.CONNECT_TIMEOUT_ENV` is set to
    `table.CONNECT_TIMEOUT` as well, so the connection attempt is bounded
    regardless of what the caller exported or what `process` stripped. An
    operator stack kept there is also given `state_switches`, so it is stored
    as the stacks CI deploys are; any other stack's run takes those from its
    caller, which `mise.toml` gave them.

    A stack whose state is committed ignores `estate_url`, and needs
    `checkout` instead, since its backend is a directory there. Its checkpoint
    is written plain because git reads it, and with no `backups/` copy, which
    would never leave the machine.
    """
    where = home(stack)
    if where is conventions.StateHome.COMMITTED:
        if checkout is None:
            raise EnvironmentRefused(f'the {stack} stack keeps its state in a checkout, and none was named')
        return {BACKEND_URL_ENV: committed_url(checkout), DISABLE_BACKUPS_ENV: 'true'}
    if estate_url is None:
        return {}
    backend = {BACKEND_URL_ENV: bundle.form(estate_url, bundle.Purpose.PULUMI)}
    if estate_url.startswith(bundle.POSTGRES_SCHEME):
        backend |= {table.CONNECT_TIMEOUT_ENV: str(table.CONNECT_TIMEOUT)}
    if where is conventions.StateHome.BACKEND:
        backend |= state_switches()
    return backend


#: How the chain's last layer asks: the question in, the answer out, or None
#: where there is nobody to ask.
Ask = Callable[[str], str | None]


def ask_on_a_terminal(question: str) -> str | None:
    """`getpass` where standard input is a terminal; None where it is not.

    A run with nobody at a terminal -- a pipe, a job, a test -- is refused by
    name instead of waiting on a prompt nobody can answer.
    """
    return getpass.getpass(question) if sys.stdin.isatty() else None


def operator_passphrase(checkout: Path, ask: Ask = ask_on_a_terminal) -> str:
    """The operator passphrase: the first the chain finds for `checkout`, else asked for.

    The chain is credentials.md §2's, the account roots' own: the desktop
    secret store, then the slot in `checkout`, then the variable. A slot that
    is there and cannot be read is refused naming it, rather than passed over:
    it holds what the operator put there. Nothing found and nobody to ask is
    refused by name, and so is an empty answer: an
    empty passphrase handed to `pulumi` is refused by the stack file's salt,
    or, in a file that has lost its salt, adopted as the new key
    (credentials.md §4.2).
    """
    slot = workstation.slots(checkout) / OPERATOR_PASSPHRASE_SLOT
    try:
        found = acquisition.find(OPERATOR_PASSPHRASE_ACCOUNT, slot, OPERATOR_PASSPHRASE_ENV)
    except OSError as exc:
        raise EnvironmentRefused(
            f'the operator passphrase slot {slot} cannot be read ({exc.strerror}): restore its mode '
            f'with `chmod 600 {slot}`, or remove it and let the rest of the chain answer'
        ) from exc
    if found is not None:
        return found[0]
    answer = ask('the operator passphrase, which no layer of the chain holds on this machine: ')
    if answer is not None and answer.strip():
        return answer.strip()
    prompt = 'nobody answered the prompt' if answer is None else 'the prompt was answered with nothing'
    raise EnvironmentRefused(
        f'no operator passphrase on this machine: not in the desktop secret store, not in {slot}, not in '
        f'{OPERATOR_PASSPHRASE_ENV}, and {prompt}. `credentials derived '
        f'{OPERATOR_PASSPHRASE_ROW} recover` puts it in the store, or in the slot where there is no store, '
        'on a machine that holds the kit'
    )


def variables(
    stack: str,
    *,
    operator: Callable[[], str],
    physical: Callable[[], str],
    stack_passphrase: Callable[[], str | None],
    url: str | None,
    bundle_dir: Path | None,
    checkout: Path | None,
) -> dict[str, str]:
    """Every variable a `pulumi` run against `stack` is given.

    The passphrase is the stack's own, and is found by its finder alone: an
    operator stack's is the operator passphrase (`operator`), `physical`'s is
    its own (`physical`), and every other stack's is the stack passphrase
    (`stack_passphrase`), which a finder answering None leaves out. A finder
    is called only for a stack under its passphrase, so a run that never
    points at such a stack never looks for that passphrase, let alone prompts
    for it, and a refusal a finder raises is the run's.

    The backend is the stack's home (`backend_variables`): `url` for a stack
    kept in the estate's backend, `checkpoints/` in `checkout` for one whose
    state is committed. An operator stack kept in the estate's backend is also
    handed the three files of the client bundle in `bundle_dir`
    (`bundle.ssl_env`), since its run keeps none of its caller's libpq
    variables (`process`); `bundle_dir` None hands it none.
    """
    where = home(stack)
    if where is not None:
        passphrase = operator()
    elif stack == PHYSICAL_STACK:
        passphrase = physical()
    else:
        passphrase = stack_passphrase()
    found = {} if passphrase is None else {PASSPHRASE_ENV: passphrase}
    found |= backend_variables(stack, checkout=checkout, estate_url=url)
    if where is conventions.StateHome.BACKEND and url is not None and bundle_dir is not None:
        found |= bundle.ssl_env(bundle_dir)
    return found


def process(base: Mapping[str, str], variables: Mapping[str, str]) -> dict[str, str]:
    """The environment a run starts with: `base` less every variable that steers `pulumi`, plus `variables`."""
    return {name: value for name, value in base.items() if not steers(name)} | dict(variables)
