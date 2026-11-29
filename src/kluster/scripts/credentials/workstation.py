"""The workstation slots inside the checkout: the local half of a credential.

`docs/credentials.md` §1 rule 6 names this storage channel. A **workstation
slot** is a repo-relative file under `.credentials/`, git-ignored, written by a
`credentials` command and read non-interactively afterwards — by `mise.toml`
when it builds a `pulumi` run's environment, or by a script that needs the
value without asking anybody for it. Every slot is one of those but the
kubeconfig's, which is the workstation's rather than a checkout's and which
`kluster.lib.workstation.kubeconfig` locates.

The stack passphrase and the state-backend client bundle are deliberately not
in the desktop secret store: they are read on *every* `pulumi` run by a
template that cannot prompt, cannot unlock a keyring and cannot fail
gracefully, so a file is the shape that fits. `physical`'s passphrase is a
file for the same reason, though no template reads it: a `pulumi` run by hand
against `physical` names the file to `pulumi` (`PULUMI_CONFIG_PASSPHRASE_FILE`,
credentials.md §4.4), which a store entry could not be. A `credentials`
command reads both passphrase slots too (`stack_passphrase`,
`physical_passphrase`), so that opening a stack under either takes no kit.
The operator passphrase is read
by the `operator-stack` driver instead, through the acquisition chain
(`kluster.lib.acquisition`), so its slot is the chain's file layer, below the
store in the chain's order: where it lives on a machine whose store does not
hold it. The model gates' API key is found the same way, by every `dispatch`
command that asks a model gate.

The names below are this package's; the directory they sit in and the modes
they are written with are `kluster.lib.workstation`, which the `physical`
stack's libvirt transport shares. A slot is durable and put there by a
`credentials` command; a working file the stack program rewrites on every run
is the other kind of thing in that directory (rfc-002 §8.4), and neither is
allowed to assume the other's lifetime.
"""

from __future__ import annotations

from pathlib import Path

from kluster.lib import stack_environment
from kluster.lib import workstation as lib_workstation
from kluster.lib.stack_environment import OPERATOR_PASSPHRASE_SLOT, PHYSICAL_PASSPHRASE_SLOT

__all__ = (
    'BUNDLE',
    'GATES_KEY',
    'GATES_KEY_ACCOUNT',
    'GATES_KEY_ENV',
    'KIT',
    'OPERATOR_PASSPHRASE',
    'PASSPHRASE',
    'PHYSICAL_PASSPHRASE',
    'ROOTS',
    'WorkstationError',
    'bundle_dir',
    'directory',
    'gates_key_path',
    'kit_path',
    'operator_passphrase_path',
    'passphrase_path',
    'physical_passphrase',
    'physical_passphrase_path',
    'repo_root',
    'root_path',
    'secret_dir',
    'stack_passphrase',
    'write',
)

# The mechanics, re-exported for this package's callers. Each of these looks
# `slots` up on its own module at call time, so the test harness's replacement
# of that one attribute reaches every caller through them
# (framework/testing.md §1.1).
WorkstationError = lib_workstation.WorkstationError
directory = lib_workstation.directory
repo_root = lib_workstation.repo_root
secret_dir = lib_workstation.secret_dir
write = lib_workstation.write

#: The seed kit's default location (§2.1). `$KLUSTER_KDBX` overrides it, which
#: is how a kit kept on removable media or shared between checkouts is used.
KIT = 'kit.kdbx'

#: The Pulumi stack passphrase, recovered from the escrow (§2.2) and cached
#: here so a local `pulumi preview`, and a `credentials` command, needs
#: neither the kit nor an eval.
PASSPHRASE = 'pulumi.passphrase'

#: The operator passphrase (§2.2), which encrypts the operator stacks and
#: nothing else. A second file rather than a second value in the first, because
#: the property it exists for is that it reaches no CI Environment: a value
#: nobody can push is easier to keep unpushed than a field of a value everybody
#: gets. Named where the driver that reads it names it.
OPERATOR_PASSPHRASE = OPERATOR_PASSPHRASE_SLOT

#: `physical`'s passphrase (§2.2), which encrypts that stack and nothing else.
#: A file of its own for the reason the operator passphrase has one: the
#: property it exists for is the set of Environments it reaches, which is
#: smaller than the stack passphrase's. Named where `stack_environment` names it.
PHYSICAL_PASSPHRASE = PHYSICAL_PASSPHRASE_SLOT

#: The Console API key of the dispatch protocol's model gates (§3), which
#: every `dispatch` command that asks a model gate finds through the
#: acquisition chain under these three
#: names: its key in the desktop secret store, this slot, the chain's file
#: layer, and the variable a one-off shell hands it in. Its own variable rather
#: than `ANTHROPIC_API_KEY`, which a shell may carry for another purpose and
#: which would then pay for the gates unasked.
GATES_KEY_ACCOUNT = 'anthropic-gates-key'
GATES_KEY = 'anthropic-gates.key'
GATES_KEY_ENV = 'KLUSTER_GATES_API_KEY'
#: The account roots' file layer (`masters.py`), one file per field.
ROOTS = 'roots'

#: The state backend's `operator` client bundle: CA, certificate, key, URL.
BUNDLE = 'state-backend'


def kit_path() -> Path:
    return directory() / KIT


def passphrase_path() -> Path:
    return directory() / PASSPHRASE


def operator_passphrase_path() -> Path:
    return directory() / OPERATOR_PASSPHRASE


def physical_passphrase_path() -> Path:
    return directory() / PHYSICAL_PASSPHRASE


def stack_passphrase() -> str | None:
    """The stack passphrase as its slot holds it; None where the slot is absent or holds nothing (`_passphrase`)."""
    return _passphrase(passphrase_path())


def physical_passphrase() -> str | None:
    """`physical`'s passphrase as its slot holds it; None where the slot is absent or holds nothing (`_passphrase`)."""
    return _passphrase(physical_passphrase_path())


def _passphrase(slot: Path) -> str | None:
    """The passphrase a slot holds; None where it is absent or holds nothing.

    The one reader of the passphrase slots a `credentials` command reads:
    each caller decides what None means to it -- a fall back to the kit
    (`lifecycle.environment`), or a refusal naming the command that writes
    the slot (`oci_recovery.slot_passphrase`). A slot that is there and
    cannot be read is refused rather than taken for absent, so a caller never
    falls back past a slot the operator meant it to use.
    """
    try:
        return slot.read_text().strip() or None
    # A level above it that is a file, rather than a directory, leaves no
    # slot there either.
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise stack_environment.EnvironmentRefused(f'{slot} cannot be read ({exc.strerror})') from exc


def gates_key_path() -> Path:
    return directory() / GATES_KEY


def root_path(name: str) -> Path:
    """The file layer of one account-root field (`masters.Field.file`)."""
    return directory() / ROOTS / name


def bundle_dir() -> Path:
    return directory() / BUNDLE
