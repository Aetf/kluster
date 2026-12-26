"""One container of a declared pod, created with podman as the kubelet would run it.

What the pod's declaration says of the container is read off the declaration
and never restated: the user and the groups, whether the root is read-only,
the capabilities, the escalation, the environment, the mounts, and the
command and arguments. A field the declaration drops is dropped here too,
except the user and its group: a pod that leaves out either is refused.

What the kubelet does and podman does not by default is done here. A
read-only root is read-only in `/tmp`, `/run` and `/var/tmp` as well, where
podman mounts a writable scratch filesystem unless told otherwise
(podman-create(1), `--read-only-tmpfs`), and `/dev/shm` stays writable beside
it, with containerd's size and options. No entry for the user is added to the
image's password file, and none of podman's own proxy variables to the
environment (`--http-proxy`).

The run leaves these out:

- the groups the image's `/etc/group` gives the user, which the kubelet's
  default adds to the pod's own
  (https://kubernetes.io/docs/tasks/configure-pod-container/security-context/,
  "Implicit group memberships");
- a volume under the files laid in at a mount: they are laid on the image's
  root, so what the image holds beside them shows, and that mount is as
  writable as the root is;
- the resource limits, the seccomp profile, `supplementalGroups`,
  `workingDir` and `envFrom`, and the kubelet's expansion of `$(NAME)` in the
  command and arguments.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import tarfile
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import process_sessions
from pinned_image import COMMAND_TIMEOUT, CONTAINER_TIMEOUT
from rendered_pods import SecretKey, environment, mounts


@dataclass(frozen=True)
class Placed:
    """A file laid into a container before it starts: its text, its mode, and its group, owned by root."""

    text: str
    mode: int = 0o644
    group: int = 0


def podman(*argv: str, timeout: float = COMMAND_TIMEOUT) -> str:
    """What `podman` prints when run with `argv`; a command that fails fails the case."""
    return process_sessions.run(['podman', *argv], timeout=timeout, check=True).stdout.decode()


def lay_in(name: str, files: Mapping[str, str | Placed]) -> None:
    """Lays each of `files`, by its path, into the created container `name`: one given as its text alone is every user's to read.

    They go through a stream `podman cp` reads, because the podman a case
    reaches may run where the case's files are not.
    """
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as tar:
        for path, file in files.items():
            placed = Placed(file) if isinstance(file, str) else file
            content = placed.text.encode()
            member = tarfile.TarInfo(path.lstrip('/'))
            member.size, member.mode, member.gid = len(content), placed.mode, placed.group
            tar.addfile(member, io.BytesIO(content))
    _ = process_sessions.run(
        ['podman', 'cp', '--archive=false', '-', f'{name}:/'],
        input=stream.getvalue(),
        timeout=COMMAND_TIMEOUT,
        check=True,
    )


#: The options of a container with a loopback of its own and no other network.
ALONE = ('--network=none',)


def joining(name: str) -> list[str]:
    """The options that put a new container in the network namespace of the container `name`, which is running.

    The namespace is joined by its path, so the new container is no dependent
    of `name`'s, and podman removes the two in either order
    (framework/testing.md §1.2). podman knows the path while `name` runs, and
    a container that is not running fails the case here.

    `--dns=none` keeps podman from writing the new container a resolver file
    out of the host's, over the one its image or the case lays in. A namespace
    with no network reaches none of the name servers in that file. One with
    pasta's network reaches them, and with the option a container there
    resolves no name either, which no case needs.

    podman still writes the new container a hosts file, which holds
    `localhost`, unless it is created with `--no-hosts`. That file does not
    hold what `name`'s does: neither container's own name, nor a host added to
    `name`.
    """
    path = podman('container', 'inspect', '--format', '{{.NetworkSettings.SandboxKey}}', name).strip()
    assert path, f'{name} is not running, so it has no network namespace to join'
    return [f'--network=ns:{path}', '--dns=none']


@dataclass(frozen=True)
class Attached:
    """A container that was started, with the command attached to it, which ends when the container does."""

    name: str
    command: process_sessions.Command
    output: Path
    """Where the command writes what the container says, which outlives the container's `--rm`."""

    @property
    def ended(self) -> int | None:
        """The status the container ended with, or `None` while it runs."""
        try:
            return self.command.wait(timeout=0)
        except subprocess.TimeoutExpired:
            return None

    def __str__(self) -> str:
        """The container's state and what it has said, for a failure to show."""
        ended = self.ended
        state = 'running' if ended is None else f'ended with status {ended}'
        return f'{self.name}: {state}\n{self.output.read_text(errors="replace")}'


@contextmanager
def attached(name: str, scratch: Path) -> Generator[Attached]:
    """The created container `name`, started for as long as the block lasts, with its output in a file of its own under `scratch`.

    Whatever leaves the block by an exception carries the container's state
    and its output as a note. The container's removal is the caller's.
    """
    output = scratch / name
    with (
        output.open('wb') as written,
        process_sessions.started(
            ['podman', 'start', '--attach', name], stdout=written, stderr=process_sessions.STDOUT
        ) as command,
    ):
        container = Attached(name, command, output)
        try:
            yield container
        except BaseException as error:
            error.add_note(str(container))
            raise


def _expanded(container: Mapping[str, Any], secrets: Mapping[SecretKey, str]) -> dict[str, str]:
    """The container's environment as the kubelet builds it: each Secret key's value, and `$(NAME)` from the variables above."""
    built: dict[str, str] = {}
    for name, given in environment(container).items():
        built[name] = (
            secrets[given]
            if isinstance(given, SecretKey)
            else re.sub(r'\$\((\w+)\)', lambda found: built.get(found[1], found[0]), given)
        )
    return built


#: The kinds a run may write to: an empty directory, and a claim, which the
#: scratch filesystem stands in for. Any other is read-only here whatever its
#: mount says, as a ConfigMap or a Secret is "always mounted as `readOnly`"
#: (https://kubernetes.io/docs/reference/storage/volume-types/).
_WRITABLE_KINDS = {'emptyDir', 'persistentVolumeClaim'}


def _mounted(
    pod: Mapping[str, Any],
    container: Mapping[str, Any],
    files: Mapping[str, str | Placed],
    volumes: Mapping[str, Path],
    volumes_from: str | None,
) -> list[str]:
    """What stands at each mount no file is laid at: the one of `volumes` given for it, the one `volumes_from` holds there, or a scratch filesystem, every user's to write.

    Each is read-only where the pod mounts it so. The scratch filesystem is
    what the kubelet makes an empty directory, and a stand-in for a claim,
    whose root the pod's user writes as the pod's `fsGroup` (cluster/storage.md
    §2).
    """
    held = mounts(pod, container)
    shared: set[str] = (
        {it['Destination'] for it in json.loads(podman('inspect', '--format={{json .Mounts}}', volumes_from))}
        if volumes_from is not None
        else set()
    )
    if unmounted := (volumes.keys() | shared) - held.keys():
        raise AssertionError(f'the container mounts nothing at {sorted(unmounted)}; it mounts at {sorted(held)}')
    options = [f'--volumes-from={volumes_from}'] if volumes_from is not None else []
    for path, mount in held.items():
        read_only = mount.read_only or not mount.volume.keys() & _WRITABLE_KINDS
        if path in shared:
            if read_only:
                raise AssertionError(
                    f'the container mounts {path} read-only, and `volumes_from` hands it over writable'
                )
        elif path in volumes:
            options.append(f'--volume={volumes[path].absolute()}:{path}:{"ro" if read_only else "rw"}')
        elif not any(PurePosixPath(file).is_relative_to(path) for file in files):
            options.append(f'--tmpfs={path}:mode=1777,notmpcopyup' + (',ro' if read_only else ''))
    return options


def create(
    reference: str,
    pod: Mapping[str, Any],
    container: Mapping[str, Any],
    *,
    name: str,
    label: str,
    network: Sequence[str] = ALONE,
    files: Mapping[str, str | Placed] | None = None,
    volumes: Mapping[str, Path] | None = None,
    volumes_from: str | None = None,
    secrets: Mapping[SecretKey, str] | None = None,
    command: Sequence[str] | None = None,
) -> None:
    """Creates the container `name`, from the image `reference`, as `pod` runs its `container`, with `files` laid in and not started.

    `network` is the options of its network: `ALONE`, or `joining` another
    container's. `files` are what the pod's volumes hold at their mounts, and
    any other file the case needs there. `volumes` are files and directories
    of the host that stand at mounts, each by the mount's path.
    `volumes_from` is another container, each of whose volumes stands in this
    one where it does in that one, and goes with the last container that
    mounts it. Any other mount is an empty directory.

    `secrets` holds the value of each Secret key the container's environment
    reads. `command` runs in place of the declared command and arguments.
    """
    files = files or {}
    context = {**pod['spec']['securityContext'], **container['securityContext']}
    entrypoint = container.get('command') if command is None else command
    arguments: list[str] = container.get('args', []) if command is None else []
    options = [
        '--rm',
        f'--timeout={CONTAINER_TIMEOUT}',
        f'--label={label}',
        process_sessions.LOG_TO_FILE,
        f'--name={name}',
        *network,
        '--passwd=false',
        '--http-proxy=false',
        f'--user={int(context["runAsUser"])}:{int(context["runAsGroup"])}',
        *([f'--group-add={int(context["fsGroup"])}'] if 'fsGroup' in context else []),
        *(
            [
                '--read-only',
                '--read-only-tmpfs=false',
                '--mount=type=tmpfs,destination=/dev/shm,tmpfs-mode=1777,tmpfs-size=64m,noexec',
            ]
            if context.get('readOnlyRootFilesystem')
            else []
        ),
        *(f'--cap-drop={it.lower()}' for it in context.get('capabilities', {}).get('drop', [])),
        *(['--security-opt=no-new-privileges'] if context.get('allowPrivilegeEscalation') is False else []),
        *_mounted(pod, container, files, volumes or {}, volumes_from),
        *(f'--env={key}={value}' for key, value in _expanded(container, secrets or {}).items()),
        *([f'--entrypoint={json.dumps(list(entrypoint))}'] if entrypoint is not None else []),
    ]
    _ = podman('create', *options, reference, *arguments)
    if files:
        lay_in(name, files)
