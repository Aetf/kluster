"""CustomResourceDefinitions as text: where the schemas of one are, and the stream without their prose.

**The prose.** A `description` in a definition's schema is upstream's text
about a field. The API server reads it for `kubectl explain` and the published
API document alone: it validates, prunes and stores by the rest of the schema.
A stack that installs a definition keeps it in its state twice, as declared and
as the server answered, and moves it with every save
(docs/physical/state-backend.md §2), and the prose is most of it. So
`without_prose` is what every definition goes through on its way to the cluster
and to the SDK of the custom resources (docs/framework/pulumi.md §4).

**The rule is the `description` of a schema, and nothing else.** A property
that a kind calls `description` is a field of that kind, and stays. So does the
text beside a printer column, and the message of a validation rule, which the
API server answers a refused object with.

**The text is cut, and never written anew.** The stream is composed for the
positions of its nodes, and each description is taken out of the text there, so
every other scalar reaches its reader as upstream wrote it, whatever that reader
makes of a `yes` or an `0644`. What is left is read again, and a definition
that lost anything else is handed on whole, prose and all (`_bare`).

This imports nothing of Pulumi's: the Helm post-renderer runs it
(`kluster.lib.post_renderer`), and so does `update_crds`, which has to start
when the SDK it regenerates does not import.
"""

# `ruamel.yaml`'s nodes and marks carry untyped attributes, and this module
# reads a stream through them, so it is glue over that library.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false

from __future__ import annotations

from collections import Counter
from collections.abc import Generator, Iterator, Mapping
from typing import Any, cast, override

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

__all__ = ('schemas', 'without_prose')

_GROUP = 'apiextensions.k8s.io/'
_KIND = 'CustomResourceDefinition'

#: The field of a schema that holds its prose.
_PROSE = 'description'

#: The keywords of a structural schema whose value is a schema, or a list of them.
_SUBSCHEMAS = ('items', 'additionalProperties', 'allOf', 'anyOf', 'oneOf', 'not')


# -- where the schemas are ---------------------------------------------------


def schemas(definition: Mapping[str, Any]) -> Generator[tuple[str, Mapping[str, Any]]]:
    """Each schema in `definition`, with its path from the version that holds it.

    The schemas are each version's `openAPIV3Schema` and every schema below
    it: of each property, of `items` and `additionalProperties`, and of each
    branch of `allOf`, `anyOf`, `oneOf` and `not`. A schema is yielded before
    those below it are looked for, so a property that the caller removes from
    it is not walked. Each is the very mapping that `definition` holds.
    """
    spec = definition.get('spec')
    versions = cast('Mapping[str, Any]', spec).get('versions') if isinstance(spec, Mapping) else None
    if not isinstance(versions, list):
        return
    for version in cast('list[object]', versions):
        if not isinstance(version, Mapping):
            continue
        name = cast('Mapping[str, Any]', version).get('name')
        schema = cast('Mapping[str, Any]', version).get('schema')
        if isinstance(schema, Mapping):
            yield from _below(cast('Mapping[str, Any]', schema).get('openAPIV3Schema'), path=f'{name}')


def _below(held: object, *, path: str) -> Generator[tuple[str, Mapping[str, Any]]]:
    if isinstance(held, list):
        for index, item in enumerate(cast('list[object]', held)):
            yield from _below(item, path=f'{path}[{index}]')
        return
    if not isinstance(held, Mapping):
        return
    schema = cast('Mapping[str, Any]', held)
    yield path, schema
    properties = schema.get('properties')
    if isinstance(properties, Mapping):
        for name, value in cast('Mapping[str, object]', properties).items():
            yield from _below(value, path=f'{path}.{name}')
    for key in _SUBSCHEMAS:
        yield from _below(schema.get(key), path=f'{path}.{key}')


# -- the stream without the prose --------------------------------------------


def without_prose(stream: str) -> str:
    """`stream`, YAML documents, with the `description` of every schema of every definition in it taken out.

    A document that is no definition is left as it is, and so is a stream that
    holds none. A schema that says nothing else becomes `{}`.
    """
    kept: list[str] = []
    at = 0
    for document in YAML(typ='safe').compose_all(stream):
        if not isinstance(document, MappingNode):
            continue
        definition = _Composed(document)
        if definition.get('kind') != _KIND or not str(definition.get('apiVersion')).startswith(_GROUP):
            continue
        start, end = document.start_mark.index, document.end_mark.index
        kept += [stream[at:start], _bare(stream, definition)]
        at = end
    return ''.join([*kept, stream[at:]])


def _bare(stream: str, definition: _Composed) -> str:
    """The text of `definition` in `stream` without its prose, or the whole of it where the cut is not that and no more.

    Where a node stands is the parser's word, and for some it is not where the
    node is used: an alias's node stands at its anchor. So the cut is not
    trusted. What it leaves is read again and compared with what was read
    before, and a definition it damaged is handed on whole, which costs its
    prose and no field.
    """
    described: list[MappingNode] = []
    for _, schema in schemas(definition):
        if _PROSE in schema:
            assert isinstance(schema, _Composed)  # what a composed definition holds
            described.append(schema.node)
    at, end = definition.node.start_mark.index, definition.node.end_mark.index
    whole = stream[at:end]
    if not described:
        return whole
    kept: list[str] = []
    # A set, since an alias puts one schema in several places.
    for start, stop, left in sorted({_cut(stream, node) for node in described}):
        kept += [stream[at:start], left]
        at = stop
    bare = ''.join([*kept, stream[at:end]])
    try:
        read: Node | None = YAML(typ='safe').compose(bare)
    except YAMLError:
        return whole
    return bare if _is_without(read, definition.node, Counter(id(node) for node in described)) else whole


def _is_without(read: Node | None, was: Node, described: Counter[int]) -> bool:
    """Whether `read` is `was`, entry for entry, but for the prose of its schemas.

    `described` counts, by the `id` of its mapping, how often each schema with
    prose stands in `was`, and is used up. An alias can put the same mapping
    where it is no schema but a value, a `default` say, and there the prose is
    a field: that place is one more than the count, so it has to be as it was.
    """
    if read is None or read.tag != was.tag:
        return False
    if isinstance(was, ScalarNode):
        return read.value == was.value
    if isinstance(was, SequenceNode):
        items = was.value
        return len(read.value) == len(items) and all(
            _is_without(one, other, described) for one, other in zip(read.value, items, strict=True)
        )
    bare = described[id(was)] > 0
    described[id(was)] -= bare
    entries = [(key, value) for key, value in was.value if not (bare and key.value == _PROSE)]
    return len(read.value) == len(entries) and all(
        _is_without(one, key, described) and _is_without(other, value, described)
        for (one, other), (key, value) in zip(read.value, entries, strict=True)
    )


class _Composed(Mapping[str, Any]):
    """A composed mapping, read as the mapping it is the text of, whose `node` says where that text stands.

    A mapping it holds is another of these, a sequence is a list, and a scalar
    is its text.
    """

    def __init__(self, node: MappingNode) -> None:
        self.node = node
        self._values: dict[str, Node] = {key.value: value for key, value in node.value if isinstance(key, ScalarNode)}

    @override
    def __getitem__(self, key: str) -> Any:
        return _read(self._values[key])

    @override
    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    @override
    def __len__(self) -> int:
        return len(self._values)


def _read(node: Node) -> object:
    if isinstance(node, MappingNode):
        return _Composed(node)
    if isinstance(node, SequenceNode):
        return [_read(item) for item in node.value]
    return node.value


def _cut(stream: str, schema: MappingNode) -> tuple[int, int, str]:
    """The edit that takes the prose out of `schema`: the span of `stream` that goes, and what is left in its place.

    It is right for the layouts that definitions are written in, and `_bare`
    checks it for every other.
    """
    entries: list[tuple[Node, Node]] = schema.value
    at = next(index for index, (key, _) in enumerate(entries) if key.value == _PROSE)
    key, value = entries[at]
    start = key.start_mark.index
    if at + 1 < len(entries):
        # The next entry moves to where this one began, its indentation with it.
        return start, entries[at + 1][0].start_mark.index, ''
    end = value.end_mark.index
    if schema.flow_style:
        return (start if at == 0 else entries[at - 1][1].end_mark.index), end, ''
    # A block scalar's span ends with the line breaks after it.
    end = start + len(stream[start:end].rstrip())
    if at == 0:
        return start, end, '{}'
    # The last of several block entries stands on lines of its own, which go
    # with the comment that may end them.
    line_end = stream.find('\n', end)
    return stream.rfind('\n', 0, start), line_end if line_end != -1 else len(stream), ''
