"""The pins, the selection rule and the regeneration behind `packages/crds` and `sdks/crds`.

What is worth holding still is which CRDs survive the filter, that the
committed bundle is the script's own output, that the pins the script reads
are the block's and the bundle was rendered from them, that a chart below its
floor is refused, that the operator version each chart declares is recorded
and `kubeseal` is the sealed-secrets one, that renovate's managers read the
block, that the Helm the script renders with is the one `mise.toml` pins and
that pin the Helm SDK the kubernetes provider embeds, that a chart renders for
the Kubernetes release the pinned Talos defaults to, and what the script
leaves behind when it regenerates the SDK. Nothing here reaches the network
but the provider plugin that one case reads the embedded release out of
(framework/testing.md §8): the pinned Helm and `talosctl` run against a chart
the case serves from `127.0.0.1`, and a case that would fetch anything else is
handed a stand-in. That the SDK was generated from the
bundle is `test_conventions`', beside the other generated SDKs.
"""

from __future__ import annotations

import json
import logging
import mmap
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Generator, Iterable, Mapping
from importlib import resources
from pathlib import Path
from typing import Any, TextIO, cast

import helm_repository
import pinned_tools
import process_sessions
import pytest
import requests
import ruamel.yaml.main as ruamel_yaml_main
import scratch_projects
from committed_stack_files import StackFiles
from renovate_text import (
    as_python_spells_it,
    as_renovate_spells_it,
    group,
    listed,
    package_rules,
    reaches,
    scalar,
)
from tqdm import tqdm

from kluster.lib import source_files
from kluster.lib.versions import CHART, MANIFEST, SOURCE, ChartPin, Floor, ProjectFile, Versions
from kluster.scripts.update_crds import cli, pins, record, sources, spellings, values
from kluster.scripts.update_crds.values import (
    CustomResourceSpec,
    MissingDefinition,
    MissingParent,
    ValuePaths,
    read_chart,
)

ROOT = Path(__file__).parent.parent


def project_config() -> dict[str, object]:
    """The `config:` block of the repository's own `Pulumi.yaml`, loaded as the script loads it."""
    return sources.read_config(ROOT / 'Pulumi.yaml')


def with_version(config: Mapping[str, object], key: str, version: str) -> dict[str, object]:
    """`config` with the pin at `key` moved to `version`, and nothing else changed."""
    pin = cast('dict[str, dict[str, object]]', config[key])
    return dict(config) | {key: {'value': pin['value'] | {'version': version}}}


CRD = """
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: widgets.example.com
status:
  acceptedNames:
    kind: Widget
spec:
  group: example.com
  names:
    kind: Widget
"""

DROPPED = """
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: acceleratorfunctions.fpga.intel.com
spec:
  group: fpga.intel.com
  names:
    kind: AcceleratorFunction
"""

DEPLOYMENT = """
apiVersion: apps/v1
kind: Deployment
metadata:
  name: controller
"""


def test_select_crds_keeps_only_custom_resource_definitions() -> None:
    selected = sources.select_crds([f'{DEPLOYMENT}---{CRD}'])

    assert [crd.name for crd in selected] == ['widgets.example.com']


def test_select_crds_drops_retired_groups() -> None:
    """`fpga.intel.com` rides along in the Intel operator chart and is retired."""
    selected = sources.select_crds([DROPPED, CRD])

    assert [crd.group for crd in selected] == ['example.com']


def test_select_crds_strips_the_cluster_written_status() -> None:
    (selected,) = sources.select_crds([CRD])

    assert 'status' not in selected.document


def test_select_crds_deduplicates_by_name() -> None:
    """Two sources may legitimately ship the same definition; the bundle carries it once."""
    selected = sources.select_crds([CRD, CRD])

    assert len(selected) == 1


def test_select_crds_orders_by_name() -> None:
    other = CRD.replace('widgets.example.com', 'anvils.example.com')

    selected = sources.select_crds([CRD, other])

    assert [crd.name for crd in selected] == ['anvils.example.com', 'widgets.example.com']


def test_select_crds_tolerates_empty_documents() -> None:
    """A rendered chart whose values disabled everything is a stream of nothing."""
    assert sources.select_crds(['---\n# Source: chart/templates/empty.yaml\n---\n']) == []


def _with_spec(properties: str, *, required: str = '') -> str:
    """`CRD` serving one version whose spec holds `properties`, YAML indented to sit under the spec's `properties:`."""
    return (
        CRD
        + """  versions:
  - name: v1
    served: true
    schema:
      openAPIV3Schema:
        type: object
        properties:
          spec:
            type: object
"""
        + required
        + """            properties:
"""
        + properties
    )


def _spec_properties(crd: sources.Definition) -> dict[str, object]:
    return crd.document['spec']['versions'][0]['schema']['openAPIV3Schema']['properties']['spec']


def test_select_crds_drops_the_underscore_spelling_of_a_camel_case_property() -> None:
    """`host_aliases` takes the Python name `hostAliases` takes, so the bundle keeps the camelCase one alone.

    Nested schemas are read too: a relabel config's twins sit in the `items` of an array.
    """
    document = _with_spec(
        """              hostAliases: {type: array}
              host_aliases: {type: array}
              relabelConfigs:
                type: array
                items:
                  type: object
                  required: [source_labels]
                  properties:
                    sourceLabels: {type: array}
                    source_labels: {type: array}
""",
        required='            required: [host_aliases, hostAliases]\n',
    )

    (selected,) = sources.select_crds([document])

    spec = cast('dict[str, Any]', _spec_properties(selected))
    assert list(spec['properties']) == ['hostAliases', 'relabelConfigs']
    assert spec['required'] == ['hostAliases']
    relabel = spec['properties']['relabelConfigs']['items']
    assert list(relabel['properties']) == ['sourceLabels']
    assert 'required' not in relabel


def test_select_crds_keeps_an_underscore_property_no_other_property_shares_a_name_with() -> None:
    """Alertmanager's own spellings (`webhook_configs`) are the only spelling of their field, and stay."""
    document = _with_spec(
        """              webhook_configs: {type: array}
              sendResolved: {type: boolean}
"""
    )

    (selected,) = sources.select_crds([document])

    assert list(cast('dict[str, Any]', _spec_properties(selected))['properties']) == ['webhook_configs', 'sendResolved']


def test_select_crds_refuses_a_shared_python_name_with_no_one_camel_case_spelling_to_keep() -> None:
    document = _with_spec(
        """              podIP: {type: string}
              podIp: {type: string}
"""
    )

    with pytest.raises(spellings.Ambiguous, match=r'widgets\.example\.com.*podIP, podIp.*pod_ip'):
        _ = sources.select_crds([document])


@pytest.mark.parametrize(
    ('document', 'reason'),
    [
        pytest.param(
            'apiVersion: apiextensions.k8s.io/v1\nkind: CustomResourceDefinition\nspec:\n  group: example.com\n',
            sources.Malformed.NO_NAME,
            id='no-name',
        ),
        pytest.param(
            'apiVersion: apiextensions.k8s.io/v1\nkind: CustomResourceDefinition\n'
            'metadata:\n  name: widgets.example.com\n',
            sources.Malformed.NO_GROUP,
            id='no-group',
        ),
    ],
)
def test_select_crds_names_what_a_definition_lacks(document: str, reason: sources.Malformed) -> None:
    with pytest.raises(sources.SourceError) as refused:
        _ = sources.select_crds([document])
    assert refused.value.reason is reason


def test_yaml_file_urls_keeps_the_yaml_entries_of_a_contents_listing() -> None:
    listing = [
        {'name': 'widget.yaml', 'download_url': 'https://example.com/widget.yaml'},
        {'name': 'anvil.yml', 'download_url': 'https://example.com/anvil.yml'},
        {'name': 'README.md', 'download_url': 'https://example.com/README.md'},
    ]

    assert sources.yaml_file_urls(listing, what='example/repo@v1:crds') == [
        'https://example.com/widget.yaml',
        'https://example.com/anvil.yml',
    ]


def test_yaml_file_urls_names_the_directory_when_the_answer_is_not_a_listing() -> None:
    """A rate-limited contents call answers an object, and every entry lookup would then fail."""
    with pytest.raises(sources.SourceError) as refused:
        _ = sources.yaml_file_urls({'message': 'API rate limit exceeded'}, what='example/repo@v1:crds')
    assert refused.value.reason is sources.Malformed.NOT_A_LISTING
    assert 'example/repo@v1:crds' in str(refused.value)


def test_yaml_file_urls_skips_the_entries_that_are_not_files() -> None:
    """A directory or a submodule is listed with `download_url: null`, legitimately."""
    listing = [
        {'name': 'subdir', 'type': 'dir', 'download_url': None},
        {'name': 'widget.yaml', 'type': 'file', 'download_url': 'https://example.com/widget.yaml'},
    ]

    assert sources.yaml_file_urls(listing, what='example/repo@v1:crds') == ['https://example.com/widget.yaml']


def test_yaml_file_urls_names_the_yaml_entry_that_has_no_download_url() -> None:
    """Demanded of the files that survive the filter, and of nothing else."""
    with pytest.raises(sources.SourceError) as refused:
        _ = sources.yaml_file_urls([{'name': 'widget.yaml', 'download_url': None}], what='example/repo@v1:crds')
    assert refused.value.reason is sources.Malformed.NO_DOWNLOAD_URL
    assert 'widget.yaml' in str(refused.value)


def test_yaml_file_urls_names_the_directory_when_an_entry_has_no_name() -> None:
    with pytest.raises(sources.SourceError) as refused:
        _ = sources.yaml_file_urls([{'download_url': 'https://example.com/widget.yaml'}], what='example/repo@v1:crds')
    assert refused.value.reason is sources.Malformed.NO_ENTRY_NAME
    assert 'example/repo@v1:crds' in str(refused.value)


@pytest.mark.parametrize(
    ('version', 'expected'),
    [
        ('1.20.1', (1, 20, 1)),
        ('v1.21.1', (1, 21, 1)),
        ('1.26', (1, 26)),
        ('1.30.0-rc1', (1, 30, 0)),
    ],
)
def test_version_tuple(version: str, expected: tuple[int, ...]) -> None:
    assert sources.version_tuple(version) == expected


# -- the pins the script reads ------------------------------------------------


def test_no_stack_file_overrides_a_pin_the_script_reads(committed_stack_files: StackFiles) -> None:
    """A stack's own file can override a project value, and the script reads only `Pulumi.yaml`.

    A pin of a kind the script reads overridden in `Pulumi.<stack>.yaml` would
    install one release while the bundle describes another, with every check
    green.
    """
    stack_files = [committed_stack_files.path(stack) for stack in committed_stack_files.stacks()]
    # Not vacuous: the stacks have files of their own.
    assert stack_files
    overriding = [
        f'{path.name}: {key}'
        for path in stack_files
        for key in sources.read_config(path, required=False)
        if key.startswith(tuple(f'versions:{kind}-' for kind in record.READ_KINDS))
    ]
    assert overriding == []


def test_the_record_is_the_pins_the_bundle_was_rendered_from() -> None:
    """`packages/crds` records the pins `update_crds` read, and they are the block's.

    Renovate moves a pin and cannot run `update_crds`, so a bump arrives with
    the bundle and the SDK describing the release before it. This is what
    makes such a bump red until someone regenerates on its branch.
    """
    written = json.loads((sources.bundle_path(ROOT / 'Pulumi.yaml').parent / record.FILE_NAME).read_text())

    assert written == record.record(ProjectFile(project_config())), (
        'packages/crds was rendered from other pins than Pulumi.yaml holds; run `mise x -- uv run update_crds`'
    )


def app_versions_written() -> dict[str, dict[str, str]]:
    """`packages/crds/app-versions.json` as `update_crds` last wrote it."""
    path = sources.bundle_path(ROOT / 'Pulumi.yaml').parent / record.APP_VERSIONS_FILE_NAME
    return cast('dict[str, dict[str, str]]', json.loads(path.read_text()))


def test_the_operator_versions_are_of_the_charts_the_script_reads_at_the_pinned_versions() -> None:
    """Each chart the script reads, at the version the block pins, so a bump leaves the record visibly stale.

    The `appVersion` is a fact of the chart, which no test can read without
    the network, so what is held here is that the record was written for the
    pins the block holds -- the same charts the pin record names, each at its
    version. A bump of one is red until `update_crds` reads it again.
    """
    project = ProjectFile(project_config())
    versions = Versions(project)

    assert {key: entry['version'] for key, entry in app_versions_written().items()} == {
        f'versions:{CHART}-{name}': versions.chart[name].version for name in record.read_charts(project)
    }, 'packages/crds records operator versions of other chart pins than Pulumi.yaml holds; run update_crds'


def chart_values_written() -> dict[str, dict[str, object]]:
    """`packages/crds/chart-values.json` as `update_crds` last wrote it."""
    path = sources.bundle_path(ROOT / 'Pulumi.yaml').parent / record.CHART_VALUES_FILE_NAME
    return cast('dict[str, dict[str, object]]', json.loads(path.read_text()))


def test_the_value_paths_are_of_every_chart_pin_at_its_pinned_version() -> None:
    """Every chart pin, at the version the block pins, so any chart bump leaves the record visibly stale.

    The paths are facts of the charts, which no test can read without the
    network, so what is held here is that the record was written for the pins
    the block holds. Every chart pin rather than the ones read for definitions:
    a component can install a chart that has none (`test_chart_values.py`).
    """
    project = ProjectFile(project_config())
    versions = Versions(project)

    assert {key: entry['version'] for key, entry in chart_values_written().items()} == {
        f'versions:{CHART}-{name}': versions.chart[name].version for name in project.names(CHART)
    }, 'packages/crds records value paths of other chart pins than Pulumi.yaml holds; run update_crds'


def test_the_value_record_lists_the_paths_in_order_and_reads_back_as_what_the_run_read() -> None:
    """Sorted, so the file is a function of the paths and not of the order a chart declared them in."""
    project = ProjectFile(project_config())
    read = {
        name: ValuePaths(paths=frozenset({f'{name}.b', f'{name}.a'}), free_form=frozenset({f'{name}.a'}))
        for name in project.names(CHART)
    }

    cilium = cast('Mapping[str, object]', record.chart_values(project, read)[f'versions:{CHART}-cilium'])

    assert cilium['paths'] == ['cilium.a', 'cilium.b']
    assert ValuePaths.from_entry(cilium) == read['cilium']


def chart(directory: Path, *, name: str, values: str, schema: object = None, dependencies: str = '') -> Path:
    """An unpacked chart: its `Chart.yaml`, its `values.yaml` and, when given, its schema."""
    directory.mkdir(parents=True)
    _ = (directory / 'Chart.yaml').write_text(f'apiVersion: v2\nname: {name}\nversion: 1.0.0\n{dependencies}')
    _ = (directory / 'values.yaml').write_text(values)
    if schema is not None:
        _ = (directory / 'values.schema.json').write_text(json.dumps(schema))
    return directory


def test_the_value_paths_of_a_chart_are_every_key_its_values_set(tmp_path: Path) -> None:
    """Each key from the root is a path; a list is a value at its path, not walked into."""
    directory = chart(
        tmp_path / 'c',
        name='c',
        values='image:\n  repository: example\n  tag: v1\nreplicas: 1\ntolerations:\n  - key: a\n',
    )

    read = read_chart(directory)

    assert read.paths == {'image', 'image.repository', 'image.tag', 'replicas', 'tolerations'}
    assert read.free_form == set()


def test_an_empty_map_and_a_null_default_are_free_form(tmp_path: Path) -> None:
    """A map the chart leaves for its user to fill, spelled `{}` or left without a default."""
    directory = chart(
        tmp_path / 'c',
        name='c',
        values='podAnnotations: {}\nmanager:\n  devices:\n    # gpu: true\n  image: x\n',
    )

    read = read_chart(directory)

    assert read.free_form == {'podAnnotations', 'manager.devices'}
    assert read.accepts(('manager', 'devices', 'gpu'))
    assert not read.accepts(('manager', 'device', 'gpu'))


def test_the_schema_adds_the_properties_it_declares_through_its_references(tmp_path: Path) -> None:
    """A path only the schema declares is one the chart has; `additionalProperties` makes a map free-form.

    cert-manager's schema reaches every property through `$ref` into `$defs`,
    so a local reference is followed, and a reference to itself ends.
    """
    schema = {
        '$ref': '#/$defs/root',
        '$defs': {
            'root': {
                'properties': {
                    'crds': {'$ref': '#/$defs/crds'},
                    'labels': {'type': 'object', 'additionalProperties': {'type': 'string'}},
                    'tree': {'$ref': '#/$defs/root'},
                },
                'allOf': [{'properties': {'webhook': {'type': 'object'}}}],
            },
            'crds': {'properties': {'enabled': {'type': 'boolean'}, 'keep': {'type': 'boolean'}}},
        },
    }
    directory = chart(tmp_path / 'c', name='c', values='crds:\n  enabled: false\n', schema=schema)

    read = read_chart(directory)

    assert read.paths == {'crds', 'crds.enabled', 'crds.keep', 'labels', 'tree', 'webhook'}
    assert read.free_form == {'labels'}


def test_a_subcharts_paths_are_below_the_key_the_parent_passes_its_values_under(tmp_path: Path) -> None:
    """A dependency's alias, or its name when it has none."""
    parent = chart(
        tmp_path / 'p',
        name='p',
        values='enabled: true\n',
        dependencies='dependencies:\n  - name: cluster\n    alias: monitoring\n  - name: plain\n',
    )
    _ = chart(parent / 'charts' / 'cluster', name='cluster', values='dashboard:\n  create: false\nlabels: {}\n')
    _ = chart(parent / 'charts' / 'plain', name='plain', values='size: 1\n')

    read = read_chart(parent)

    assert read.paths == {
        'enabled',
        'monitoring',
        'monitoring.dashboard',
        'monitoring.dashboard.create',
        'monitoring.labels',
        'plain',
        'plain.size',
    }
    assert read.free_form == {'monitoring.labels'}


#: A definition as a chart ships it in `crds/`: one version, whose spec fixes
#: `storage.storageClassName` and leaves `affinity` open, the way the
#: VictoriaMetrics operator's definitions do.
PASSED_THROUGH_DEFINITION = """\
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: vmthings.operator.example.invalid
spec:
  group: operator.example.invalid
  names:
    kind: VMThing
  versions:
    - name: v1beta1
      schema:
        openAPIV3Schema:
          type: object
          properties:
            spec:
              type: object
              properties:
                affinity:
                  type: object
                  x-kubernetes-preserve-unknown-fields: true
                disableNamespaceMatcher:
                  type: boolean
                storage:
                  type: object
                  properties:
                    storageClassName:
                      type: string
"""

PASSED_THROUGH = CustomResourceSpec('operator.example.invalid', 'v1beta1', 'VMThing')


def test_a_spec_the_chart_passes_through_has_the_paths_of_its_definition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Below a declared pass-through map the definition's schema decides, and a misspelled key is refused.

    The definition is read where a subchart ships it, and an open object in the
    schema is free-form below, as `{}` is in `values.yaml`.
    """
    monkeypatch.setattr(values, 'SPEC_PASS_THROUGH', {'stack': {('thing', 'spec'): PASSED_THROUGH}})
    parent = chart(
        tmp_path / 'stack',
        name='stack',
        values='thing:\n  spec:\n    port: "8428"\n',
        dependencies='dependencies:\n  - name: operator\n',
    )
    operator = chart(parent / 'charts' / 'operator', name='operator', values='replicas: 1\n')
    (operator / 'crds').mkdir()
    _ = (operator / 'crds' / 'crd.yaml').write_text(PASSED_THROUGH_DEFINITION)

    read = read_chart(parent)

    assert read.accepts(('thing', 'spec', 'port'))
    assert read.accepts(('thing', 'spec', 'storage', 'storageClassName'))
    assert read.accepts(('thing', 'spec', 'disableNamespaceMatcher'))
    assert read.accepts(('thing', 'spec', 'affinity', 'nodeAffinity', 'requiredDuringSchedulingIgnoredDuringExecution'))
    assert not read.accepts(('thing', 'spec', 'storage', 'storageClasName'))
    assert not read.accepts(('thing', 'spec', 'disableNamespaceMatchr'))


@pytest.mark.parametrize(
    'defaults',
    [
        'thing:\n  spec: {}\n',
        'thing:\n  spec:\n    port: "1"\n    storage: null\n',
        'thing:\n  spec:\n    storage: {}\n',
    ],
    ids=['an empty spec', 'a null default below it', 'an empty map below it'],
)
def test_a_free_form_default_below_a_pass_through_map_opens_nothing_its_definition_fixes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, defaults: str
) -> None:
    """The definition, not the chart's `{}` or null, decides what is free-form at and below the map."""
    monkeypatch.setattr(values, 'SPEC_PASS_THROUGH', {'stack': {('thing', 'spec'): PASSED_THROUGH}})
    directory = chart(tmp_path / 'stack', name='stack', values=defaults)
    (directory / 'crds').mkdir()
    _ = (directory / 'crds' / 'crd.yaml').write_text(PASSED_THROUGH_DEFINITION)

    read = read_chart(directory)

    assert read.accepts(('thing', 'spec', 'storage', 'storageClassName'))
    assert not read.accepts(('thing', 'spec', 'storage', 'storageClasName'))
    assert not read.accepts(('thing', 'spec', 'disableNamespaceMatchr'))


def test_a_pass_through_is_matched_at_the_pinned_charts_root_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A subchart that carries a listed chart's name is read as any subchart is, and needs no definition."""
    monkeypatch.setattr(values, 'SPEC_PASS_THROUGH', {'stack': {('thing', 'spec'): PASSED_THROUGH}})
    parent = chart(
        tmp_path / 'top',
        name='top',
        values='enabled: true\n',
        dependencies='dependencies:\n  - name: stack\n',
    )
    _ = chart(parent / 'charts' / 'stack', name='stack', values='thing:\n  spec: {}\n')

    read = read_chart(parent)

    assert read.accepts(('stack', 'thing', 'spec', 'anything'))


def test_a_declared_pass_through_whose_definition_the_chart_does_not_ship_stops_the_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bump that drops the definition, or a declaration naming the wrong one, is refused rather than read as open."""
    monkeypatch.setattr(
        values,
        'SPEC_PASS_THROUGH',
        {'stack': {('thing', 'spec'): CustomResourceSpec('operator.example.invalid', 'v1', 'VMThing')}},
    )
    directory = chart(tmp_path / 'stack', name='stack', values='thing:\n  spec: {}\n')
    (directory / 'crds').mkdir()
    _ = (directory / 'crds' / 'crd.yaml').write_text(PASSED_THROUGH_DEFINITION)

    with pytest.raises(MissingDefinition):
        read_chart(directory)


#: A chart whose `resources` sets `requests` and comments `limits`, and whose
#: subchart comments `priorityClassName`, as metrics-server's and the node
#: exporter's do.
COMMENTED = 'resources:\n  requests:\n    cpu: 100m\n    # limits:\n    #   cpu:\n'


def _commented_chart(directory: Path) -> Path:
    parent = chart(directory, name='stack', values=COMMENTED, dependencies='dependencies:\n  - name: exporter\n')
    _ = chart(parent / 'charts' / 'exporter', name='exporter', values='# priorityClassName: ""\nreplicas: 1\n')
    return parent


def test_a_key_values_only_comments_is_refused_until_its_template_read_is_declared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A commented key is no path; declared, it is one, free-form where it is a map, and its neighbours stay refused."""
    monkeypatch.setattr(values, 'TEMPLATE_READ', {})
    undeclared = read_chart(_commented_chart(tmp_path / 'undeclared'))
    monkeypatch.setattr(
        values,
        'TEMPLATE_READ',
        {'stack': {('resources', 'limits'): True, ('exporter', 'priorityClassName'): False}},
    )
    declared = read_chart(_commented_chart(tmp_path / 'declared'))

    assert not undeclared.accepts(('resources', 'limits', 'cpu'))
    assert not undeclared.accepts(('exporter', 'priorityClassName'))
    assert declared.accepts(('resources', 'limits', 'cpu'))
    assert declared.accepts(('exporter', 'priorityClassName'))
    assert not declared.accepts(('exporter', 'priorityClassName', 'below'))
    assert not declared.accepts(('resources', 'limit', 'cpu'))


def test_a_declared_template_read_below_a_key_the_chart_lacks_stops_the_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry a bump left behind is refused rather than opening a key the chart dropped."""
    monkeypatch.setattr(values, 'TEMPLATE_READ', {'stack': {('resource', 'limits'): True}})

    with pytest.raises(MissingParent):
        read_chart(_commented_chart(tmp_path / 'stack'))


def test_kubeseal_is_the_release_of_the_controller_the_sealed_secrets_chart_installs() -> None:
    """`credentials` seals with `mise.toml`'s `kubeseal`, for the controller the chart's pin installs.

    The controller's release is the chart's declared `appVersion`, which the
    record carries. A chart bump to a new controller is red once `update_crds`
    has rewritten the record on its branch, and a `kubeseal` bump at once;
    renovate moves the two in one pull request (the rule below).
    """
    import tomllib

    tools = tomllib.loads((ROOT / 'mise.toml').read_text())['tools']
    controller = app_versions_written()[f'versions:{CHART}-sealed-secrets']['appVersion']

    assert str(tools['kubeseal']) == controller.removeprefix('v')


def test_renovate_moves_kubeseal_with_the_sealed_secrets_chart() -> None:
    """The pair the test above holds equal has to move in one renovate pull request.

    The mise manager reads `mise.toml`, and the rule matching that manager puts
    every tool in the toolchain group; the rule taking `kubeseal` into the
    in-cluster group, where the chart's bump travels, has to come after that one
    -- the last match wins a field -- match that one dependency, spelled the way
    `mise.toml` keys it, and name the in-cluster group. The slug is the branch.
    Renovate reads its configuration from the default branch, so nothing goes
    red there when this breaks.
    """
    import tomllib

    rules = package_rules((ROOT / 'renovate.json5').read_text())
    (toolchain,) = [
        index
        for index, rule in enumerate(rules)
        if listed(rule, 'matchManagers') == ['mise'] and not listed(rule, 'matchDepNames')
    ]
    (kubeseal,) = [index for index, rule in enumerate(rules) if 'kubeseal' in listed(rule, 'matchDepNames')]
    rule = rules[kubeseal]

    assert toolchain < kubeseal
    keys = re.findall(r'^\s*(\w+):', rule, re.MULTILINE)
    assert [key for key in keys if key.startswith(('match', 'exclude'))] == ['matchDepNames']
    (tool,) = listed(rule, 'matchDepNames')
    assert tool in tomllib.loads((ROOT / 'mise.toml').read_text())['tools']
    assert len(group(rule)) == 2
    assert group(rule) == group(rules[in_cluster_rule(rules)])
    # No later rule that sets a group takes it back out.
    for later in rules[kubeseal + 1 :]:
        if group(later):
            assert tool not in listed(later, 'matchDepNames'), later
            assert 'mise' not in listed(later, 'matchManagers') or listed(later, 'matchDepNames'), later


def test_the_record_holds_what_the_script_reads_and_nothing_else() -> None:
    """A bump of a pin the script reads moves the record; a bump of one it reads nothing from does not.

    A chart that renders no definitions, has no floor and names no source tree
    is installed by the stack and nothing more, so its bump needs no
    regeneration and must not be held red waiting for one.
    """
    config = project_config()
    project = ProjectFile(config)
    read = record.read_charts(project)
    unread = [name for name in project.names(CHART) if name not in read]
    # Not vacuous: the block holds charts of both kinds.
    assert read
    assert unread

    before = record.record(project)
    for name in read:
        moved = with_version(config, f'versions:chart-{name}', '99.0.0')
        assert record.record(ProjectFile(moved)) != before, name
    for name in unread:
        moved = with_version(config, f'versions:chart-{name}', '99.0.0')
        assert record.record(ProjectFile(moved)) == before, name


def test_a_source_pin_is_read_by_the_programs_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing is generated from a source pin, so a run fetches none of its files and its record ignores it.

    A bump of one, or its removal, leaves the record as it is, so it is not
    held red waiting for a regeneration that would change nothing.
    """
    config = project_config()
    project = ProjectFile(config)
    names = project.names(SOURCE)
    # Not vacuous: the block pins a source.
    assert names
    before = record.record(project)
    for name in names:
        key = f'versions:{SOURCE}-{name}'
        pin = cast('dict[str, dict[str, object]]', config[key])['value']
        moved = dict(config) | {
            key: {'value': pin | {'tag': 'v99.0.0', 'commit': '0' * 40, 'files': {'crd/other.yaml': '0' * 64}}}
        }
        assert record.record(ProjectFile(moved)) == before, name
        assert record.record(ProjectFile({k: v for k, v in config.items() if k != key})) == before, name

    fetched: list[str] = []

    def get(url: str, **_: object) -> requests.Response:
        fetched.append(url)
        raise AssertionError(f'a run fetched {url}')

    def nothing(*_: object, **__: object) -> list[str]:
        return []

    def app_version(*_: object, **__: object) -> str:
        return '99.0.0'

    def value_paths(*_: object, **__: object) -> ValuePaths:
        return ValuePaths(paths=frozenset(), free_form=frozenset())

    def find_helm() -> Path:
        return tmp_path / 'helm'

    def kube_version(*, talos: str) -> str:
        return 'v1.99.0'

    monkeypatch.setattr(source_files.requests, 'get', get)
    monkeypatch.setattr(sources, 'find_helm', find_helm)
    monkeypatch.setattr(sources, 'kube_version', kube_version)
    monkeypatch.setattr(sources, 'chart_value_paths', value_paths)
    monkeypatch.setattr(sources, 'chart_app_version', app_version)
    monkeypatch.setattr(sources, 'fetch_source_tree', nothing)
    monkeypatch.setattr(cli, 'fetch_manifest', app_version)
    monkeypatch.setattr(sources, 'render_chart', app_version)

    _ = cli.collect_documents(tmp_path, project)

    assert fetched == []


def test_a_chart_the_script_reads_only_for_its_floor_is_recorded() -> None:
    """A floor is checked by the run, so a chart carrying one is read even when it renders nothing.

    Bumped, such a chart could fall below its floor with nothing checking it
    but the next run of `update_crds`, so its bump waits for one.
    """
    floored = {
        'versions:chart-floored': {
            'value': {
                'repository': 'https://charts.example.invalid/',
                'version': '1.0.0',
                'definitions': False,
                'floor': {'operator': '1.0', 'document': 'a section that states it'},
            }
        }
    }

    assert record.read_charts(ProjectFile(floored)) == ['floored']


def test_a_chart_the_script_reads_only_for_its_source_tree_is_recorded() -> None:
    """A chart whose version is a source tree's ref is read even when it renders nothing and has no floor.

    Cilium's carries a floor today, which would hide a record that forgot the
    tree: once the floor were dropped, a Cilium bump would leave the record
    as it was, and the bundle would keep describing the previous release.
    """
    (tree,) = pins.SOURCE_TREES
    tree_only = {
        f'versions:chart-{tree.chart}': {
            'value': {'repository': 'https://charts.example.invalid/', 'version': '1.0.0', 'definitions': False}
        }
    }

    assert record.read_charts(ProjectFile(tree_only)) == [tree.chart]


def test_the_cilium_source_tree_is_read_at_the_cilium_chart_version() -> None:
    """The chart installs no definitions, so the bundle would silently describe the wrong release.

    The tree's ref is derived from the chart pin rather than written beside it,
    so a chart bump moves the tree with it.
    """
    (tree,) = [tree for tree in pins.SOURCE_TREES if tree.repo == 'cilium/cilium']

    def pin(version: str) -> ChartPin:
        return ChartPin(
            name=tree.chart,
            repository='oci://registry.example.invalid/charts',
            version=version,
            digest=f'sha256:{"0" * 64}',
            definitions=False,
        )

    assert tree.ref(pin('1.2.3')) == 'v1.2.3'
    assert tree.ref(pin('9.9.9')) == 'v9.9.9'


FLOORED = ChartPin(
    name='cloudnative-pg',
    repository='https://charts.example.invalid/',
    version='0.29.0',
    digest=None,
    definitions=True,
    floor=Floor(operator='1.26', document='cluster-infra.md §1 item 5'),
)


@pytest.mark.parametrize('app_version', ['1.26', '1.26.0', '1.30.0', 'v1.26.1'])
def test_a_chart_whose_operator_clears_its_floor_passes(app_version: str) -> None:
    sources.check_floor(FLOORED, app_version)


@pytest.mark.parametrize('app_version', ['1.25.9', 'v1.20.1'])
def test_a_chart_whose_operator_is_below_its_floor_is_refused_by_name(app_version: str) -> None:
    """The floor is on the operator the chart declares, not on the chart's own version.

    `cloudnative-pg` 0.29.0 ships CNPG 1.30.0, so the version the check reads
    is the chart's `appVersion`, which the refusal names beside the document
    stating the floor.
    """
    with pytest.raises(sources.BelowFloor, match='versions:chart-cloudnative-pg') as refused:
        sources.check_floor(FLOORED, app_version)
    assert app_version in str(refused.value)
    assert 'cluster-infra.md §1 item 5' in str(refused.value)


def test_a_run_reads_every_source_from_the_pins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What a run fetches is what the block pins, end to end, with the network replaced.

    The operator version of every chart the script reads is read, and the
    floors checked against it, before anything is rendered, and is handed back
    by chart; the source tree is fetched at the ref its chart's pin names, the
    manifest through the digest-checked fetch, exactly the charts that render
    definitions are rendered, each from its pin, and the value paths of every
    chart pin are read, each from its pin, and handed back by chart.
    """
    config = with_version(project_config(), 'versions:chart-cilium', '9.9.9')
    project = ProjectFile(config)
    versions = Versions(project)
    calls: list[str] = []
    helm = tmp_path / 'helm'

    def app_version(_: Path, pin: ChartPin, *, workdir: Path) -> str:
        calls.append(f'app-version {pin.name}')
        return f'99.0.{len(calls)}'

    def tree(source: pins.SourceTree, ref: str) -> list[str]:
        calls.append(f'tree {source.repo}@{ref}')
        return []

    def manifest(pin: object) -> str:
        calls.append(f'manifest {pin}')
        return ''

    def render(_: Path, pin: ChartPin, *, workdir: Path, kube_version: str) -> str:
        calls.append(f'render {pin.name} {pin.version} for {kube_version}')
        return ''

    def value_paths(_: Path, pin: ChartPin, *, workdir: Path) -> ValuePaths:
        calls.append(f'values {pin.name} {pin.version}')
        return ValuePaths(paths=frozenset({pin.name}), free_form=frozenset())

    def find_helm() -> Path:
        return helm

    asked_for: list[str] = []

    def kube_version(*, talos: str) -> str:
        asked_for.append(talos)
        return 'v1.99.0'

    monkeypatch.setattr(sources, 'find_helm', find_helm)
    monkeypatch.setattr(sources, 'kube_version', kube_version)
    monkeypatch.setattr(sources, 'chart_value_paths', value_paths)
    monkeypatch.setattr(sources, 'chart_app_version', app_version)
    monkeypatch.setattr(sources, 'fetch_source_tree', tree)
    monkeypatch.setattr(cli, 'fetch_manifest', manifest)
    monkeypatch.setattr(sources, 'render_chart', render)

    _, declared, read_values = cli.collect_documents(tmp_path, project)

    charts = [versions.chart[name] for name in project.names(CHART)]
    read = record.read_charts(project)
    assert asked_for == [versions.talos]
    assert calls[: len(read)] == [f'app-version {name}' for name in read]
    assert declared == {name: f'99.0.{position}' for position, name in enumerate(read, start=1)}
    assert 'tree cilium/cilium@v9.9.9' in calls
    assert [call for call in calls if call.startswith('manifest')] == [
        f'manifest {versions.manifest[name]}' for name in project.names(MANIFEST)
    ]
    assert [call for call in calls if call.startswith('render')] == [
        f'render {chart.name} {chart.version} for v1.99.0' for chart in charts if chart.definitions
    ]
    assert [call for call in calls if call.startswith('values')] == [
        f'values {chart.name} {chart.version}' for chart in charts
    ]
    assert read_values == {
        chart.name: ValuePaths(paths=frozenset({chart.name}), free_form=frozenset()) for chart in charts
    }


def test_a_pinned_chart_is_fetched_from_where_its_pin_says() -> None:
    """An OCI chart by its digest-pinned reference, an HTTP chart by name within its repository."""
    digest = f'sha256:{"a" * 64}'
    oci = ChartPin(
        name='widget',
        repository='oci://registry.example.invalid/charts',
        version='1.2.3',
        digest=digest,
        definitions=True,
    )
    http = ChartPin(
        name='anvil', repository='https://charts.example.invalid/', version='4.5.6', digest=None, definitions=True
    )

    assert sources._chart_location(oci) == [  # pyright: ignore[reportPrivateUsage] -- the seam under test
        f'oci://registry.example.invalid/charts/widget@{digest}',
        '--version',
        '1.2.3',
    ]
    assert sources._chart_location(http) == [  # pyright: ignore[reportPrivateUsage] -- the seam under test
        'anvil',
        '--version',
        '4.5.6',
        '--repo',
        'https://charts.example.invalid/',
    ]


#: The bound on that child process: below the suite's per-case bound
#: (`pyproject.toml`), so a child that hangs fails as a `TimeoutExpired`
#: naming the command before the case's own bound fires, and several times
#: what an interpreter importing the script takes on a loaded machine.
IMPORT_RUN_TIMEOUT = 30


def test_update_crds_starts_when_the_sdk_does_not_import() -> None:
    """The script regenerates `sdks/crds`, so it is what repairs an SDK that no longer imports.

    It therefore imports nothing of the SDK, directly or through `kluster.lib`:
    run with `pulumi_crds` made unimportable, `--help` still answers.
    """
    broken = (
        'import sys; sys.modules["pulumi_crds"] = None; '
        'from kluster.scripts.update_crds import main; sys.exit(main(["--help"]))'
    )

    run = process_sessions.run([sys.executable, '-c', broken], text=True, timeout=IMPORT_RUN_TIMEOUT, check=False)

    assert run.returncode == 0, run.stderr
    assert '--project' in run.stdout


class Kept(logging.Handler):
    """A handler that keeps every record it is handed, and remembers being closed."""

    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []
        self.closed: bool = False

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())

    def close(self) -> None:
        self.closed = True
        super().close()


def logging_state() -> list[tuple[str, int, bool, bool, list[logging.Handler]]]:
    """The root logger's and the package logger's level, propagation, disabled flag and handlers."""
    return [
        (logger.name, logger.level, logger.propagate, logger.disabled, list(logger.handlers))
        for logger in (logging.getLogger(), logging.getLogger(cli.LOG_NAME))
    ]


def test_a_run_leaves_the_process_logging_as_it_found_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The run prints its lines, and afterwards every handler, level and logger of the process is as it was.

    `main` runs inside the test process, as it can inside any other: a handler
    it closed -- a test run's log file -- would drop every later record, a
    propagation it switched off would keep the package's records from the root
    for good, and a logger made before it and disabled would go quiet.
    """
    _ = stand_ins(tmp_path, monkeypatch)
    project = project_dir(tmp_path)
    rendered = tmp_path / 'rendered.yaml'
    _ = rendered.write_text(CRD)
    made_before = logging.getLogger('kluster.scripts.credentials.made_before_update_crds')
    kept = Kept()
    root = logging.getLogger()
    root.addHandler(kept)
    try:
        before = logging_state()

        code = cli.main(
            ['--project', str(project / 'Pulumi.yaml'), '--from-bundle', str(rendered), '--bundle', str(tmp_path / 'o')]
        )

        assert code == 0
        assert capsys.readouterr().out, 'the run reported nothing'
        assert logging_state() == before
        assert not kept.closed
        assert not made_before.disabled
        logging.getLogger(f'{cli.LOG_NAME}.after').warning('logged after the run')
        made_before.warning('logged by a logger made before it')
        assert kept.messages[-2:] == ['logged after the run', 'logged by a logger made before it']
    finally:
        root.removeHandler(kept)
        made_before.disabled = False


def written_under_a_bar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, logged: Callable[[], None]) -> list[str]:
    """Every line `tqdm.write` was handed during a run in which `logged` ran while a progress bar was drawn.

    `tqdm.write` clears the bars, prints the line and draws them again; a
    handler that prints to the stream itself puts the line in the middle of
    the bar. The bar is drawn, and `logged` run, from inside the selection
    step of a run that reads a rendered bundle and writes nothing else.
    """
    _ = stand_ins(tmp_path, monkeypatch)
    project = project_dir(tmp_path)
    rendered = tmp_path / 'rendered.yaml'
    _ = rendered.write_text(CRD)
    written: list[str] = []
    write = tqdm.write

    def recording_write(s: str, file: TextIO | None = None, end: str = '\n', nolock: bool = False) -> None:
        written.append(s)
        write(s, file=file, end=end, nolock=nolock)

    select_crds = sources.select_crds

    def select_under_a_bar(documents: Iterable[str]) -> list[sources.Definition]:
        with tqdm(total=1, desc='a bar') as bar:
            logged()
            _ = bar.update()
        return select_crds(documents)

    monkeypatch.setattr(tqdm, 'write', staticmethod(recording_write))
    monkeypatch.setattr(sources, 'select_crds', select_under_a_bar)

    code = cli.main(
        ['--project', str(project / 'Pulumi.yaml'), '--from-bundle', str(rendered), '--bundle', str(tmp_path / 'o')]
    )

    assert code == 0
    return written


def test_a_line_the_package_logs_under_a_progress_bar_goes_through_tqdms_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A line a module of the package logs while a bar is drawn is handed to `tqdm.write`, formatted as the console formats it.

    The record is a sibling module's, a child of the package logger, which
    does not propagate, so redirecting the root logger alone would not reach
    it.
    """
    written = written_under_a_bar(tmp_path, monkeypatch, lambda: sources.log.info('logged under a bar'))

    lines = [line for line in written if 'logged under a bar' in line]
    assert [line.split(' ', 3)[3] for line in lines] == ['INFO: logged under a bar']
    assert [line for line in capsys.readouterr().out.splitlines() if 'logged under a bar' in line] == lines


def test_a_warning_from_outside_the_package_under_a_progress_bar_goes_through_tqdms_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A library's warning logged while a bar is drawn is handed to `tqdm.write` as well.

    The record propagates to the root logger, which the console gives no
    handler, and which is redirected beside the package logger: in a process
    with no handler of its own, the record would otherwise print through
    `logging.lastResort`, straight to stderr.
    """
    library = logging.getLogger('a_library_beside_update_crds')

    written = written_under_a_bar(tmp_path, monkeypatch, lambda: library.warning('a library warned under a bar'))

    assert len([line for line in written if 'a library warned under a bar' in line]) == 1


def _helm_printing(printed: str) -> Callable[..., str]:
    """A stand-in for `sources._helm` that runs nothing and prints `printed`."""

    def helm(*_args: object, **_kwargs: object) -> str:
        return printed

    return helm


_A_PIN = ChartPin(
    name='widgets',
    repository='oci://registry.example.invalid/charts',
    version='1.0.0',
    digest=f'sha256:{"0" * 64}',
    definitions=False,
)


def test_a_chart_that_declares_no_app_version_is_refused_by_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, '_helm', _helm_printing('name: widgets\nversion: 1.0.0\n'))

    with pytest.raises(sources.SourceError) as refused:
        _ = sources.chart_app_version(tmp_path / 'helm', _A_PIN, workdir=tmp_path)
    assert refused.value.reason is sources.Malformed.NO_APP_VERSION


def test_a_chart_that_unpacks_into_no_chart_is_refused_with_the_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, '_helm', _helm_printing(''))

    with pytest.raises(sources.SourceError) as refused:
        _ = sources.chart_value_paths(tmp_path / 'helm', _A_PIN, workdir=tmp_path)
    assert (refused.value.reason, refused.value.count) == (sources.Malformed.CHART_COUNT, 0)


def test_a_stack_file_with_no_config_block_overrides_nothing(tmp_path: Path) -> None:
    """What `pulumi stack init` writes before any `config set`: a salt and no block."""
    stack = tmp_path / 'Pulumi.fresh.yaml'
    _ = stack.write_text('encryptionsalt: v1:abc\n')

    assert sources.read_config(stack, required=False) == {}
    with pytest.raises(sources.SourceError) as refused:
        _ = sources.read_config(stack)
    assert refused.value.reason is sources.Malformed.NO_CONFIG


# -- renovate's managers on the block ---------------------------------------------

#: What `renovate.json5` reads the block with, one pattern per manager, spelled
#: as Python spells the pattern; `as_renovate_spells_it` turns each into the
#: line the file holds.
HTTP_CHART_MATCH_STRING = (
    r'versions:chart-(?<depName>[\w-]+):\s+value:\s+repository: (?<registryUrl>https://\S+)'
    r'\s+version: (?<currentValue>\S+)'
)
OCI_CHART_MATCH_STRING = (
    r'versions:chart-(?<depName>[\w-]+):\s+value:\s+repository: oci://(?<registry>\S+)'
    r'\s+version: (?<currentValue>\S+)\s+digest: (?<currentDigest>sha256:[0-9a-f]{64})'
)
MANIFEST_MATCH_STRING = (
    r'versions:manifest-[\w-]+:\s+value:\s+repository: (?<depName>[\w.-]+/[\w.-]+)'
    r'\s+release: (?<currentValue>\S+)\s+asset: \S+\s+sha256: (?<currentDigest>[0-9a-f]{64})'
)
SOURCE_MATCH_STRING = (
    r'versions:source-[\w-]+:\s+value:\s+repository: (?<depName>[\w.-]+/[\w.-]+)'
    r'\s+tag: (?<currentValue>\S+)\s+commit: (?<currentDigest>[0-9a-f]{40})'
)


def managers() -> list[str]:
    """Each `customManagers` entry of `renovate.json5` that reads `Pulumi.yaml`, as text.

    An entry is cut at the next `customType:`, since a template may carry the
    braces a brace scan would cut at.
    """
    config = (ROOT / 'renovate.json5').read_text()
    block = config[config.index('customManagers: [') : config.index('customDatasources: {')]
    return [entry for entry in block.split('customType:')[1:] if "'/^Pulumi\\\\.yaml$/'" in entry]


def manager(pattern: str) -> str:
    """The one manager entry holding `pattern`."""
    (entry,) = [entry for entry in managers() if as_renovate_spells_it(pattern) in entry]
    return entry


def test_the_http_chart_manager_reads_every_http_chart_pin_and_nothing_else() -> None:
    """The chart, its repository and its version, from one match, through the Helm data source."""
    text = (ROOT / 'Pulumi.yaml').read_text()
    versions = Versions(ProjectFile(project_config()))
    entry = manager(HTTP_CHART_MATCH_STRING)

    found = {
        match['depName']: (match['registryUrl'], match['currentValue'])
        for match in as_python_spells_it(HTTP_CHART_MATCH_STRING).finditer(text)
    }
    expected = {
        name: (pin.repository, pin.version)
        for name in ProjectFile(project_config()).names(CHART)
        if not (pin := versions.chart[name]).oci
    }
    assert expected
    assert found == expected
    assert scalar(entry, 'datasourceTemplate') == 'helm'


def test_the_oci_chart_manager_reads_every_oci_chart_pin_and_nothing_else() -> None:
    """The version and the digest from one match, through the docker data source, so a bump moves both.

    The package is the reference Helm pulls: the registry path with the
    chart's name, which is the key's `<name>`, appended.
    """
    text = (ROOT / 'Pulumi.yaml').read_text()
    versions = Versions(ProjectFile(project_config()))
    entry = manager(OCI_CHART_MATCH_STRING)

    found = {
        match['depName']: (f'{match["registry"]}/{match["depName"]}', match['currentValue'], match['currentDigest'])
        for match in as_python_spells_it(OCI_CHART_MATCH_STRING).finditer(text)
    }
    expected = {
        name: (f'{pin.repository.removeprefix("oci://")}/{name}', pin.version, pin.digest)
        for name in ProjectFile(project_config()).names(CHART)
        if (pin := versions.chart[name]).oci
    }
    assert expected
    assert found == expected
    assert scalar(entry, 'packageNameTemplate') == '{{{registry}}}/{{{depName}}}'
    assert scalar(entry, 'datasourceTemplate') == 'docker'


def test_the_manifest_manager_moves_the_release_and_its_digest_in_one_match() -> None:
    """Apart, a release bump would land with a digest the fetch then refuses."""
    text = (ROOT / 'Pulumi.yaml').read_text()
    versions = Versions(ProjectFile(project_config()))
    entry = manager(MANIFEST_MATCH_STRING)

    found = [
        (match['depName'], match['currentValue'], match['currentDigest'])
        for match in as_python_spells_it(MANIFEST_MATCH_STRING).finditer(text)
    ]
    expected = [
        ((pin := versions.manifest[name]).repository, pin.release, pin.sha256)
        for name in ProjectFile(project_config()).names(MANIFEST)
    ]
    assert expected
    assert found == expected
    assert scalar(entry, 'datasourceTemplate') == 'github-release-attachments'


def test_the_source_manager_moves_the_tag_and_its_commit_in_one_match() -> None:
    """The tag is the version and the commit its digest, so a bump moves both, through the tags data source.

    Apart, a bump would land with the files fetched at the commit before it.
    """
    text = (ROOT / 'Pulumi.yaml').read_text()
    versions = Versions(ProjectFile(project_config()))
    entry = manager(SOURCE_MATCH_STRING)

    found = [
        (match['depName'], match['currentValue'], match['currentDigest'])
        for match in as_python_spells_it(SOURCE_MATCH_STRING).finditer(text)
    ]
    expected = [
        ((pin := versions.source[name]).repository, pin.tag, pin.commit)
        for name in ProjectFile(project_config()).names(SOURCE)
    ]
    assert expected
    assert found == expected
    assert scalar(entry, 'datasourceTemplate') == 'github-tags'


#: The data sources the block's in-cluster pins are read through: the two chart
#: managers', the manifest manager's, the source manager's and the image
#: manager's.
IN_CLUSTER_DATASOURCES = {'helm', 'docker', 'github-release-attachments', 'github-tags'}


def in_cluster_rule(rules: list[str]) -> int:
    """The index of the rule that groups the block's in-cluster pins: by the file, not by a dependency.

    Its group is shared: the `kubeseal` rule names it too, so the slug alone
    does not find it.
    """
    (found,) = [
        index
        for index, rule in enumerate(rules)
        if scalar(rule, 'groupSlug') == 'in-cluster' and listed(rule, 'matchFileNames') == ['Pulumi.yaml']
    ]
    return found


def own_slug(rules: list[str], index: int) -> str:
    """The group slug the rule at `index` sets, which it has to set: the slug is the branch."""
    slug = scalar(rules[index], 'groupSlug')
    assert slug is not None, f'the rule sets no groupSlug:\n{rules[index]}'
    return slug


def sibling_slugs(rules: list[str], index: int) -> set[str]:
    """The group slug of every other rule that sets one: a group of its own is a slug none of these is."""
    return {slug for position, rule in enumerate(rules) if position != index and (slug := scalar(rule, 'groupSlug'))}


def test_the_in_cluster_rule_groups_what_the_block_managers_read() -> None:
    """The group the chart, manifest, source and in-cluster image bumps travel in.

    Matched by the file the managers read and the data sources they read
    through. The gateway's root filesystems are images in the same file, so
    the rule that takes them into their own group has to sit after this one:
    the last matching rule wins a field. Nothing goes red in renovate itself
    when this breaks -- renovate reads its configuration from the default
    branch -- so it is held here.
    """
    config = (ROOT / 'renovate.json5').read_text()
    rules = package_rules(config)
    in_cluster = in_cluster_rule(rules)
    (gateway,) = [index for index, rule in enumerate(rules) if scalar(rule, 'groupSlug') == 'gateway-rootfs']
    rule = rules[in_cluster]

    assert listed(rule, 'matchFileNames') == ['Pulumi.yaml']
    assert set(listed(rule, 'matchDatasources')) == IN_CLUSTER_DATASOURCES
    read_through = {
        scalar(entry, 'datasourceTemplate')
        for pattern in (HTTP_CHART_MATCH_STRING, OCI_CHART_MATCH_STRING, MANIFEST_MATCH_STRING, SOURCE_MATCH_STRING)
        for entry in [manager(pattern)]
    }
    assert read_through <= IN_CLUSTER_DATASOURCES
    assert in_cluster < gateway


# -- the pinned Helm ----------------------------------------------------------


def on_path(monkeypatch: pytest.MonkeyPatch, directory: Path, *, reports: str | None) -> Path:
    """`PATH` set to `directory` alone, holding a `helm` that reports `reports` as its version, or none when `None`."""
    monkeypatch.setenv('PATH', str(directory))
    helm = directory / sources.HELM
    if reports is not None:
        _ = helm.write_text(f'#!/bin/sh\nprintf %s {reports}\n')
        helm.chmod(0o755)
    return helm


def test_find_helm_takes_the_pinned_release_off_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    helm = on_path(monkeypatch, tmp_path, reports=sources.pinned_helm_version())

    assert sources.find_helm() == helm


def test_find_helm_refuses_another_release_by_the_version_it_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host's Helm 4, found on `PATH` by a run outside `mise x`, renders nothing."""
    _ = on_path(monkeypatch, tmp_path, reports='v4.0.0')

    with pytest.raises(sources.NotThePinnedHelm) as refused:
        _ = sources.find_helm()
    assert refused.value.found == 'v4.0.0'


def test_find_helm_refuses_a_path_without_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ = on_path(monkeypatch, tmp_path, reports=None)

    with pytest.raises(sources.NotThePinnedHelm) as refused:
        _ = sources.find_helm()
    assert refused.value.found is None


def test_the_pin_is_read_from_a_table_as_from_a_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`mise.toml` writes a pin as a version or as a table carrying one, and both name the same release."""
    monkeypatch.setattr(sources.workstation, 'repo_root', lambda: tmp_path)
    mise_toml = tmp_path / 'mise.toml'

    _ = mise_toml.write_text('[tools]\nhelm = "3.1.4"\n')
    as_version = sources.pinned_helm_version()
    _ = mise_toml.write_text('[tools]\nhelm = { version = "3.1.4" }\n')

    assert sources.pinned_helm_version() == as_version == 'v3.1.4'


@pytest.mark.parametrize('entry', ['{ url = "https://example.invalid/helm.tar.gz" }', '3', 'false'])
def test_a_pin_of_another_shape_is_refused_by_reason(
    entry: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources.workstation, 'repo_root', lambda: tmp_path)
    _ = (tmp_path / 'mise.toml').write_text(f'[tools]\nhelm = {entry}\n')

    with pytest.raises(sources.SourceError) as refused:
        _ = sources.pinned_helm_version()
    assert refused.value.reason is sources.Malformed.NO_HELM_VERSION


#: How long installing the provider plugin may take before the case fails
#: naming the command: a stop-loss, which nothing asserts on. The download and
#: the unpacking took a couple of seconds.
PLUGIN_TIMEOUT = 240

#: The line Go's build information carries for the Helm SDK module a binary
#: was built with: its major in the module path, and its release.
HELM_DEPENDENCY = re.compile(rb'\ndep\thelm\.sh/helm/v(\d+)\t(v[^\t\n]+)')


@pytest.mark.skipif(shutil.which('pulumi') is None, reason='the pinned pulumi CLI is not on PATH')
@pytest.mark.timeout(PLUGIN_TIMEOUT + 30)
def test_the_helm_pin_is_the_release_the_kubernetes_provider_renders_with(tmp_path: Path) -> None:
    """The Helm `update_crds` renders with is the Helm SDK the cluster's charts are rendered with.

    The cluster's charts are rendered inside the kubernetes provider, by the
    Helm SDK its plugin was built with. The plugin is the release the locked
    `pulumi-kubernetes` registers, installed into a `PULUMI_HOME` of the
    case's own, and the SDK's release is read out of the plugin's Go build
    information, which the binary carries as text: no Go toolchain reads it.
    A `pulumi-kubernetes` bump that embeds another release is red here until
    `mise.toml`'s `helm` and `mise.lock` have moved to it, which renovate does
    not do (the pin's comment).
    """
    # The plugin the SDK registers, by the field the engine resolves it from.
    registered = json.loads((resources.files('pulumi_kubernetes') / 'pulumi-plugin.json').read_text())
    provider = str(registered['version'])
    env = scratch_projects.scrubbed(os.environ) | scratch_projects.cli_directories(tmp_path)
    home = Path(env['PULUMI_HOME'])
    try:
        installed = process_sessions.run(
            ['pulumi', '--non-interactive', 'plugin', 'install', 'resource', 'kubernetes', provider],
            env=env,
            text=True,
            timeout=PLUGIN_TIMEOUT,
        )
        assert installed.returncode == 0, installed.stderr
        plugin = home / 'plugins' / f'resource-kubernetes-v{provider}' / 'pulumi-resource-kubernetes'
        # Mapped rather than read: the binary is a couple of hundred megabytes.
        with plugin.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as binary:
            embedded = {match[2].decode() for match in HELM_DEPENDENCY.finditer(binary)}
    finally:
        # Unpacked, the plugin is hundreds of megabytes: gone with the case.
        shutil.rmtree(home, ignore_errors=True)

    assert embedded == {sources.pinned_helm_version()}, (
        f'pulumi-kubernetes {provider} renders with Helm {", ".join(sorted(embedded)) or "(none found)"}; '
        "move mise.toml's helm to it and run `mise lock helm`"
    )


#: A chart of the case's own: one definition, templated, whose description
#: names the Kubernetes release the chart was rendered for, and a floor on that
#: release in its `Chart.yaml`, as five of the pinned charts carry.
PROBE_CHART = {
    'Chart.yaml': 'apiVersion: v2\nname: probe\nversion: 0.1.0\nappVersion: 1.2.3\nkubeVersion: ">=1.29.0-0"\n',
    'values.yaml': 'widgets:\n  enabled: true\n',
    'templates/crd.yaml': """\
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: widgets.example.com
spec:
  group: example.com
  names:
    kind: Widget
    plural: widgets
  scope: Namespaced
  versions:
    - name: v1
      served: true
      storage: true
      schema:
        openAPIV3Schema:
          type: object
          description: rendered for {{ .Capabilities.KubeVersion.Version }}
""",
}


@pytest.fixture
def probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[ChartPin]:
    """`PROBE_CHART`, pinned in a Helm repository the case serves from `127.0.0.1`."""
    # A proxy the test run's environment names would be asked for the loopback.
    monkeypatch.setenv('no_proxy', '127.0.0.1')
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    with helm_repository.served(tmp_path / 'repository', PROBE_CHART) as repository:
        yield ChartPin(name='probe', repository=repository, version='0.1.0', digest=None, definitions=True)


def talosctl_naming(directory: Path, monkeypatch: pytest.MonkeyPatch, *, release: str, images: str) -> None:
    """A `talosctl` in `directory`, ahead of the rest of `PATH`, of the Talos `release`, that lists `images` by default."""
    directory.mkdir()
    talosctl = directory / sources.TALOSCTL
    _ = talosctl.write_text(
        f'#!/bin/sh\nif [ "$1" = version ]; then printf \'Client:\\nTalos %s\\n\' {release}; exit 0; fi\n'
        f"cat <<'EOF'\n{images}EOF\n"
    )
    talosctl.chmod(0o755)
    monkeypatch.setenv('PATH', f'{directory}{os.pathsep}{os.environ["PATH"]}')


#: The Talos release the stand-in cases name as the fleet's.
FLEET = 'v1.13.9'


def rendered_for(helm: Path, pin: ChartPin, workdir: Path, kube_version: str) -> str:
    """The release `PROBE_CHART`'s one definition says it was rendered for."""
    (crd,) = sources.select_crds([sources.render_chart(helm, pin, workdir=workdir, kube_version=kube_version)])
    return str(crd.document['spec']['versions'][0]['schema']['openAPIV3Schema']['description'])


def test_the_pinned_helm_pulls_a_chart_and_reads_it(probe: ChartPin, tmp_path: Path) -> None:
    """The binary on the gate's `PATH` is the pinned Helm, and pulls and reads a chart as the script asks it to."""
    _ = pinned_tools.located(sources.HELM)
    helm = sources.find_helm()

    assert sources.chart_app_version(helm, probe, workdir=tmp_path / 'app-version') == '1.2.3'
    assert sources.chart_value_paths(helm, probe, workdir=tmp_path / 'values').accepts(('widgets', 'enabled'))


def test_a_chart_renders_for_the_release_talosctl_names(
    probe: ChartPin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The release is `talosctl`'s and nobody else's: a stand-in naming another is the one the chart sees.

    Rendered with no release named, the chart sees the one the Helm binary was
    built with, which is no cluster's.
    """
    _ = pinned_tools.located(sources.HELM)
    helm = sources.find_helm()
    talosctl_naming(
        tmp_path / 'bin',
        monkeypatch,
        release=FLEET,
        images='registry.k8s.io/etcd:v3.6.0\nregistry.k8s.io/kube-apiserver:v1.31.7\n',
    )

    kube_version = sources.kube_version(talos=FLEET)

    assert kube_version == 'v1.31.7'
    assert rendered_for(helm, probe, tmp_path / 'render', kube_version) == 'rendered for v1.31.7'


def test_a_chart_renders_for_the_release_the_pinned_talos_defaults_to(probe: ChartPin, tmp_path: Path) -> None:
    """The pinned `talosctl`'s listing names a release, and the pinned Helm renders a floored chart for it."""
    _ = pinned_tools.located(sources.HELM)
    _ = pinned_tools.located(sources.TALOSCTL)

    kube_version = sources.kube_version(talos=Versions(sources.read_project(ROOT / 'Pulumi.yaml')).talos)

    assert rendered_for(sources.find_helm(), probe, tmp_path / 'render', kube_version) == f'rendered for {kube_version}'


def test_a_listing_without_the_api_server_is_refused_by_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    talosctl_naming(tmp_path / 'bin', monkeypatch, release=FLEET, images='registry.k8s.io/etcd:v3.6.0\n')

    with pytest.raises(sources.SourceError) as refused:
        _ = sources.kube_version(talos=FLEET)
    assert refused.value.reason is sources.Malformed.NO_KUBE_APISERVER


def test_kube_version_refuses_another_talos_release_by_the_one_it_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host's own `talosctl`, found on `PATH` by a run outside `mise x`, names its own release's Kubernetes."""
    talosctl_naming(
        tmp_path / 'bin',
        monkeypatch,
        release='v1.12.0',
        images='registry.k8s.io/kube-apiserver:v1.35.0\n',
    )

    with pytest.raises(sources.NotTheFleetsTalosctl) as refused:
        _ = sources.kube_version(talos=FLEET)
    assert refused.value.found == 'v1.12.0'


def test_a_path_without_talosctl_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('PATH', str(tmp_path))

    with pytest.raises(sources.NotTheFleetsTalosctl) as refused:
        _ = sources.kube_version(talos=FLEET)
    assert refused.value.found is None


def test_the_cilium_chart_travels_alone() -> None:
    """A Cilium bump replaces every node's datapath, so it is a pull request of its own, as Talos's is.

    The rule names the chart pin's dependency, which the OCI chart manager
    takes from the key's `<name>`, and sits after the in-cluster rule, which
    matches the same pin by file and data source: the last matching rule wins
    a field. No later rule that sets a group may reach it. Renovate reads its
    configuration from the default branch, so nothing goes red there when
    this breaks.
    """
    config = (ROOT / 'renovate.json5').read_text()
    rules = package_rules(config)
    versions = Versions(ProjectFile(project_config()))
    in_cluster = in_cluster_rule(rules)
    (cilium,) = [index for index, rule in enumerate(rules) if 'cilium' in listed(rule, 'matchDepNames')]
    rule = rules[cilium]

    assert versions.chart['cilium'].oci
    assert listed(rule, 'matchDepNames') == ['cilium']
    assert listed(rule, 'matchFileNames') == ['Pulumi.yaml']
    assert own_slug(rules, cilium) not in sibling_slugs(rules, cilium)
    assert in_cluster < cilium
    presents = {
        'matchDepNames': ('cilium',),
        'matchPackageNames': ('quay.io/cilium/charts/cilium',),
        'matchFileNames': ('Pulumi.yaml',),
        'matchDatasources': ('docker',),
        'matchManagers': ('custom.regex', 'regex'),
    }
    for later in rules[cilium + 1 :]:
        if scalar(later, 'groupName') is None and scalar(later, 'groupSlug') is None:
            continue
        assert not reaches(later, presents), f'a later rule regroups the Cilium chart:\n{later}'


def test_the_mise_action_rule_outranks_the_github_actions_group() -> None:
    """Order is what puts `jdx/mise-action` in its own group, so order is held here.

    `packageRules` are applied in the order they are written and the last match
    wins a given field, so the rule naming the dependency has to come after the
    rule matching its manager. Reordered, the dependency returns to the actions
    group and nothing goes red: renovate reads its configuration from the
    default branch, so no check on a pull request can see it.

    Held as text, the way the manager pattern above is, because there is no
    JSON5 parser here. Each substring is written exactly once, which the test
    states rather than assumes.
    """
    config = (ROOT / 'renovate.json5').read_text()

    assert config.count("'github-actions'") == 1
    assert config.count("'jdx/mise-action'") == 1

    assert config.index("'jdx/mise-action'") > config.index("'github-actions'")


def test_the_kubernetes_provider_rule_outranks_the_python_group() -> None:
    """The same order rule, for the rule that takes `pulumi-kubernetes` out of the python group.

    The pep621 manager reads the pin, so the rule naming the dependency has to
    come after the rule matching that manager; reordered, the provider bump
    rides in the python group again, where a bump waiting on a regeneration
    holds every other library bump red, and nothing goes red here for it.
    Each rule is found by what it matches, so the dependency's name written
    elsewhere -- the manager on the `packages:` block names it too -- is no
    second candidate.
    """
    rules = package_rules((ROOT / 'renovate.json5').read_text())

    (python,) = [index for index, rule in enumerate(rules) if 'pep621' in listed(rule, 'matchManagers')]
    (provider,) = [index for index, rule in enumerate(rules) if 'pulumi-kubernetes' in listed(rule, 'matchDepNames')]

    assert provider > python
    assert own_slug(rules, provider) not in sibling_slugs(rules, provider)


# -- the bundle -------------------------------------------------------------------


#: The repository's own bundle, at the path its `packages:` entry names.
BUNDLE = sources.bundle_path(ROOT / 'Pulumi.yaml')


def test_the_bundle_is_where_the_packages_entry_names_it() -> None:
    """The script writes the manifest `pulumi install` reads, so it reads the path from the same entry."""
    assert BUNDLE.is_file()


def test_the_bundle_path_is_the_one_the_entry_names(tmp_path: Path) -> None:
    """Relative to the project, whatever the entry names: the script holds no path of its own."""
    project = tmp_path / 'Pulumi.yaml'
    entry = {'source': 'kubernetes', 'extensions': ['name=crds', 'crd-manifest=elsewhere/definitions.yaml']}
    _ = project.write_text(json.dumps({'name': 'p', 'packages': {'crds': entry}}))

    assert sources.bundle_path(project) == tmp_path / 'elsewhere/definitions.yaml'


@pytest.mark.parametrize(
    ('packages', 'reason', 'count'),
    [
        ({}, sources.Malformed.NO_PACKAGES_ENTRY, None),
        ({'crds': {'source': 'kubernetes', 'version': '1.0.0'}}, sources.Malformed.NO_PACKAGES_ENTRY, None),
        ({'crds': {'source': 'kubernetes', 'extensions': ['name=crds']}}, sources.Malformed.MANIFEST_COUNT, 0),
        (
            {'crds': {'source': 'kubernetes', 'extensions': ['crd-manifest=a.yaml', 'crd-manifest=b.yaml']}},
            sources.Malformed.MANIFEST_COUNT,
            2,
        ),
    ],
)
def test_a_project_whose_entry_names_no_one_manifest_is_refused_by_name(
    tmp_path: Path, packages: dict[str, object], reason: sources.Malformed, count: int | None
) -> None:
    project = tmp_path / 'Pulumi.yaml'
    _ = project.write_text(json.dumps({'name': 'p', 'packages': packages}))

    with pytest.raises(sources.SourceError) as refused:
        _ = sources.bundle_path(project)
    assert (refused.value.reason, refused.value.count) == (reason, count)


def test_the_committed_bundle_is_the_scripts_own_output() -> None:
    """Selecting from the committed bundle and dumping it again gives back the same text.

    The bundle is the one input of the SDK's generation, and what keeps it
    honest is that it has one writer: definitions out of the order the
    selection writes them in, a `status` left in, a definition of a dropped
    group restored, or text laid out other than the dumper lays it out, is not
    a fixed point of the selection. A value edited in the dumper's own layout
    is one, and no offline check reaches it: `test_conventions` holds the
    resources the SDK carries to the bundle's, not their fields.
    """
    text = BUNDLE.read_text()

    assert sources.dump_bundle(sources.select_crds([text])) == text, (
        'packages/crds/crds.yaml is not what update_crds writes; run `mise x -- uv run update_crds`'
    )


def test_the_bundle_is_parsed_and_emitted_by_libyaml() -> None:
    """`_yaml()` gets ruamel's C parser and emitter, which `YAML(typ='safe')` drops without a word.

    The pure-Python parser takes seconds over the bundle, and the pure emitter
    lays it out other than the committed bundle is laid out, so a dependency
    change that lost `ruamel.yaml.clib` would show as a slow run and a bundle
    that is no longer the script's own output; this names it instead.
    """
    yaml = sources._yaml()  # pyright: ignore[reportPrivateUsage] -- the seam under test
    # The classes `YAML` chooses between are untyped, and `main` re-exports the
    # C ones -- `None` when the extension does not import -- without `__all__`.
    c_parser: object = ruamel_yaml_main.CParser  # pyright: ignore[reportPrivateImportUsage, reportUnknownMemberType, reportUnknownVariableType]
    c_emitter: object = ruamel_yaml_main.CEmitter  # pyright: ignore[reportPrivateImportUsage, reportUnknownMemberType, reportUnknownVariableType]
    parser: object = yaml.Parser  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    emitter: object = yaml.Emitter  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]

    assert c_parser is not None, 'ruamel.yaml.clib does not import: the `ruamel-yaml[oldlibyaml]` dependency is missing'
    assert parser is c_parser
    assert emitter is c_emitter


#: The Cilium kinds only the agent writes, whose schemas carry hyphenated
#: property names the extension's generator takes since pulumi-kubernetes
#: 4.34.2 (pulumi/pulumi-kubernetes#4611).
AGENT_WRITTEN_CILIUM = (
    'ciliumendpoints.cilium.io',
    'ciliumendpointslices.cilium.io',
    'ciliumidentities.cilium.io',
    'ciliumnodes.cilium.io',
)


def test_the_bundle_carries_the_agent_written_cilium_kinds() -> None:
    """Nothing declares these four, and the bundle carries them like every definition its sources ship.

    The bundle is the cluster's definitions as the pins render them, not a
    list of what the stacks happen to use, so a kind is missing from it only
    by a rule `select_crds` states. None names these.
    """
    names = {crd.name for crd in sources.select_crds([BUNDLE.read_text()])}

    assert [name for name in AGENT_WRITTEN_CILIUM if name not in names] == []


# -- the regeneration ---------------------------------------------------------------

#: A stand-in for a tool the regeneration runs: it appends what it was asked
#: and from where to the log `FAKE_LOG` names, does what the real `pulumi
#: install` does to `pyproject.toml` -- rewrites it -- and exits with
#: `FAKE_EXIT`.
FAKE_TOOL = """#!{python}
import json, os, pathlib, sys
name = pathlib.Path(sys.argv[0]).name
with open(os.environ['FAKE_LOG'], 'a') as log:
    log.write(json.dumps({{
        'tool': name,
        'argv': sys.argv[1:],
        'cwd': os.getcwd(),
        'backend': os.environ.get('PULUMI_BACKEND_URL'),
    }}) + '\\n')
if name == 'pulumi':
    pathlib.Path('pyproject.toml').write_text('[tool.uv.sources]\\nrewritten = true\\n')
sys.exit(int(os.environ.get('FAKE_EXIT', '0')))
"""

PROJECT = """\
name: project
packages:
  crds:
    source: kubernetes
    version: 1.0.0
    extensions:
      - name=crds
      - crd-manifest=packages/crds/crds.yaml
"""

PYPROJECT = '[project]\nname = "project"\n'


def stand_ins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """`pulumi` and `uv` stand-ins first on `PATH`, and the log they write: the bin directory and the log."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    for tool in ('pulumi', 'uv'):
        script = bin_dir / tool
        _ = script.write_text(FAKE_TOOL.format(python=sys.executable))
        script.chmod(0o755)
    log = tmp_path / 'tools.log'
    monkeypatch.setenv('FAKE_LOG', str(log))
    monkeypatch.setenv('PATH', f'{bin_dir}{os.pathsep}{os.environ["PATH"]}')
    # Whatever backend the caller's environment names is not the one the run uses.
    monkeypatch.setenv('PULUMI_BACKEND_URL', 'postgres://the-callers-backend.invalid/state')
    return bin_dir, log


def runs(log: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def project_dir(tmp_path: Path) -> Path:
    project = tmp_path / 'project'
    (project / 'packages/crds').mkdir(parents=True)
    _ = (project / 'Pulumi.yaml').write_text(PROJECT)
    _ = (project / 'pyproject.toml').write_text(PYPROJECT)
    return project


def test_generate_runs_pulumi_install_on_a_backend_of_its_own_then_relocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`pulumi install` from the project, offline of any backend the caller's environment names, then `uv lock`.

    The backend it is handed is an empty `file://` directory under the run's
    working directory: with no backend logged in, the CLI in an agent's
    environment signs up a Pulumi Cloud account to answer a package lookup.
    `pyproject.toml` comes back byte for byte, since the rewrite `pulumi
    install` makes of it is not part of a regeneration.
    """
    bin_dir, log = stand_ins(tmp_path, monkeypatch)
    project = project_dir(tmp_path)
    workdir = tmp_path / 'work'
    workdir.mkdir()

    cli.generate(project / 'Pulumi.yaml', pulumi=bin_dir / 'pulumi', workdir=workdir)

    install, lock = runs(log)
    assert install['tool'] == 'pulumi'
    assert install['argv'] == ['--non-interactive', 'install', '--no-dependencies', '--no-plugins']
    assert install['cwd'] == str(project)
    assert install['backend'] == (workdir / 'backend').as_uri()
    assert lock['tool'] == 'uv'
    assert lock['argv'] == ['lock']
    assert lock['cwd'] == str(project)
    assert (project / 'pyproject.toml').read_text() == PYPROJECT


def test_a_failed_install_leaves_pyproject_as_it_was_and_locks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, log = stand_ins(tmp_path, monkeypatch)
    monkeypatch.setenv('FAKE_EXIT', '1')
    project = project_dir(tmp_path)
    workdir = tmp_path / 'work'
    workdir.mkdir()

    with pytest.raises(subprocess.CalledProcessError):
        cli.generate(project / 'Pulumi.yaml', pulumi=bin_dir / 'pulumi', workdir=workdir)

    assert [run['tool'] for run in runs(log)] == ['pulumi']
    assert (project / 'pyproject.toml').read_text() == PYPROJECT


def test_a_run_with_no_pulumi_on_path_is_refused_before_it_reads_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The render is minutes of network a missing CLI would throw away, so the CLI is asked for first."""
    monkeypatch.setenv('PATH', str(tmp_path))
    missing = tmp_path / 'no-such-project.yaml'

    with pytest.raises(cli.NoPulumi):
        _ = cli.main(['--project', str(missing)])


def test_a_run_from_a_bundle_writes_the_selection_where_the_entry_names_it_and_regenerates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--from-bundle` selects, writes the bundle the block names, regenerates from it, and records nothing.

    No record, because the pins did not produce that bundle: a record written
    beside it would vouch for a render that never ran.
    """
    _, log = stand_ins(tmp_path, monkeypatch)
    project = project_dir(tmp_path)
    rendered = tmp_path / 'rendered.yaml'
    _ = rendered.write_text(f'{DEPLOYMENT}---{DROPPED}---{CRD}')

    assert cli.main(['--project', str(project / 'Pulumi.yaml'), '--from-bundle', str(rendered)]) == 0

    written = project / 'packages/crds/crds.yaml'
    assert written.read_text() == sources.dump_bundle(sources.select_crds([CRD]))
    assert not (written.parent / record.FILE_NAME).exists()
    assert [run['tool'] for run in runs(log)] == ['pulumi', 'uv']


def test_a_run_with_bundle_writes_only_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--bundle` is a look at the render, and leaves the committed bundle, the record and the SDK alone."""
    _, log = stand_ins(tmp_path, monkeypatch)
    project = project_dir(tmp_path)
    rendered = tmp_path / 'rendered.yaml'
    _ = rendered.write_text(CRD)
    out = tmp_path / 'out.yaml'

    assert (
        cli.main(['--project', str(project / 'Pulumi.yaml'), '--from-bundle', str(rendered), '--bundle', str(out)]) == 0
    )

    assert out.read_text() == sources.dump_bundle(sources.select_crds([CRD]))
    assert list((project / 'packages/crds').iterdir()) == []
    assert runs(log) == []
