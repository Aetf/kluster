"""One property per Python name: a definition's extra spellings of a property, left out of the bundle.

**The defect.** The Kubernetes provider's CRD extension names each property of
a generated class by Pulumi's Python codegen, which turns `hostAliases` into
`host_aliases` (`pyName` in `pkg/codegen/python/python.go`, pulumi v3.274.1).
A schema that holds both `hostAliases` and `host_aliases` therefore gets one
argument twice in its class's `__init__`, and the module holding that class
fails at import with `SyntaxError: duplicate argument 'host_aliases' in
function definition`, taking every kind of its group and version with it.
The VictoriaMetrics operator's definitions hold three such pairs:
`hostAliases` and `host_aliases` on each kind that runs a pod, and
`sourceLabels` and `source_labels`, `targetLabel` and `target_label` in each
relabel config.

**The rule.** Where two or more properties of one schema take one Python
name, the bundle keeps the camelCase one -- the one with no underscore -- and
leaves out each other spelling, and its name with it from the schema's
`required`. A collision without exactly one camelCase member has no spelling
to keep, so it is refused by name. A property whose Python name nothing else
takes is kept, underscore or not. The operator documents each of its
underscore forms as an extra spelling of the camelCase field
(`docs/api.md` and `api/operator/v1beta1/vmextra_types.go` at operator
v0.74.0): `source_labels` and `target_label` are "for compatibility with
original relabel config", and `host_aliases` is the "underscore version" of
`hostAliases`. The components here spell every one camelCase, so leaving the
other spelling out costs nothing a declaration uses.

**The layer** is this module and its one call in `sources.select_crds`, with
the cases of `tests/test_update_crds.py` that name `spellings`. It works on
the bundle rather than on the generator's input alone because every
`pulumi install` reads the bundle, the one the `sdk-regenerate` workflow runs
on a provider bump included.

**Removal**: once the generator gives the properties of one schema distinct
Python names, so that an SDK generated from a bundle that keeps both
spellings imports, this module goes with its call and its cases, and the
next `update_crds` run puts the other spellings back into the bundle.
"""

from __future__ import annotations

import keyword
from collections import defaultdict
from typing import Any, cast

__all__ = ('Ambiguous', 'drop_extra_spellings', 'python_name')


class Ambiguous(RuntimeError):
    """Two or more properties of one schema take one Python name, and none, or several, of them is camelCase."""


def python_name(name: str) -> str:
    """The Python name the generator gives a property named `name`.

    A port of `pyName` (`pkg/codegen/python/python.go`, pulumi v3.274.1)
    without its legacy set, whose names are not CRD properties: a word starts
    at each capital that follows a lower-case letter or a digit, a run of
    capitals is one word that keeps a digit or an `s` after it and gives up
    its last capital to a lower-case letter, a character no identifier may
    hold becomes `_`, and a keyword takes a trailing `_`.
    """
    words: list[str] = []
    current = ''
    state = 'first'
    for char in name:
        if not (char.isidentifier() or ('a' + char).isidentifier()):
            char = '_'
        if state == 'first':
            if not char.isidentifier():
                current += '_'
            if char.isupper():
                state, current = 'upper', current + char.lower()
            else:
                state, current = 'lower', current + char
        elif state == 'upper':
            if char.isupper():
                state, current = 'acronym', current + char.lower()
            else:
                state, current = 'lower', current + char
        elif state == 'acronym':
            if char.isupper():
                current += char.lower()
            elif char.isdigit() or char == 's':
                state, current = 'lower', current + char
            else:
                words.append(current[:-1])
                state, current = 'lower', current[-1] + char
        elif char.isupper():
            words.append(current)
            state, current = 'upper', char.lower()
        else:
            current += char
    if current:
        words.append(current)
    joined = '_'.join(words)
    return f'{joined}_' if keyword.iskeyword(joined) else joined


def drop_extra_spellings(document: dict[str, Any], *, definition: str) -> None:
    """Leave out of every schema in `document` each property another one's Python name already takes.

    `definition` names the definition in a refusal. The schemas are each
    served version's `openAPIV3Schema` and every schema below it: of each
    property, of `items` and `additionalProperties`, and of each branch of
    `allOf`, `anyOf`, `oneOf` and `not`.
    """
    spec = document.get('spec')
    versions = cast('dict[str, Any]', spec).get('versions') if isinstance(spec, dict) else None
    if not isinstance(versions, list):
        return
    for version in cast('list[object]', versions):
        if not isinstance(version, dict):
            continue
        name = cast('dict[str, Any]', version).get('name')
        schema = cast('dict[str, Any]', version).get('schema')
        if isinstance(schema, dict):
            root = cast('dict[str, Any]', schema).get('openAPIV3Schema')
            _walk(root, definition=definition, path=f'{name}')


#: The keywords of a structural schema whose value is a schema, or a list of them.
SUBSCHEMAS = ('items', 'additionalProperties', 'allOf', 'anyOf', 'oneOf', 'not')


def _walk(node: object, *, definition: str, path: str) -> None:
    if isinstance(node, list):
        for index, item in enumerate(cast('list[object]', node)):
            _walk(item, definition=definition, path=f'{path}[{index}]')
        return
    if not isinstance(node, dict):
        return
    schema = cast('dict[str, Any]', node)
    properties = schema.get('properties')
    if isinstance(properties, dict):
        properties = cast('dict[str, Any]', properties)
        _drop(schema, properties, definition=definition, path=path)
        for name, value in properties.items():
            _walk(value, definition=definition, path=f'{path}.{name}')
    for key in SUBSCHEMAS:
        _walk(schema.get(key), definition=definition, path=f'{path}.{key}')


def _drop(schema: dict[str, Any], properties: dict[str, Any], *, definition: str, path: str) -> None:
    by_name: defaultdict[str, list[str]] = defaultdict(list)
    for name in properties:
        by_name[python_name(name)].append(name)
    dropped: set[str] = set()
    for python, names in by_name.items():
        if len(names) == 1:
            continue
        camel = [name for name in names if '_' not in name]
        if len(camel) != 1:
            raise Ambiguous(
                f'{definition}: the properties {", ".join(names)} of {path} all take the Python name {python}, '
                f'and {len(camel)} of them, not one, is camelCase, so there is no spelling to keep'
            )
        dropped.update(name for name in names if name != camel[0])
    for name in dropped:
        del properties[name]
    required = schema.get('required')
    if dropped and isinstance(required, list):
        kept = [name for name in cast('list[object]', required) if name not in dropped]
        if kept:
            schema['required'] = kept
        else:
            del schema['required']
