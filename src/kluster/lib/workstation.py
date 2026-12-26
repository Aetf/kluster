"""The checkout-local secret directory, and how a file gets into it.

The mechanics only: find the checkout root, keep the directory `0700`, and put
a secret into it as a `0600` file. What each file *is* — a passphrase, a
client bundle — belongs to whichever package owns that file; the
credentials scripts name their slots in `kluster.scripts.credentials.workstation`
and the `physical` stack's libvirt transport names its working files beside the
component that writes them.

One directory holds all of it but the cluster's two client files (below), for
two reasons:

-   **A checkout carries everything local it needs.** The seed kit is one
    file in the operator's synced folder, which a machine that opens it
    names with `$KLUSTER_KDBX` (credentials.md §2.1). Moving a workstation
    is `git clone` plus copying one directory, and the client files are
    written again by the command that wrote them.
-   **One thing to protect.** `.credentials/` is `0700`, and so is every
    level under it that a write passes through; `.gitignore` covers it in one
    line, and the answer to "what on this machine is secret" is that
    directory and the client files.

Which mode a file in it has depends on whether the file is a secret:

-   **A secret is `0600` from the moment it exists.** Everything `write` puts
    down is treated as one — a passphrase, a token file, a private key, and
    whatever else a caller hands it, public or not — and is created with that
    mode rather than narrowed to it afterwards, so no reader ever finds it
    wider.
-   **A public file may take the umask.** A CA or client certificate, a
    connection string that carries no credential, a pinned host key: the
    module that writes one may create it itself, and the `0700` directory
    above it is what keeps it the owner's.

The root is found by walking up to the `mise.toml` that defines the project,
which is the same directory mise calls `config_root` — so a path written here
and a path read by a mise template cannot drift apart. `repo_root` is the one
place that walk is written: every reader of the checkout in this package
derives from it rather than finding the root its own way.

`slots` is the one place a checkout's `.credentials/` is formed from the
checkout: `directory` goes through it, and so does every reader handed a
checkout rather than finding its own. That is a property of this package
rather than a style, because the test harness closes the layer by replacing
that one function (framework/testing.md §1.1).

**Two secrets are the workstation's rather than a checkout's: the cluster's
kubeconfig and its talosconfig** (`kubeconfig`, `talosconfig`), with which
every checkout on the machine opens the one cluster. `credentials derived
sync` writes both with `write`, so each has a secret's modes like any slot.

-   **The kubeconfig** is what `perf` and `drill` read, and what a `kubectl`
    run through `mise x` reads in every checkout, since `mise.toml` sets
    `KUBECONFIG` to the same path. It sits where a user's kubeconfigs sit,
    under the XDG configuration directory, beside the legacy cluster's
    `kube/config` and kept apart from it by its name.
-   **The talosconfig** is what `perf`, `drill` and a `talosctl` handed it by
    `--talosconfig` read. It sits in the directory `talosctl` keeps its own
    configuration in, `~/.talos/config`, and is kept apart from that by its
    name.

`kubeconfig` is the one place the first path is formed, and `talosconfig` the
second. Each is a function read at each call, so that the test harness can
close it by replacing it, as it closes `.credentials/` by replacing `slots`.
"""

from __future__ import annotations

import logging
import os
import stat
import tempfile
from pathlib import Path

from kluster.lib import Refused

log = logging.getLogger(__name__)

#: The one git-ignored directory. Named for what it holds rather than hidden
#: under a tool's name: it survives any of the tools that read from it.
#: Private, so that no other module forms the path from it: `slots` is the one
#: place the directory is formed, and the place the test harness closes.
_DIRECTORY = '.credentials'


#: The workstation's kubeconfig for the cluster, relative to the XDG
#: configuration directory; `kubeconfig` is the path.
KUBECONFIG = Path('kube', 'kluster')

#: That path as a reader is told it, for a listing and for a help text.
KUBECONFIG_NAME = f'$XDG_CONFIG_HOME/{KUBECONFIG.as_posix()}'

#: The workstation's talosconfig for the cluster, relative to the home
#: directory; `talosconfig` is the path.
TALOSCONFIG = Path('.talos', 'kluster')

#: That path as a reader is told it, for a listing and for a help text.
TALOSCONFIG_NAME = f'~/{TALOSCONFIG.as_posix()}'


class WorkstationError(Refused):
    """The checkout this code is running from cannot be located."""


def repo_root(module: Path = Path(__file__)) -> Path:
    """The checkout `module` sits in; by default, the one this package is running from.

    `mise.toml` is the marker because it is the file whose directory mise
    itself calls `config_root`: the templates in it and the code here resolve
    the same directory or the code refuses to guess. The nearest one wins, so a
    checkout nested inside another — a workspace under the primary's
    `.claude/workspaces/` — is its own root, not the one around it.
    """
    for candidate in module.resolve().parents:
        if (candidate / 'mise.toml').is_file():
            return candidate
    raise WorkstationError(f'no mise.toml above {module}: the workstation slots are relative to a checkout')


def slots(checkout: Path) -> Path:
    """`checkout`'s `.credentials/`. Not created by looking at it.

    Reached as an attribute of this module, never bound by name elsewhere:
    the test harness replaces this attribute for the life of its process,
    and a copy bound by `from`-import is one the replacement never reaches.
    """
    return checkout / _DIRECTORY


def directory() -> Path:
    """`.credentials/` in the checkout this package runs from. Not created by looking at it."""
    return slots(repo_root())


def kubeconfig() -> Path:
    """The workstation's kubeconfig for the cluster: `$XDG_CONFIG_HOME/kube/kluster`.

    `~/.config` stands in for the variable where it is unset, empty or not an
    absolute path, which is the XDG Base Directory rule. Read at each call, so
    the path follows the environment of the process that asks.

    Reached as an attribute of this module, never bound by name elsewhere,
    for the reason `slots` is: the test harness replaces this attribute for
    the life of its process (framework/testing.md §1.1).
    """
    configured = os.environ.get('XDG_CONFIG_HOME', '')
    base = Path(configured) if os.path.isabs(configured) else Path.home() / '.config'
    return base / KUBECONFIG


def talosconfig() -> Path:
    """The workstation's talosconfig for the cluster: `~/.talos/kluster`.

    Under the home directory whatever the XDG variables say, as the directory
    `talosctl` keeps its own configuration in is. Read at each call, and
    reached as an attribute of this module, for the reasons `kubeconfig` is.
    """
    return Path.home() / TALOSCONFIG


def secret_dir(path: Path) -> Path:
    """`path`, created `0700` where missing, and narrowed to its owner where it lies in `.credentials/`.

    A missing level is created `0700`, each one separately because
    `mkdir(parents=True)` applies the mode to the last one only, and a `0755`
    directory above a `0600` file still tells anyone with a shell that the file
    is there.

    A level that already exists is narrowed to its owner's bits when it is
    `.credentials/` or lies under it: that tree is this system's, and a copy of
    it brought over from another machine arrives with whatever mode the copy
    gave it. A level outside that tree — the directory a kit on removable media
    sits in, say — is the operator's and is left as it is. "Under" is decided
    on resolved paths, because `chmod` follows a symlink: a link inside the
    tree that points out of it, or a `..` that climbs out, names a directory
    the tree does not own.
    """
    if not path.is_dir():
        if path.parent != path and not path.parent.is_dir():
            _ = secret_dir(path.parent)
        path.mkdir(mode=0o700)
    try:
        own = directory().resolve()
    except WorkstationError:
        # Outside a checkout there is no `.credentials/` to hold to its mode.
        return path
    here = path.resolve()
    for level in (here, *here.parents):
        if not level.is_relative_to(own):
            break
        mode = stat.S_IMODE(level.stat().st_mode)
        if mode & 0o077:
            level.chmod(mode & 0o700)
            log.info('narrowed %s to %o', level, mode & 0o700)
    return path


def write(path: Path, value: str) -> Path:
    """Put a secret in a slot: `0600` from creation, newline-terminated, directory `0700`.

    The value goes into a sibling that `mkstemp` creates `0600`, which is then
    renamed over `path`. Creating the file with its mode is what leaves no
    moment at which the secret sits in a file the umask made wider, and the
    rename is what replaces an existing file — whatever mode it had — rather
    than writing into it; a symlink in the slot is replaced, not followed. The
    sibling is flushed to disk before the rename, so a run stopped part-way,
    or a machine that loses power, leaves the previous file or the whole new
    one, never half a secret.

    The trailing newline is what makes the file readable by everything that
    reads it — `read_file(...) | trim` in a mise template, `$(cat ...)` in a
    shell — and what keeps a hand-inspected file from looking truncated.
    """
    return write_bytes(path, (value if value.endswith('\n') else value + '\n').encode())


def write_bytes(path: Path, value: bytes) -> Path:
    """Put a secret that is not text in a slot, exactly as given: `write`'s staging and modes, and nothing appended.

    For a file whose bytes are the artifact — an image a provider uploads —
    where a newline would be content the reader never asked for.
    """
    _ = secret_dir(path.parent)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.new')
    staged = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as sink:
            _ = sink.write(value)
            sink.flush()
            os.fsync(sink.fileno())
        _ = staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    log.info('wrote %s', path)
    return path
