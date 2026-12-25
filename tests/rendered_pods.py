"""What a recorded run declared, read back as the cluster would hold it: one object, a Deployment's pod, and what a container of it is given.

A pod is its template throughout, the object with a `metadata` and a `spec`,
and a container is one of that template's, as declared. `in_namespace` answers
with every object of a type in one namespace. Each other reader answers about
exactly one object, and refuses a run or a pod that holds none or several of
what it is asked for, or one variable, flag, mount or volume twice, naming
what is there.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from mock_monitor import AUTONAME_SUFFIX, Declaration, Recorder

DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
CONFIG_MAP = 'kubernetes:core/v1:ConfigMap'


def _the_one[ItemT](what: str, found: list[ItemT], held: list[str]) -> ItemT:
    if len(found) != 1:
        raise AssertionError(f'{len(found)} of {what}, where one is read; there are {held}')
    return found[0]


def _keyed[ItemT](what: str, held: list[tuple[str, ItemT]]) -> dict[str, ItemT]:
    keyed = dict(held)
    if len(keyed) != len(held):
        raise AssertionError(f'one of {what} is given twice; there are {[key for key, _ in held]}')
    return keyed


def _name(declaration: Declaration) -> str:
    return declaration.inputs['metadata'].get('name', f'{declaration.name}-{AUTONAME_SUFFIX}')


def _declared(monitor: Recorder, typ: str, namespace: str | None) -> list[Declaration]:
    declared = monitor.of_type(typ)
    if namespace is None:
        return declared
    if stray := [_name(it) for it in declared if 'namespace' not in it.inputs['metadata']]:
        raise AssertionError(f'{typ} {stray} name no namespace, where those in {namespace!r} are read')
    return [it for it in declared if it.inputs['metadata']['namespace'] == namespace]


def in_namespace(monitor: Recorder, typ: str, namespace: str) -> list[dict[str, Any]]:
    """The inputs of every object of `typ` the run declared in `namespace`; a run where one of `typ` names no namespace is refused."""
    return [it.inputs for it in _declared(monitor, typ, namespace)]


def the_one(monitor: Recorder, typ: str, name: str | None = None, *, namespace: str | None = None) -> dict[str, Any]:
    """The inputs of the one object of `typ` the run declared, or of the one named `name` in Kubernetes, in `namespace` where one is given.

    An object declared with no name goes by the one `Autonaming` gives it, so
    a reference another object holds finds it.
    """
    declared = _declared(monitor, typ, namespace)
    found = [it.inputs for it in declared if name in (None, _name(it))]
    what = ' '.join([typ, *([repr(name)] if name else []), *([f'in {namespace!r}'] if namespace else [])])
    return _the_one(what, found, [_name(it) for it in declared])


def pod_of(monitor: Recorder, name: str | None = None, *, namespace: str | None = None) -> dict[str, Any]:
    """The pod template of the run's one Deployment, or of the one `name` and `namespace` say."""
    return the_one(monitor, DEPLOYMENT, name, namespace=namespace)['spec']['template']


def container_of(pod: Mapping[str, Any], name: str | None = None) -> dict[str, Any]:
    """The pod's container named `name`, or its one container; an init container is neither."""
    held: list[dict[str, Any]] = pod['spec']['containers']
    found = [it for it in held if name in (None, it['name'])]
    return _the_one(
        "the pod's containers" if name is None else f'container {name!r}', found, [it['name'] for it in held]
    )


@dataclass(frozen=True)
class SecretKey:
    """A pod's reference to the key of a Secret, whole: one that states a further field, such as `optional`, is refused."""

    name: str
    key: str


def environment(container: Mapping[str, Any]) -> dict[str, Any]:
    """Each variable the container is given, in order: its value as declared, or the `SecretKey` it is read from."""
    return _keyed(
        'the variables',
        [
            (it['name'], SecretKey(**it['valueFrom']['secretKeyRef']) if 'valueFrom' in it else it['value'])
            for it in container.get('env', [])
        ],
    )


def flags(container: Mapping[str, Any]) -> dict[str, str]:
    """The container's arguments, each a `--name=value`, by name, one that carries no value under an empty string.

    An argument that opens with no `--` is refused: what a program does with
    one, and with the flags after it, is that program's own.
    """
    held: list[str] = container['args']
    if other := [it for it in held if not it.startswith('--')]:
        raise AssertionError(f'{other} open with no `--`, where only flags are read; there are {held}')
    named = [it.removeprefix('--').partition('=') for it in held]
    return _keyed('the flags', [(name, value) for name, _, value in named])


@dataclass(frozen=True)
class Mount:
    """What a container mounts at a path: the pod's volume, as declared, or the file `sub_path` of it."""

    volume: Mapping[str, Any]
    sub_path: str | None
    read_only: bool


def mounts(pod: Mapping[str, Any], container: Mapping[str, Any]) -> dict[str, Mount]:
    """Everything the container mounts, by the path it is mounted at."""
    volumes = _keyed("the pod's volumes", [(it['name'], it) for it in pod['spec'].get('volumes', [])])
    return _keyed(
        'the mounts',
        [
            (it['mountPath'], Mount(volumes[it['name']], it.get('subPath'), it.get('readOnly', False)))
            for it in container.get('volumeMounts', [])
        ],
    )


def mount_path(container: Mapping[str, Any], volume: str) -> str:
    """The path the container mounts the pod's volume named `volume` at."""
    held = container.get('volumeMounts', [])
    return _the_one(
        f'mounts of {volume!r}', [it['mountPath'] for it in held if it['name'] == volume], [it['name'] for it in held]
    )


def config_files(
    monitor: Recorder, pod: Mapping[str, Any], container: Mapping[str, Any], *, namespace: str | None = None
) -> dict[str, str]:
    """Every file the container finds where it mounts a ConfigMap, by its path there, with its text.

    A pod finds the ConfigMaps of its own namespace alone: `namespace` is the
    pod's, and one declared in another is refused.
    """
    files: dict[str, str] = {}
    for path, mount in mounts(pod, container).items():
        if 'configMap' not in mount.volume:
            continue
        source = mount.volume['configMap']
        data: dict[str, str] = the_one(monitor, CONFIG_MAP, source['name'], namespace=namespace)['data']
        laid = {it['path']: data[it['key']] for it in source['items']} if 'items' in source else data
        if mount.sub_path is None:
            files |= {f'{path}/{file}': text for file, text in laid.items()}
        else:
            files[path] = laid[mount.sub_path]
    return files
