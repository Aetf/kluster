"""`bin/prepare-container`: prerequisite checks, pinned download, shell activation, jj identity, and renovate pin."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path

import pinned_tools
import process_sessions
import pytest
from renovate_config import Pin, looked_up, merged, pins_off, renovate_config
from workflow_files import mise_action_versions

ROOT = Path(__file__).parent.parent

SCRIPT = 'bin/prepare-container'

#: The programs the script runs from the machine it is on, but curl, which the
#: case brings. mise is not among them, so the script installs it, and into the
#: case's own home, since `/usr/local/bin` is not on the path either.
FOUND = ('dirname', 'git', 'gzip', 'mkdir', 'mktemp', 'mv', 'rm', 'sha256sum', 'sort', 'tar', 'uname')

#: System CA bundle paths that satisfy step 1 on Debian/Ubuntu, Alpine/Arch, and Fedora/RHEL images.
CA_BUNDLES = (
    'etc/ssl/certs/ca-certificates.crt',
    'etc/ssl/cert.pem',
    'etc/pki/tls/certs/ca-bundle.crt',
)

#: A stop-loss for a script that ends in milliseconds.
TIMEOUT = 30


def _pin() -> Pin:
    """The one pin renovate's custom managers read off the script."""
    (pin,) = pins_off(renovate_config(), SCRIPT)
    return pin


def _populate_sysroot(
    sysroot: Path,
    *,
    glibc: bool = True,
    tzdata: bool = True,
    ca_bundle: str | None = 'etc/ssl/certs/ca-certificates.crt',
) -> None:
    """Writes the host-filesystem probes `bin/prepare-container` checks under `sysroot`."""
    files = [
        *(('lib64/ld-linux-x86-64.so.2',) if glibc else ()),
        *(('usr/share/zoneinfo/UTC',) if tzdata else ()),
        *((ca_bundle,) if ca_bundle is not None else ()),
    ]
    for relative in files:
        target = sysroot / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()


def _with_sysroot(script: str, sysroot: Path) -> str:
    """Redirects `[ -e /... ]` probes in `script` into `sysroot`, leaving error messages untouched."""
    return re.sub(r'(?<=\[ -[efr] )/', lambda _: f'{sysroot}/', script)


def _activation_snippet(stdout: str) -> str:
    """The shell commands printed between the closing header and the `dispatch status` paragraph."""
    start = 'The container is ready. Every shell of the session begins with\n'
    end = '\nand the session itself,'
    assert start in stdout, stdout
    after = stdout.split(start, 1)[1]
    assert end in after, stdout
    return after.split(end, 1)[0].strip()


@dataclass(frozen=True)
class Download:
    """A machine that has no mise, and what its curl serves: an archive whose `mise` leaves a mark and then fails."""

    root: Path

    @property
    def archive(self) -> Path:
        return self.root / 'served.tar.gz'

    @property
    def path_dir(self) -> Path:
        return self.root / 'path'

    @property
    def asked_path(self) -> Path:
        return self.root / 'asked'

    def serve(self) -> None:
        program = self.root / 'served' / 'mise' / 'bin' / 'mise'
        program.parent.mkdir(parents=True)
        _ = program.write_text(f'#!/bin/sh\n: > {self.root}/ran\nexit 1\n')
        program.chmod(0o755)
        with tarfile.open(self.archive, 'w:gz') as packed:
            packed.add(program.parent.parent, 'mise')

        path = self.path_dir
        path.mkdir()
        for name in (*FOUND, 'cp'):
            host = shutil.which(name)
            assert host is not None, f'this machine has no {name}'
            (path / name).symlink_to(host)
        curl = path / 'curl'
        _ = curl.write_text(f"""\
#!/bin/sh
while [ "$1" != --output ]; do shift; done
cp {self.archive} "$2"
echo "$3" > {self.asked_path}
""")
        curl.chmod(0o755)

    def run_script(self, script: str) -> subprocess.CompletedProcess[str]:
        """Runs `script` as a clone's under the pinned dash and returns the completed process."""
        clone = self.root / 'clone' / 'bin'
        clone.mkdir(parents=True, exist_ok=True)
        program = clone / 'prepare-container'
        _ = program.write_text(script)
        return process_sessions.run(
            [pinned_tools.located('dash'), os.fspath(program)],
            timeout=TIMEOUT,
            env={'PATH': os.fspath(self.path_dir), 'HOME': os.fspath(self.root)},
            text=True,
        )

    def run(self, script: str) -> str:
        """Runs `script` as a clone's, which ends at the `mise` above at the latest, and gives the URL it asked for."""
        done = self.run_script(script)
        assert done.returncode != 0
        assert self.asked_path.exists(), done.stderr
        return self.asked_path.read_text().strip()

    @property
    def ran(self) -> bool:
        """Whether anything ran the `mise` of the archive."""
        return (self.root / 'ran').exists()


@dataclass(frozen=True)
class Container:
    """A shallow local clone with isolated HOME, real `mise activate`, and real pinned `jj`."""

    root: Path

    @property
    def clone(self) -> Path:
        return self.root / 'clone'

    @property
    def home(self) -> Path:
        return self.root / 'home'

    @property
    def path_dir(self) -> Path:
        return self.root / 'path'

    def _base_env(self) -> dict[str, str]:
        return {
            'PATH': os.fspath(self.path_dir),
            'HOME': os.fspath(self.home),
            'XDG_CONFIG_HOME': os.fspath(self.home / '.config'),
            'XDG_DATA_HOME': os.fspath(self.home / '.local' / 'share'),
            'GIT_CONFIG_NOSYSTEM': '1',
            'GIT_CONFIG_GLOBAL': os.fspath(self.home / '.gitconfig'),
        }

    @classmethod
    def create(cls, root: Path) -> Container:
        """Creates a bare `origin`, shallow single-branch `clone`, isolated `home`, and `mise` stand-in."""
        container = cls(root)
        container.home.mkdir(parents=True)
        (container.home / '.config' / 'jj').mkdir(parents=True)
        container.path_dir.mkdir(parents=True)

        for name in (*FOUND, 'cat', 'head'):
            host = shutil.which(name)
            assert host is not None, f'this machine has no {name}'
            (container.path_dir / name).symlink_to(host)
        curl = container.path_dir / 'curl'
        _ = curl.write_text('#!/bin/sh\necho "unexpected curl $*" >&2\nexit 1\n')
        curl.chmod(0o755)

        real_mise = shutil.which('mise')
        assert real_mise is not None, 'mise is not on PATH'
        real_jj = pinned_tools.located('jj')
        mise_dir = os.path.dirname(real_mise)
        mise_wrapper = container.path_dir / 'mise'
        _ = mise_wrapper.write_text(
            '#!/bin/sh\n'
            'case "${1:-}" in\n'
            '--version)\n'
            '    echo "2099.1.0 linux-x64"\n'
            '    ;;\n'
            'trust | install)\n'
            '    exit 0\n'
            '    ;;\n'
            'activate)\n'
            f'    PATH={shlex.quote(mise_dir)}:"$PATH" exec {shlex.quote(real_mise)} "$@"\n'
            '    ;;\n'
            'x)\n'
            '    case "${2:-}" in\n'
            '    uv)\n'
            '        exit 0\n'
            '        ;;\n'
            '    --)\n'
            '        shift 2\n'
            '        case "${1:-}" in\n'
            '        jj)\n'
            '            shift\n'
            f'            exec {shlex.quote(real_jj)} "$@"\n'
            '            ;;\n'
            '        gh)\n'
            '            echo "no token" >&2\n'
            '            exit 1\n'
            '            ;;\n'
            '        *)\n'
            '            echo "unexpected mise x -- $*" >&2\n'
            '            exit 1\n'
            '            ;;\n'
            '        esac\n'
            '        ;;\n'
            '    *)\n'
            '        echo "unexpected mise $*" >&2\n'
            '        exit 1\n'
            '        ;;\n'
            '    esac\n'
            '    ;;\n'
            '*)\n'
            '    echo "unexpected mise $*" >&2\n'
            '    exit 1\n'
            '    ;;\n'
            'esac\n'
        )
        mise_wrapper.chmod(0o755)

        git = shutil.which('git')
        assert git is not None, 'this machine has no git'
        seed_env = {
            **container._base_env(),
            'GIT_AUTHOR_NAME': 'Seed',
            'GIT_AUTHOR_EMAIL': 'seed@example.com',
            'GIT_COMMITTER_NAME': 'Seed',
            'GIT_COMMITTER_EMAIL': 'seed@example.com',
        }
        origin = root / 'origin.git'
        seed = root / 'seed'
        for argv, cwd in (
            ([git, 'init', '--quiet', '--bare', '--initial-branch=main', os.fspath(origin)], root),
            ([git, 'init', '--quiet', '--initial-branch=main', os.fspath(seed)], root),
        ):
            done = process_sessions.run(argv, cwd=cwd, env=seed_env, timeout=TIMEOUT, text=True)
            assert done.returncode == 0, done.stderr
        _ = (seed / 'README.md').write_text('seed\n')
        for argv in (
            [git, 'add', 'README.md'],
            [git, 'commit', '--quiet', '-m', 'init'],
            [git, 'remote', 'add', 'origin', os.fspath(origin)],
            [git, 'push', '--quiet', 'origin', 'main'],
        ):
            done = process_sessions.run(argv, cwd=seed, env=seed_env, timeout=TIMEOUT, text=True)
            assert done.returncode == 0, done.stderr
        shutil.rmtree(seed)

        done = process_sessions.run(
            [git, 'clone', '--quiet', '--depth=1', '--single-branch', f'file://{origin}', os.fspath(container.clone)],
            cwd=root,
            env=container._base_env(),
            timeout=TIMEOUT,
            text=True,
        )
        assert done.returncode == 0, done.stderr

        program = container.clone / 'bin' / 'prepare-container'
        program.parent.mkdir(parents=True)
        _ = program.write_text((ROOT / SCRIPT).read_text())
        program.chmod(0o755)
        return container

    def set_jj_config(self, *, name: str | None = None, email: str | None = None) -> None:
        lines = ['[user]']
        if name is not None:
            lines.append(f'name = "{name}"')
        if email is not None:
            lines.append(f'email = "{email}"')
        _ = (self.home / '.config' / 'jj' / 'config.toml').write_text('\n'.join(lines) + '\n')

    def set_git_config(self, *, name: str | None = None, email: str | None = None) -> None:
        git = shutil.which('git')
        assert git is not None
        for key, value in (('user.name', name), ('user.email', email)):
            if value is None:
                continue
            done = process_sessions.run(
                [git, 'config', key, value],
                cwd=self.clone,
                env=self._base_env(),
                timeout=TIMEOUT,
                text=True,
            )
            assert done.returncode == 0, done.stderr

    def run(
        self,
        *,
        shell: str = '/bin/sh',
        dispatch_session: str | None = 'test-session',
    ) -> subprocess.CompletedProcess[str]:
        env = {**self._base_env(), 'SHELL': shell}
        if dispatch_session is not None:
            env['DISPATCH_SESSION'] = dispatch_session
        return process_sessions.run(
            [pinned_tools.located('dash'), os.fspath(self.clone / 'bin' / 'prepare-container')],
            cwd=self.clone,
            env=env,
            timeout=TIMEOUT,
            text=True,
        )

    def jj(self, *args: str) -> str:
        done = process_sessions.run(
            [pinned_tools.located('jj'), *args],
            cwd=self.clone,
            env=self._base_env(),
            timeout=TIMEOUT,
            text=True,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()


def test_a_download_with_other_bytes_is_not_run(tmp_path: Path) -> None:
    download = Download(tmp_path)
    download.serve()

    _ = download.run((ROOT / SCRIPT).read_text())

    assert not download.ran


def test_a_bump_of_renovates_moves_the_release_and_its_sum(tmp_path: Path) -> None:
    """The script asks for the release a bump names, and takes the bytes of the sum the bump brings.

    Renovate writes the new tag and digest over the old ones inside the text
    its manager matched, and that is what this does to the script.
    """
    download = Download(tmp_path)
    download.serve()
    pin = _pin()
    assert pin.datasource == 'github-release-attachments'
    assert pin.value is not None
    assert pin.digest is not None

    release = 'v2099.1.0'
    moved = pin.text.replace(pin.value, release).replace(
        pin.digest, hashlib.sha256(download.archive.read_bytes()).hexdigest()
    )
    asked = download.run((ROOT / SCRIPT).read_text().replace(pin.text, moved))

    assert asked == f'https://github.com/{pin.package}/releases/download/{release}/mise-{release}-linux-x64.tar.gz'
    assert download.ran


def test_it_installs_the_mise_ci_installs() -> None:
    """One pull request moves both; where renovate finds no archive to take a sum from, the script would stay behind."""
    versions = mise_action_versions()

    # A census that found no step would hold nothing.
    assert versions
    assert set(versions.values()) == {(_pin().value or '').removeprefix('v')}


def test_its_mise_travels_with_the_others() -> None:
    """The branch of the mise `renovate.json5` constrains renovate to, which moves with the workflows'."""
    config = renovate_config()
    constraint = {
        'matchDepNames': ('mise',),
        'matchPackageNames': ('jdx/mise',),
        'matchManagers': ('renovate-config',),
        'matchFileNames': ('renovate.json5',),
        'matchDatasources': ('github-releases',),
    }

    slug = merged(config, looked_up(_pin(), SCRIPT), 'groupSlug')

    assert slug is not None
    assert slug == merged(config, constraint, 'groupSlug')


@pytest.mark.parametrize('shell', ('/bin/dash', '/usr/sbin/nologin', '/usr/bin/fish'))
def test_shell_activation_snippet_runs_under_posix_sh(tmp_path: Path, shell: str) -> None:
    """The printed activation lines succeed under any `SHELL` and put mise shims on `PATH` under POSIX `sh`."""
    container = Container.create(tmp_path)

    done = container.run(shell=shell)

    assert done.returncode == 0, done.stderr
    snippet = _activation_snippet(done.stdout)
    assert 'fish_add_path' not in snippet
    evaluated = process_sessions.run(
        [pinned_tools.located('dash'), '-eu', '-c', f'{snippet}\nprintf %s "$PATH"'],
        env={'PATH': '/usr/bin:/bin', 'HOME': os.fspath(container.home)},
        timeout=TIMEOUT,
        text=True,
    )
    assert evaluated.returncode == 0, evaluated.stderr
    expected_shims = os.fspath(container.home / '.local' / 'share' / 'mise' / 'shims')
    assert expected_shims in evaluated.stdout.split(':')


def test_a_non_glibc_image_is_refused_before_downloading(tmp_path: Path) -> None:
    """An image lacking the glibc dynamic linker is refused in step 1 before any download runs."""
    download = Download(tmp_path)
    download.serve()
    sysroot = tmp_path / 'sysroot'
    _populate_sysroot(sysroot, glibc=False)

    done = download.run_script(_with_sysroot((ROOT / SCRIPT).read_text(), sysroot))

    assert done.returncode != 0
    assert not download.asked_path.exists()
    assert '/lib64/ld-linux-x86-64.so.2' in done.stderr


def test_an_image_without_a_ca_bundle_is_refused_before_downloading(tmp_path: Path) -> None:
    """An image lacking a system CA bundle is refused in step 1 naming `ca-certificates` before any download runs."""
    download = Download(tmp_path)
    download.serve()
    sysroot = tmp_path / 'sysroot'
    _populate_sysroot(sysroot, ca_bundle=None)

    done = download.run_script(_with_sysroot((ROOT / SCRIPT).read_text(), sysroot))

    assert done.returncode != 0
    assert not download.asked_path.exists()
    assert 'ca-certificates' in done.stderr


@pytest.mark.parametrize('bundle', CA_BUNDLES)
def test_any_system_ca_bundle_passes_step_one(tmp_path: Path, bundle: str) -> None:
    """Each distro's system CA bundle path satisfies step 1 so the script reaches step 2."""
    download = Download(tmp_path)
    download.serve()
    sysroot = tmp_path / 'sysroot'
    _populate_sysroot(sysroot, ca_bundle=bundle)

    done = download.run_script(_with_sysroot((ROOT / SCRIPT).read_text(), sysroot))

    assert done.returncode != 0
    assert download.asked_path.exists(), done.stderr


def test_checksum_verification_works_without_gnu_long_flags(tmp_path: Path) -> None:
    """Archive checksum verification passes under a `sha256sum` that rejects GNU `--*` options."""
    download = Download(tmp_path)
    download.serve()
    real_sha256sum = shutil.which('sha256sum')
    assert real_sha256sum is not None
    strict = download.path_dir / 'sha256sum'
    strict.unlink()
    _ = strict.write_text(
        '#!/bin/sh\n'
        'for arg in "$@"; do\n'
        '    case "$arg" in --*) echo "unsupported option: $arg" >&2; exit 2 ;; esac\n'
        'done\n'
        f'exec {shlex.quote(real_sha256sum)} "$@"\n'
    )
    strict.chmod(0o755)

    pin = _pin()
    assert pin.digest is not None
    script = (ROOT / SCRIPT).read_text().replace(pin.digest, hashlib.sha256(download.archive.read_bytes()).hexdigest())
    _ = download.run(script)

    assert download.ran


def test_mise_version_check_works_without_gnu_long_flags(tmp_path: Path) -> None:
    """The installed-mise check keeps newer mise and replaces older mise under a `sort` rejecting `-C` and `--*`."""
    real_sort = shutil.which('sort')
    assert real_sort is not None
    strict_sort = (
        '#!/bin/sh\n'
        'for arg in "$@"; do\n'
        '    case "$arg" in -C | --*) echo "unsupported option: $arg" >&2; exit 2 ;; esac\n'
        'done\n'
        f'exec {shlex.quote(real_sort)} "$@"\n'
    )

    newer = Download(tmp_path / 'newer')
    newer.serve()
    (newer.path_dir / 'sort').unlink()
    _ = (newer.path_dir / 'sort').write_text(strict_sort)
    (newer.path_dir / 'sort').chmod(0o755)
    kept = newer.root / 'kept'
    _ = (newer.path_dir / 'mise').write_text(
        f'#!/bin/sh\nif [ "$1" = --version ]; then echo "2099.1.0 linux-x64"; exit 0; fi\n: > {kept}\nexit 1\n'
    )
    (newer.path_dir / 'mise').chmod(0o755)
    done_newer = newer.run_script((ROOT / SCRIPT).read_text())
    assert done_newer.returncode != 0
    assert kept.exists(), done_newer.stderr
    assert not newer.asked_path.exists()

    older = Download(tmp_path / 'older')
    older.serve()
    (older.path_dir / 'sort').unlink()
    _ = (older.path_dir / 'sort').write_text(strict_sort)
    (older.path_dir / 'sort').chmod(0o755)
    _ = (older.path_dir / 'mise').write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo "2020.1.0 linux-x64"; exit 0; fi\nexit 1\n'
    )
    (older.path_dir / 'mise').chmod(0o755)
    _ = older.run((ROOT / SCRIPT).read_text())


def test_existing_jj_identity_is_preserved_when_git_has_none(tmp_path: Path) -> None:
    """An existing user jj config is kept on `@` when git has no configured identity."""
    container = Container.create(tmp_path)
    container.set_jj_config(name='Existing User', email='existing@example.com')

    done = container.run()

    assert done.returncode == 0, done.stderr
    author = container.jj('log', '-r', '@', '--no-graph', '-T', 'author.name() ++ " <" ++ author.email() ++ ">"')
    assert author == 'Existing User <existing@example.com>'
    assert 'jj config set --repo user.name' not in done.stdout


@pytest.mark.parametrize(
    ('jj_name', 'jj_email', 'expected_name', 'expected_email'),
    [
        pytest.param(None, 'jj@example.com', 'Git Name', 'jj@example.com', id='missing-name'),
        pytest.param('JJ Name', None, 'JJ Name', 'git@example.com', id='missing-email'),
    ],
)
def test_missing_jj_identity_field_is_copied_from_git(
    tmp_path: Path,
    jj_name: str | None,
    jj_email: str | None,
    expected_name: str,
    expected_email: str,
) -> None:
    """When jj has only half of an identity, git fills the missing field on `@` without overwriting the other."""
    container = Container.create(tmp_path)
    container.set_jj_config(name=jj_name, email=jj_email)
    container.set_git_config(name='Git Name', email='git@example.com')

    done = container.run()

    assert done.returncode == 0, done.stderr
    assert container.jj('config', 'get', 'user.name') == expected_name
    assert container.jj('config', 'get', 'user.email') == expected_email
    author = container.jj('log', '-r', '@', '--no-graph', '-T', 'author.name() ++ " <" ++ author.email() ++ ">"')
    assert author == f'{expected_name} <{expected_email}>'
    assert 'jj config set --repo user.name' not in done.stdout


@pytest.mark.parametrize(
    ('jj_name', 'jj_email'),
    [
        pytest.param(None, 'jj@example.com', id='missing-name'),
        pytest.param('JJ Name', None, id='missing-email'),
    ],
)
def test_closing_summary_warns_when_jj_identity_is_incomplete(
    tmp_path: Path,
    jj_name: str | None,
    jj_email: str | None,
) -> None:
    """When either jj `user.name` or `user.email` remains unset, the closing summary warns that jj cannot push."""
    container = Container.create(tmp_path)
    container.set_jj_config(name=jj_name, email=jj_email)

    done = container.run()

    assert done.returncode == 0, done.stderr
    assert 'jj config set --repo user.name' in done.stdout


def test_replacing_an_older_mise_runs_the_newly_installed_binary(tmp_path: Path) -> None:
    """Installing a newer mise ahead of an older one on `PATH` runs the new binary and resolves `command -v` to it."""
    container = Container.create(tmp_path)
    installed_delegate = tmp_path / 'mise-new-delegate'
    _ = installed_delegate.write_text((container.path_dir / 'mise').read_text())
    installed_delegate.chmod(0o755)

    new_ran = tmp_path / 'new-ran'
    ran_path = tmp_path / 'ran-path'
    staged = tmp_path / 'served' / 'mise' / 'bin' / 'mise'
    staged.parent.mkdir(parents=True)
    _ = staged.write_text(
        '#!/bin/sh\n'
        'if [ "${1:-}" = trust ]; then\n'
        f'    : > {shlex.quote(os.fspath(new_ran))}\n'
        f'    printf "%s\\n" "$0" > {shlex.quote(os.fspath(ran_path))}\n'
        'fi\n'
        f'exec {shlex.quote(os.fspath(installed_delegate))} "$@"\n'
    )
    staged.chmod(0o755)
    archive = tmp_path / 'served.tar.gz'
    with tarfile.open(archive, 'w:gz') as packed:
        packed.add(staged.parent.parent, 'mise')

    curl = container.path_dir / 'curl'
    _ = curl.write_text(
        f'#!/bin/sh\nwhile [ "$1" != --output ]; do shift; done\ncat {shlex.quote(os.fspath(archive))} > "$2"\n'
    )
    curl.chmod(0o755)

    old_ran = tmp_path / 'old-ran'
    old_mise = container.path_dir / 'mise'
    _ = old_mise.write_text(
        '#!/bin/sh\n'
        'if [ "${1:-}" = --version ]; then\n'
        '    echo "2020.1.0 linux-x64"\n'
        '    exit 0\n'
        'fi\n'
        f': > {shlex.quote(os.fspath(old_ran))}\n'
        'exit 1\n'
    )
    old_mise.chmod(0o755)

    pin = _pin()
    assert pin.digest is not None
    program = container.clone / 'bin' / 'prepare-container'
    _ = program.write_text(program.read_text().replace(pin.digest, hashlib.sha256(archive.read_bytes()).hexdigest()))

    done = container.run()

    assert done.returncode == 0, done.stderr
    assert new_ran.exists()
    assert not old_ran.exists()
    expected_bin = container.home / '.local' / 'bin'
    assert ran_path.read_text().strip() == os.fspath(expected_bin / 'mise')
    assert f'export PATH="{expected_bin}:$PATH"' in _activation_snippet(done.stdout)
