"""Where the schemas of a CustomResourceDefinition are: the one reading of a definition's shape.

What the script changes in a schema (`spellings`, `sources.sdk_definitions`)
it changes in each schema `walk` yields, so a place that can hold a schema is
named here alone.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any, cast

__all__ = ('walk',)

#: The keywords of a structural schema whose value is a schema, or a list of them.
SUBSCHEMAS = ('items', 'additionalProperties', 'allOf', 'anyOf', 'oneOf', 'not')


def walk(document: dict[str, Any]) -> Generator[tuple[str, dict[str, Any]]]:
    """Each schema in the definition `document`, with its path from the version that holds it.

    The schemas are each version's `openAPIV3Schema` and every schema below
    it: of each property, of `items` and `additionalProperties`, and of each
    branch of `allOf`, `anyOf`, `oneOf` and `not`. A schema is yielded before
    those below it are looked for, so a property that the caller removes from
    it is not walked.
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
            yield from _below(cast('dict[str, Any]', schema).get('openAPIV3Schema'), path=f'{name}')


def _below(node: object, *, path: str) -> Generator[tuple[str, dict[str, Any]]]:
    if isinstance(node, list):
        for index, item in enumerate(cast('list[object]', node)):
            yield from _below(item, path=f'{path}[{index}]')
        return
    if not isinstance(node, dict):
        return
    schema = cast('dict[str, Any]', node)
    yield path, schema
    properties = schema.get('properties')
    if isinstance(properties, dict):
        for name, value in cast('dict[str, object]', properties).items():
            yield from _below(value, path=f'{path}.{name}')
    for key in SUBSCHEMAS:
        yield from _below(schema.get(key), path=f'{path}.{key}')
