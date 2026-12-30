"""What a test process may see of the operator's credentials in its environment: nothing.

`mise.toml` materializes the passphrases that decrypt this installation's
committed configuration and its state, and the backend URL that names a client
key, into every process it starts, and it does so from a file rather than from
the caller, so each wins over anything set on the command line. An account
root, and the operator passphrase, arrive the same way where an operator's
shell exports one, which is the third layer of the chain that finds them. A
`pytest` run started the way AGENTS.md requires therefore carries live
credentials whether the suite wants them or not.

That is only a hazard because Pulumi prints a resource's inputs when an
assertion about it fails, and a provider's inputs include its credential: the
first failing assertion in a suite that declares a provider renders whatever
the environment was holding into the report.

So the masking is a property of the test environment rather than of each
suite that remembers to ask for it. `tests/conftest.py` calls `strip` at
import, before any test module is imported, and every suite in the process
runs with the variables below absent. A suite that needs a value asks for a
fake one by name through `fake_credentials`; a suite that needs one and does
not ask gets whatever the code under test raises for an unset variable, which
names the variable it wanted.

**The environment is one of three channels, and this module closes only it.**
The acquisition chain (`kluster.lib.acquisition.find`) consults the desktop
secret store, then a file under the checkout's own `.credentials/`, and only
then the variable; `workstation` resolves that directory from `__file__`, so
on an operator workstation the file layer answers with live material without
the environment being involved at all. Each of the other two is closed where
it is first reached, which is later than this: the file layer while the test
modules are collected, so `tests/conftest.py` closes it from
`pytest_configure` (`tests/file_layer.py`), and the store only ever from
inside a test, so a session-scoped fixture there closes it.
`docs/framework/testing.md` §1.1 has all three.

This module is a named module rather than part of `conftest`, because test
modules import from it and `conftest` is not a name an import can aim at.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from kluster.lib import stack_environment
from kluster.scripts.credentials import masters

if TYPE_CHECKING:
    from collections.abc import Generator, MutableMapping

#: Every variable an account root can arrive in, read off the register that
#: defines the roots rather than listed again here. A root added there is
#: masked by that addition alone, which is the whole point: the protection
#: cannot be forgotten by the next person to declare a provider.
ROOT_VARIABLES = frozenset(field.env for root in masters.ROOTS.values() for field in root.fields)

#: The variables that carry a passphrase or a backend rather than an
#: account-root field: the stack passphrase, which decrypts the state and every
#: other stack's config, and the backend URL, which names a client key -- the
#: two `mise.toml` lists under `redactions` -- and the operator passphrase,
#: which decrypts the operator stacks' config and is the variable layer of its
#: chain, named where the driver reads it. The register above does not carry
#: them, and they are secrets on exactly the same terms.
BACKEND_VARIABLES = frozenset(
    {
        'PULUMI_CONFIG_PASSPHRASE',
        stack_environment.OPERATOR_PASSPHRASE_ENV,
        'PULUMI_BACKEND_URL',
    }
)

#: What `strip` removes and `fake` will stand in for.
MASKED = ROOT_VARIABLES | BACKEND_VARIABLES

#: Variables that carry a *path* to credential material rather than the
#: material itself, and are therefore not masked: a failing assertion renders
#: the path, which discloses nothing. A path is what a process follows to the
#: material, though, so the file layer's closure removes these from the test
#: process instead, reading them from here (`file_layer.close`). Named rather
#: than merely absent so that `test_root_credentials.py` can hold every key
#: `mise.toml` sets to a deliberate verdict -- masked, or knowingly not --
#: rather than to silence.
UNMASKED_PATHS = frozenset({'PGSSLROOTCERT', 'PGSSLCERT', 'PGSSLKEY', 'KUBECONFIG', 'KLUSTER_KDBX'})

#: Variables that carry a tool's setting, neither a credential nor a path to
#: one, and are left in place for the same reason as the paths: so that every
#: key `mise.toml` sets has a verdict. `JAVA_OPTS` is the stack the prose
#: checker's server runs on (`mise.toml`, kluster-ops#465); the two
#: `PULUMI_DIY_BACKEND_` switches are how every `pulumi` run writes a stack's
#: state, compressed and with no `backups/` copy (physical/state-backend.md
#: §2), which a case here that runs `pulumi` sets or clears for itself;
#: `PGCONNECT_TIMEOUT` bounds how long libpq and Pulumi's Postgres driver
#: wait to open a connection (`kluster.lib.state_backend.table.CONNECT_TIMEOUT`).
UNMASKED_SETTINGS = frozenset(
    {
        'JAVA_OPTS',
        'PGCONNECT_TIMEOUT',
        'PULUMI_DIY_BACKEND_ZSTD',
        'PULUMI_DIY_BACKEND_DISABLE_CHECKPOINT_BACKUPS',
    }
)


def strip(environment: MutableMapping[str, str]) -> None:
    """Remove every masked variable from `environment`.

    A variable that was not set is not an error -- the operator's workstation
    holds a different set of these from CI, and a suite may not depend on
    which. Nothing is reported back, in either direction: a caller that asked
    what was there would be holding the answer this exists to destroy.
    """
    for name in MASKED:
        environment.pop(name, None)


def fake(name: str) -> str:
    """The stand-in value for `name`.

    Derived from the variable rather than a literal shared between suites, so
    that a value showing up in a failing assertion says both which credential
    the suite was standing in for and that it opens nothing. A name this
    module does not mask is refused: a suite setting one would be relying on a
    protection that is not there.
    """
    if name not in MASKED:
        raise ValueError(f'{name} carries no credential this module masks')
    return f'a-fake-{name.lower().replace("_", "-")}-that-opens-nothing'


@contextmanager
def fake_credentials(*names: str) -> Generator[dict[str, str]]:
    """Hold a fake value in each of `names` for the length of the block.

    Yields what it set, so that a suite can assert against the value the code
    under test received without spelling it a second time.
    """
    values = {name: fake(name) for name in names}
    with pytest.MonkeyPatch.context() as patch:
        for name, value in values.items():
            patch.setenv(name, value)
        yield values
