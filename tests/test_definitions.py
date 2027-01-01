"""The prose of a definition's schemas is cut out of a stream, and nothing else is.

`kluster.lib.definitions` takes the `description` of each schema out of the
text of a definition by its position there. So what is held is that the stream
reads as it did but for those, in each layout a chart, a release asset or the
dumper of `update_crds` writes, and that the text that stays was not written
anew.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from ruamel.yaml import YAML

from kluster.lib.definitions import without_prose
from kluster.lib.snapshot_definitions import snapshot_definitions


def read(stream: str) -> list[Any]:
    loaded: list[Any] = list(YAML(typ='safe').load_all(stream))  # pyright: ignore[reportUnknownMemberType] -- untyped stream
    return loaded


def definition(schema: str) -> str:
    """A definition whose one version's schema is `schema`, YAML that starts on the line of its key."""
    return f"""\
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: widgets.example.com
  annotations:
    description: the object's, and not a schema's
spec:
  group: example.com
  versions:
    - name: v1
      additionalPrinterColumns:
        - name: Size
          description: the column's
          jsonPath: .spec.size
      schema:
        openAPIV3Schema:{schema}
"""


def schema_of(stream: str) -> object:
    (document,) = read(stream)
    return document['spec']['versions'][0]['schema']['openAPIV3Schema']


@pytest.mark.parametrize(
    ('schema', 'left'),
    [
        pytest.param('\n          description: first\n          type: object', {'type': 'object'}, id='first'),
        pytest.param('\n          type: object\n          description: last', {'type': 'object'}, id='last'),
        pytest.param('\n          description: alone', {}, id='alone'),
        pytest.param(
            '\n          description: |-\n            one: two\n\n            - three\n          type: object',
            {'type': 'object'},
            id='literal',
        ),
        pytest.param(
            '\n          type: object\n          description: >\n            folded\n            text\n\n',
            {'type': 'object'},
            id='folded and last',
        ),
        pytest.param(
            '\n          type: object\n          description: plain text\n            that goes on  # a comment',
            {'type': 'object'},
            id='plain over two lines, and a comment',
        ),
        pytest.param(
            '\n          pattern: |-\n            ^a$\n          description: last  # a comment',
            {'pattern': '^a$'},
            id='behind a literal',
        ),
        pytest.param(' {description: "first, {or}", type: object}', {'type': 'object'}, id='flow, first'),
        pytest.param(" {type: object, description: 'last'}", {'type': 'object'}, id='flow, last'),
        pytest.param(' {description: alone}', {}, id='flow, alone'),
        pytest.param(' {type: object, description: }', {'type': 'object'}, id='flow, last and empty'),
        pytest.param(
            '\n          anyOf:\n            - description: of a branch\n              type: string\n            - description: alone',
            {'anyOf': [{'type': 'string'}, {}]},
            id='in a sequence',
        ),
        pytest.param(
            '\n          properties:\n            description:\n              description: the field of that name, größer\n              type: string\n'
            '          x-kubernetes-validations:\n            - {rule: "true", message: stays, description: stays}\n'
            '          default: {description: stays}',
            {
                'properties': {'description': {'type': 'string'}},
                'x-kubernetes-validations': [{'rule': 'true', 'message': 'stays', 'description': 'stays'}],
                'default': {'description': 'stays'},
            },
            id='what is no schema',
        ),
    ],
)
def test_a_schema_loses_its_description_in_every_layout(schema: str, left: object) -> None:
    """And the definition around it reads as it did, the descriptions that are no schema's among it."""
    stream = definition(schema)

    bare = without_prose(stream)

    assert schema_of(bare) == left
    (was,), (reads,) = read(stream), read(bare)
    for document in (was, reads):
        document['spec']['versions'][0]['schema'] = None
    assert reads == was


@pytest.mark.parametrize(
    'schema',
    [
        pytest.param(
            ' {title: &t object, nullable: true, maxLength: 5, type: *t, description: behind an alias}', id='alias'
        ),
        pytest.param(' {title: &t text, type: object, description: *t}', id='an alias itself'),
        pytest.param(
            ' {properties: {size: &s {type: object, description: a schema}}, default: *s}', id='a value as well'
        ),
        pytest.param(
            '\n          type: object\n          description: &t text\n          title: *t', id='an anchor still named'
        ),
    ],
)
def test_a_definition_the_cut_would_damage_is_handed_on_whole(schema: str) -> None:
    """Where the position of a node is not where the text has it, the prose stays, and with it every field."""
    stream = definition(schema)

    assert without_prose(stream) == stream


def without_descriptions(schema: object) -> object:
    """`schema` as a reader loads it, without the description of it or of any schema below.

    Written for the keywords the snapshot definitions nest schemas by.
    """
    if not isinstance(schema, dict):
        return schema
    left = {key: value for key, value in cast('dict[str, Any]', schema).items() if key != 'description'}
    for keyword in ('items', 'additionalProperties'):
        if keyword in left:
            left[keyword] = without_descriptions(left[keyword])
    if 'properties' in left:
        left['properties'] = {name: without_descriptions(value) for name, value in left['properties'].items()}
    return left


def test_upstreams_own_text_reads_as_it_did_but_for_the_descriptions() -> None:
    """Over the definitions of the volume snapshots, as external-snapshotter writes them."""
    stream = snapshot_definitions()
    expected = read(stream)
    for document in filter(None, expected):
        for version in document['spec']['versions']:
            version['schema']['openAPIV3Schema'] = without_descriptions(version['schema']['openAPIV3Schema'])

    bare = without_prose(stream)

    assert read(bare) == expected
    assert len(bare) < len(stream)
    # What is left was cut, and not written anew: every line of it is one of upstream's.
    assert set(bare.splitlines()) <= set(stream.splitlines())


def test_a_document_that_is_no_definition_is_left_as_it_is() -> None:
    """An object that only looks like one in its fields, beside a definition, a comment and an empty document."""
    other = """\
apiVersion: example.com/v1
kind: CustomResourceDefinition
spec:
  versions:
    - name: v1
      schema: {openAPIV3Schema: {description: kept, mode: 0644}}
"""
    stream = f'# a comment\n---\n---\n{other}---\n' + definition(' {description: cut}')

    assert without_prose(stream) == f'# a comment\n---\n---\n{other}---\n' + definition(' {}')
