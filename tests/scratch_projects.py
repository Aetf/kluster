"""A scratch Pulumi project that the pinned CLI runs over a backend and a home of the case's own.

Engine tests (framework/testing.md §8) run a program of stand-ins against the
`pulumi` that `mise.toml` pins. What every one of them needs around its
program is the same, and lives here: a Python project under the `uv`
toolchain, in a virtual environment of the case's own whose `.pth` file
reaches the test run's packages, so the locked SDK is the one that runs and
nothing is fetched; a `file://` backend and a `PULUMI_HOME` under the case's
temporary directory; and an environment that starts from the few variables
of the test run's own a command needs (`scrubbed`), so nothing steers it at
another backend (§5.1) or changes what it prints.

**The CLI's own directories are the case's** (`cli_directories`): its
`PULUMI_HOME`, and the `TMPDIR` every process under it makes its temporary
files in -- a plugin's tarball, a provider's kubeconfig, `uv`'s locks -- so
pytest's clean-up of the case's directory takes them, a run killed
mid-download included. Every suite that runs the pinned CLI takes both from
there.

**A run that stands for one of CI's carries `mise.toml`'s switches**, the
`PULUMI_` variables its `[env]` sets to a literal, which every
`mise x -- pulumi` is given. The case reads them where the program does,
`kluster.lib.stack_environment.state_switches`.

**A stand-in the engine imports is a provider plugin of the case's own**
(`providers`), a Python program in a directory under the case's, run on the
project's environment and served from the project's `plugins.providers`
path, so the engine fetches nothing for it (§8).

**A state several cases start from is made once and copied** (`copied`): one
run of the CLI makes it, for a module's fixture, and each case runs over a
copy that is its own.
"""

from __future__ import annotations

import os
import shutil
import site
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import process_sessions

from kluster.scripts.credentials import pulumi_config

#: The project around a program. A `uv` environment has no `pip`, which the
#: language host asks for unless it runs under `uv` (the `toolchain` option, or
#: a `uv.lock` above the project), and then it asks for the lock beside the
#: project (rfc-006 slice 0, X7).
PROJECT = """\
name: {name}
runtime:
  name: python
  options:
    toolchain: uv
    virtualenv: {venv}
"""
#: The project's `plugins.providers`, followed by one `PROVIDER` entry per
#: provider plugin the case serves.
PLUGINS = """\
plugins:
  providers:
"""
PROVIDER = """\
    - name: {name}
      path: {path}
"""
#: A provider plugin's own project file: the program in its directory, run by
#: the Python language host on the environment the project runs on. The host
#: runs a plugin and installs nothing for it, so it asks for neither `pip` nor
#: a lock.
PLUGIN = """\
runtime:
  name: python
  options:
    virtualenv: {venv}
"""
PYPROJECT = """\
[project]
name = "probe"
version = "0"
requires-python = ">={major}.{minor}"
dependencies = []

[tool.uv]
package = false
"""

PASSPHRASE = 'a-passphrase-for-a-scratch-stack-that-holds-nothing'

#: How long building the project's environment, or locking it, may take
#: before the case fails naming the `uv` command: a stop-loss, below the case
#: bound of every module that builds one.
SETUP_TIMEOUT = 120


@dataclass(frozen=True)
class ScratchProject:
    """A project directory holding a program, and the environment every command against it runs with."""

    directory: Path
    env: dict[str, str]


#: The names the CLI, its plugins and `uv` give the temporary files a run can
#: leave behind in `TMPDIR`: a plugin's tarball, an unpacked package, a
#: provider's kubeconfig, a project environment's lock.
LEFT_BEHIND = ('pulumi-', 'kubeconfig', 'uv-')


def cli_directories(root: Path, *, home: Path | None = None) -> dict[str, str]:
    """The `PULUMI_HOME` and `TMPDIR` of a run of the pinned CLI, both under `root` unless `home` names the home.

    `TMPDIR` is what Go's temporary files and `uv`'s locks follow, in `pulumi`
    and in every plugin and language host it starts, so whatever a run leaves
    behind lands under `root`. It is created here: a temporary file in a
    directory that does not exist fails.
    """
    temporary = root / 'tmp'
    temporary.mkdir(parents=True, exist_ok=True)
    return {'PULUMI_HOME': str(home or root / 'pulumi-home'), 'TMPDIR': str(temporary)}


#: The test run's own variables that a run of the pinned CLI is given: where
#: its programs and its home are, how a plugin is fetched from where the test
#: run sits, and whether Python writes bytecode, which a round of mutations
#: turns off (framework/testing.md §6).
INHERITED = frozenset(
    {
        'PATH',
        'HOME',
        *('HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy'),
        *('SSL_CERT_FILE', 'SSL_CERT_DIR'),
        'PYTHONDONTWRITEBYTECODE',
    }
)


def scrubbed(environ: Mapping[str, str]) -> dict[str, str]:
    """What a run of the pinned CLI is given of the test run's environment: `INHERITED`, and nothing else.

    What could steer it otherwise is more than a list can hold. `PULUMI_` and
    `PG` variables name another backend. At a terminal, `NO_COLOR` and `TERM`
    decide whether `pulumi` colors its output, and `TERM` and the variables
    of every CI system it knows whether it draws its interactive display
    (pulumi 3.281.0, `cmdutil` and `ciutil` under `sdk/go/common/util`).
    `FORCE_COLOR` has `uv` color what it prints, which the Python language
    host then fails to parse.
    """
    return {name: value for name, value in environ.items() if name in INHERITED}


def write_project(directory: Path, program: str, *, name: str, venv: Path) -> None:
    """`program` as the `__main__.py` of a project named `name` in `directory`, on an environment made at `venv`.

    For a case whose directory, backend and environment are its own; the
    runs against the project then need `UV_OFFLINE` set, which
    `scratch_project`'s environment carries.
    """
    _ = process_sessions.run(
        ['uv', 'venv', '-q', '--python', sys.executable, str(venv)], timeout=SETUP_TIMEOUT, check=True
    )
    (site_packages,) = venv.glob('lib/python*/site-packages')
    _ = (site_packages / 'test_run.pth').write_text('\n'.join(site.getsitepackages()) + '\n')
    _ = (directory / '__main__.py').write_text(program)
    _ = (directory / 'Pulumi.yaml').write_text(PROJECT.format(name=name, venv=venv))
    _ = (directory / 'pyproject.toml').write_text(
        PYPROJECT.format(major=sys.version_info.major, minor=sys.version_info.minor)
    )
    _ = process_sessions.run(['uv', 'lock', '-q', '--offline'], cwd=directory, timeout=SETUP_TIMEOUT, check=True)


def made(stack: pulumi_config.Stack) -> pulumi_config.Stack:
    """`stack`, made in its backend by the `stack init` an operator runs before anything fills it.

    Started as every run against the stack is, under the environment and the
    passphrase that open it.
    """
    _ = stack._pulumi('stack', 'init', '--no-select', '--stack', stack.name)  # pyright: ignore[reportPrivateUsage]
    return stack


#: The variables a GitHub Actions runner sets by which a command annotates the
#: job and reads the push that started it. A scratch project is no job's, and
#: the push would have it ask the forge (framework/testing.md §7).
RUN_ON_ACTIONS = frozenset({'GITHUB_ACTIONS', 'GITHUB_EVENT_PATH'})


def scratch_project(
    root: Path, program: str, *, name: str = 'probe', providers: Mapping[str, str] | None = None
) -> ScratchProject:
    """`program` as the `__main__.py` of a project under `root`, with its backend and home under `root` too.

    `name` is the project's, which every URN the program registers carries.
    `providers` maps a provider plugin's name to the program that serves it:
    each is written to a directory of its own under `root` and named in the
    project's `plugins.providers`, so a resource of that package is served by
    it rather than by a plugin the engine would install.
    """
    project = root / 'project'
    project.mkdir()
    venv = root / 'venv'
    write_project(project, program, name=name, venv=venv)
    if providers:
        declared = PLUGINS
        for plugin, served in providers.items():
            directory = root / 'plugins' / plugin
            directory.mkdir(parents=True)
            _ = (directory / '__main__.py').write_text(served)
            _ = (directory / 'PulumiPlugin.yaml').write_text(PLUGIN.format(venv=venv))
            declared += PROVIDER.format(name=plugin, path=directory)
        with (project / 'Pulumi.yaml').open('a') as written:
            _ = written.write(declared)
    (root / 'state').mkdir()
    env = (
        {variable: value for variable, value in scrubbed(os.environ).items() if variable not in RUN_ON_ACTIONS}
        | cli_directories(root)
        | {
            'PULUMI_BACKEND_URL': f'file://{root / "state"}',
            'PULUMI_CONFIG_PASSPHRASE': PASSPHRASE,
            'PULUMI_SKIP_UPDATE_CHECK': 'true',
            'UV_OFFLINE': '1',
        }
    )
    return ScratchProject(directory=project, env=env)


def copied(original: ScratchProject, root: Path) -> ScratchProject:
    """`original` as it stands, its stacks' configuration and state with it, as a project of its own under `root`.

    What a run writes is the copy's: the project's directory, the backend,
    the home and the temporary files. What a run only reads is `original`'s
    still, by the paths its project file names: the virtual environment and
    the provider plugins. So `original` outlives every copy, as a module's
    fixture outlives its cases, and nothing runs in it once it is copied.
    Which stack is selected is the home's, so a command over a copy names its
    stack, by `--stack` or in `PULUMI_STACK`. A state records what its
    resources were given, so a program whose resource takes a path gives one
    relative to the project, and one whose resource takes an address dials a
    server that serves the original and its copies alike.

    **A file of the copy is another file.** Its contents, its mode and its
    modification time are the original's, and its inode and its change time
    are its own. A state that records either, as `FactoryImage`'s does of the
    file it wrote, names no file of the copy, and a provider that acts only on
    the file it recorded takes none of the copy's for its own.
    """
    project, state = root / 'project', root / 'state'
    _ = shutil.copytree(original.directory, project)
    _ = shutil.copytree(original.directory.parent / 'state', state)
    return ScratchProject(
        directory=project, env=original.env | cli_directories(root) | {'PULUMI_BACKEND_URL': state.as_uri()}
    )
