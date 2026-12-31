"""Monitoring, declared against mocks: the stack's settings, the rules, alertmanager's receivers and the issue receiver.

The program runs whole, against a `physical` that has published its addresses
(`k8s_base_installation`), with what the stack file holds: every sealed value
the stack declares sealed in (rfc-007 §7). The random provider's password is
answered as it would be generated into state.

Literals written here are upstream contracts: the charts' value names, the
label Talos puts on a control plane node, Kubernetes' Pod Security semantics,
and how the VictoriaMetrics operator and alertmanager read the routes. What the
program derives from a convention, a pin or a census is held to that.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import http.client
import http.server
import itertools
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Generator, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit

import apps_program
import crd_bundle
import image_busybox
import pinned_tools
import process_sessions
import promql_parser
import psutil
import pulumi
import pytest
import pytest_asyncio
import query_points
import s3_server
import waiting
import yaml
from client_kubeconfig import KUBECONFIG, NOT_AFTER
from fences import prose
from k8s_base_installation import (
    PUBLISHED,
    SEALED,
    VERSIONS_CONFIG,
    Autonaming,
    Run,
    release_assets,
    sealed_without,
)
from k8s_quantity import quantity
from mock_monitor import AUTONAME_SUFFIX, Declaration, Recorder, declaring, run_under_backstop
from moto.core.models import DEFAULT_ACCOUNT_ID
from moto.s3.models import s3_backends
from renovate_config import effective, presented, renovate_config

import kluster.conventions.schedule as schedule
from kluster import conventions
from kluster.components.apps import runners
from kluster.components.apps.database import Drill, Empty, database, drill_job
from kluster.components.cilium import worker_gua_sync
from kluster.components.monitoring import (
    ISSUE_RECEIVER,
    RECEIVER,
    backup_sizes,
    custom_resources,
    dashboard,
    grafana,
    issues,
    logs,
    memory,
    rules,
    scrape_jobs,
)
from kluster.components.monitoring.operator_objects import GROUP, type_token
from kluster.components.monitoring.rules import (
    CLOUD_NODES_UNREAD,
    HEARTBEAT,
    HEARTBEAT_TIMER,
    ISSUE_LEG_CHECK_IN,
    KUBECONFIG_COPY,
    LINE_LENGTH,
    MANY_RULES,
    MANY_RULES_FAILING,
    MANY_RULES_SPAN,
    PLAYBOOK_URL_ANNOTATION,
    RULE_EVALUATION_FAILING,
    SCRAPER_DOWN,
    TIER_LABEL,
    TITLE_LENGTH,
    AlertRule,
    ScrapeJob,
    chinese,
    inputs,
    kubeconfig_copy,
    slo,
    target_down,
)
from kluster.conventions.alert import Citation, Tier
from kluster.conventions.routes import PROXIED, REWRITE, Held, Route
from kluster.lib.k8s import (
    KUBECONFIG_KEY,
    UNCONSTRAINED,
    Ciphertext,
    Cpu,
    Estimate,
    Memory,
    Resources,
    sealed_ciphertext,
)
from kluster.lib.monitoring import readings
from kluster.lib.monitoring.jobs import (
    LOG_AGENT_JOB,
    LOG_STORE_JOB,
    SERIES_BRIDGE,
    TOPOLVM_NODE_JOB,
)
from kluster.lib.monitoring.selectors import JOB_LABEL, Selector, selectors
from kluster.lib.monitoring.vmsingle import STACK_CHART
from kluster.lib.state_backend import settings as backend_settings
from kluster.lib.versions import ImagePin
from putils import Component

pytestmark = pytest.mark.images(
    image_busybox.pinned('metrics-history'),
    image_busybox.pinned('metrics-bucket'),
    image_busybox.pinned('metrics-snapshot'),
    image_busybox.pinned('metrics-restore'),
    image_busybox.pinned('metrics-backup'),
)

ROOT = Path(__file__).resolve().parents[1]

CHART = 'kubernetes:helm.sh/v4:Chart'
NAMESPACE = 'kubernetes:core/v1:Namespace'
SECRET = 'kubernetes:core/v1:Secret'
PASSWORD = 'random:index/randomPassword:RandomPassword'
SEALED_SECRET = 'crds:bitnami.com/v1alpha1:SealedSecret'
VM_RULE = type_token('VMRule')
VM_ALERTMANAGER_CONFIG = type_token('VMAlertmanagerConfig')
VM_POD_SCRAPE = type_token('VMPodScrape')
VM_NODE_SCRAPE = type_token('VMNodeScrape')
VM_STATIC_SCRAPE = type_token('VMStaticScrape')
VM_SINGLE = type_token('VMSingle')
VL_SINGLE = type_token('VLSingle')
VL_AGENT = type_token('VLAgent')
CRONJOB = 'kubernetes:batch/v1:CronJob'
CONFIGMAP = 'kubernetes:core/v1:ConfigMap'
DEPLOYMENT = 'kubernetes:apps/v1:Deployment'
CLUSTER_ROLE = 'kubernetes:rbac.authorization.k8s.io/v1:ClusterRole'
CLUSTER_ROLE_BINDING = 'kubernetes:rbac.authorization.k8s.io/v1:ClusterRoleBinding'
POLICY = 'crds:cilium.io/v2:CiliumNetworkPolicy'
SERVICE = 'kubernetes:core/v1:Service'
HTTP_ROUTE = 'crds:gateway.networking.k8s.io/v1:HTTPRoute'

#: Every kind of the operator's the component declares.
OPERATOR_KINDS = (
    VM_RULE,
    VM_ALERTMANAGER_CONFIG,
    VM_POD_SCRAPE,
    VM_NODE_SCRAPE,
    VM_STATIC_SCRAPE,
    VM_SINGLE,
    VL_SINGLE,
    VL_AGENT,
)

#: The logical names of the component's two charts.
STACK = 'monitoring'
METRICS_SERVER = 'monitoring-metrics-server'

WEBHOOK = conventions.sealed.ALERT_WEBHOOK
ALERTS_KEY = conventions.sealed.GITHUB_ALERTS_KEY
WRITER_KEY = conventions.sealed.writer_key(conventions.MONITORING_NAMESPACE, conventions.BackupFamily.VM)

#: The label Talos puts on every control plane node and on no other
#: (`node_label_spec.go` L83-85 at Talos v1.13.9).
TALOS_CONTROL_PLANE_LABEL = 'node-role.kubernetes.io/control-plane'
#: The label the kubelet gives every node, its own name.
HOSTNAME_LABEL = 'kubernetes.io/hostname'

#: How a secret value crosses to the engine: wrapped, under the signature key,
#: with the secret signature beside it (`pulumi/runtime/rpc.py` L65 and L83).
SECRET_ENVELOPE = {'4dabf18193072939515e22adb298388d': '1b47061264138c4ac30d75fd1eb44270'}


class Generating(Autonaming):
    """`Autonaming`, answering a password's `result` as the random provider would: a value of its own per resource."""

    @staticmethod
    def generated(name: str) -> str:
        """What the random provider generates for the password of this name, as it would into state."""
        return f'generated-in-state-for-{name}'

    def computed(self, args: pulumi.runtime.MockResourceArgs) -> dict[str, Any]:
        outputs = super().computed(args)
        return outputs | {'result': self.generated(args.name)} if args.typ == PASSWORD else outputs


async def declare(
    *,
    routes: tuple[grafana.GrafanaRoute, ...] = (),
    client: conventions.sso.Client | None = None,
    sealed: Mapping[str, object] = SEALED,
) -> Run:
    """The whole program with the stack file's sealed values, unless `sealed` is given, and a zones token.

    `routes` and `client` are what `k8s-base` hands the monitoring component
    as Grafana's roll and its client.
    """
    from kluster.lib.versions import set_pins
    from kluster.stacks import k8s_base

    config = {
        f'kluster:{KUBECONFIG_KEY}': KUBECONFIG,
        f'kluster:{conventions.sealed.CONFIG_KEY}': json.dumps(sealed),
        f'kluster:{conventions.CLOUDFLARE_API_TOKEN}': 'a-zones-token',
    }
    pulumi.runtime.set_all_config(config, secret_keys=[f'kluster:{KUBECONFIG_KEY}'])
    set_pins(VERSIONS_CONFIG)
    monitor = await run_under_backstop(Generating(), stack=conventions.STACK_NAMES.k8s_base)
    with release_assets() as fetched, pytest.MonkeyPatch.context() as patch:
        patch.setattr(k8s_base, 'GRAFANA_ROUTES', routes)
        patch.setattr(k8s_base, 'GRAFANA_SSO_CLIENT', client)
        async with declaring():
            await k8s_base.main()
    return Run(monitor, fetched)


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    """The program as it stands, Grafana's roll and client its own, with the stack as its file holds it: every sealed value it declares sealed in, the webhook among them."""
    from kluster.stacks import k8s_base

    return await declare(routes=k8s_base.GRAFANA_ROUTES, client=k8s_base.GRAFANA_SSO_CLIENT)


def _values(run: Run) -> dict[str, Any]:
    return run.values(STACK)


def _declared(run: Run) -> list[dict[str, Any]]:
    return _rules(run.monitor)


def _rules(monitor: Recorder) -> list[dict[str, Any]]:
    """Every rule a run's `VMRule`s declare, in whatever namespace."""
    return [
        rule
        for declared in monitor.of_type(VM_RULE)
        for group in declared.inputs['spec']['groups']
        for rule in group['rules']
    ]


def _alert_rules(monitor: Recorder) -> list[dict[str, Any]]:
    return [rule for rule in _rules(monitor) if 'alert' in rule]


def _declared_rules(run: Run) -> list[dict[str, Any]]:
    """Every alerting rule the program declares."""
    return [rule for rule in _declared(run) if 'alert' in rule]


def _declared_records(run: Run) -> dict[str, str]:
    """Each series the declared recording rules write, and the expression it is written from."""
    written = tuple(
        rules.RecordingRule(record=rule['record'], expr=rule['expr']) for rule in _declared(run) if 'record' in rule
    )
    return rules.recorded([rules.RuleGroup('declared', written)])


def _receiver(run: Run) -> dict[str, Any]:
    (declared,) = run.monitor.of_type(VM_ALERTMANAGER_CONFIG)
    return declared.inputs


def _webhooks(run: Run, receiver: str) -> list[dict[str, Any]]:
    """The webhooks of one of alertmanager's receivers, by its name."""
    (found,) = [spec for spec in _receiver(run)['spec']['receivers'] if spec['name'] == receiver]
    return found['webhook_configs']


def _issue_receiver(run: Run) -> dict[str, Any]:
    (deployment,) = [it for it in run.monitor.of_type(DEPLOYMENT) if it.inputs['metadata']['name'] == issues.NAME]
    return deployment.inputs


def _issue_pod_container(run: Run, name: str) -> dict[str, Any]:
    """The container of the issue receiver's pod that `name` names."""
    (container,) = [it for it in _issue_receiver(run)['spec']['template']['spec']['containers'] if it['name'] == name]
    return container


def _issue_receiver_container(run: Run) -> dict[str, Any]:
    return _issue_pod_container(run, memory.ISSUE_RECEIVER.name)


def _commenter_container(run: Run) -> dict[str, Any]:
    return _issue_pod_container(run, memory.ISSUE_COMMENTER.name)


def _backup_sizes(run: Run) -> dict[str, Any]:
    (deployment,) = [it for it in run.monitor.of_type(DEPLOYMENT) if it.inputs['metadata']['name'] == backup_sizes.NAME]
    return deployment.inputs


def _backup_sizes_container(run: Run) -> dict[str, Any]:
    (container,) = _backup_sizes(run)['spec']['template']['spec']['containers']
    return container


# -- The installation -------------------------------------------------------------


@pytest.mark.parametrize('chart', [STACK, METRICS_SERVER])
def test_each_chart_is_installed_from_its_pin(applied: Run, chart: str) -> None:
    """The reference and the version are the pin's; an HTTP repository's address is passed beside the name."""
    from k8s_base_installation import VERSIONS

    pin = VERSIONS.chart[{STACK: 'victoria-metrics-k8s-stack', METRICS_SERVER: 'metrics-server'}[chart]]
    inputs = applied.inputs(CHART, chart)

    assert (inputs['chart'], inputs['version']) == (pin.reference, pin.version)
    assert inputs.get('repositoryOpts', {}).get('repo') == (None if pin.oci else pin.repository)


@pytest.mark.parametrize(
    'path',
    [
        ('syncJob', 'enabled'),
        ('defaultRules', 'enabled'),
        ('defaultDashboards', 'enabled'),
        ('kubeControllerManager', 'enabled'),
        ('kubeScheduler', 'enabled'),
        ('kubeEtcd', 'enabled'),
        ('victoria-metrics-operator', 'crds', 'cleanup', 'enabled'),
    ],
    ids='.'.join,
)
def test_what_the_chart_would_fetch_hook_or_scrape_for_nothing_is_off(applied: Run, path: tuple[str, ...]) -> None:
    """The sync job and the operator's cleanup are hooks, the defaults are downloads, and the three jobs scrape nothing.

    Each is on at the chart's own values (rfc-007 §7.1, cluster-infra.md §1.2),
    so each has to be stated off.
    """
    value: Any = _values(applied)
    for key in path:
        value = value[key]

    assert value is False


def test_the_namespace_is_privileged_for_the_node_exporter(applied: Run) -> None:
    """Talos enforces `baseline`, which refuses the node exporter's host network, PID namespace and paths."""
    namespaces = applied.monitor.by_name(NAMESPACE)

    (labels,) = [
        ns['metadata']['labels']
        for ns in namespaces.values()
        if ns['metadata']['name'] == conventions.MONITORING_NAMESPACE
    ]
    assert labels['pod-security.kubernetes.io/enforce'] == 'privileged'
    assert applied.inputs(CHART, STACK)['namespace'] == conventions.MONITORING_NAMESPACE


def _talos_nodes() -> dict[str, dict[str, str]]:
    """The cluster's nodes, labeled as Talos labels them: every cloud node is a control plane node, the worker is not."""
    return {
        **{node: {HOSTNAME_LABEL: node, TALOS_CONTROL_PLANE_LABEL: ''} for node in conventions.CLOUD_NODES},
        conventions.HOMELAB_NODE: {HOSTNAME_LABEL: conventions.HOMELAB_NODE},
    }


def test_each_store_writes_in_the_class_that_caps_what_it_writes_to_the_disk_etcd_shares(applied: Run) -> None:
    """Its claim is on its node's shared disk, wherever it is first placed; on a control plane the class caps its writes.

    Each store, the log store among them. The operator carries
    `podMetadata`'s annotations to the store's pod template, and containerd
    reads the class off the pod's annotation.
    """
    recent = _values(applied)['vmsingle']['spec']
    history = _history(applied)['spec']
    log_store = _log_store(applied)['spec']

    for spec in (recent, history, log_store):
        annotations = spec['podMetadata']['annotations']
        assert annotations[conventions.BLOCKIO_POD_ANNOTATION] == conventions.ETCD_DISK_WRITER.name


# -- Grafana's admin -----------------------------------------------------------------


def _grafana_admin(run: Run) -> tuple[dict[str, Any], Declaration]:
    """The chart's `grafana.admin` values, and the Secret declared with no stated name whose generated name they give."""
    admin = _values(run)['grafana']['admin']
    (secret,) = [
        it
        for it in run.monitor.of_type(SECRET)
        if 'name' not in it.inputs['metadata'] and f'{it.name}-{AUTONAME_SUFFIX}' == admin['existingSecret']
    ]
    return admin, secret


def test_grafanas_admin_is_a_secret_the_program_declares_with_a_password_generated_in_state(
    applied: Run,
) -> None:
    """The chart is handed Grafana's credentials, so no render draws a password or hashes one.

    Left to its own, the grafana chart draws the password at render time and
    reuses its Secret through `lookup`, but the Deployment's `checksum/secret`
    hashes a second draw on a first install and the found Secret afterward
    (`templates/_helpers.tpl` L131-138, `templates/_config.tpl` L172-184 at
    grafana chart 12.7.3), so the first `up` applies a Deployment no later run
    renders. Given `admin.existingSecret` it renders neither the Secret nor the
    annotation (`templates/secret.yaml` L1, `templates/deployment.yaml` L44),
    and its pod reads the two keys `userKey` and `passwordKey` name from that
    Secret, in the release's namespace (`templates/_pod.tpl` L1420-1433).

    The name is the one the provider generates, which a replaced password
    changes, so the replacement is in Grafana's pod template and rolls it: a
    Grafana started again over its database keeps the password it created the
    admin with.
    """
    admin, secret = _grafana_admin(applied)
    data = secret.inputs['stringData']

    assert secret.inputs['metadata']['namespace'] == applied.inputs(CHART, STACK)['namespace']
    # The password reaches the engine as a secret, and so state as one.
    assert {key: data[key] for key in SECRET_ENVELOPE} == SECRET_ENVELOPE
    assert admin['userKey'] in data['value']
    assert data['value'][admin['passwordKey']] in {
        Generating.generated(it.name) for it in applied.monitor.of_type(PASSWORD)
    }


# -- Grafana's route and sign-in ---------------------------------------------------

#: Grafana's client, the census's row the portal registers for it.
GRAFANA_CLIENT = conventions.sso.client_of(conventions.sso.GRAFANA_APPLICATION)


def _grafana_row(host: str) -> grafana.GrafanaRoute:
    """A row by name for Grafana on `internet` and `lan`, held, so it publishes no record and needs no zones token."""
    return Held(Route(host, internet=PROXIED, lan=REWRITE))


def _grafana_ini(run: Run) -> dict[str, Any]:
    return _values(run)['grafana'].get('grafana.ini', {})


@pytest.mark.parametrize('host', ['graphs', 'dashboards'])
@pytest.mark.asyncio
async def test_grafana_answers_at_the_name_of_the_row_it_is_handed(host: str) -> None:
    """The row's routes carry its name to Grafana's Service, and Grafana's links and each alert's chart are under that name.

    The routes attach through the namespace's route label, which the
    Gateways' `allowedRoutes` select on, and forward to the Service the chart
    names Grafana's (`grafana.fullname`, grafana chart 12.7.3). The link
    vmalert gives an alert starts with its `-external.url`.
    """
    run = await declare(routes=(_grafana_row(host),))
    name = f'{host}.{conventions.ZONE_PRIMARY}'
    routes = [
        it.inputs['spec']
        for it in run.monitor.of_type(HTTP_ROUTE)
        if it.inputs['metadata']['namespace'] == conventions.MONITORING_NAMESPACE
    ]
    (namespace,) = [
        it.inputs['metadata']
        for it in run.monitor.of_type(NAMESPACE)
        if it.inputs['metadata']['name'] == conventions.MONITORING_NAMESPACE
    ]

    assert _grafana_ini(run)['server']['root_url'] == f'https://{name}'
    assert _values(run)['vmalert']['spec']['extraArgs']['external.url'] == f'https://{name}'
    assert routes
    assert all(spec['hostnames'] == [name] for spec in routes)
    assert {(ref['name'], ref['port']) for spec in routes for rule in spec['rules'] for ref in rule['backendRefs']} == {
        ('monitoring-grafana', 80)
    }
    assert conventions.routes.ROUTE_LABEL.items() <= namespace['labels'].items()


@pytest.mark.parametrize('client', [GRAFANA_CLIENT, None], ids=['client', 'none'])
@pytest.mark.asyncio
async def test_grafana_signs_in_through_the_portal_exactly_where_it_is_handed_a_client(
    client: conventions.sso.Client | None,
) -> None:
    """Handed its client, Grafana signs in at the portal's issuer with the values of its client's SealedSecret.

    Handed none, it configures no sign-in and the run reads no sealed value
    for one: the stack's configuration then holds none, and the run goes on.
    Grafana reads the identifier and the secret from the files of the Secret
    its pod mounts (`$__file{…}`, `extraSecretMounts`), and its pod reaches
    the issuer's name at the issuer's addresses.
    """
    value = conventions.sealed.GRAFANA_CLIENT
    run = await declare(
        routes=(_grafana_row(GRAFANA_CLIENT.host),),
        client=client,
        sealed=SEALED if client is not None else sealed_without(value),
    )
    declared = [
        it.inputs['metadata']['name']
        for it in run.monitor.of_type(SEALED_SECRET)
        if it.inputs['metadata']['namespace'] == value.namespace
    ]
    oauth: dict[str, Any] | None = _grafana_ini(run).get('auth.generic_oauth')

    if client is None:
        assert value.name not in declared
        assert oauth is None
        assert 'extraSecretMounts' not in _values(run)['grafana']
        assert 'annotations' not in _values(run)['grafana']
        return
    issuer = _issuer()
    (mount,) = _values(run)['grafana']['extraSecretMounts']
    assert oauth is not None
    endpoints: set[str] = {oauth[key] for key in ('auth_url', 'token_url', 'api_url')}
    assert value.name in declared
    assert run.urn(SEALED_SECRET, 'monitoring-grafana-client') in run.dependencies(CHART, STACK)
    assert oauth['enabled'] is True
    assert {endpoint.partition('/api/')[0] for endpoint in endpoints} == {issuer.url}
    assert mount['secretName'] == value.name
    # The legacy Secret's data keys, each read by its own setting.
    assert oauth['client_id'] == f'$__file{{{mount["mountPath"]}/oauth_client_id}}'
    assert oauth['client_secret'] == f'$__file{{{mount["mountPath"]}/oauth_client_secret}}'
    assert _values(run)['grafana']['hostAliases'] == [
        {'ip': str(address), 'hostnames': [issuer.host]} for address in issuer.addresses
    ]
    # Grafana expands the files once, at its start, so Reloader rolls it on
    # the sealing controller's update of the Secret (style/pulumi.md).
    assert _values(run)['grafana']['annotations'] == {'reloader.stakater.com/auto': 'true'}


def _issuer() -> conventions.sso.Issuer:
    return conventions.sso.issuer(conventions.routes.EXPOSURES[conventions.sso.PORTAL_APPLICATION])


def _portal_client(row: conventions.sso.Client = GRAFANA_CLIENT) -> grafana.PortalClient:
    """`row` as Grafana is handed it, with the portal's issuer and the stack file's ciphertext."""
    return grafana.PortalClient(
        row=row, issuer=_issuer(), values=sealed_ciphertext(conventions.sealed.GRAFANA_CLIENT, SEALED)
    )


def _oauth(row: conventions.sso.Client) -> dict[str, Any]:
    """Grafana's generic OAuth settings for `row`, at the address `row` is served at."""
    rendered = grafana.values((_grafana_row(row.host),), _portal_client(row))
    return cast(dict[str, Any], rendered['grafana.ini'])['auth.generic_oauth']


def test_grafanas_sign_in_settings_are_read_from_its_clients_row() -> None:
    """The scopes, how Grafana authenticates at the token endpoint and whether it sends PKCE are the row's, by Grafana's names.

    Two rows apart in each: Grafana's `auth_style` names the header and the
    body forms `InHeader` and `InParams` (`pkg/login/social/connectors/common.go`
    at Grafana v13.1.1), and a refresh token is used where the row asks for
    `offline_access`.
    """
    scope = conventions.sso.Scope
    other = dataclasses.replace(
        GRAFANA_CLIENT,
        token_endpoint_auth=conventions.sso.TokenEndpointAuth.POST,
        pkce=not GRAFANA_CLIENT.pkce,
        scopes=(scope.OPENID, scope.GROUPS),
    )
    rendered = {row.token_endpoint_auth: _oauth(row) for row in (GRAFANA_CLIENT, other)}

    assert GRAFANA_CLIENT.token_endpoint_auth is conventions.sso.TokenEndpointAuth.BASIC
    for row in (GRAFANA_CLIENT, other):
        oauth = rendered[row.token_endpoint_auth]
        assert oauth['scopes'].split() == [it.value for it in row.scopes]
        assert oauth['use_pkce'] is row.pkce
        assert oauth['use_refresh_token'] is (scope.OFFLINE_ACCESS in row.scopes)
    assert rendered[GRAFANA_CLIENT.token_endpoint_auth]['auth_style'] == 'InHeader'
    assert rendered[other.token_endpoint_auth]['auth_style'] == 'InParams'


def test_grafanas_roles_are_the_legacy_mapping_of_the_groups() -> None:
    """The role of a subject is the legacy cluster's Grafana's, by the first of its groups the mapping names.

    The expression is the legacy component's, the derivation's expected
    output: `admins` the server's administrator, `dev` an organization's
    `Admin`, `grafana-users` an `Editor`, and a subject in none of them no
    role, which `role_attribute_strict` refuses.
    """
    assert _oauth(GRAFANA_CLIENT)['role_attribute_path'] == (
        "contains(groups[*], 'admins') && 'GrafanaAdmin' || contains(groups[*], 'dev') && 'Admin' || "
        "contains(groups[*], 'grafana-users') && 'Editor'"
    )


@pytest.mark.parametrize(
    ('routes', 'row', 'refusal'),
    [
        pytest.param((_grafana_row('graphs'), _grafana_row('dashboards')), None, 'one address', id='two-addresses'),
        pytest.param((_grafana_row('graphs'),), GRAFANA_CLIENT, GRAFANA_CLIENT.served, id='served-elsewhere'),
        pytest.param((), GRAFANA_CLIENT, 'no address', id='no-row'),
        pytest.param(
            (_grafana_row(GRAFANA_CLIENT.host),),
            dataclasses.replace(
                GRAFANA_CLIENT,
                scopes=tuple(it for it in GRAFANA_CLIENT.scopes if it is not conventions.sso.Scope.GROUPS),
            ),
            'groups',
            id='no-groups',
        ),
    ],
)
def test_grafana_refuses_a_roll_or_a_client_it_could_not_sign_in_at(
    routes: tuple[grafana.GrafanaRoute, ...], row: conventions.sso.Client | None, refusal: str
) -> None:
    """Each refusal names what is wrong, before anything is declared.

    Two addresses are refused, since Grafana renders its links under one; a
    client served at an address the roll does not give Grafana, or with no
    row at all, since the portal sends a browser back where Grafana does not
    answer; and a client that does not grant `groups`, whose claim the roles
    are read from.
    """
    with pytest.raises(ValueError, match=re.escape(refusal)):
        _ = grafana.values(routes, None if row is None else _portal_client(row))


def test_the_stack_chart_still_installs_the_grafana_the_token_filter_answers() -> None:
    """The stack chart's pin is on the release line the token filter of Grafana's sign-in was read against.

    The filter is a workaround for a Grafana that prints the portal's access
    token at warn, and the chart's pin is what moves the Grafana it installs.
    Nothing here records that Grafana's own release, so the case is red on any
    move off the line, which is when the Grafana the new chart installs is to
    be read against the removal condition at the filter.
    """
    from kluster.lib.versions import Versions, read_versions

    pinned = Versions(read_versions(ROOT / 'versions')).chart[STACK_CHART].version

    assert pinned.split('.')[:2] == grafana.TOKEN_FILTER_CHART_LINE.split('.'), (
        f'the stack chart moves to {pinned}, off {grafana.TOKEN_FILTER_CHART_LINE}: where the Grafana it installs is '
        'v13.1.6 or later on 13.1, v13.2.2 or later on 13.2, or any release from 13.3, the token filter of '
        "components.monitoring.grafana's sign-in goes, with TOKEN_FILTER_CHART_LINE and this case; otherwise read "
        "that Grafana's retrieveRawJWTPayload and move TOKEN_FILTER_CHART_LINE to the new line"
    )


def test_the_chart_is_installed_behind_grafanas_secret(applied: Run) -> None:
    """Grafana's pod reads the Secret when it starts, and pulumi-kubernetes waits for the pod to be ready."""
    _, declared = _grafana_admin(applied)

    assert applied.urn(SECRET, declared.name) in applied.dependencies(CHART, STACK)


# -- What vmagent scrapes ------------------------------------------------------------

#: The number of labels vmsingle accepts on a series, `__name__` counted, when
#: `-maxLabelsPerTimeseries` is not set; a row with more is ignored whole
#: (`lib/timeserieslimits/timeseries_limits.go` L30, L86-95 at VictoriaMetrics
#: v1.150.0).
STORE_LABEL_LIMIT = 40

#: The kubelet scrapes at the stack chart's own values, which the component's
#: values are merged over: one spec every scrape starts from, and each scrape's
#: own (`values.yaml` L2231-2281 at victoria-metrics-k8s-stack 0.91.2).
CHART_KUBELET: Mapping[str, Any] = {
    'vmScrapes': {
        'cadvisor': {'enabled': True, 'spec': {'path': '/metrics/cadvisor'}},
        'probes': {'enabled': True, 'spec': {'path': '/metrics/probes'}},
        'resources': {'enabled': True, 'spec': {'path': '/metrics/resource'}},
        'kubelet': {'spec': {}},
    },
    'vmScrape': {
        'kind': 'VMNodeScrape',
        'spec': {
            'scheme': 'https',
            'interval': '30s',
            'metricRelabelConfigs': [
                {'action': 'labeldrop', 'regex': '(uid)'},
                {'action': 'labeldrop', 'regex': '(id|name)'},
            ],
            'relabelConfigs': [
                {'action': 'labelmap', 'regex': '__meta_kubernetes_node_label_(.+)'},
                {'sourceLabels': ['__metrics_path__'], 'targetLabel': 'metrics_path'},
                {'targetLabel': 'job', 'replacement': 'kubelet'},
            ],
        },
    },
}

#: The interval vmagent scrapes at where nothing sets one, at the stack
#: chart's own values (`values.yaml`, `vmagent.spec.scrapeInterval`, at
#: 0.91.2).
CHART_SCRAPE_INTERVAL = '20s'

#: The API server's scrape endpoint at the stack chart's own values
#: (`values.yaml` L2289-2297 at 0.91.2).
CHART_APISERVER_ENDPOINT: Mapping[str, Any] = {
    'bearerTokenFile': '/var/run/secrets/kubernetes.io/serviceaccount/token',
    'port': 'https',
    'scheme': 'https',
    'tlsConfig': {'caFile': '/var/run/secrets/kubernetes.io/serviceaccount/ca.crt', 'serverName': 'kubernetes'},
}

#: A cAdvisor series as the kubelet serves it, before any relabeling.
CADVISOR_SAMPLE = {
    '__name__': 'container_cpu_usage_seconds_total',
    'container': 'app',
    'cpu': 'total',
    'id': '/kubepods/burstable/pod0/0123',
    'image': 'docker.io/library/app:1',
    'name': '0123',
    'namespace': 'apps',
    'pod': 'app-0',
}


def _helm_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Values merged as Helm merges them, and as the chart's `mergeOverwrite` does: maps key by key, anything else replaced."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _helm_merge(cast('Mapping[str, Any]', merged[key]), cast('Mapping[str, Any]', value))
        else:
            merged[key] = value
    return merged


def _kubelet_scrapes(run: Run) -> dict[str, dict[str, Any]]:
    """Each kubelet scrape's spec as the chart renders it: the shared spec, each scrape's own merged over it."""
    kubelet = _helm_merge(CHART_KUBELET, _values(run).get('kubelet', {}))
    return {
        name: _helm_merge(kubelet['vmScrape']['spec'], scrape.get('spec', {}))
        for name, scrape in kubelet['vmScrapes'].items()
        if scrape.get('enabled', True)
    }


def _sanitized(name: str) -> str:
    return re.sub(r'[^a-zA-Z0-9_]', '_', name)


def _expand(match: re.Match[str], replacement: str) -> str:
    return re.sub(r'\$\{?(\d+)\}?', lambda ref: match.group(int(ref[1])) or '', replacement)


def _relabel(labels: Mapping[str, str], configs: list[Mapping[str, Any]]) -> dict[str, str] | None:
    """Labels after a relabeling, `None` where it drops them: Prometheus' semantics, which vmagent follows.

    Each regular expression is anchored at both ends; a source label that is
    absent reads as empty; a replacement that comes out empty removes the label.
    """
    out = dict(labels)
    for config in configs:
        action = config.get('action', 'replace')
        regex: re.Pattern[str] = re.compile(config.get('regex', '(.*)'))
        sources: list[str] = config.get('sourceLabels', config.get('source_labels', []))
        value = str(config.get('separator', ';')).join(out.get(name, '') for name in sources)
        if action == 'replace':
            match = regex.fullmatch(value)
            if match:
                target = config.get('targetLabel', config.get('target_label'))
                replaced = _expand(match, config.get('replacement', '$1'))
                if replaced:
                    out[target] = replaced
                else:
                    out.pop(target, None)
        elif action == 'keep':
            if not regex.fullmatch(value):
                return None
        elif action == 'drop':
            if regex.fullmatch(value):
                return None
        elif action == 'labelmap':
            for name, label in list(out.items()):
                match = regex.fullmatch(name)
                if match:
                    out[_expand(match, config.get('replacement', '$1'))] = label
        elif action == 'labeldrop':
            out = {name: label for name, label in out.items() if not regex.fullmatch(name)}
        else:
            raise AssertionError(f'no relabeling action {action!r} in this model')
    return out


def _selector_relabeling(selector: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """A node scrape's selector as the operator turns it into relabeling (`vmscrapes.go` L426-475 at operator v0.74.0)."""
    configs: list[Mapping[str, Any]] = [
        {'action': 'keep', 'sourceLabels': [f'__meta_kubernetes_node_label_{_sanitized(key)}'], 'regex': value}
        for key, value in sorted(selector.get('matchLabels', {}).items())
    ]
    for expression in selector.get('matchExpressions', []):
        label = _sanitized(expression['key'])
        configs.append(
            {
                'In': {'action': 'keep', 'sourceLabels': [f'__meta_kubernetes_node_label_{label}']},
                'NotIn': {'action': 'drop', 'sourceLabels': [f'__meta_kubernetes_node_label_{label}']},
                'Exists': {'action': 'keep', 'sourceLabels': [f'__meta_kubernetes_node_labelpresent_{label}']},
                'DoesNotExist': {'action': 'drop', 'sourceLabels': [f'__meta_kubernetes_node_labelpresent_{label}']},
            }[expression['operator']]
            | {'regex': '|'.join(expression.get('values', [])) or 'true'}
        )
    return configs


def _scraped(
    spec: Mapping[str, Any], scrape_name: str, node: str, node_labels: Mapping[str, str], sample: Mapping[str, str]
) -> tuple[dict[str, str], dict[str, str] | None] | None:
    """What a node scrape makes of one node: its target, and one sample's series; `None` where the node is not scraped.

    The relabeling the operator writes ahead of the spec's own is its selector,
    `node` from the node's name, and a `job` from the object's namespace and
    name, and the port where the spec names one (`nodescrape.go` L53-97 at
    operator v0.74.0). A label of the target's that starts with `__` is gone
    once relabeling ends, `instance` defaulting to the address. With
    `honorLabels`, the sample's own labels win over the target's.
    """
    target = {
        '__address__': f'{node}.internal:10250',
        '__metrics_path__': spec.get('path', '/metrics'),
        '__scheme__': spec.get('scheme', 'http'),
        '__meta_kubernetes_node_name': node,
        **{f'__meta_kubernetes_node_label_{_sanitized(k)}': v for k, v in node_labels.items()},
        **{f'__meta_kubernetes_node_labelpresent_{_sanitized(k)}': 'true' for k in node_labels},
    }
    operator: list[Mapping[str, Any]] = [
        *_selector_relabeling(spec.get('selector', {})),
        {'sourceLabels': ['__meta_kubernetes_node_name'], 'targetLabel': 'node'},
        {'targetLabel': 'job', 'replacement': f'{conventions.MONITORING_NAMESPACE}/{scrape_name}'},
    ]
    if spec.get('port'):
        operator.append(
            {
                'sourceLabels': ['__address__'],
                'targetLabel': '__address__',
                'regex': '^(.*):(.*)',
                'replacement': f'${{1}}:{spec["port"]}',
            }
        )
    relabeled = _relabel(target, [*operator, *spec.get('relabelConfigs', [])])
    if relabeled is None:
        return None
    relabeled.setdefault('instance', relabeled['__address__'])
    kept = {name: value for name, value in relabeled.items() if not name.startswith('__')}
    series = {**kept, **sample} if spec.get('honorLabels') else {**sample, **kept}
    return relabeled, _relabel(series, spec.get('metricRelabelConfigs', []))


def test_no_kubelet_scrape_maps_the_nodes_labels_onto_its_series(applied: Run) -> None:
    """A node's labels are many and grow with what runs there; copied onto every series, they cost the series."""
    node_label = '__meta_kubernetes_node_label_feature_node_kubernetes_io_cpu_model_vendor_id'
    scrapes = _kubelet_scrapes(applied)

    assert {'kubelet', 'cadvisor'} <= set(scrapes)
    for name, spec in scrapes.items():
        for config in spec.get('relabelConfigs', []):
            mapped = config.get('action') == 'labelmap' and re.fullmatch(config.get('regex', '(.*)'), node_label)
            assert not mapped, f'{name} maps every node label: {config}'


def test_a_series_from_a_node_with_more_labels_than_the_store_accepts_is_stored_labeled_by_its_node(
    applied: Run,
) -> None:
    """Every kubelet scrape of a node carrying twice the store's limit in labels yields a series the store keeps.

    The series still names its node, the one node label a reading groups by.
    """
    limit = int(
        _values(applied)['vmsingle']['spec'].get('extraArgs', {}).get('maxLabelsPerTimeseries', STORE_LABEL_LIMIT)
    )
    node = conventions.HOMELAB_NODE
    labels = {
        HOSTNAME_LABEL: node,
        **{f'feature.node.kubernetes.io/feature-{i}': 'true' for i in range(2 * STORE_LABEL_LIMIT)},
    }

    for name, spec in _kubelet_scrapes(applied).items():
        scraped = _scraped({**spec, 'selector': {}}, name, node, labels, CADVISOR_SAMPLE)
        assert scraped is not None, name
        _, series = scraped
        assert series is not None, name
        assert len(series) <= limit, f'{name}: {len(series)} labels'
        assert series['node'] == node, name


def test_etcd_is_scraped_on_every_control_plane_and_nowhere_else(applied: Run) -> None:
    """On its metrics listener, over plain HTTP, under one `job` whatever name the object is given.

    Talos gives the control plane label an empty value, and the worker none: a
    selector the operator reads as "the label's value is empty" keeps both.
    """
    (scrape,) = applied.monitor.of_type(VM_NODE_SCRAPE)
    spec = scrape.inputs['spec']
    sample = {'__name__': 'etcd_disk_wal_fsync_duration_seconds_bucket', 'le': '0.008'}

    scraped = {node: _scraped(spec, scrape.name, node, labels, sample) for node, labels in _talos_nodes().items()}
    targets = {node: it for node, it in scraped.items() if it is not None}

    assert set(targets) == set(conventions.CLOUD_NODES)
    jobs: set[str] = set()
    for node, (target, series) in targets.items():
        assert target['__address__'].rsplit(':', 1)[1] == str(conventions.ETCD_METRICS_PORT), node
        assert (target['__scheme__'], target['__metrics_path__']) == ('http', '/metrics'), node
        assert series is not None, node
        assert series['node'] == node
        jobs.add(series['job'])
    (control_plane, *_) = conventions.CLOUD_NODES
    renamed = _scraped(spec, 'another-name', control_plane, _talos_nodes()[control_plane], sample)
    assert renamed is not None
    assert renamed[1] is not None
    assert jobs == {renamed[1]['job']}, "the job follows the object's name"


def _pod_scraped(
    endpoint: Mapping[str, Any], scrape_name: str, node: str, sample: Mapping[str, str]
) -> tuple[dict[str, str], dict[str, str] | None] | None:
    """What a pod scrape's endpoint makes of a pod on `node` serving that port: its target, and one sample's series.

    The operator keeps the target whose container port is the endpoint's,
    labels it with its namespace, container and pod, gives it a `job` from
    the object's namespace and name and an `endpoint` from the port, and runs
    the endpoint's own relabeling after all of them (`podscrape.go` L87-94,
    L119-133, L144-177 at operator v0.74.0). A label of the target's that
    starts with `__` is gone once relabeling ends. A sample's own label wins
    over the target's of the same name where the endpoint honors labels, and
    loses otherwise.
    """
    target = {
        '__address__': f'{node}.internal:9962',
        '__meta_kubernetes_namespace': conventions.CILIUM_NAMESPACE,
        '__meta_kubernetes_pod_name': f'cilium-{node}',
        '__meta_kubernetes_pod_container_name': 'cilium-agent',
        '__meta_kubernetes_pod_container_port_name': endpoint['port'],
        '__meta_kubernetes_pod_node_name': node,
    }
    operator: list[Mapping[str, Any]] = [
        {'action': 'keep', 'sourceLabels': ['__meta_kubernetes_pod_container_port_name'], 'regex': endpoint['port']},
        {'sourceLabels': ['__meta_kubernetes_namespace'], 'targetLabel': 'namespace'},
        {'sourceLabels': ['__meta_kubernetes_pod_container_name'], 'targetLabel': 'container'},
        {'sourceLabels': ['__meta_kubernetes_pod_name'], 'targetLabel': 'pod'},
        {'targetLabel': 'job', 'replacement': f'{conventions.MONITORING_NAMESPACE}/{scrape_name}'},
        {'targetLabel': 'endpoint', 'replacement': endpoint['port']},
    ]
    relabeled = _relabel(target, [*operator, *endpoint.get('relabelConfigs', [])])
    if relabeled is None:
        return None
    relabeled.setdefault('instance', relabeled['__address__'])
    kept = {name: value for name, value in relabeled.items() if not name.startswith('__')}
    written = {**kept, **sample} if endpoint.get('honorLabels') else {**sample, **kept}
    return relabeled, _relabel(written, endpoint.get('metricRelabelConfigs', []))


@pytest.mark.parametrize(
    ('workload', 'sample'),
    [
        ('cilium', {'__name__': readings.NODE_HEALTH, 'type': 'node', 'status': 'unreachable'}),
        ('cilium-envoy', {'__name__': readings.ROUTER_TOOK[0], 'envoy_cluster_name': 'a-cluster'}),
    ],
)
def test_the_series_of_ciliums_agent_and_envoy_reach_what_selects_them_labeled_with_their_node(
    applied: Run, workload: str, sample: Mapping[str, str]
) -> None:
    """Each reading and each alert over a reading's group selects the series by a job, and may group them by node, whatever name the object is given.

    The samples and the target's `up` are written with the target's labels,
    so the target is what carries both.
    """
    (scrape,) = [
        it
        for it in applied.monitor.of_type(VM_POD_SCRAPE)
        if it.inputs['spec']['selector']['matchLabels'] == {'k8s-app': workload}
    ]
    family = sample['__name__'].split('_')[0]
    read = {
        job
        for group in rules.READING_GROUPS
        for rule in group.rules
        for selector in selectors(rule.expr)
        if selector.metric.startswith(f'{family}_')
        for job in selector.jobs or {''}
    }

    assert read
    for name in (scrape.name, 'another-name'):
        written: list[dict[str, str]] = []
        for endpoint in scrape.inputs['spec']['podMetricsEndpoints']:
            scraped = _pod_scraped(endpoint, name, 'cp2', sample)
            if scraped is not None and scraped[1] is not None:
                written.append(scraped[1])
        selected = [series for series in written if series['job'] in read]
        assert {series['job'] for series in selected} == read, name
        assert {series['node'] for series in selected} == {'cp2'}, name


@pytest.mark.parametrize(
    ('metric', 'kept'),
    [
        ('etcd_disk_wal_fsync_duration_seconds_bucket', True),
        ('etcd_disk_backend_commit_duration_seconds_bucket', True),
        ('etcd_server_is_leader', True),
        ('process_resident_memory_bytes', True),
        ('process_cpu_seconds_total', True),
        ('grpc_server_handled_total', False),
        ('grpc_server_started_total', False),
        ('etcd_debugging_mvcc_keys_total', False),
    ],
)
def test_etcds_scrape_drops_the_grpc_and_debugging_families_and_keeps_the_rest(
    applied: Run, metric: str, kept: bool
) -> None:
    """etcd's per-method gRPC series and its debugging series are most of a member's; what a reading reads stays."""
    (scrape,) = applied.monitor.of_type(VM_NODE_SCRAPE)

    series = _relabel({'__name__': metric}, scrape.inputs['spec'].get('metricRelabelConfigs', []))

    assert (series is not None) is kept


def test_the_api_servers_dropped_histograms_lose_their_buckets_and_keep_their_count_and_sum(
    applied: Run,
) -> None:
    """The buckets are the series; the count and the sum still answer a rate and a mean, and the endpoint is the chart's."""
    from kluster.components.monitoring import APISERVER_DROPPED_HISTOGRAMS

    (endpoint,) = _values(applied)['kubeApiServer']['vmScrape']['spec']['endpoints']
    configs = endpoint.get('metricRelabelConfigs', [])

    assert {key: endpoint.get(key) for key in CHART_APISERVER_ENDPOINT} == dict(CHART_APISERVER_ENDPOINT)
    assert APISERVER_DROPPED_HISTOGRAMS
    for family in APISERVER_DROPPED_HISTOGRAMS:
        assert _relabel({'__name__': f'{family}_bucket', 'le': '1'}, configs) is None, family
        for kept in ('_count', '_sum'):
            assert _relabel({'__name__': f'{family}{kept}'}, configs) is not None, family + kept
    for other in (
        'apiserver_request_total',
        'apiserver_current_inflight_requests',
        'apiserver_request_duration_seconds_bucket',
    ):
        assert _relabel({'__name__': other}, configs) is not None, other


def test_every_scrape_runs_at_vmagents_one_interval(applied: Run) -> None:
    """A rate over a window then reads the same number of samples from every source."""
    interval = _values(applied)['vmagent']['spec'].get('scrapeInterval', CHART_SCRAPE_INTERVAL)
    declared = [
        it.inputs['spec']
        for typ in (VM_NODE_SCRAPE, VM_POD_SCRAPE, VM_STATIC_SCRAPE)
        for it in applied.monitor.of_type(typ)
    ]
    # The scrapes the operator declares for the log store and its agents,
    # from the spec each is given there.
    declared += [
        it.inputs['spec']['serviceScrapeSpec'] for typ in (VL_SINGLE, VL_AGENT) for it in applied.monitor.of_type(typ)
    ]
    intervals = {
        **{f'kubelet {name}': spec.get('interval') for name, spec in _kubelet_scrapes(applied).items()},
        **{f'declared {i}': spec.get('interval') for i, spec in enumerate(declared)},
        **{
            f'declared {i} endpoint': endpoint.get('interval')
            for i, spec in enumerate(declared)
            for endpoint in [
                *spec.get('podMetricsEndpoints', []),
                *spec.get('endpoints', []),
                *spec.get('targetEndpoints', []),
            ]
        },
    }

    assert {name: it or interval for name, it in intervals.items()} == dict.fromkeys(intervals, interval)


#: The flags of vmsingle's endpoints that delete or copy what it stores: series
#: deletion, snapshots, and forced merges (`app/vmselect/main.go` L34 and
#: `app/vmstorage/main.go` L44-45 at VictoriaMetrics v1.150.0). Each takes a
#: file's contents where its value is `file://<path>` (`lib/flagutil/password.go`
#: L21-23, L96-97).
MUTATING_ENDPOINT_FLAGS = ('deleteAuthKey', 'snapshotAuthKey', 'forceMergeAuthKey')

#: Where the operator mounts each Secret a VictoriaMetrics object lists in its
#: `secrets` (`docs/api.md` at operator v0.74.0).
OPERATOR_SECRETS_DIR = '/etc/vm/secrets'


def test_each_mutating_endpoint_of_the_store_takes_a_generated_key_no_rendered_object_carries(
    applied: Run,
) -> None:
    """Each flag names a file of a Secret vmsingle mounts, holding a password of its own generated into state.

    The chart is installed behind the Secret, since vmsingle does not start
    without what it mounts.
    """
    spec = _values(applied)['vmsingle']['spec']
    mounted = set(spec.get('secrets', []))
    secrets = {
        (it.inputs['metadata']['namespace'], it.inputs['metadata'].get('name')): it
        for it in applied.monitor.of_type(SECRET)
    }
    generated = {Generating.generated(it.name) for it in applied.monitor.of_type(PASSWORD)}
    keys: list[str] = []

    for flag in MUTATING_ENDPOINT_FLAGS:
        path = spec.get('extraArgs', {}).get(flag, '')
        match = re.fullmatch(rf'file://{OPERATOR_SECRETS_DIR}/([^/]+)/([^/]+)', path)
        assert match, f'{flag}: {path!r} reads no mounted file'
        secret_name, key = match.groups()
        assert secret_name in mounted, flag
        secret = secrets[(conventions.MONITORING_NAMESPACE, secret_name)]
        # The SDK marks a Secret's `stringData` secret whatever it is given.
        value = secret.inputs['stringData']['value'][key]
        assert value in generated, flag
        keys.append(value)
        assert applied.urn(SECRET, secret.name) in applied.dependencies(CHART, STACK)
    assert len(set(keys)) == len(keys), 'two endpoints share a key'


# -- Resources ----------------------------------------------------------------------

#: The logical name of the chart each pin installs, as the program declares it.
INSTALLED_AS = {STACK_CHART: STACK, memory.METRICS_SERVER_CHART: METRICS_SERVER}


def _mib(quantity: str) -> int:
    """A memory quantity in the one unit the program writes, `Mi`."""
    match = re.fullmatch(r'(\d+)Mi', quantity)
    assert match, f'{quantity!r} is not in Mi'
    return int(match[1])


def _installed_memory(
    run: Run, containers: tuple[memory.Container, ...] = memory.CONTAINERS
) -> dict[str, Mapping[str, Any]]:
    """Each container's `resources`, read where its chart reads them in the values the program installs.

    A container the component declares itself is read in its declaration: each
    store's in that object's declared inputs, the issue receiver's and the
    commenter's in their containers of its Deployment, and the backup-sizes
    reader's in its Deployment's container.
    """
    declared = {
        memory.HISTORY_STORE.name: lambda: _history(run),
        memory.LOG_STORE.name: lambda: _log_store(run),
        memory.LOG_AGENT.name: lambda: _log_agents(run),
        memory.ISSUE_RECEIVER.name: lambda: _issue_receiver_container(run),
        memory.ISSUE_COMMENTER.name: lambda: _commenter_container(run),
        memory.BACKUP_SIZES.name: lambda: _backup_sizes_container(run),
    }
    found: dict[str, Mapping[str, Any]] = {}
    for container in containers:
        value: Any = (
            run.values(INSTALLED_AS[container.chart]) if container.chart is not None else declared[container.name]()
        )
        for key in container.path:
            value = value[key]
        found[container.name] = value
    return found


def _limited(resources: Mapping[str, Any], *where: str) -> None:
    """Both a request and a limit for CPU and for memory, each request at most its limit."""
    for resource in ('cpu', 'memory'):
        request, limit = resources['requests'][resource], resources['limits'][resource]
        assert quantity(request) <= quantity(limit), (*where, resource)


def test_every_container_the_stack_runs_requests_and_is_limited_in_cpu_and_memory(applied: Run) -> None:
    """The scheduler may place any of the stack's pods on a cloud node, where etcd shares the cores (workloads.md §1).

    Read where each chart reads a container's resources in the values the
    program installs, and on each store's init containers, which run before
    the store on the node it is given; a pod with one unlimited container has
    no pod-level limit at all.
    """
    for container in memory.CONTAINERS:
        _limited(_installed_memory(applied, (container,))[container.name], container.name)
    stores = {'vmsingle': _values(applied)['vmsingle']['spec'], 'vmsingle-history': _history(applied)['spec']}
    for store, spec in stores.items():
        assert spec['initContainers'], store
        for container in spec['initContainers']:
            _limited(container['resources'], store, container['name'])


def test_every_container_of_every_job_requests_and_is_limited_in_cpu_and_memory(applied: Run) -> None:
    """The scheduler may place a job's pod on a cloud node too (workloads.md §1)."""
    jobs = [it for it in applied.monitor.of_type(CRONJOB) if it.name.startswith(f'{STACK}-')]

    assert jobs
    for job in jobs:
        pod = job.inputs['spec']['jobTemplate']['spec']['template']['spec']
        for container in [*pod.get('initContainers', []), *pod['containers']]:
            _limited(container['resources'], job.name, container['name'])


def test_each_per_node_agent_outranks_every_pod_the_scheduler_may_place_on_its_node(applied: Run) -> None:
    """Its DaemonSet keeps it on its node, so a free pod placed first must not leave it nothing to preempt.

    The node exporter and the log agents. A free pod names no class and runs
    at 0, and a held pod at a class below the system's, so a class the system
    reserves outranks both. The log agents write their position and buffer
    to the node's system disk through a host path, so they write in the
    class that caps a writer to the disk etcd shares (cluster/nodes.md §1.2
    rule 5).
    """
    exporter = _values(applied)['prometheus-node-exporter']
    agents = _log_agents(applied)['spec']

    for name, spec in {'node exporter': exporter, 'log agents': agents}.items():
        assert spec['priorityClassName'].startswith('system-'), name
    assert agents['podMetadata']['annotations'][conventions.BLOCKIO_POD_ANNOTATION] == conventions.ETCD_DISK_WRITER.name


def test_every_memory_limit_is_at_least_its_request(applied: Run) -> None:
    """A limit under its request is refused by the API server, for the pod, at apply."""
    for name, resources in _installed_memory(applied).items():
        assert _mib(resources['limits']['memory']) >= _mib(resources['requests']['memory']), name


def test_grafana_installs_no_plugin_at_start(applied: Run) -> None:
    """Grafana's preinstall, its download of a plugin set on every start, is off, and no plugin is listed to install.

    `GF_PLUGINS_PREINSTALL_DISABLED` is Grafana's environment form of
    `[plugins] preinstall_disabled`; the chart installs what `plugins` lists.
    """
    grafana = _values(applied)['grafana']

    assert grafana['env']['GF_PLUGINS_PREINSTALL_DISABLED'] == 'true'
    assert not grafana.get('plugins')


# -- The rules ---------------------------------------------------------------------


def test_an_slo_alerts_subject_names_its_readings_labels_and_no_other() -> None:
    """A subject that misses a label the reading's series are told apart by, or names one they lack, is refused.

    The first would render one summary for two alerts of the rule; the
    second, a summary naming a label no alert of the rule carries.
    """
    (reading,) = (one for one in readings.READINGS if one.name == 'container_restarts')
    missing, extra = reading.per[1:], (*reading.per, 'instance')
    for labels in (missing, extra):
        subject = '/'.join(f'{{{{ $labels.{label} }}}}' for label in labels)
        with pytest.raises(ValueError, match='its subject names'):
            _ = slo(
                reading,
                alert='Restarting',
                tier=Tier.ROUTINE,
                subject=subject,
                title='重启',
                meaning='它重启了。',
                first_step='看日志。',
                reading=None,
                section='13.1',
            )


def _broken(
    subject: str | None = None, title: str = '坏了', meaning: str = '它坏了。', first_step: str = '看日志。'
) -> AlertRule:
    return AlertRule(
        alert='Broken',
        expr='vector(1)',
        tier=Tier.ROUTINE,
        subject=subject,
        title=title,
        meaning=meaning,
        first_step=first_step,
        reading=None,
        playbook=Citation('docs/operations.md', '3'),
    )


@pytest.mark.parametrize(
    'subject',
    [
        '',
        '{{ $labels.node }}\n{{ $labels.name }}',
        '{{ $labels.node }}@{{ $value }}',
        '{{ $labels.node }} {{ query "up" | first | value }}',
        '{{ $labels.node }} {{ printf "%s}" $value }}',
        '{{ $labels.node }} at {{ $labels.zone }}',
        '节点 {{ $labels.node }}',
    ],
)
def test_an_alerts_subject_is_the_values_of_its_labels_and_punctuation(subject: str) -> None:
    """A subject is refused where it is no line of text, reads a value, which would rewrite the summary, or holds a word."""
    with pytest.raises(ValueError, match='its subject'):
        _ = _broken(subject)


@pytest.mark.parametrize('text', ['', ' ', '坏了。\n看日志。', '{{ . }}坏了'])
@pytest.mark.parametrize('field', ['title', 'meaning', 'first_step'])
def test_the_plain_texts_of_an_alert_are_one_line_with_no_template(field: str, text: str) -> None:
    """A blank one says nothing, one over two lines breaks a notification's form, and a template can fail to render."""
    with pytest.raises(ValueError, match=f'its {field.replace("_", " ")} is'):
        _ = _broken(**{field: text})


@pytest.mark.parametrize(
    ('field', 'most'), [('title', TITLE_LENGTH), ('meaning', LINE_LENGTH), ('first_step', LINE_LENGTH)]
)
def test_an_alerts_text_past_its_length_is_refused(field: str, most: int) -> None:
    """A notification cuts a text longer than its bound; one of exactly the bound stands."""
    _ = _broken(**{field: '坏' * most})
    with pytest.raises(ValueError, match=f'its {field.replace("_", " ")} is'):
        _ = _broken(**{field: '坏' * (most + 1)})


@pytest.mark.parametrize(
    ('length', 'written'),
    [
        (dt.timedelta(minutes=1), '1 分钟'),
        (dt.timedelta(minutes=7, seconds=30), '7 分钟 30 秒'),
        (dt.timedelta(minutes=90), '90 分钟'),
        (dt.timedelta(hours=36), '36 小时'),
        (dt.timedelta(days=1), '1 天'),
        (dt.timedelta(days=10, hours=12), '10 天 12 小时'),
    ],
)
def test_a_length_reads_in_the_largest_unit_it_holds_more_than_one_of(length: dt.timedelta, written: str) -> None:
    """A bound beside a measured age is a length a reader takes in at once, with nothing of it dropped."""
    assert chinese(length) == written


def test_every_declared_rule_sends_each_text_a_notification_reads(applied: Run, wired: Recorder) -> None:
    """The summary, the title, the meaning and the first step reach alertmanager with every alert, and the title inside the summary."""
    for rule in [*_declared_rules(applied), *_alert_rules(wired)]:
        annotations = cast('Mapping[str, str]', rule['annotations'])
        assert annotations.keys() >= {'summary', 'title', 'meaning', 'first_step'}, rule['alert']
        assert annotations['summary'].endswith(annotations['title']), rule['alert']
        assert ('subject' in annotations) == (annotations['summary'] != annotations['title']), rule['alert']


def test_every_declared_rule_carries_a_census_tier_a_summary_and_a_playbook_that_resolves(
    applied: Run, wired: Recorder
) -> None:
    """The playbook rule as a gate: an alert whose response procedure is not written down is not shipped.

    Every rule the programs declare, whatever built it, is read off the
    declaration: `k8s-base`'s, and those of `apps` with a database wired
    beside it, whose component declares its drill's rules, and each is held
    to the gate (`apps_program.assert_playbooks_resolve`).
    """
    declared = _declared_rules(applied)
    beside = _alert_rules(wired)

    assert declared, 'the program declared no rule'
    assert beside, 'the wired database declared no rule'
    apps_program.assert_playbooks_resolve([*declared, *beside])


#: The counter vmsingle keeps of the rows it received and did not store, one
#: series per `reason` (`lib/timeserieslimits/timeseries_limits.go` L52-63 and
#: `app/vmstorage/main.go` L489-497 at VictoriaMetrics v1.150.0).
IGNORED_ROWS = 'vm_rows_ignored_total'


def test_a_row_the_store_ignores_for_any_reason_raises_an_alert(applied: Run) -> None:
    """A series the store ignores is lost whole and silently, so some rule reads the counter for every reason.

    A matcher on the counter would narrow the rule to the reasons it names,
    and a reason the store adds later would go unseen.
    """
    reading = re.compile(rf'\b{IGNORED_ROWS}\b(?!\s*\{{)')

    assert [rule['alert'] for rule in _declared_rules(applied) if reading.search(rule['expr'])]


def test_each_series_logs_dropped_reads_is_kept_by_its_jobs_scrape_and_nothing_else_is(applied: Run) -> None:
    """The log store's scrape and its agents' keep what the alert reads of each, under the job it selects them by.

    A scrape that kept short of the alert would leave it reading nothing, and
    nothing would report it: the job's targets still answer, so
    `ScrapeTargetDown` holds back. An agent's series carries its node, which
    the alert tells one agent's losses from another's by. Each endpoint's
    relabeling runs after the job the operator gives its scrape, for a pod
    scrape and a Service's alike, so the scrape's name does not matter.
    """
    (rule,) = [it for it in _declared_rules(applied) if it['alert'] == 'LogsDropped']
    endpoints = {
        LOG_STORE_JOB: _log_store(applied)['spec']['serviceScrapeSpec']['endpoints'],
        LOG_AGENT_JOB: _log_agents(applied)['spec']['serviceScrapeSpec']['endpoints'],
    }
    # A series either exports, which the alert does not read.
    unread = 'vl_bytes_ingested_total'

    for job, declared in endpoints.items():
        # vmagent writes `up` for a target itself, past the endpoint's relabeling.
        read = {it.metric for it in selectors(rule['expr']) if it.jobs is not None and job in it.jobs} - {'up'}
        assert read, job
        for metric in (*read, unread):
            written = [
                scraped[1]
                for endpoint in declared
                if (scraped := _pod_scraped(endpoint, 'any-name', 'worker', {'__name__': metric})) is not None
            ]
            if metric == unread:
                assert written == [None], job
                continue
            assert [series and series['job'] for series in written] == [job], (job, metric)
            if job == LOG_AGENT_JOB:
                assert [series and series['node'] for series in written] == ['worker'], metric


def test_each_series_the_pool_alerts_read_is_kept_by_the_drivers_scrape_under_its_node(applied: Run) -> None:
    """The scrape of TopoLVM's node pods keeps what the alerts read of them, under the job they select and the pod's node.

    `PoolFilling` would be silent for good over a series the scrape dropped,
    while the targets answer. The driver's count of its requests carries no
    node of its own, so the node is the target's.
    """
    (scrape,) = [
        it
        for it in applied.monitor.of_type(VM_POD_SCRAPE)
        if it.inputs['spec'].get('namespaceSelector', {}).get('matchNames') == [conventions.TOPOLVM_NAMESPACE]
    ]
    (endpoint,) = scrape.inputs['spec']['podMetricsEndpoints']
    # vmagent writes `up` for a target itself, past the endpoint's relabeling.
    read = {
        selector.metric
        for rule in _declared_rules(applied)
        for selector in selectors(rule['expr'])
        if selector.jobs is not None and TOPOLVM_NODE_JOB in selector.jobs
    } - {'up'}

    assert read
    for metric in read:
        scraped = _pod_scraped(endpoint, 'any-name', 'worker', {'__name__': metric})
        assert scraped is not None
        assert scraped[1] is not None, f'{metric} is dropped'
        assert (scraped[1]['job'], scraped[1]['node']) == (TOPOLVM_NODE_JOB, 'worker'), metric


def test_each_series_the_host_alerts_read_is_kept_by_the_hosts_scrape(applied: Run) -> None:
    """The scrape of the homelab host keeps what the alerts read of it, in each state they read, under the job they select.

    An alert would be silent for good over a series the scrape dropped, while
    the target answers.
    """
    (scrape,) = applied.monitor.of_type(VM_STATIC_SCRAPE)
    job = scrape.inputs['spec']['jobName']
    (endpoint,) = scrape.inputs['spec']['targetEndpoints']
    read = [
        {matcher.name: matcher.value for matcher in selector.matchers.matchers}
        | {'__name__': cast('str', selector.name)}
        for rule in _declared_rules(applied)
        # The target's own alert reads `up`, which vmagent writes past the
        # endpoint's relabeling.
        if rule['alert'] != TARGET_DOWN
        for selector in _vector_selectors(rule['expr'])
        if (JOB_LABEL, job) in _equalities(selector) and selector.name != 'up'
    ]

    assert read
    for selected in read:
        for state in selected.get('state', '').split('|'):
            sample = {**selected, 'state': state}
            assert _relabel(sample, endpoint['metricRelabelConfigs']) is not None, f'{sample} is dropped'


def test_the_rules_are_declared_behind_the_chart_that_defines_them(applied: Run) -> None:
    """pulumi-kubernetes waits for workloads, not for a definition's registration, so the order is declared."""
    chart = applied.urn(CHART, STACK)
    objects = [(typ, declared.name) for typ in OPERATOR_KINDS for declared in applied.monitor.of_type(typ)]

    assert objects
    for typ, name in objects:
        assert chart in applied.dependencies(typ, name), name


# -- The readings, their records, their alerts and the dashboard ---------------------


def _vector_selectors(expr: str) -> list[Any]:
    """Every vector selector of a PromQL expression, as `promql_parser` parses it."""
    found: list[Any] = []

    def visit(node: promql_parser.Expr) -> bool:
        if isinstance(node, promql_parser.VectorSelector):
            found.append(node)
        return True

    _ = promql_parser.walk(promql_parser.parse(expr), pre_visit=visit)
    return found


def _ranges(expr: str) -> set[dt.timedelta]:
    """The range of every range selector and every subquery of a PromQL expression."""
    found: set[dt.timedelta] = set()

    def visit(node: promql_parser.Expr) -> bool:
        if isinstance(node, promql_parser.MatrixSelector):
            found.add(node.range)
        if isinstance(node, promql_parser.SubqueryExpr) and node.range is not None:
            found.add(node.range)
        return True

    _ = promql_parser.walk(promql_parser.parse(expr), pre_visit=visit)
    return found


def _equalities(selector: Any) -> set[tuple[str, str]]:
    return {(m.name, m.value) for m in selector.matchers.matchers if m.op == promql_parser.MatchOp.Equal}


def test_the_node_exporters_series_are_labeled_with_the_node_they_are_read_on(applied: Run) -> None:
    """A reading of a node groups by `node`, which the operator gives a pod's target no other way.

    The endpoint is stated whole, so the chart's own drop of the kubelet's pod
    mounts is held too.
    """
    (endpoint,) = _values(applied)['prometheus-node-exporter']['vmScrape']['spec']['endpoints']
    target = {'__meta_kubernetes_pod_node_name': 'cp2', 'pod': 'node-exporter-x', 'namespace': STACK}
    mounted = {'__name__': 'node_filesystem_avail_bytes', 'mountpoint': '/var/lib/kubelet/pods/0/volumes/v'}

    assert (_relabel(target, endpoint['relabelConfigs']) or {}).get('node') == 'cp2'
    assert _relabel(mounted, endpoint['metricRelabelConfigs']) is None
    assert _relabel({**mounted, 'mountpoint': '/var'}, endpoint['metricRelabelConfigs']) is not None


def test_each_reading_is_recorded_once_under_its_name_and_the_window_it_computes_over(
    applied: Run,
) -> None:
    """The window a record's name carries is the range of every range selector and subquery of its expression.

    The bridge a series of kube-state-metrics is read through at a moment
    (`jobs.bridged`) is the one other range, which a reading over any window
    reads that series' value through.
    """
    records = {
        record: expr
        for record, expr in _declared_records(applied).items()
        if record.startswith(f'{readings.RECORD_PREFIX}:')
    }

    assert records == {reading.record: reading.expr for reading in readings.READINGS}
    for reading in readings.READINGS:
        assert reading.record.startswith(f'{readings.RECORD_PREFIX}:{reading.name}:'), reading.record
        assert _ranges(reading.expr) - {SERIES_BRIDGE} == {reading.window}, reading.record


def test_every_reading_selects_this_clusters_series_of_one_job(applied: Run) -> None:
    """The history holds the legacy cluster's series beside this one's, under `cluster="legacy"`.

    A sum by node, pod or namespace over both adds the two together, so every
    selector names this cluster, and every scraped one its job.
    """
    for reading in readings.READINGS:
        record, expr = reading.record, _declared_records(applied)[reading.record]
        for selector in _vector_selectors(expr):
            assert (readings.CLUSTER_LABEL, '') in _equalities(selector), f'{record}: {selector}'
            scraped = not re.fullmatch(rules.IMPORTED, selector.name or '')
            named = any(matcher.name == JOB_LABEL for matcher in selector.matchers.matchers)
            assert not scraped or named, f'{record}: {selector}'


def test_every_reading_reads_series_the_history_keeps_and_its_record_is_kept(applied: Run) -> None:
    """A reading is computed again over every period on record, which the history holds only of the class it keeps.

    A reading whose inputs the history does not keep says so, and its record
    is kept all the same.
    """
    relabeling = _history_write(applied)['inlineUrlRelabelConfig']

    for reading in readings.READINGS:
        kept = [
            _relabel(
                {'__name__': selector.metric, **({JOB_LABEL: min(selector.jobs)} if selector.jobs else {})}, relabeling
            )
            is not None
            for selector in selectors(reading.expr)
        ]
        assert all(kept) is reading.inputs_kept, reading.record
        assert _relabel({'__name__': reading.record}, relabeling) is not None, reading.record


def test_every_recorded_series_an_alert_or_the_dashboard_reads_is_declared(applied: Run) -> None:
    records = _declared_records(applied)
    prefix = f'{readings.RECORD_PREFIX}:'
    read = [
        selector.metric
        for rule in _declared_rules(applied)
        for selector in selectors(rule['expr'])
        if selector.metric.startswith(prefix)
    ] + [
        selector.metric
        for panel in _dashboard(applied)['panels']
        for target in panel.get('targets', [])
        for selector in selectors(_offset(target['expr']))
        if selector.metric.startswith(prefix)
    ]

    assert read
    assert set(read) <= set(records)


#: An SLO alert's expression: a recorded series, the matcher its budget binds
#: by, and the comparison with the budget's limit.
_SLO = re.compile(r'^(?P<record>[\w:]+)\{(?P<scope>[^}]*)\} (?P<bound>[<>]) (?P<limit>\S+)$')


def test_each_slo_alert_fires_where_its_reading_leaves_its_budget(applied: Run) -> None:
    """The threshold of an alert over a reading with a budget is that budget, on the series the budget binds.

    A reading with no budget is a diagnostic, which the gate does not judge,
    so an alert over its record has no budget to agree with.
    """
    by_record = {reading.record: reading for reading in readings.READINGS}
    prefix = f'{readings.RECORD_PREFIX}:'
    over_readings = [rule for rule in _declared_rules(applied) if rule['expr'].startswith(prefix)]
    budgeted = [rule for rule in over_readings if by_record[rule['expr'].partition('{')[0]].budget is not None]

    assert budgeted
    for rule in budgeted:
        match = _SLO.match(rule['expr'])
        assert match, rule['expr']
        budget = by_record[match['record']].budget
        assert budget is not None, rule['alert']
        assert (match['scope'], match['bound'], float(match['limit'])) == (budget.scope, budget.bound, budget.limit)


#: The multiplier of each unit a budget is stated in, to the unit its reading is in.
_BUDGET_UNITS = {'ms': 1e-3, 's': 1.0, '%': 1e-2, 'GiB': 2.0**30, 'MB/s': 1e6, 'core': 1.0, 'IOPS': 1.0}
_STATED = re.compile(r'(?<![\w.])(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>ms|s|%|GiB|MB/s|core|IOPS)?(?!\w)')

#: The window a budget's phrase states it over, where it states one.
_STATED_WINDOW = re.compile(r'(?:in|over) every (?P<minutes>\d+) minutes|(?P<hour>averaged over an hour)')

#: The glitch a budget's phrase lets pass: the longest spell, and how far apart two must start.
_STATED_GLITCH = re.compile(
    r'for at most (?P<lasting>\d+(?:\.\d+)?) minutes at a stretch and at most once in any (?P<apart>\d+) hours'
)


def _section(document: str, number: str) -> str:
    """The prose of one numbered section of a document, its subsections included, on one line."""
    lines = prose(document).splitlines()
    heading = re.compile(rf'^(#+)\s+§?{re.escape(number)}\.?\s')
    ((start, opened),) = [(index, match) for index, line in enumerate(lines) if (match := heading.match(line))]
    depth = len(opened[1])
    end = next(
        (
            index
            for index in range(start + 1, len(lines))
            if (other := re.match(r'^(#+)\s', lines[index])) and len(other[1]) <= depth
        ),
        len(lines),
    )
    return ' '.join(' '.join(lines[start:end]).split())


def _limit(stated: str, bound: readings.Bound) -> float:
    """The number a budget's phrase states, in its reading's unit.

    Where the phrase states an absence, the reading's value where all is
    well: none of what it counts, under `AT_MOST`, or one where what is
    absent is a second (`twice`); and under `AT_LEAST`, 1, the value of a
    reading that holds a path up or a peer connected.
    """
    if stated.startswith(('no ', 'none ')) or stated.endswith('not increasing'):
        if bound is readings.Bound.AT_LEAST:
            return 1.0
        return 1.0 if re.search(r'\btwice\b', stated) else 0.0
    match = _STATED.search(stated)
    assert match, stated
    return float(match['number']) * _BUDGET_UNITS[match['unit'] or 's']


def test_each_budget_is_the_one_its_source_states(applied: Run) -> None:
    """A budget's limit is the number of the canon's phrase, and the phrase stands in the section it names.

    Where the phrase states the window the budget holds over, that is the
    reading's window. A glitch's phrase stands there too, and its minutes
    and hours are the glitch's `lasting` and `apart`.
    """
    _ = applied
    bounded = [(reading, reading.budget) for reading in readings.READINGS if reading.budget is not None]

    assert bounded
    for reading, budget in bounded:
        text = _section((ROOT / budget.source.document).read_text(), budget.source.section)
        assert budget.stated in text, f'{reading.record}: {budget.source} does not say {budget.stated!r}'
        assert _limit(budget.stated, budget.bound) == pytest.approx(budget.limit), reading.record
        if window := _STATED_WINDOW.search(budget.stated):
            stated = dt.timedelta(hours=1) if window['hour'] else dt.timedelta(minutes=int(window['minutes']))
            assert stated == reading.window, reading.record
        glitch = budget.glitch
        if glitch is not None:
            assert glitch.stated in text, f'{reading.record}: {budget.source} does not say {glitch.stated!r}'
            spells = _STATED_GLITCH.fullmatch(glitch.stated)
            assert spells, glitch.stated
            lasting = dt.timedelta(minutes=float(spells['lasting']))
            assert (lasting, dt.timedelta(hours=int(spells['apart']))) == (glitch.lasting, glitch.apart), reading.record


def _namespaces(run: Run) -> set[str]:
    """Every namespace the program declares an object in, a chart's installation among them."""
    found: set[str] = set()
    for declared in run.monitor.declared:
        metadata: Mapping[str, Any] = declared.inputs.get('metadata') or {}
        named: list[object] = [metadata.get('namespace'), declared.inputs.get('namespace')]
        if declared.typ == NAMESPACE:
            named.append(metadata['name'])
        found.update(it for it in named if isinstance(it, str))
    return found


def test_the_platforms_namespaces_are_the_ones_k8s_base_declares_objects_in(applied: Run) -> None:
    """A pod in a namespace `k8s-base` uses is the platform's, so a namespace it adds is never read as a workload's."""
    assert set(readings.PLATFORM_NAMESPACES) == _namespaces(applied)


def _dashboard(run: Run) -> dict[str, Any]:
    (declared,) = [
        it for it in run.monitor.of_type(CONFIGMAP) if it.inputs['metadata'].get('name') == dashboard.CONFIGMAP
    ]
    return json.loads(declared.inputs['data'][dashboard.FILE])


def _series(expr: str) -> set[tuple[str, frozenset[str] | None]]:
    """The series an expression reads, by metric and job, whatever range it reads each over."""
    return {(selector.metric, selector.jobs) for selector in selectors(expr)}


def _offset(expr: str) -> str:
    """A panel's query as Grafana sends it, the offset variable and the panel's step at durations."""
    return expr.replace('$__interval', '1m').replace(f'${dashboard.OFFSET_VARIABLE}', '1d')


def test_the_dashboard_is_a_configmap_the_charts_sidecar_hands_to_grafana(applied: Run) -> None:
    """The stack's sidecar collects a `ConfigMap` labeled `grafana_dashboard: "1"`, in every namespace.

    `values.yaml`, `grafana.sidecar.dashboards`, at stack chart 0.91.2, with
    `searchNamespace` at the value the grafana chart reads as every one
    (12.7.3): an application declares its dashboard in its own.
    """
    (declared,) = [
        it for it in applied.monitor.of_type(CONFIGMAP) if it.inputs['metadata'].get('name') == dashboard.CONFIGMAP
    ]
    metadata = declared.inputs['metadata']

    assert metadata['labels'] == {'grafana_dashboard': '1'}
    sidecar = _values(applied)['grafana']['sidecar']['dashboards']
    assert (sidecar['resource'], sidecar['searchNamespace']) == ('configmap', ['ALL'])
    # The values leave the rest of what the sidecar collects at those defaults.
    assert {'enabled', 'label', 'labelValue', 'resourceName'}.isdisjoint(sidecar)


def test_every_reading_has_a_panel_computing_it_and_an_earlier_period_from_the_history(
    applied: Run,
) -> None:
    """Each panel computes its reading from the history's series, and draws the same query as of an earlier time.

    The history keeps every period of a reading's inputs, so a panel reads
    those, and the record only where the history keeps no input. A reading
    per node is drawn for the control planes.
    """
    model = _dashboard(applied)
    (history,) = [it['uid'] for it in _grafana_datasources(applied) if it['url'] == _history_service(applied)]
    variables = {it['name'] for it in model['templating']['list']}
    panels = [panel for panel in model['panels'] if panel['type'] != 'row']

    assert dashboard.OFFSET_VARIABLE in variables
    assert len(panels) == len(readings.READINGS)
    for reading in readings.READINGS:
        (panel,) = [it for it in panels if it['description'].startswith(f'`{reading.record}`')]
        now, earlier = panel['targets']
        computed = reading.expr if reading.inputs_kept else reading.record
        assert {panel['datasource']['uid'], now['datasource']['uid'], earlier['datasource']['uid']} == {history}
        assert _series(now['expr']) == _series(computed), reading.record
        assert _series(_offset(earlier['expr'])) == _series(computed), reading.record
        assert f'offset ${dashboard.OFFSET_VARIABLE}' in earlier['expr'], reading.record
        shown = set(re.findall(r'"node", "([^"]+)"', now['expr']))
        assert shown == (set(conventions.CLOUD_NODES) if 'node' in reading.per else set()), reading.record


# -- The scrape-target family -------------------------------------------------------

#: The scrape-target family's alert on a job, by name.
TARGET_DOWN = target_down('a-job').alert


def _scrape_jobs() -> tuple[ScrapeJob, ...]:
    return scrape_jobs(STACK, STACK_CHART)


def _family(declared: Sequence[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """The declared rules split in two: `ScraperDown` and the scrape-target family's alert on each job, and every other."""
    family = {SCRAPER_DOWN.alert, TARGET_DOWN}
    return [rule for rule in declared if rule['alert'] in family], [
        rule for rule in declared if rule['alert'] not in family
    ]


@pytest.mark.parametrize(
    ('expr', 'expected'),
    [
        ('increase(a_total[15m]) > 0', (Selector('a_total', None, dt.timedelta(minutes=15)),)),
        ('vector(1)', ()),
        (
            'time() - max by (namespace, name) (a_seconds{class="daily"}) > 36h',
            (Selector('a_seconds', None, None),),
        ),
        (
            'sum(rate(a_total{job="x"}[5m])) by (instance) / on(instance) group_left(node) b_info',
            (Selector('a_total', frozenset({'x'}), dt.timedelta(minutes=5)), Selector('b_info', None, None)),
        ),
        (
            'a offset 1h30m or b{namespace="n", job=~"x|y-z"} unless absent(c) > bool 0',
            (Selector('a', None, None), Selector('b', frozenset({'x', 'y-z'}), None), Selector('c', None, None)),
        ),
        ('max without (cpu) (a) > 0', (Selector('a', None, None),)),
        (
            'max_over_time((a > 0)[1h:5m]) and last_over_time(b[5m] offset 1h) and c',
            (
                Selector('a', None, dt.timedelta(hours=1)),
                Selector('b', None, dt.timedelta(minutes=5)),
                Selector('c', None, None),
            ),
        ),
        (
            'max_over_time(last_over_time(a[5m])[1h:5m]) + b',
            (Selector('a', None, dt.timedelta(minutes=5)), Selector('b', None, None)),
        ),
        ('a * on() group_left b', (Selector('a', None, None), Selector('b', None, None))),
    ],
)
def test_the_reader_finds_each_selector_and_nothing_else(expr: str, expected: tuple[Selector, ...]) -> None:
    """Functions, aggregations, keywords, grouping labels, durations and label values select nothing.

    A selector is read over the range of its range selector or of the
    innermost subquery that holds it, and at an instant outside both.
    """
    assert selectors(expr) == expected


@pytest.mark.parametrize(
    'expr',
    [
        '{job="x"} == 0',
        '{__name__="a"}',
        'a{__name__=~"b"}',
        'a{__name__="a"}',
        'a{job!="x"}',
        'a{job=~"x.*"}',
        'a{job="x", job="y"}',
        'a $ b',
        'a{job="x" or job="y"}',
        'a{job=~"a.b"}',
        'a{job=""}',
        'a{job=~"x|"}',
        'a{job="x|y"}',
        'a default 0',
    ],
)
def test_the_reader_refuses_an_expression_it_cannot_follow(expr: str) -> None:
    """A selector it could only read short is refused rather than skipped, and so is what the parser refuses.

    That is no metric, alternatives of matchers, no definite set of jobs, and
    MetricsQL's own syntax.
    """
    with pytest.raises(ValueError, match=re.escape(repr(expr))):
        _ = selectors(expr)


def test_a_metric_read_by_name_alone_is_read_from_each_job_that_exports_it() -> None:
    """A selector naming its job reads that job; one naming none reads every job whose `exports` claims the name."""
    jobs = (ScrapeJob('one', 'shared_.+|one_.+'), ScrapeJob('two', 'shared_.+'))

    assert inputs('one_a + two_b{job="two"}', jobs) == {'one', 'two'}
    assert inputs('shared_a > 0', jobs) == {'one', 'two'}
    assert inputs('one_a{job="elsewhere"}', jobs) == {'elsewhere'}


@pytest.mark.parametrize(
    'metric', ['cilium_drop_count_total', 'kube_apiserver_pod_logs_backend_tls_failure_total', 'up']
)
def test_a_metric_no_job_exports_is_refused_naming_it(metric: str) -> None:
    """A rule cannot read a series whose job would go unwatched: the name must be a job's, or the selector name one.

    The API server's `kube_apiserver_` families share kube-state-metrics'
    prefix and are not its, and `up` is every target's.
    """
    with pytest.raises(ValueError, match=re.escape(repr(metric))):
        _ = inputs(f'{metric} > 0', _scrape_jobs())


def test_a_recorded_series_is_read_from_the_jobs_its_recording_rule_reads() -> None:
    """An alert over a reading reads the jobs the reading does, through every record it is built on."""
    jobs = (ScrapeJob('one', 'one_.+'),)
    records = {'kluster:a:5m': 'sum(rate(one_a[5m]))', 'kluster:b:5m': 'kluster:a:5m + two_b{job="two"}'}

    assert inputs('kluster:b:5m > 0', jobs, records) == {'one', 'two'}
    with pytest.raises(ValueError, match=re.escape("'kluster:b:5m'")):
        _ = inputs('kluster:b:5m > 0', jobs)


def test_an_imported_series_is_read_from_no_scrape_job() -> None:
    """OCI's series are written by the pull, which its own scheduled-job rows watch, and no target stands for them."""
    from kluster.components.monitoring import oci_pull

    for namespace, metrics in oci_pull.METRICS.items():
        for metric in metrics:
            assert inputs(f'{namespace}_{metric} > 0', _scrape_jobs()) == frozenset(), metric


@pytest.mark.parametrize(
    ('expr', 'records'),
    [
        ('max by (node) (kube_node_info) == 0', {}),
        ('kube_node_info{job="kube-state-metrics"} offset 10m > 0', {}),
        ('max_over_time(kube_node_info[1m]) == 0', {}),
        ('last_over_time((kube_node_info == 0)[1m:30s])', {}),
        ('kluster:a:5m > 0', {'kluster:a:5m': 'max_over_time(kube_node_info[5m]) or 0 * count(kube_node_info)'}),
    ],
)
def test_a_series_of_kube_state_metrics_read_over_less_than_an_unreported_gap_is_refused(
    expr: str, records: Mapping[str, str]
) -> None:
    """A gap in kube-state-metrics' series goes unreported for `TARGET_DOWN_PENDING`, and a rule reads one over at least that.

    Its series is told by the job it is read from, by its `job` or by the
    job's exports, and an alert over a reading is held to what the reading
    reads.
    """
    with pytest.raises(ValueError, match=re.escape("'kube_node_info'")):
        _ = inputs(expr, _scrape_jobs(), records)


def test_every_job_an_alerting_rule_reads_has_a_target_alert_and_no_other_job_has_one(
    applied: Run,
) -> None:
    """The family is a definition: the jobs whose series the declared rules read, each watched once.

    Read off the declaration, every alert outside the family through the
    reader, the declared recording rules and the scrape jobs' exports,
    against the job each target alert is labeled with and reads.
    """
    watching, reading = _family(_declared_rules(applied))
    jobs = _scrape_jobs()
    records = _declared_records(applied)
    read = {job for rule in reading for job in inputs(rule['expr'], jobs, records)}
    watched = [rule['labels'][JOB_LABEL] for rule in watching if rule['alert'] == TARGET_DOWN]

    assert read, 'no rule reads a scrape job'
    assert sorted(watched) == sorted(read)
    for rule in watching:
        if rule['alert'] == TARGET_DOWN:
            # The condition that holds every target alert back alike reads jobs of its own, which this alert does not watch.
            own = rule['expr'].replace(CLOUD_NODES_UNREAD, 'vector(0)')
            named = {selector.jobs for selector in selectors(own) if selector.jobs is not None}
            assert named == {frozenset({rule['labels'][JOB_LABEL]})}, rule['expr']


def test_the_family_waits_out_two_scrapes_and_an_evaluation(applied: Run) -> None:
    """A single failed scrape, a restart, or the stagger of jobs going stale as vmagent stops, reports nothing.

    Both intervals are read off what the program declares, as the
    scheduled-job family's lag is.
    """
    values = _values(applied)
    scrape = _duration(values['vmagent']['spec']['scrapeInterval'])
    evaluation = _duration(values['vmalert']['spec']['evaluationInterval'])
    watching, _ = _family(_declared_rules(applied))

    assert watching
    for rule in watching:
        assert _duration(rule['for']) > 2 * scrape + evaluation, rule['alert']


def test_the_scrapes_the_job_names_follow_keep_the_job_they_are_derived_from(applied: Run) -> None:
    """`scrape_jobs` derives each job from a default the declared objects leave in place.

    The operator's scrape of its own objects takes the job from the Service's
    name (`servicescrape.go` L209-220 at operator v0.74.0) unless the object's
    `serviceScrapeSpec` says otherwise, and the stack chart's scrape of
    kube-state-metrics takes it from its `jobLabel`, which the component's
    values leave to the chart, as no endpoint they state relabels `job`. That the live series carry the names is the recent
    store's to show (operations.md §6.4).
    """
    values = _values(applied)
    history = _history(applied)
    specs = {name: values[name]['spec'] for name in ('vmsingle', 'vmagent', 'vmalert', 'alertmanager')} | {
        'history': history['spec']
    }

    for name, spec in specs.items():
        assert 'serviceScrapeSpec' not in spec, name
    ksm = values['kube-state-metrics'].get('vmScrape', {}).get('spec', {})
    assert 'jobLabel' not in ksm
    for endpoint in ksm.get('endpoints', []):
        relabeled = [it.get('targetLabel') for it in endpoint.get('relabelConfigs', [])]
        assert 'job' not in relabeled, endpoint


# -- alertmanager's receivers and routes ---------------------------------------------


def test_home_assistants_receiver_reads_the_webhooks_url_from_its_sealed_secret(applied: Run) -> None:
    """The URL is in no rendered configuration: each of its webhooks names the sealed value's Secret, in its namespace.

    The operator reads `url_secret` from the receiver object's own namespace
    (`vmalertmanagerconfig_types.go` L533-563 at operator v0.74.0), which is
    therefore the namespace the value is sealed to.
    """
    receiver = _receiver(applied)
    webhooks = _webhooks(applied, RECEIVER)

    assert receiver['metadata']['namespace'] == WEBHOOK.namespace
    assert webhooks
    for webhook in webhooks:
        assert 'url' not in webhook
        assert webhook['url_secret']['name'] == WEBHOOK.name


def test_every_receiver_is_sent_resolutions(applied: Run) -> None:
    """Every webhook sends an alert's resolution (operations.md §4).

    Home Assistant withdraws the alert's notification on it, and the issue
    receiver marks the alert's issue resolved. The field is stated on every
    webhook rather than left to a default, so the rendered configuration
    itself says what reaches each.
    """
    webhooks = [
        config for spec in _receiver(applied)['spec']['receivers'] for config in spec.get('webhook_configs', [])
    ]

    assert {spec['name'] for spec in _receiver(applied)['spec']['receivers']} == {RECEIVER, ISSUE_RECEIVER}
    for webhook in webhooks:
        assert webhook.get('send_resolved') is True


def test_the_sealed_webhook_is_declared_where_the_receiver_reads_it(applied: Run) -> None:
    """Sealed in, the value becomes the Secret the receiver names, at the scope the census row seals it.

    The key the receiver reads is one the SealedSecret renders rather than
    the sealed id, and it renders a URL at Home Assistant's own address
    around the id; `test_sealing` opens it as the controller does.
    """
    receiver = _receiver(applied)
    (secret,) = [
        it.inputs for it in applied.monitor.of_type(SEALED_SECRET) if it.inputs['metadata']['name'] == WEBHOOK.name
    ]
    keys = {config['url_secret']['key'] for config in _webhooks(applied, RECEIVER)}
    rendered = secret['spec']['template']['data']

    assert secret['metadata']['namespace'] == receiver['metadata']['namespace']
    assert secret['spec']['encryptedData'] == SEALED[WEBHOOK.name]
    assert secret['metadata']['annotations'] == {f'sealedsecrets.bitnami.com/{WEBHOOK.scope.value}': 'true'}
    assert keys
    assert keys <= set(rendered) - set(WEBHOOK.keys)
    for key in keys:
        url = urlsplit(cast('str', rendered[key]))
        assert (url.scheme, url.hostname, url.port) == (
            'http',
            str(conventions.HOME_ASSISTANT.v4),
            conventions.HOME_ASSISTANT_PORT,
        )


_DURATION = re.compile(r'^(\d+)([smhdw])$')
_UNITS = {'s': 'seconds', 'm': 'minutes', 'h': 'hours', 'd': 'days', 'w': 'weeks'}


def _duration(text: str) -> dt.timedelta:
    match = _DURATION.match(text)
    assert match, f'{text!r} is no single-unit duration'
    return dt.timedelta(**{_UNITS[match[2]]: int(match[1])})


def _routes(route: Mapping[str, Any], labels: Mapping[str, str]) -> list[Mapping[str, Any]]:
    """Every route an alert with these labels ends on, from `route` down, each with what it inherits.

    alertmanager's walk (`Route.Match` in `dispatch/route.go` at alertmanager
    v0.32.1): a route whose matchers do not all hold takes nothing; one that
    does tries its children in order, and stops at the first child that took
    the alert unless that child continues; it ends the alert itself when no
    child took it. Each matcher is an equality, the one form written here. A
    child inherits what it does not set, but its matchers and whether it
    continues.
    """
    if not all(_matches(matcher, labels) for matcher in route.get('matchers', [])):
        return []
    inherited = {key: value for key, value in route.items() if key not in ('routes', 'matchers', 'continue')}
    ended: list[Mapping[str, Any]] = []
    for child in route.get('routes', []):
        taken = _routes({**inherited, **child}, labels)
        ended += taken
        if taken and not child.get('continue', False):
            break
    return ended or [route]


def _matches(matcher: str, labels: Mapping[str, str]) -> bool:
    name, value = re.fullmatch(r'\s*([\w]+)\s*=\s*"(.*)"\s*', matcher).groups()  # pyright: ignore[reportOptionalMemberAccess] -- an unparsable matcher fails the case
    return labels.get(name) == value


def _top_route(run: Run) -> Mapping[str, Any]:
    """The receiver's route as the operator places it under alertmanager's root.

    The operator adds `namespace = "<the object's namespace>"` to the top route
    of every VMAlertmanagerConfig unless the VMAlertmanager disables it
    (`config.go` `buildRoute` at operator v0.74.0).
    """
    receiver = _receiver(run)
    route = dict(receiver['spec']['route'])
    if not _values(run)['alertmanager']['spec'].get('disableNamespaceMatcher', False):
        route['matchers'] = [*route.get('matchers', []), f'namespace="{receiver["metadata"]["namespace"]}"']
    return route


def _alert_labels(rule: Mapping[str, Any]) -> dict[str, str]:
    """The labels an alert of a declared rule reaches alertmanager with: the rule's own, and its name, which vmalert adds."""
    return {**cast('Mapping[str, str]', rule['labels']), 'alertname': rule['alert']}


def _receivers_for(tier: str | None, alert: str) -> set[str]:
    """Where cluster/architecture.md §4.3 sends an alert.

    The cluster's check-in restarts Home Assistant's timer, and the issue
    leg's rewrites its standing issue; an `urgent` alert is a push; every
    other alert, of any other tier or of none, is an issue alone.
    """
    if alert == HEARTBEAT.alert or tier == Tier.URGENT.value:
        return {RECEIVER}
    return {ISSUE_RECEIVER}


def test_every_alert_reaches_the_receivers_its_tier_is_delivered_by(applied: Run, wired: Recorder) -> None:
    """Each declared rule's alert, and an alert of no tier and of a tier no route names, ends where its tier sends it.

    Read with its own labels alone: the check-ins carry no label but their
    tier, so a route confined to a namespace would drop them. Every route
    that ends an alert on the issue receiver groups by every label, so each
    post carries one alert and the issue it finds is that alert's
    (`components.monitoring.issues`).
    """
    top = _top_route(applied)
    declared = [_alert_labels(rule) for rule in [*_declared_rules(applied), *_alert_rules(wired)]]
    beside = [{'alertname': 'Untiered'}, {'alertname': 'Unrouted', TIER_LABEL: 'unheard-of'}]

    assert {labels['alertname'] for labels in declared} >= {HEARTBEAT.alert, ISSUE_LEG_CHECK_IN.alert}
    for labels in [*declared, *beside]:
        ended = _routes(top, labels)
        assert {route['receiver'] for route in ended} == _receivers_for(labels.get(TIER_LABEL), labels['alertname']), (
            labels
        )
        for route in ended:
            if route['receiver'] == ISSUE_RECEIVER:
                assert route['group_by'] == ['...'], labels


def test_the_clusters_check_in_repeats_inside_its_timer(applied: Run) -> None:
    """Its repeat reaches Home Assistant at most a group interval after the repeat interval, inside the timer it restarts (rfc-007 §7.3)."""
    (check_in,) = [rule for rule in _declared_rules(applied) if rule['alert'] == HEARTBEAT.alert]
    (route,) = _routes(_top_route(applied), _alert_labels(check_in))

    latest = _duration(route['repeat_interval']) + _duration(route['group_interval'])
    assert latest < HEARTBEAT_TIMER


# -- The issue receiver ---------------------------------------------------------------


def _flag(command: Sequence[str], name: str) -> str:
    """The value of the flag `--<name>=<value>` on a command line."""
    (value,) = [it.removeprefix(f'--{name}=') for it in command if it.startswith(f'--{name}=')]
    return value


def test_alertmanager_posts_to_the_issue_receivers_service_naming_the_ops_repository(applied: Run) -> None:
    """The webhook's address is the receiver's Service, on the port that reaches the commenter, and the query names the repository.

    The Service selects the receiver's pods, and its port targets the
    commenter's container port by name, the one the commenter listens on;
    the commenter relays each post to the receiver's container port, the one
    the receiver listens on. The receiver reads the repository its issues are
    written in from the post's query (`resolveRepository` in
    `pkg/notifier/github.go` at alertmanager-to-github v0.3.2).
    """
    (webhook,) = _webhooks(applied, ISSUE_RECEIVER)
    url = urlsplit(cast('str', webhook['url']))
    (service,) = [it.inputs for it in applied.monitor.of_type(SERVICE) if it.inputs['metadata']['name'] == issues.NAME]
    pod = _issue_receiver(applied)['spec']['template']
    (port,) = service['spec']['ports']
    commenter, receiver = _commenter_container(applied), _issue_receiver_container(applied)
    commenter_ports = {it['name']: it['containerPort'] for it in commenter['ports']}
    receiver_ports = {it['containerPort'] for it in receiver['ports']}
    relayed = urlsplit(_flag(commenter['command'], 'receiver'))
    query = dict(parse_qsl(url.query))

    assert url.hostname == f'{service["metadata"]["name"]}.{service["metadata"]["namespace"]}.svc'
    assert url.port == port['port']
    assert int(_flag(commenter['command'], 'port')) == commenter_ports[port['targetPort']]
    assert relayed.port == int(_flag(receiver['args'], 'listen').removeprefix(':'))
    assert relayed.port in receiver_ports
    assert service['spec']['selector'].items() <= pod['metadata']['labels'].items()
    assert f'{query["owner"]}/{query["repo"]}' == conventions.forge.OPS.full_name


@pytest.mark.parametrize('name', [memory.ISSUE_RECEIVER.name, memory.ISSUE_COMMENTER.name])
def test_the_issue_receiver_and_its_commenter_read_the_alerts_apps_key_from_its_sealed_secret(
    applied: Run, name: str
) -> None:
    """The key is in no rendered object: each container's variable names the Secret the census row is sealed into, beside it.

    Sealed in, the value becomes a Secret of the row's name in the row's
    namespace, which is the namespace the receiver's pod runs in, at the scope
    the row seals it.
    """
    container = _issue_pod_container(applied, name)
    namespace = _issue_receiver(applied)['metadata']['namespace']
    variables = {it['name']: it for it in container.get('env', [])}
    (secret,) = [
        it.inputs for it in applied.monitor.of_type(SEALED_SECRET) if it.inputs['metadata']['name'] == ALERTS_KEY.name
    ]

    assert 'value' not in variables[issues.KEY_VARIABLE]
    reference = variables[issues.KEY_VARIABLE]['valueFrom']['secretKeyRef']
    assert reference['name'] == ALERTS_KEY.name
    assert reference['key'] in ALERTS_KEY.keys
    assert secret['metadata']['namespace'] == namespace == ALERTS_KEY.namespace
    assert secret['spec']['encryptedData'] == SEALED[ALERTS_KEY.name]
    assert secret['metadata']['annotations'] == {f'sealedsecrets.bitnami.com/{ALERTS_KEY.scope.value}': 'true'}


def test_the_issue_receivers_series_carry_its_job_whatever_the_scrape_is_named(applied: Run) -> None:
    """vmagent scrapes the receiver's pods, and its count of the writes it completed is read under `issues.JOB`.

    The scrape selects the pods the Deployment runs, on the receiver's own
    port rather than the commenter's.
    """
    (scrape,) = [
        it
        for it in applied.monitor.of_type(VM_POD_SCRAPE)
        if it.inputs['spec']['selector']['matchLabels'] == dict(issues.LABELS)
    ]
    pod = _issue_receiver(applied)['spec']['template']
    ports = {it['name'] for it in _issue_receiver_container(applied)['ports']}
    sample = {'__name__': 'github_api_requests_total', 'api': 'issues', 'status': '200'}

    assert scrape.inputs['spec']['selector']['matchLabels'].items() <= pod['metadata']['labels'].items()
    for name in (scrape.name, 'another-name'):
        written = [
            scraped[1]
            for endpoint in scrape.inputs['spec']['podMetricsEndpoints']
            if (scraped := _pod_scraped(endpoint, name, 'worker', sample)) is not None and scraped[1] is not None
        ]
        assert {endpoint['port'] for endpoint in scrape.inputs['spec']['podMetricsEndpoints']} <= ports
        assert [series['job'] for series in written] == [issues.JOB], name


# -- The backup-sizes reader ------------------------------------------------------------


def test_the_backup_sizes_readers_series_carry_its_job_and_the_sources_namespace(applied: Run) -> None:
    """vmagent scrapes the reader's pods, and what each claim's copy read is kept under `backup_sizes.JOB` in the claim's namespace.

    The scrape selects the pods the Deployment runs, on the container's port,
    and keeps the namespace the reader serves, the source's, over the
    monitoring namespace its pod runs in, whatever the scrape is named.
    """
    (scrape,) = [
        it
        for it in applied.monitor.of_type(VM_POD_SCRAPE)
        if it.inputs['spec']['selector']['matchLabels'] == dict(backup_sizes.LABELS)
    ]
    pod = _backup_sizes(applied)['spec']['template']
    ports = {it['name'] for it in _backup_sizes_container(applied)['ports']}
    sample = {'__name__': rules.CLAIM_FILES, 'namespace': 'golinks', 'repository': 'data'}

    assert scrape.inputs['spec']['selector']['matchLabels'].items() <= pod['metadata']['labels'].items()
    for name in (scrape.name, 'another-name'):
        written = [
            scraped[1]
            for endpoint in scrape.inputs['spec']['podMetricsEndpoints']
            if (scraped := _pod_scraped(endpoint, name, 'worker', sample)) is not None and scraped[1] is not None
        ]
        assert {endpoint['port'] for endpoint in scrape.inputs['spec']['podMetricsEndpoints']} <= ports
        assert [(series['job'], series['namespace']) for series in written] == [(backup_sizes.JOB, 'golinks')], name


def test_the_backup_sizes_reader_reads_the_sources_kube_state_metrics_reads_and_nothing_else(applied: Run) -> None:
    """Its account's one grant reads `ReplicationSource` objects, without a verb that writes, and is bound to the account its pod runs as."""
    source = custom_resources.REPLICATION_SOURCE
    pod = _backup_sizes(applied)['spec']['template']['spec']
    namespace = _backup_sizes(applied)['metadata']['namespace']
    (role,) = [
        it.inputs for it in applied.monitor.of_type(CLUSTER_ROLE) if it.inputs['metadata']['name'] == backup_sizes.NAME
    ]
    (binding,) = [
        it.inputs
        for it in applied.monitor.of_type(CLUSTER_ROLE_BINDING)
        if it.inputs['roleRef']['name'] == role['metadata']['name']
    ]

    for rule in role['rules']:
        assert (rule['apiGroups'], rule['resources']) == ([source.group], [source.plural])
        assert set(rule['verbs']) <= {'get', 'list', 'watch'}
    assert binding['subjects'] == [
        {'kind': 'ServiceAccount', 'name': pod['serviceAccountName'], 'namespace': namespace}
    ]


def test_the_backup_sizes_reader_admits_the_scraper_at_its_port_and_reaches_the_api_server_alone(applied: Run) -> None:
    """Its policy selects its pods, admits vmagent's at the container's port, and lets them out to the API server's port only."""
    (policy,) = [
        it.inputs for it in applied.monitor.of_type(POLICY) if it.inputs['metadata']['name'] == backup_sizes.NAME
    ]
    spec = policy['spec']
    pod = _backup_sizes(applied)['spec']['template']
    (port,) = _backup_sizes_container(applied)['ports']
    scraper = conventions.SCRAPER

    assert spec['endpointSelector']['matchLabels'].items() <= pod['metadata']['labels'].items()
    assert spec['enableDefaultDeny'] == {'ingress': True, 'egress': True}
    (ingress,) = spec['ingress']
    assert ingress['fromEndpoints'] == [
        {'matchLabels': {**scraper.labels, 'k8s:io.kubernetes.pod.namespace': scraper.namespace}}
    ]
    assert ingress['toPorts'] == [{'ports': [{'port': str(int(port['containerPort'])), 'protocol': 'TCP'}]}]
    (egress,) = spec['egress']
    assert egress['toEntities'] == ['kube-apiserver']
    assert egress['toPorts'] == [{'ports': [{'port': str(conventions.MANAGEMENT_PORTS.kubernetes), 'protocol': 'TCP'}]}]


# -- The worker-gua-sync scraper -------------------------------------------------------


def test_worker_gua_sync_scrape_keeps_every_exported_metric_under_its_job(applied: Run) -> None:
    """vmagent scrapes `worker-gua-sync` in its own namespace on its metrics port, relabeling `job` to `worker_gua_sync.JOB`."""
    (scrape,) = [
        it
        for it in applied.monitor.of_type(VM_POD_SCRAPE)
        if it.inputs['spec'].get('namespaceSelector', {}).get('matchNames') == [conventions.WORKER_GUA_SYNC_NAMESPACE]
    ]
    (deployment,) = [
        it.inputs
        for it in applied.monitor.of_type(DEPLOYMENT)
        if it.inputs['metadata']['namespace'] == conventions.WORKER_GUA_SYNC_NAMESPACE
        and it.inputs['metadata']['name'] == worker_gua_sync.NAME
    ]
    pod = deployment['spec']['template']
    (container,) = pod['spec']['containers']
    ports = {it['name'] for it in container['ports']}

    assert scrape.inputs['spec']['selector']['matchLabels'].items() <= pod['metadata']['labels'].items()
    assert {endpoint['port'] for endpoint in scrape.inputs['spec']['podMetricsEndpoints']} <= ports
    for metric in (
        worker_gua_sync.LB_READY,
        worker_gua_sync.HOME_DENY_READY,
        worker_gua_sync.HOME_DENY_STALE,
        worker_gua_sync.HOME_DENY_PREFIX_COUNT,
        worker_gua_sync.RECONCILE_SUCCESS,
    ):
        for name in (scrape.name, 'another-name'):
            written = [
                scraped[1]
                for endpoint in scrape.inputs['spec']['podMetricsEndpoints']
                if (scraped := _pod_scraped(endpoint, name, 'worker', {'__name__': metric})) is not None
                and scraped[1] is not None
            ]
            assert [series['job'] for series in written] == [worker_gua_sync.JOB], (metric, name)


def test_every_rules_playbook_url_is_its_playbooks_document_on_the_forge(applied: Run, wired: Recorder) -> None:
    """The link an issue gives the playbook opens the document the `playbook` annotation names, which the tree holds.

    It reads the deployment repository's `main`, which every merge lands on.
    """
    base = f'https://github.com/{conventions.forge.DEPLOYMENT.full_name}/blob/main/'

    for rule in [*_declared_rules(applied), *_alert_rules(wired)]:
        url = cast('str', rule['annotations'][PLAYBOOK_URL_ANNOTATION])
        document = cast('str', rule['annotations']['playbook']).split(' §')[0]
        assert url == base + document, rule['alert']
        assert (ROOT / url.removeprefix(base)).is_file(), rule['alert']


# -- The kubeconfig copy's expiry ---------------------------------------------------


def _kubeconfig_copy(run: Run) -> Mapping[str, Any]:
    (rule,) = [rule for rule in _declared_rules(run) if rule['alert'] == KUBECONFIG_COPY]
    return rule


def test_the_kubeconfig_copys_rule_fires_from_the_margin_before_its_certificate_expires(
    applied: Run,
) -> None:
    """The threshold is read off the copy the program is configured with: its certificate's `NotAfter`, less the margin.

    The expression keeps every evaluation from the threshold on, and none
    before it: the evaluation's time against a number of seconds since the
    epoch. It reaches the engine in the clear, so a preview shows the date
    move when a new copy is committed.
    """
    rule = _kubeconfig_copy(applied)
    tree = promql_parser.parse(rule['expr'])

    assert isinstance(tree, promql_parser.BinaryExpr), rule['expr']
    assert str(tree.op) == '>'
    assert isinstance(tree.lhs, promql_parser.Call) and str(tree.lhs) == 'vector(time())', rule['expr']
    assert isinstance(tree.rhs, promql_parser.NumberLiteral), rule['expr']
    assert dt.datetime.fromtimestamp(tree.rhs.val, dt.UTC) == NOT_AFTER - conventions.KUBECONFIG_ALERT_MARGIN
    assert 'for' not in rule


def test_an_expiry_with_no_time_zone_is_refused() -> None:
    """A date with no zone is no instant, and its threshold would move with the zone the program ran in."""
    with pytest.raises(ValueError, match='time zone'):
        _ = kubeconfig_copy(NOT_AFTER.replace(tzinfo=None))


def test_the_alert_margin_lies_inside_the_renewal_window() -> None:
    """The playbook's `physical` apply issues a new certificate only within the window, so the alert fires inside it.

    Fired earlier, the apply its playbook asks for would issue nothing, and
    the sync after it would find nothing new to copy.
    """
    assert dt.timedelta(0) < conventions.KUBECONFIG_ALERT_MARGIN < conventions.KUBECONFIG_RENEWAL


# -- The workaround layer: what it gives up ---------------------------------------------


def _spec_schemas() -> dict[tuple[str, str], Mapping[str, Any]]:
    """The `spec` schema of each of the operator's definitions, by `apiVersion` and kind."""
    schemas: dict[tuple[str, str], Mapping[str, Any]] = {}
    for definition in crd_bundle.definitions(GROUP):
        body = definition['spec']
        for version in body['versions']:
            spec = version['schema']['openAPIV3Schema']['properties'].get('spec')
            if spec is not None:
                schemas[(f'{body["group"]}/{version["name"]}', body['names']['kind'])] = spec
    return schemas


def _unknown_fields(value: object, schema: Mapping[str, Any], path: str) -> list[str]:
    """Every path in `value` its schema does not declare, where the schema fixes its keys.

    An object the schema leaves open -- `x-kubernetes-preserve-unknown-fields`
    or `additionalProperties` -- takes any key, as the API server does; a
    field outside a closed object is pruned by the API server on apply,
    silently, which is the failure this walk exists to catch.
    """
    if isinstance(value, Mapping):
        mapping = cast('Mapping[str, object]', value)
        properties = cast('Mapping[str, Any]', schema.get('properties', {}))
        open_object = schema.get('x-kubernetes-preserve-unknown-fields') is True or schema.get(
            'additionalProperties'
        ) not in (None, False)
        found: list[str] = []
        for key, item in mapping.items():
            if key in properties:
                found += _unknown_fields(item, properties[key], f'{path}.{key}')
            elif not open_object:
                found.append(f'{path}.{key}')
        return found
    if isinstance(value, list):
        items = cast('Mapping[str, Any]', schema.get('items', {}))
        return [
            field
            for i, item in enumerate(cast('list[object]', value))
            for field in _unknown_fields(item, items, f'{path}[{i}]')
        ]
    return []


@pytest.fixture(scope='module', name='spec_schemas')
def spec_schemas_fixture() -> dict[tuple[str, str], Mapping[str, Any]]:
    return _spec_schemas()


def test_every_untyped_operator_object_is_spelled_as_its_definition_declares(
    applied: Run, spec_schemas: dict[tuple[str, str], Mapping[str, Any]]
) -> None:
    """The check the SDK's typed `Args` would make, while the layer declares the operator's kinds untyped.

    It goes with `components.monitoring.operator_objects`.
    """
    declared = [it for typ in OPERATOR_KINDS for it in applied.monitor.of_type(typ)]

    assert declared
    for it in declared:
        schema = spec_schemas[(it.inputs['apiVersion'], it.inputs['kind'])]
        assert _unknown_fields(it.inputs['spec'], schema, 'spec') == [], it.name


def test_the_spelling_check_names_a_field_its_definition_lacks(
    spec_schemas: dict[tuple[str, str], Mapping[str, Any]],
) -> None:
    """Its control: a misspelled field below a closed object is named; one below an open object is not."""
    schema = spec_schemas[('operator.victoriametrics.com/v1beta1', 'VMAlertmanagerConfig')]
    spec = {
        'receivers': [{'name': 'r', 'webhook_configs': [{'send_resolvd': False}]}],
        'route': {'receiver': 'r', 'routes': [{'anything': 'goes'}]},
    }

    assert _unknown_fields(spec, schema, 'spec') == ['spec.receivers[0].webhook_configs[0].send_resolvd']


# -- The two stores --------------------------------------------------------------------


def _history(run: Run) -> dict[str, Any]:
    (store,) = run.monitor.of_type(VM_SINGLE)
    return store.inputs


def _log_store(run: Run) -> dict[str, Any]:
    (store,) = run.monitor.of_type(VL_SINGLE)
    return store.inputs


def _log_agents(run: Run) -> dict[str, Any]:
    (agents,) = run.monitor.of_type(VL_AGENT)
    return agents.inputs


def _grafana_datasources(run: Run) -> list[dict[str, Any]]:
    """The datasources Grafana provisions at start, from its chart's one datasources file."""
    (file,) = _values(run)['grafana']['datasources'].values()
    return file['datasources']


def _history_service(run: Run) -> str:
    """The address of the history store's Service, as the operator names it: `vmsingle-<object>` on 8428.

    `PrefixedName` and the Service's one port (`api/operator/v1beta1/vmsingle_types.go`
    L340-345 and `factory/build/service.go` L45-65 at operator v0.74.0).
    """
    metadata = _history(run)['metadata']
    return f'http://vmsingle-{metadata["name"]}.{metadata["namespace"]}.svc:8428'


def test_the_history_stores_mutating_endpoints_take_the_stacks_keys(applied: Run) -> None:
    """Deleting the history is behind a key, as deleting the recent store's series is."""
    spec = _history(applied)['spec']
    recent = _values(applied)['vmsingle']['spec']

    assert {flag: spec['extraArgs'].get(flag) for flag in MUTATING_ENDPOINT_FLAGS} == {
        flag: recent['extraArgs'][flag] for flag in MUTATING_ENDPOINT_FLAGS
    }
    assert set(recent['secrets']) <= set(spec.get('secrets', []))


def test_the_history_store_is_given_no_bound_on_a_query(applied: Run) -> None:
    """The two stores share their keys' arguments, and the bound is the recent store's alone: the history's own ceiling is enough (`memory.HISTORY_STORE`)."""
    assert not [flag for flag in _history(applied)['spec']['extraArgs'] if flag.startswith('search.')]


#: The series each selector of a rule may keep before its query is refused:
#: more than any selector a rule keeps whole is expected to hold. The store's
#: own count of the selectors past a quarter of the bound,
#: `vm_memory_intensive_queries_total`, is what shows one that comes near.
SERIES_OF_A_SELECTOR = 10_000


def test_every_declared_rules_query_fits_the_recent_stores_bound(applied: Run, wired: Recorder) -> None:
    """A rule whose query the store refuses at every evaluation is an alert gone silent, which `RuleEvaluationFailing` reports only once it has.

    Every rule of `k8s-base` and of `apps`, the recording rules an alert reads
    among them. The store counts each selector alone and refuses the query on
    one past the bound, so each is held to it at `SERIES_OF_A_SELECTOR` series
    kept whole. An aggregate, which the store may count at fewer, is held the
    same way.
    """
    given = re.fullmatch(r'(\d+)MiB', _values(applied)['vmsingle']['spec']['extraArgs']['search.maxMemoryPerQuery'])
    assert given is not None
    bound = int(given[1]) * 2**20
    declared, beside = _declared(applied), _rules(wired)

    assert declared
    assert beside, 'the wired database declared no rule'
    refused = {
        rule.get('alert') or rule['record']: rule['expr']
        for rule in [*declared, *beside]
        if any(
            query_points.requested(points, series=SERIES_OF_A_SELECTOR) > bound
            for points in query_points.points(rule['expr'])
        )
    }
    assert refused == {}


def _history_write(run: Run) -> dict[str, Any]:
    (write,) = [
        it
        for it in _values(run)['vmagent'].get('additionalRemoteWrites', [])
        if it['url'].startswith(_history_service(run))
    ]
    return write


def test_vmagent_writes_to_the_history_stores_service(applied: Run) -> None:
    """On its write path, where vmsingle takes Prometheus remote write (`/api/v1/write`)."""

    assert _history_write(applied)['url'] == f'{_history_service(applied)}/api/v1/write'


@pytest.mark.parametrize(
    ('series', 'kept'),
    [
        ({'__name__': 'node_pressure_cpu_waiting_seconds_total', 'job': 'node-exporter'}, True),
        ({'__name__': 'node_disk_written_bytes_total', 'job': 'node-exporter'}, True),
        ({'__name__': 'node_memory_MemAvailable_bytes', 'job': 'node-exporter'}, True),
        ({'__name__': 'etcd_disk_wal_fsync_duration_seconds_bucket', 'job': 'etcd'}, True),
        ({'__name__': 'process_resident_memory_bytes', 'job': 'etcd'}, True),
        ({'__name__': 'container_cpu_usage_seconds_total', 'job': 'kubelet'}, True),
        ({'__name__': 'kube_pod_container_resource_requests', 'job': 'kube-state-metrics'}, True),
        ({'__name__': 'kube_pod_status_phase', 'job': 'kube-state-metrics'}, True),
        ({'__name__': 'apiserver_request_total', 'job': 'apiserver'}, True),
        ({'__name__': 'kluster:etcd_wal_fsync_p99:5m'}, True),
        ({'__name__': 'oci_blockstore_VolumeThrottledIOs', 'job': 'oci'}, True),
        ({'__name__': 'etcd_debugging_mvcc_keys_total', 'job': 'etcd'}, False),
        ({'__name__': 'process_resident_memory_bytes', 'job': 'kubelet'}, False),
        ({'__name__': 'etcd_request_duration_seconds_count', 'job': 'apiserver'}, False),
        ({'__name__': 'node_memory_Cached_bytes', 'job': 'node-exporter'}, False),
        ({'__name__': 'vm_rows', 'job': 'vmsingle'}, False),
        ({'__name__': 'up', 'job': 'kubelet'}, False),
    ],
    ids=lambda it: it if isinstance(it, bool) else f'{it.get("job", "")}:{it["__name__"]}',
)
def test_the_history_store_is_written_the_class_it_keeps_and_nothing_else(
    applied: Run, series: dict[str, str], kept: bool
) -> None:
    """What a node, etcd or a container consumes and how long etcd's operations take; etcd's process, not another's.

    The class of Aetf/kluster-ops#790's design, §2, read through the remote
    write's relabeling as vmagent applies it to a series it sends.
    """

    assert (_relabel(series, _history_write(applied)['inlineUrlRelabelConfig']) is not None) is kept


def test_vmalerts_recording_rules_reach_the_stores_through_vmagent(applied: Run) -> None:
    """Written to vmagent, a rule's series takes the history's relabeling as a scraped one does.

    The chart points vmalert's remote write at vmagent under this value, and at
    the recent store otherwise (`templates/_helpers.tpl` L79-83 at 0.91.2).
    """

    assert _values(applied)['vmalert'].get('remoteWriteVMAgent') is True


def test_grafana_reads_the_history_store(applied: Run) -> None:
    """A datasource of its own, at the address vmagent writes the history to, beside the recent store's default."""
    (history,) = [it for it in _grafana_datasources(applied) if it['url'] == _history_service(applied)]

    assert history['type'] == 'prometheus'
    assert not history['isDefault']


def test_a_reader_of_the_log_store_reaches_the_paths_that_read_and_no_other(applied: Run) -> None:
    """Grafana and the disk check get an answer to a query, and to nothing that writes a line or manages the store.

    A path is matched whole, its query string with it, as Envoy matches the
    rule Cilium writes from the policy (`getHTTPRule`,
    `pkg/envoy/policy/envoy_l7_rules_translator.go` at v1.20.4). The paths are
    those VictoriaLogs v1.56.0 serves. Whoever sends lines is held to no path.
    """
    (policy,) = _named(applied, POLICY, logs.WORKLOAD)
    paths: dict[str, list[str]] = {}
    for rule in policy['spec']['ingress']:
        http = [it['path'] for ports in rule['toPorts'] for it in ports.get('rules', {}).get('http', [])]
        paths |= {it['matchLabels']['app.kubernetes.io/name']: http for it in rule.get('fromEndpoints', [])}

    assert paths.pop('vlagent') == paths.pop('vmagent') == []
    assert paths.keys() == {'grafana', schedule.NODE_DISK_CHECK.cronjob}
    for allowed in paths.values():
        (path,) = allowed
        assert re.fullmatch(path, '/select/logsql/query?query=*&limit=1')
        assert re.fullmatch(path, '/select/buildinfo')
        for refused in ('/insert/jsonline', '/internal/partition/detach?name=x', '/delete/run_task', '/metrics'):
            assert not re.fullmatch(path, refused), refused


#: The release each metrics store and its backups run, as `update_crds` recorded the
#: stack chart's `appVersion` beside the bundle.
APP_VERSIONS = ROOT / 'packages' / 'crds' / 'app-versions.json'

#: Where each image keeps its one binary.
VMBACKUP_BINARY = '/vmbackup-prod'
VMRESTORE_BINARY = '/vmrestore-prod'
STORE_BINARY = '/victoria-metrics-prod'


def _at_the_charts_release(run: Run) -> set[ImagePin]:
    """The pin of each image that runs at the stack chart's release, its `appVersion`, as the declarations name them.

    They are the history store's, and those that each store's backup runs
    `vmbackup` in and its restore `vmrestore`.
    """
    names = image_busybox.pins_of(VERSIONS_CONFIG)
    pins = {image_busybox.history_store_pin(run.monitor, VERSIONS_CONFIG)}
    for store, restore in _restores(run).items():
        (job,) = _named(run, CRONJOB, schedule.METRICS_BACKUPS[store].cronjob)
        for containers, binary in ((_pod_containers(job), VMBACKUP_BINARY), (restore, VMRESTORE_BINARY)):
            (container,) = [it for it in containers if binary in it['command']]
            pins.add(image_busybox.pinned(names[container['image']]))
    return pins


def test_the_stores_images_are_the_release_the_chart_runs_the_recent_store_at(applied: Run) -> None:
    """`vmbackup` and `vmrestore` read the parts the store writes, and the two stores are one release.

    A chart bump that moves the release is red here once `update_crds` has
    rewritten the record on its branch. Renovate's `victoriametrics` group
    moves the chart and the three pins in one pull request, which is red here
    until a chart release records the images' release.
    """
    pins = _at_the_charts_release(applied)
    recorded = json.loads(APP_VERSIONS.read_text())['versions:chart-victoria-metrics-k8s-stack']['appVersion']

    assert {pin.tag for pin in pins} == {recorded}, sorted(map(str, pins))


def test_the_chart_and_the_pins_renovate_reads_at_its_release_are_a_group_of_their_own(applied: Run) -> None:
    """The chart and every pin held to its release that a manager reads are one group, apart from every other, so a lagging chart holds back those pins alone.

    The pins are those of `_at_the_charts_release` and the `vmutils` archive
    that puts `vmalert-tool` on the suite's path, which
    `tests/test_alert_evaluation.py` holds to the chart's release. Apart, each
    is red on its own and the chart red without them, so neither pull request
    could pass. For each, presented as its manager extracts it, the rule
    renovate takes its group from -- the last rule that sets one and can match
    the update -- is the chart's, and no other rule names that group's slug.
    The operator's pin in `tests/pinned_image.py`, which
    `tests/test_operator_updates.py` holds to a release the chart installs, is
    read by no manager and moves by hand in the group's pull request. Renovate
    reads its configuration from the default branch, so nothing goes red there
    when this breaks.
    """
    import tomllib

    from kluster.lib.versions import Versions, read_versions

    config = renovate_config()
    chart_name = Versions(read_versions(ROOT / 'versions')).chart['victoria-metrics-k8s-stack'].name
    images = sorted(pin.repository for pin in _at_the_charts_release(applied))
    tools: dict[str, Any] = tomllib.loads((ROOT / 'mise.toml').read_text())['tools']
    # The pin that puts `vmalert-tool` on the path: the subject of the test
    # holding it to the chart's release.
    (vmutils,) = [
        key
        for key, tool in tools.items()
        if isinstance(tool, dict)
        and 'vmalert-tool' in str(cast('dict[str, Any]', tool).get('filter_bins', '')).split(',')
    ]

    updates = {
        name: {**presented(config, 'versions/k8s-base.yaml', name), 'matchUpdateTypes': ('minor',)}
        for name in (chart_name, *images)
    }
    # The mise manager names a GitHub backend's tool by its key and its
    # package by the repository.
    updates[vmutils] = {
        'matchDepNames': (vmutils,),
        'matchPackageNames': (vmutils.partition(':')[2],),
        'matchManagers': ('mise',),
        'matchFileNames': ('mise.toml',),
        'matchDatasources': ('github-releases',),
        'matchUpdateTypes': ('minor',),
    }
    grouping = {name: effective(config, update, 'groupSlug') for name, update in updates.items()}
    slugs = {name: None if rule is None else rule['groupSlug'] for name, rule in grouping.items()}
    chart = grouping[chart_name]
    assert chart is not None, f'no rule groups the chart: {slugs}'
    assert all(rule is chart for rule in grouping.values()), (
        f'the chart and the pins at its release are grouped apart: {slugs}'
    )

    assert [rule for rule in config['packageRules'] if rule.get('groupSlug') == chart['groupSlug']] == [chart]


# -- Backups and restores ------------------------------------------------------------


def _restores(run: Run) -> dict[str, list[dict[str, Any]]]:
    """Each store's init containers, by store: the chart's vmsingle and the history store."""
    return {
        'recent': _values(run)['vmsingle']['spec'].get('initContainers', []),
        'history': _history(run)['spec'].get('initContainers', []),
    }


def _backup_jobs(run: Run) -> dict[str, dict[str, Any]]:
    """Each backup CronJob's spec, by the claim its pod mounts."""
    names = {job.cronjob for job in schedule.METRICS_BACKUPS.values()}
    jobs: dict[str, dict[str, Any]] = {}
    for job in run.monitor.of_type(CRONJOB):
        if job.inputs['metadata']['name'] not in names:
            continue
        pod = job.inputs['spec']['jobTemplate']['spec']['template']['spec']
        (claim,) = [it['persistentVolumeClaim'] for it in pod['volumes'] if 'persistentVolumeClaim' in it]
        jobs[claim['claimName']] = job.inputs
    return jobs


def test_each_store_is_backed_up_hourly_from_its_own_claim_read_only(applied: Run) -> None:
    """The operator's claim of each store (`vmsingle-<object>`, `factory/vmsingle/vmsingle.go` L59-62), at two minutes.

    The job's pod lands on the store's node with the claim, and each of its
    containers mounts the claim read-only, so it can write nothing there. The
    pod states the stores' `fsGroup` and mounts the claim's source read-write:
    the kubelet gives a claim's root to whichever pod mounts it first, and only
    at a read-write mount, so a backup's pod that mounts a new claim ahead of
    its store leaves the root to the store's group.
    """
    jobs = _backup_jobs(applied)
    (group,) = {
        spec['securityContext']['fsGroup'] for spec in (_values(applied)['vmsingle']['spec'], _history(applied)['spec'])
    }
    (history,) = applied.monitor.of_type(VM_SINGLE)
    chart_store = f'vmsingle-{conventions.MONITORING_NAMESPACE}-victoria-metrics-k8s-stack'

    assert set(jobs) == {f'vmsingle-{history.inputs["metadata"]["name"]}', chart_store}
    minutes: set[str] = set()
    for claim, job in jobs.items():
        minute, *every = job['spec']['schedule'].split()
        assert every == ['*'] * 4, claim
        minutes.add(minute)
        pod = job['spec']['jobTemplate']['spec']['template']['spec']
        (volume,) = [it for it in pod['volumes'] if 'persistentVolumeClaim' in it]
        mounts = [
            it for container in _pod_containers(job) for it in container['volumeMounts'] if it['name'] == volume['name']
        ]
        assert mounts, claim
        assert all(it['readOnly'] for it in mounts), claim
        assert not volume['persistentVolumeClaim'].get('readOnly', False), claim
        assert pod['securityContext']['fsGroup'] == group, claim
        assert job['spec']['concurrencyPolicy'] == 'Forbid'
    assert len(minutes) == len(jobs), 'two backups at one minute'


def _pod_containers(job: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A backup job's containers in the order its pod runs them: the init containers, then the rest."""
    pod = job['spec']['jobTemplate']['spec']['template']['spec']
    return [*pod.get('initContainers', []), *pod['containers']]


def test_a_snapshot_a_cut_off_backup_leaves_is_deleted_well_after_any_run_ends(applied: Run) -> None:
    """Its hard links would keep every part merged away since on disk; no run loses the snapshot it copies."""
    longest = max(job.deadline for job in schedule.METRICS_BACKUPS.values())

    for spec in (_values(applied)['vmsingle']['spec'], _history(applied)['spec']):
        assert _duration(spec['extraArgs']['snapshotsMaxAge']) > longest


def _env(container: Mapping[str, Any]) -> dict[str, Any]:
    return {it['name']: it.get('value', it.get('valueFrom')) for it in container['env']}


def _scripts(container: Mapping[str, Any]) -> list[str]:
    """The text of each script `container` runs: one its command holds, and one its command names in the backup's ConfigMap."""
    from kluster.components.monitoring import stores

    command = container['command']
    held = [text for option, text in itertools.pairwise(command) if option == '-c']
    return [*held, *(stores.SHELL[Path(arg).name] for arg in command if arg.startswith(f'{stores.SHELL_DIR}/'))]


def _reaches_the_bucket(container: Mapping[str, Any]) -> bool:
    """Whether `container` runs `vmbackup` or `vmrestore`, or a script that calls `rclone`."""
    return any(arg in ('/vmbackup-prod', '/vmrestore-prod') for arg in container['command']) or any(
        re.search(r'^[^#\n]*\brclone ', script, re.MULTILINE) for script in _scripts(container)
    )


def _secret_references(container: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """Each variable `container` takes from a Secret, and the Secret's name and key it takes it from."""
    return {
        it['name']: it['valueFrom']['secretKeyRef']
        for it in container.get('env', [])
        if 'secretKeyRef' in it.get('valueFrom', {})
    }


def test_the_writer_key_is_declared_where_the_backups_and_restores_read_it(applied: Run) -> None:
    """Sealed in, the key becomes the Secret every backup and restore container that reaches the bucket reads both halves from.

    A container that does not reach the bucket is handed neither half.
    """
    (secret,) = [
        it.inputs for it in applied.monitor.of_type(SEALED_SECRET) if it.inputs['metadata']['name'] == WRITER_KEY.name
    ]
    containers = [
        *[container for job in _backup_jobs(applied).values() for container in _pod_containers(job)],
        *[container for restores in _restores(applied).values() for container in restores],
    ]

    assert secret['metadata']['namespace'] == conventions.MONITORING_NAMESPACE
    assert secret['spec']['encryptedData'] == SEALED[WRITER_KEY.name]
    assert any(_reaches_the_bucket(it) for it in containers)
    assert not all(_reaches_the_bucket(it) for it in containers)
    for container in containers:
        references = _secret_references(container).values()
        if _reaches_the_bucket(container):
            assert {it['name'] for it in references} == {secret['metadata']['name']}, container['name']
            assert sorted(it['key'] for it in references) == sorted(conventions.WRITER_KEY_FIELDS), container['name']
        else:
            assert not references, container['name']


# -- The scripts, run --------------------------------------------------------------------

#: `vmrestore` and `vmbackup`: each records its arguments, in a file of its own
#: and as a line of the state directory's `events`, and fails where its name is
#: in the state directory's `fails`; `vmrestore` writes a part into the data
#: directory its arguments name, and `vmbackup` fails where the snapshot its
#: arguments name is not one the store holds (`FAKE_STORE_CURL`).
FAKE_BINARY = """
import os, sys
from pathlib import Path

state = Path(os.environ['FAKE_STATE'])
name = Path(sys.argv[0]).name
(state / f'{name}.args').write_text('\\n'.join(sys.argv[1:]))
with (state / 'events').open('a') as events:
    events.write(' '.join([name, *sys.argv[1:]]) + '\\n')
if (state / 'fails').exists() and name in (state / 'fails').read_text().split():
    sys.exit(1)
for arg in sys.argv[1:]:
    if name == 'vmrestore' and arg.startswith('-storageDataPath='):
        (Path(arg.split('=', 1)[1]) / 'restored-part').write_text('part')
    if name == 'vmbackup' and arg.startswith('-snapshotName='):
        if not (state / 'snapshots' / arg.split('=', 1)[1]).is_dir():
            sys.exit(f'no snapshot {arg}')
"""

#: A store's `/snapshot/*` endpoints as `curl` reaches them; any other path is
#: refused. The store takes its key as the form value `authKey`, and the fake
#: takes it from the url-encoded body alone, as `--data-urlencode` sends it --
#: a `name@file` argument reads the file -- so a key sent in the address is
#: refused like a wrong one. `/snapshot/create` answers a name and keeps it
#: under the state directory's `snapshots`, and `/snapshot/delete` deletes the
#: one its body names, each as a line of `events`, in the shapes the store
#: answers (`app/vmstorage/main.go` at v1.150.0, which
#: `test_the_pinned_store_takes_its_snapshot_key_from_a_posts_body` holds).
FAKE_STORE_CURL = """
import json, os, sys
from pathlib import Path
from urllib.parse import urlsplit

state = Path(os.environ['FAKE_STATE'])
args, fields, url = sys.argv[1:], {}, None
rest = list(args)
while rest:
    arg = rest.pop(0)
    if arg == '--data-urlencode':
        value = rest.pop(0)
        if '=' in value and ('@' not in value or value.index('=') < value.index('@')):
            name, found = value.split('=', 1)
        else:
            name, path = value.split('@', 1)
            found = Path(path).read_text()
        fields[name] = found
    elif arg in ('-H', '--data', '--data-binary', '-o', '--max-time'):
        rest.pop(0)
    elif not arg.startswith('-'):
        url = arg
path = urlsplit(url).path
with (state / 'curl.argv').open('a') as log:
    log.write(json.dumps(args) + '\\n')


def refuse(status):
    print(f'curl: (22) The requested URL returned error: {status}', file=sys.stderr)
    sys.exit(22)


def event(line):
    with (state / 'events').open('a') as events:
        events.write(line + '\\n')


if not path.startswith('/snapshot/'):
    refuse(404)
if urlsplit(url).query or fields.get('authKey') != os.environ['FAKE_SNAPSHOT_KEY']:
    refuse(401)
snapshots = state / 'snapshots'
snapshots.mkdir(exist_ok=True)
if path == '/snapshot/create':
    name = f'20261126120000-{len(list(snapshots.iterdir())) + 1:016X}'
    (snapshots / name).mkdir()
    event(f'create {name}')
    print(json.dumps({'status': 'ok', 'snapshot': name}, separators=(',', ':')), end='')
    sys.exit(0)
if path == '/snapshot/delete':
    name = fields.get('snapshot', '')
    if not name or not (snapshots / name).is_dir():
        refuse(500)
    (snapshots / name).rmdir()
    event(f'delete {name}')
    print(json.dumps({'status': 'ok'}, separators=(',', ':')), end='')
    sys.exit(0)
refuse(400)
"""

#: `rclone` as the bucket steps call it: each run's arguments appended to the
#: state directory's `rclone.argv`, then the image's own binary run with them.
RCLONE_SHIM = """
import json, os, sys
from pathlib import Path

with (Path(os.environ['FAKE_STATE']) / 'rclone.argv').open('a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\\n')
os.execv(os.environ['FAKE_RCLONE'], ['rclone', *sys.argv[1:]])
"""

#: `sleep` as `backup-check.sh` calls it, ahead of reading the store again. A
#: stand-in's data and the pinned store's rows stand before the script runs, so
#: there is nothing that the pause is for.
FAKE_SLEEP = ''

#: The store's snapshot key as a backup pod's Secret volume holds it, and as
#: the fake store takes it.
SNAPSHOT_KEY = 'theStoresSnapshotKey0123456789'

#: The bound on one script's run, which takes a fraction of a second: a
#: stop-loss under the case bound, which nothing asserts on.
SHELL_TIMEOUT = 45

#: The shell a script container's command names, which is its image's busybox.
SHELL = '/bin/sh'

#: The pins of the images a backup or restore pod runs a script in, each
#: script under its own image's busybox (`image_busybox`): rclone's runs the
#: scripts that reach the bucket, curl's those that take and delete the
#: snapshot, `vmrestore`'s runs `restore.sh` and `vmbackup`'s `backup.sh`.
BUCKET_PIN = 'metrics-bucket'
SCRIPT_IMAGES = (BUCKET_PIN, 'metrics-snapshot', 'metrics-restore', 'metrics-backup')

#: Where rclone's image keeps `rclone`, beside its busybox.
RCLONE_BINARY = '/usr/local/bin/rclone'


@pytest.fixture(scope='module', name='shells')
def shells_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """For each pin a script runs in, a directory of its image's busybox applets, as the image lays them out under one `PATH`."""
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    return {
        pin: image_busybox.applets(
            image_busybox.extracted(image_busybox.pinned(pin), cache), tmp_path_factory.mktemp(pin)
        )
        for pin in SCRIPT_IMAGES
    }


@pytest.fixture(scope='module', name='rclone')
def rclone_fixture(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The `rclone` of the bucket client's image."""
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    return image_busybox.copied(image_busybox.pinned(BUCKET_PIN), RCLONE_BINARY, cache)


def _free_port() -> int:
    """A port nothing on the host's loopback holds, asked of the kernel."""
    with socket.socket() as bound:
        bound.bind((s3_server.HOST, 0))
        return bound.getsockname()[1]


class _Exposition(http.server.BaseHTTPRequestHandler):
    """A store's `/metrics`, answered from the file the server names, or a 404 where it is not there."""

    def do_GET(self) -> None:
        found = cast('_ExpositionServer', self.server).metrics
        if self.path != '/metrics' or not found.exists():
            self.send_error(404)
            return
        body = found.read_bytes()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        _ = self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 -- the name the base class gives it
        """Nothing: a request is the case's, and its answer is what the script reads."""


class _ExpositionServer(http.server.ThreadingHTTPServer):
    def __init__(self, metrics: Path) -> None:
        super().__init__((s3_server.HOST, 0), _Exposition)
        self.metrics = metrics

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f'http://{host!s}:{port}'


@dataclasses.dataclass(frozen=True)
class Stand:
    """What a pod's containers reach beside the files: the bucket, a local S3 server, and the store's `/metrics`.

    `pins` is the pin each image reference the installation is configured with
    comes from, so a container's `image` names the pin whose busybox, of
    `shells`, it runs its script under.
    """

    pins: Mapping[str, str]
    shells: Mapping[str, Path]
    rclone: Path
    server: s3_server.S3Server
    store: _ExpositionServer


@pytest.fixture(name='stand')
def stand_fixture(shells: Mapping[str, Path], rclone: Path, tmp_path: Path) -> Iterator[Stand]:
    with s3_server.serving() as server, _ExpositionServer(tmp_path / 'store-metrics') as store:
        server.bucket(conventions.BUCKET_BACKUP)
        # `shutdown` waits for the loop's next poll, which is half a second apart by default.
        serving = threading.Thread(target=store.serve_forever, args=(0.01,), daemon=True)
        serving.start()
        try:
            yield Stand(image_busybox.pins_of(VERSIONS_CONFIG), shells, rclone, server, store)
        finally:
            store.shutdown()
            serving.join()


class Pod:
    """A store's restore or backup pod, its containers run in order against the stand, each under its image's busybox.

    The init containers run as the kubelet runs them, one after another, the
    next only once the one before it has succeeded, and then the pod's main
    container. The kubelet starts a pod's main containers together, which a
    sequence does not model, so a pod with more than one is refused. A
    restore's pod is its store's, whose main container, the store itself,
    is not run. A container's `/bin/sh` and its `PATH`'s applets are the
    busybox of the pin its `image` is configured from, and `PATH` holds the
    fakes beside them alone, as the images hold no other tool, and `rclone`
    in the bucket client's image. `sleep` is one of the fakes, and
    returns at once. A container whose command names `/bin/sh`
    in an image whose busybox is not read is refused, naming the image.

    What a container reads from its environment is the declared value, with
    each path of the pod written as the case's directory for it, the
    account's endpoint as the S3 server's (`endpoint`), a path no volume of
    the container's is mounted at as one that is not there, a store's address as
    the stand's (`store`), and each half of the writer key as the server's
    key's (`halves`), and a case may set variables over them
    (`environment`). Each Secret volume of `volumes` is laid out as the
    kubelet lays it out, a file per item, holding `SNAPSHOT_KEY`, and a
    container sees it at its mount path. `scripts` holds the files of the
    ConfigMap the pod mounts, by name; a restore's pod mounts none.
    """

    def __init__(
        self,
        tmp_path: Path,
        stand: Stand,
        init: Sequence[Mapping[str, Any]],
        main: Sequence[Mapping[str, Any]] = (),
        volumes: Sequence[Mapping[str, Any]] = (),
        scripts: Mapping[str, str] | None = None,
    ) -> None:
        from kluster.components.monitoring import stores

        assert len(main) <= 1, f'the kubelet runs {len(main)} main containers together, which a sequence does not model'
        containers = [*init, *main]

        self.state = tmp_path / 'state'
        self.data = tmp_path / 'data'
        self.work = tmp_path / 'work'
        shell, self.fakes, self.rclone = tmp_path / 'shell', tmp_path / 'bin', tmp_path / 'rclone'
        for directory in (self.state, self.data, self.work, shell, self.fakes, self.rclone):
            directory.mkdir(parents=True, exist_ok=True)
        for name, text in (scripts or {}).items():
            _ = (shell / name).write_text(text)
        for directory, name, text in (
            (self.fakes, 'vmrestore', FAKE_BINARY),
            (self.fakes, 'vmbackup', FAKE_BINARY),
            (self.fakes, 'curl', FAKE_STORE_CURL),
            (self.fakes, 'sleep', FAKE_SLEEP),
            (self.rclone, 'rclone', RCLONE_SHIM),
        ):
            binary = directory / name
            _ = binary.write_text(f'#!{sys.executable}\n{text}')
            binary.chmod(0o755)
        self.binaries = {
            '/vmrestore-prod': str(self.fakes / 'vmrestore'),
            '/vmbackup-prod': str(self.fakes / 'vmbackup'),
        }
        #: Each path a container of the pod may mount, as the case's directory for it.
        self.mounts = {
            stores.SHELL_DIR: str(shell),
            stores.DATA_DIR: str(self.data),
            stores.WORK_DIR: str(self.work),
        }
        self.unmounted = str(tmp_path / 'unmounted')
        secrets = {it['name']: it['secret'] for it in volumes if 'secret' in it}
        for container in containers:
            for mount in container.get('volumeMounts', []):
                if mount['name'] not in secrets:
                    continue
                directory = tmp_path / 'volumes' / mount['name']
                directory.mkdir(parents=True, exist_ok=True)
                for item in secrets[mount['name']]['items']:
                    _ = (directory / item['path']).write_text(SNAPSHOT_KEY)
                self.mounts[mount['mountPath']] = str(directory)
        self.stand = stand
        self.stores = {store.url for store in stores.stores(STACK, STACK_CHART)}
        self.containers = containers
        self.endpoint = stand.server.endpoint
        self.store = stand.store.url
        self.halves = {'AWS_ACCESS_KEY_ID': stand.server.key.id, 'AWS_SECRET_ACCESS_KEY': stand.server.key.secret}
        self.environment: Mapping[str, str] = {}

    def _shell(self, container: Mapping[str, Any]) -> Path | None:
        """The applets of the busybox in `container`'s image, `None` for an image whose busybox is not read."""
        image = container['image']
        assert image in self.stand.pins, f'{container["name"]} runs {image}, which no `versions:image-*` pin configures'
        shell = self.stand.shells.get(self.stand.pins[image])
        assert shell is not None or SHELL not in container['command'], (
            f'{container["name"]} names {SHELL} in {image}, whose busybox the suite does not read'
        )
        return shell

    def _here(self, value: str, shell: Path | None, container: Mapping[str, Any]) -> str:
        if value == conventions.B2_ACCOUNT.s3_endpoint:
            return self.endpoint
        if value in self.stores:
            return self.store
        mounted = {it['mountPath'] for it in container.get('volumeMounts', [])}
        paths = {remote: path if remote in mounted else self.unmounted for remote, path in self.mounts.items()}
        for remote, path in {**self.binaries, **paths}.items():
            value = value.replace(remote, path)
        return value.replace(SHELL, str(shell / 'sh')) if shell is not None else value

    def _env(self, container: Mapping[str, Any], shell: Path | None) -> dict[str, str]:
        tools = [self.fakes, *([self.rclone] if self.stand.pins[container['image']] == BUCKET_PIN else []), shell]
        return {
            'PATH': ':'.join(str(it) for it in tools if it is not None),
            'FAKE_STATE': str(self.state),
            'FAKE_SNAPSHOT_KEY': SNAPSHOT_KEY,
            'FAKE_RCLONE': str(self.stand.rclone),
            **{
                it['name']: self._here(it['value'], shell, container)
                if 'value' in it
                else self.halves[it['valueFrom']['secretKeyRef']['key']]
                for it in container.get('env', [])
            },
            **self.environment,
        }

    def argv(self, container: Mapping[str, Any]) -> list[str]:
        """`container`'s command as the pod launches it here."""
        shell = self._shell(container)
        return [self._here(arg, shell, container) for arg in container['command']]

    def run(self) -> list[subprocess.CompletedProcess[str]]:
        """Each container's run, up to and including the first that fails."""
        runs: list[subprocess.CompletedProcess[str]] = []
        for container in self.containers:
            completed = process_sessions.run(
                self.argv(container), env=self._env(container, self._shell(container)), text=True, timeout=SHELL_TIMEOUT
            )
            runs.append(completed)
            if completed.returncode != 0:
                break
        return runs

    def succeeded(self) -> bool:
        runs = self.run()
        self.stderr = '\n'.join(it.stderr for it in runs)
        self.output = '\n'.join(f'{it.stdout}\n{it.stderr}' for it in runs)
        return len(runs) == len(self.containers) and all(it.returncode == 0 for it in runs)

    def events(self) -> list[str]:
        """What the store and the binaries did, in order: a snapshot taken or deleted, a binary run with its arguments."""
        found = self.state / 'events'
        return found.read_text().splitlines() if found.exists() else []

    def ran(self, binary: str) -> list[str] | None:
        """The arguments `binary` was run with, `None` where it was not run."""
        found = self.state / f'{binary}.args'
        return found.read_text().split('\n') if found.exists() else None

    def arguments(self, client: str) -> list[list[str]]:
        """The arguments of each run of `client`, `curl` or `rclone`, in order."""
        found = self.state / f'{client}.argv'
        return [json.loads(line) for line in found.read_text().splitlines()] if found.exists() else []

    def unreachable(self) -> str:
        """An address on the host's loopback that nothing answers at."""
        return f'http://{s3_server.HOST}:{_free_port()}'

    def put(self, name: str, body: bytes = b'') -> None:
        """`body` as the object `name` of the backup bucket."""
        self.stand.server.put(conventions.BUCKET_BACKUP, name, body)

    def held(self, name: str) -> bytes | None:
        """The current object `name` of the backup bucket, `None` where it holds none."""
        found = s3_backends[DEFAULT_ACCOUNT_ID]['aws'].get_object(conventions.BUCKET_BACKUP, name)
        return found.value if found is not None else None


def _restore_pod(run: Run, store: str, tmp_path: Path, stand: Stand) -> Pod:
    return Pod(tmp_path, stand, _restores(run)[store])


def _backup_pod(run: Run, store: str, tmp_path: Path, stand: Stand) -> Pod:
    (job,) = [
        it.inputs
        for it in run.monitor.of_type(CRONJOB)
        if it.inputs['metadata']['name'] == schedule.METRICS_BACKUPS[store].cronjob
    ]
    pod = job['spec']['jobTemplate']['spec']['template']['spec']
    _, shell = _mounted_config_map(run, pod)
    return Pod(tmp_path, stand, pod.get('initContainers', []), pod['containers'], pod['volumes'], shell['data'])


def _prefix(pod: Pod) -> str:
    (check, *_) = pod.containers
    return _env(check)['PREFIX']


def _record(pod: Pod) -> str:
    (check, *_) = pod.containers
    return _env(check)['RECORD']


def _backed_up(pod: Pod, prefix: str) -> None:
    """A complete backup under `prefix`, as `vmbackup` leaves one."""
    for name in ('backup_complete.ignore', 'data/small/2026_11/part/index.bin'):
        pod.put(f'{prefix}{name}')


@pytest.mark.parametrize('store', ['recent', 'history'])
def test_an_empty_store_with_a_backup_is_restored(applied: Run, tmp_path: Path, stand: Stand, store: str) -> None:
    """From its own prefix, by the `vmrestore` command the container declares, into the store's data directory."""
    pod = _restore_pod(applied, store, tmp_path, stand)
    _backed_up(pod, _prefix(pod))

    assert pod.succeeded(), pod.stderr
    args = pod.ran('vmrestore')
    assert args is not None
    assert f'-storageDataPath={pod.data}' in args
    assert any(arg.startswith('-src=s3://') and arg.endswith('/' + _prefix(pod).rstrip('/')) for arg in args)
    assert (pod.data / 'restored-part').exists()


def test_an_empty_store_with_no_backup_starts_empty(applied: Run, tmp_path: Path, stand: Stand) -> None:
    """The first install: nothing at the store's prefix, whatever another store's prefix holds."""
    pod = _restore_pod(applied, 'history', tmp_path, stand)
    _backed_up(pod, 'vm/monitoring/recent/')

    assert pod.succeeded(), pod.stderr
    assert pod.ran('vmrestore') is None
    assert list(pod.data.iterdir()) == []


def test_a_store_holding_data_starts_on_it_without_reading_the_bucket(
    applied: Run, tmp_path: Path, stand: Stand
) -> None:
    """A restarted store keeps what it holds, with the bucket unreachable all the while."""
    pod = _restore_pod(applied, 'history', tmp_path, stand)
    _backed_up(pod, _prefix(pod))
    (pod.data / 'flock.lock').write_text('')
    pod.endpoint = pod.unreachable()

    assert pod.succeeded(), pod.stderr
    assert pod.ran('vmrestore') is None


@pytest.mark.parametrize('failure', ['bucket down', 'key refused', 'restore fails', 'data unreadable'])
def test_a_backup_that_cannot_be_read_keeps_the_store_from_starting(
    applied: Run, tmp_path: Path, stand: Stand, failure: str
) -> None:
    """Whatever stops the read -- the bucket, the key, `vmrestore`, the data directory -- the store waits.

    A listing that fails reads as nothing listed unless its failure stops the
    container, and nothing listed starts the store empty over the backup that
    exists.
    """
    pod = _restore_pod(applied, 'history', tmp_path, stand)
    _backed_up(pod, _prefix(pod))
    if failure == 'bucket down':
        pod.endpoint = pod.unreachable()
        pod.environment = s3_server.NO_BACKOFF
    elif failure == 'key refused':
        pod.halves = {**pod.halves, 'AWS_SECRET_ACCESS_KEY': 'not-the-key'}
    elif failure == 'restore fails':
        (pod.state / 'fails').write_text('vmrestore')
    else:
        pod.data.rmdir()

    assert not pod.succeeded()
    assert (pod.ran('vmrestore') is not None) is (failure == 'restore fails')
    assert not pod.data.exists() or list(pod.data.iterdir()) == []


@pytest.mark.parametrize('held', [True, False])
def test_a_restore_that_did_not_finish_is_run_again_and_never_started_on(
    applied: Run, tmp_path: Path, stand: Stand, held: bool
) -> None:
    """`vmrestore`'s lock file left in the directory: restored again, or refused where the backup is gone."""
    pod = _restore_pod(applied, 'history', tmp_path, stand)
    if held:
        _backed_up(pod, _prefix(pod))
    (pod.data / 'restore-in-progress').write_text('')

    assert pod.succeeded() is held, pod.stderr
    assert (pod.ran('vmrestore') is not None) is held


def _metrics(pod: Pod, rows: int) -> None:
    """The store's exposition with `rows` rows across its parts, beside its index's items, which are not rows, and its data, of no month yet."""
    (pod.data / 'data' / 'small').mkdir(parents=True, exist_ok=True)
    small, big = rows // 3, rows - rows // 3
    _ = pod.stand.store.metrics.write_text(
        f'vm_rows{{type="indexdb/file"}} 999999999\n'
        f'vm_rows{{type="storage/inmemory"}} 0\n'
        f'vm_rows{{type="storage/small"}} {small}\n'
        f'vm_rows{{type="storage/big"}} {big}\n'
        'vm_rows_ignored_total{reason="too_many_labels"} 7\n'
    )


def _month(pod: Pod, month: str, parts: Mapping[str, int]) -> None:
    """The rows of `month` in the store's data: a part of each size, `small` or `big`, as the store lists and describes it."""
    listed: dict[str, list[str]] = {'Small': [], 'Big': []}
    for index, (size, rows) in enumerate(parts.items()):
        name = f'{0x18F41A10CE19CF8C + index:016X}'
        listed[size.capitalize()].append(name)
        part = pod.data / 'data' / size / month / name
        part.mkdir(parents=True)
        _ = (part / 'metadata.json').write_text(
            f'{{"RowsCount":{rows},"BlocksCount":7,"MinTimestamp":1,"MaxTimestamp":2,"MinDedupInterval":0}}'
        )
    small = pod.data / 'data' / 'small' / month
    small.mkdir(parents=True, exist_ok=True)
    _ = (small / 'parts.json').write_text(json.dumps(listed, separators=(',', ':')))


@pytest.mark.parametrize('recorded', [None, 41_000_000_000, 42_000_000_000])
def test_the_history_store_is_backed_up_and_its_rows_recorded_where_it_holds_no_fewer(
    applied: Run, tmp_path: Path, stand: Stand, recorded: int | None
) -> None:
    """The backup copies a snapshot the store took for it, then deletes it, and the count read becomes the record.

    With no record, the store has never been backed up, and is.
    """
    pod = _backup_pod(applied, 'history', tmp_path, stand)
    _metrics(pod, 42_000_000_000)
    if recorded is not None:
        pod.put(_record(pod), str(recorded).encode())

    assert pod.succeeded(), pod.stderr
    _copied_one_snapshot(pod)
    assert pod.held(_record(pod)) == b'42000000000\n'


@pytest.mark.parametrize(
    'failure', ['fewer rows', 'record not a number', 'record empty', 'bucket down', 'key refused', 'store down']
)
def test_the_history_store_is_not_backed_up_where_its_record_does_not_clear_it(
    applied: Run, tmp_path: Path, stand: Stand, failure: str
) -> None:
    """Fewer rows than the record, a record that cannot be read or is no count, or rows that cannot be: no backup, the record kept.

    An empty record is no count either, rather than no record. A store that
    does not answer is not counted as holding none, which with no record
    would be backed up and recorded at nought.

    A store that started without its history would otherwise overwrite the
    history in the bucket, and lower the record so that every later run
    passes. A read of the record that fails reads as no record unless its
    failure stops the container.
    """
    pod = _backup_pod(applied, 'history', tmp_path, stand)
    _metrics(pod, 1_000)
    held = {'record not a number': b'some rows', 'record empty': b'', 'store down': None}.get(failure, b'42000000000')
    if held is not None:
        pod.put(_record(pod), held)
    if failure == 'bucket down':
        pod.endpoint = pod.unreachable()
        pod.environment = s3_server.NO_BACKOFF
    elif failure == 'key refused':
        pod.halves = {**pod.halves, 'AWS_SECRET_ACCESS_KEY': 'not-the-key'}
    elif failure == 'store down':
        pod.store = pod.unreachable()

    assert not pod.succeeded()
    assert pod.ran('vmbackup') is None
    assert pod.held(_record(pod)) == held


def _month_of(now: dt.datetime, days: float) -> str:
    """The month `days` before `now`, as the store names its data's directory."""
    return (now - dt.timedelta(days=days)).strftime('%Y_%m')


def _edge_and_kept() -> tuple[str, str]:
    """A month the history's retention has begun to delete, and one it keeps, for whenever in the case the backup's script reads the date.

    The first began before the retention's edge as of now, so as of any later
    date too. The second is the month of a day 40 days past that edge, which
    no month is as long as, so the edge is in an earlier one for days yet.
    """
    now = dt.datetime.now(dt.UTC)  # noqa: TID251 -- the date: the backup's script reads the real one
    edge = conventions.HISTORY_RETENTION.days
    return _month_of(now, edge), _month_of(now, edge - 40)


@pytest.mark.parametrize('lost', ['of a month its retention deletes', 'of a month it keeps'])
def test_the_history_stores_backup_passes_the_rows_its_age_took_and_no_others(
    applied: Run, tmp_path: Path, stand: Stand, lost: str
) -> None:
    """The month the retention's edge lies in has lost rows since the last backup, and the store holds fewer; so it does in the other case.

    The record is each past month's rows beside the sum, from its small parts
    and its big ones.
    """

    edge, kept = _edge_and_kept()
    aged = lost == 'of a month its retention deletes'
    pod = _backup_pod(applied, 'history', tmp_path, stand)
    _month(pod, edge, {'small': 10, 'big': 490 if aged else 990})
    _month(pod, kept, {'small': 20, 'big': 1_980 if aged else 1_480})
    _metrics(pod, 100_000)
    pod.put(_record(pod), f'100500\n{edge} 1000\n{kept} 2000\n'.encode())
    before = pod.held(_record(pod))

    assert pod.succeeded() is aged, pod.output
    assert pod.held(_record(pod)) == (f'100000\n{edge} 500\n{kept} 2000\n'.encode() if aged else before)


@pytest.mark.parametrize('unread', ["a month's list of parts", 'the data'])
def test_the_history_store_is_not_backed_up_where_its_data_does_not_read(
    applied: Run, tmp_path: Path, stand: Stand, unread: str
) -> None:
    """A month kept has lost rows. The month being deleted, or every month, read as empty would leave the sums saying nothing is lost."""
    edge, kept = _edge_and_kept()
    pod = _backup_pod(applied, 'history', tmp_path, stand)
    _metrics(pod, 99_000)
    _month(pod, edge, {'big': 1_000})
    _month(pod, kept, {'big': 1_000})
    pod.put(_record(pod), f'100000\n{edge} 1000\n{kept} 2000\n'.encode())
    before = pod.held(_record(pod))
    if unread == 'the data':
        shutil.rmtree(pod.data / 'data')
    else:
        # A directory in its place is what no user may read, root included.
        listed = pod.data / 'data' / 'small' / edge / 'parts.json'
        listed.unlink()
        listed.mkdir()

    assert not pod.succeeded()
    assert 'could not be read' in pod.stderr
    assert pod.held(_record(pod)) == before


def test_the_backups_check_runs_in_a_pod_made_before_it_read_the_stores_data(
    applied: Run, tmp_path: Path, stand: Stand
) -> None:
    """An apply replaces the scripts ahead of the CronJobs, so a run between the two has the new script in the old pod."""
    from kluster.components.monitoring import stores

    pod = _backup_pod(applied, 'history', tmp_path, stand)
    check, *rest = pod.containers
    env = [it for it in check['env'] if it['name'] not in ('DATA', 'RETENTION')]
    mounts = [it for it in check['volumeMounts'] if it['mountPath'] != stores.DATA_DIR]
    pod.containers = [{**check, 'env': env, 'volumeMounts': mounts}, *rest]
    _metrics(pod, 42_000)
    pod.put(_record(pod), b'41000')

    assert pod.succeeded(), pod.stderr
    assert pod.held(_record(pod)) == b'42000\n'


@pytest.mark.parametrize('store', ['recent', 'history'])
def test_a_failed_backup_deletes_its_snapshot_fails_and_records_nothing(
    applied: Run, tmp_path: Path, stand: Stand, store: str
) -> None:
    """The snapshot goes whatever `vmbackup` did, and the record is of the last backup that completed.

    A snapshot left behind holds its parts' hard links, and so every part
    merged away since, until the store's `-snapshotsMaxAge` deletes it.
    """
    pod = _backup_pod(applied, store, tmp_path, stand)
    _metrics(pod, 1_000)
    (pod.state / 'fails').write_text('vmbackup')

    assert not pod.succeeded()
    (created,) = [it.split()[1] for it in pod.events() if it.startswith('create ')]
    assert f'delete {created}' in pod.events()
    assert not list((pod.state / 'snapshots').iterdir())
    if store == 'history':
        assert pod.held(_record(pod)) is None


def _copied_one_snapshot(pod: Pod) -> None:
    """The store took one snapshot, `vmbackup` copied it by name, and the store deleted it after, holding none."""
    events = pod.events()
    (created,) = [it.split()[1] for it in events if it.startswith('create ')]
    (copied,) = [it for it in events if it.startswith('vmbackup ')]
    assert f'-snapshotName={created}' in copied.split()
    assert events.index(f'create {created}') < events.index(copied) < events.index(f'delete {created}')
    assert not list((pod.state / 'snapshots').iterdir())


def test_the_recent_store_is_backed_up_whatever_it_holds(applied: Run, tmp_path: Path, stand: Stand) -> None:
    """Its rows age out with its retention, so its count falls, and its backup reads neither its rows nor a record.

    The bucket is unreachable throughout, and the store is called for its
    snapshot alone.
    """
    pod = _backup_pod(applied, 'recent', tmp_path, stand)
    pod.endpoint = pod.unreachable()

    assert pod.succeeded(), pod.stderr
    _copied_one_snapshot(pod)
    assert [urlsplit(call[-1]).path for call in pod.arguments('curl')] == ['/snapshot/create', '/snapshot/delete']
    assert not pod.arguments('rclone')


def test_no_credential_is_an_argument_or_a_line_of_output_of_any_process_the_pods_start(
    applied: Run, tmp_path: Path, stand: Stand
) -> None:
    """The node exporter reads every process's arguments on the node, and a pod's log outlives it.

    Every call the restore and each backup make to the bucket and the store,
    recorded by `rclone`'s shim and the fake `curl`, and the arguments
    `vmbackup` and `vmrestore` are run with, are read for the writer key's two
    halves and the store's snapshot key; so is everything each container
    writes.
    """
    restore = _restore_pod(applied, 'history', tmp_path / 'restore', stand)
    _backed_up(restore, _prefix(restore))
    backups = [_backup_pod(applied, store, tmp_path / store, stand) for store in ('recent', 'history')]
    _metrics(backups[-1], 1_000)
    backups[-1].put(_record(backups[-1]), b'1')

    pods = [restore, *backups]
    for pod in pods:
        assert pod.succeeded(), pod.stderr
    secrets = (*restore.halves.values(), SNAPSHOT_KEY)
    calls = [call for pod in pods for client in ('curl', 'rclone') for call in pod.arguments(client)]
    binaries = [args for pod in pods for args in (pod.ran('vmbackup'), pod.ran('vmrestore')) if args is not None]
    assert {client for pod in pods for client in ('curl', 'rclone') if pod.arguments(client)} == {'curl', 'rclone'}
    assert len(binaries) == len(pods)
    assert any(arg.startswith('authKey@') for call in calls for arg in call), 'no call sends the snapshot key'
    for call in [*calls, *binaries]:
        assert not [secret for secret in secrets if any(secret in arg for arg in call)], call
    for pod in pods:
        assert not [secret for secret in secrets if secret in pod.output]


def test_the_snapshot_key_reaches_only_the_steps_that_call_the_store_and_only_as_a_file(applied: Run) -> None:
    """The writer key reaches containers through their environment; the snapshot key through a volume of its Secret alone.

    So no container's command or environment carries the snapshot key, or
    a reference to it for a binary to expand into an address, and the
    volume holds that key of the Secret and no other.
    """
    from kluster.components.monitoring import AUTH_KEYS_SECRET, stores

    containers = [
        *[container for job in _backup_jobs(applied).values() for container in _pod_containers(job)],
        *[container for restores in _restores(applied).values() for container in restores],
    ]
    keyed = {
        it['valueFrom']['secretKeyRef']['name']
        for container in containers
        for it in container.get('env', [])
        if 'valueFrom' in it
    }

    assert keyed == {WRITER_KEY.name}
    for container in containers:
        assert not [arg for arg in container['command'] if 'generated-in-state' in arg or 'AgB-sealed' in arg]
        assert not [arg for arg in container['command'] if '%{' in arg]
    for job in _backup_jobs(applied).values():
        pod = job['spec']['jobTemplate']['spec']['template']['spec']
        (key,) = [it['secret'] for it in pod['volumes'] if 'secret' in it]
        assert key == {'secretName': AUTH_KEYS_SECRET, 'items': [{'key': 'snapshotAuthKey', 'path': 'snapshotAuthKey'}]}
        mounting = [
            container['name']
            for container in _pod_containers(job)
            if any(it['name'] == stores.SNAPSHOT_KEY_VOLUME for it in container['volumeMounts'])
        ]
        calling = [
            container['name']
            for container in _pod_containers(job)
            if any('/snapshot/' in script for script in _scripts(container))
        ]
        assert mounting == calling
        assert mounting


# -- The snapshot layer's tripwire ------------------------------------------------
#
# `components.monitoring.stores` takes and deletes each backup's snapshot
# itself, around `vmbackup`, because `vmbackup` can send the store's key only
# in an address it logs. These cases run the pinned binaries: the first, the
# case of the layer's removal condition, turns red once `vmbackup` takes that
# key through a password-type flag of its own, when the layer goes, and both
# once what the layer leans on moves.

#: How long the pinned store may take to listen and answer `/health`, and to
#: answer a call: a stop-loss.
STORE_TIMEOUT = 30.0


@pytest.fixture(scope='module', name='store_binary')
def store_binary_fixture(
    applied: Run, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    """The store's binary, read out of the image the history store names.

    It stands for the recent store too, which names no image, since its chart
    does: the two are one release (`_at_the_charts_release`).
    """
    pin = image_busybox.history_store_pin(applied.monitor, VERSIONS_CONFIG)
    return image_busybox.copied(pin, STORE_BINARY, image_busybox.cache_directory(request.config, tmp_path_factory))


def _flags(help_text: str) -> dict[str, str]:
    """Each flag a Go program's `-help` lists, by name: its description, every line of it."""
    flags: dict[str, str] = {}
    name = None
    for line in help_text.splitlines():
        if found := re.match(r'^  -(\S+)', line):
            name = found.group(1)
            flags[name] = ''
        elif name is not None and line.startswith('    '):
            flags[name] += line.strip() + '\n'
    return flags


@pytest.mark.parametrize('store', list(schedule.METRICS_BACKUPS))
def test_the_pinned_vmbackup_has_no_password_flag_for_the_snapshot_key(
    applied: Run, request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, store: str
) -> None:
    """No `-snapshot.*` flag reads its value from a file, as a password flag does, and a snapshot is backed up by name.

    A password flag says so in its help (`flagutil.NewPassword`), which
    `-httpAuth.password` shows the reading recognizes. Once a `-snapshot.*`
    flag does, `vmbackup` can take the store's key without logging it, and
    the snapshot layer goes, as its removal condition says. The case watches
    for that remedy, not for the defect: a `vmbackup` that stops logging the
    key by redacting it leaves the case green.
    """
    (job,) = _named(applied, CRONJOB, schedule.METRICS_BACKUPS[store].cronjob)
    (container,) = [it for it in _pod_containers(job) if VMBACKUP_BINARY in it['command']]
    pin = image_busybox.pins_of(VERSIONS_CONFIG)[container['image']]
    cache = image_busybox.cache_directory(request.config, tmp_path_factory)
    binary = image_busybox.copied(image_busybox.pinned(pin), VMBACKUP_BINARY, cache)

    run = process_sessions.run([str(binary), '-help'], text=True, timeout=STORE_TIMEOUT)
    flags = _flags(run.stdout)
    passwords = {name for name, text in flags.items() if f'-{name}=file://' in text}

    assert 'httpAuth.password' in passwords, run.stdout
    assert 'snapshotName' in flags
    assert not {name for name in passwords if name.startswith('snapshot')}, (
        'vmbackup takes the snapshot key from a file: the snapshot layer of components.monitoring.stores goes'
    )


def _listening(pid: int) -> int:
    """The port the process `pid` listens at once it does, within `STORE_TIMEOUT`."""
    process = psutil.Process(pid)

    def ports() -> list[int]:
        return [held.laddr.port for held in process.net_connections(kind='tcp') if held.status == psutil.CONN_LISTEN]

    return waiting.until(ports, 'the store listens', within=STORE_TIMEOUT)[0]


def _healthy(port: int) -> None:
    """Return once the store at `port` answers `/health` with `OK`, within `STORE_TIMEOUT`, or fail naming its last answer."""

    def health() -> tuple[int, bytes] | OSError:
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=STORE_TIMEOUT)
        try:
            connection.request('GET', '/health')
            response = connection.getresponse()
            return response.status, response.read()
        except OSError as error:
            return error
        finally:
            connection.close()

    _ = waiting.until(
        health,
        'the store answers /health with OK',
        within=STORE_TIMEOUT,
        holds=lambda answer: answer == (http.HTTPStatus.OK, b'OK'),
    )


def _post(port: int, path: str, fields: Mapping[str, str]) -> tuple[int, str]:
    """The store's status and body for a POST of `fields` to `path`, url-encoded in the body as `curl --data-urlencode` sends them."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=STORE_TIMEOUT)
    try:
        connection.request(
            'POST', path, body=urlencode(fields), headers={'Content-Type': 'application/x-www-form-urlencoded'}
        )
        response = connection.getresponse()
        return response.status, response.read().decode()
    finally:
        connection.close()


def test_the_pinned_store_takes_its_snapshot_key_from_a_posts_body(store_binary: Path, tmp_path: Path) -> None:
    """`/snapshot/create` and `/snapshot/delete` take `authKey` from a url-encoded body, and answer as `FAKE_STORE_CURL` does.

    The store is the history store's own binary, which runs at the release
    the chart runs the recent store at, read out of its pinned image and run
    on the host on a port it picks, with its key read from a file as the
    cluster's stores read theirs. A call with no key is refused, so it is
    the key in the body that the store takes.
    """
    key = tmp_path / 'snapshotAuthKey'
    key.write_text(SNAPSHOT_KEY)
    data = tmp_path / 'store'
    argv = [
        str(store_binary),
        '-httpListenAddr=127.0.0.1:0',
        f'-storageDataPath={data}',
        f'-snapshotAuthKey=file://{key}',
        '-loggerLevel=ERROR',
    ]

    with process_sessions.started(argv, stdout=process_sessions.DEVNULL, stderr=process_sessions.DEVNULL) as running:
        port = _listening(running.pid)
        _healthy(port)
        refused, _ = _post(port, '/snapshot/create', {})
        created_status, created = _post(port, '/snapshot/create', {'authKey': SNAPSHOT_KEY})
        name = json.loads(created)['snapshot']
        taken = sorted(it.name for it in (data / 'snapshots').iterdir())
        deleted = _post(port, '/snapshot/delete', {'authKey': SNAPSHOT_KEY, 'snapshot': name})

    assert refused == 401
    assert created_status == 200
    assert json.loads(created) == {'status': 'ok', 'snapshot': name}
    assert re.fullmatch(r'[0-9]{14}-[0-9A-Fa-f]+', name)
    assert taken == [name]
    assert deleted == (200, '{"status":"ok"}')
    assert not list((data / 'snapshots').iterdir())


# -- The history's guard on the pinned store ----------------------------------------


@contextlib.contextmanager
def _keeping(binary: Path, data: Path, retention: str) -> Generator[int]:
    """The pinned store on `data`, keeping `retention`: its port, once it answers; ended with all it holds on disk."""
    argv = [
        str(binary),
        '-httpListenAddr=127.0.0.1:0',
        f'-storageDataPath={data}',
        f'-retentionPeriod={retention}',
        '-loggerLevel=ERROR',
    ]
    with process_sessions.started(argv, stdout=process_sessions.DEVNULL, stderr=process_sessions.DEVNULL) as running:
        port = _listening(running.pid)
        _healthy(port)
        yield port
        # A store asked to end writes what it still holds in memory to its data.
        os.kill(running.pid, signal.SIGTERM)
        assert running.wait(timeout=STORE_TIMEOUT) == 0


def _rows(port: int) -> int:
    """The rows the store at `port` holds, as its `/metrics` gives them."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=STORE_TIMEOUT)
    try:
        connection.request('GET', '/metrics')
        lines = connection.getresponse().read().decode().splitlines()
    finally:
        connection.close()
    return sum(int(line.split()[1]) for line in lines if line.startswith('vm_rows{type="storage/'))


def test_the_history_stores_backup_goes_on_once_the_pinned_store_deletes_and_still_refuses_a_lost_month(
    applied: Run, store_binary: Path, tmp_path: Path, stand: Stand
) -> None:
    """The store deletes what is older than its retention as it merges, holds fewer rows than were recorded, and is backed up.

    It is backed up first under a retention that keeps every sample, and then
    runs under the history's own. The forced merge deletes at once what the
    store's own passes over its parts take minutes to. A month inside the
    retention is then taken out of its data, and the backup refuses.
    """
    pod = _backup_pod(applied, 'history', tmp_path, stand)
    now = dt.datetime.now(dt.UTC)  # noqa: TID251 -- the date: the store's retention reads the real one
    edge = conventions.HISTORY_RETENTION.days
    ages = [edge + 400, edge + 90, *(edge + 0.01 + it / 1000 for it in range(5)), edge - 0.5, edge - 40, 365, 1]
    kept = [it for it in ages if it < edge]
    samples = '\n'.join(
        f'node_load1{{age="{age}"}} 1 {int((now - dt.timedelta(days=age)).timestamp() * 1000)}' for age in ages
    )

    with _keeping(store_binary, pod.data, '100y') as port:
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=STORE_TIMEOUT)
        connection.request('POST', '/api/v1/import/prometheus', body=samples)
        assert connection.getresponse().status == http.HTTPStatus.NO_CONTENT
        connection.close()
    with _keeping(store_binary, pod.data, '100y') as port:
        pod.store = f'http://127.0.0.1:{port}'
        assert pod.succeeded(), pod.output
    first = (pod.held(_record(pod)) or b'').decode().splitlines()

    with _keeping(store_binary, pod.data, _history(applied)['spec']['retentionPeriod']) as port:
        pod.store = f'http://127.0.0.1:{port}'
        assert _post(port, '/internal/force_merge', {})[0] == http.HTTPStatus.OK
        rows = waiting.until(
            lambda: _rows(port),
            'the store holds no row older than its retention',
            within=STORE_TIMEOUT,
            holds=lambda rows: rows <= len(kept),
        )
        assert rows == len(kept)
        assert pod.succeeded(), pod.output
    second = (pod.held(_record(pod)) or b'').decode().splitlines()

    for size in ('data/small', 'data/big', 'data/indexdb'):
        shutil.rmtree(pod.data / size / _month_of(now, 365))
    with _keeping(store_binary, pod.data, _history(applied)['spec']['retentionPeriod']) as port:
        pod.store = f'http://127.0.0.1:{port}'
        refused = not pod.succeeded()

    assert first[0] == str(len(ages))
    assert second[0] == str(len(kept))
    assert refused
    assert (pod.held(_record(pod)) or b'').decode().splitlines() == second


# -- What vmalert counts of a rule the store refuses -------------------------------
#
# `tests/test_alert_evaluation.py` holds when `RuleEvaluationFailing` and
# `ManyRulesFailing` fire, over series it writes. These cases hold that vmalert publishes those series
# when the store refuses it, the two pinned binaries run together.

#: vmalert's binary, which the pinned `vmutils` archive holds beside
#: `vmalert-tool` and `mise.toml` keeps off `PATH`.
VMALERT_BINARY = 'vmalert-prod'

#: The group the cases' rules are in, and its rules: an alert and a record
#: whose selector asks for more memory than the store lends one, among rules
#: that it answers, as many in all as one alert stands for.
WATCHED_GROUP = 'a-group'
WIDE = 'max_over_time(wide[10d:30s])'
REFUSED = ('Wide', 'wide:max')
ANSWERED = tuple(f'Answered{number}' for number in range(MANY_RULES - len(REFUSED)))
WATCHED_RULES = (
    *({'alert': name, 'expr': 'vector(1)'} for name in ANSWERED),
    {'alert': 'Wide', 'expr': WIDE},
    {'record': 'wide:max', 'expr': WIDE},
)


def _got(port: int, path: str) -> str:
    """The body of a GET the program at `port` answers with success."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=STORE_TIMEOUT)
    try:
        connection.request('GET', path)
        response = connection.getresponse()
        body = response.read().decode()
        assert response.status < 300, f'{path}: {response.status} {body[:300]}'
        return body
    finally:
        connection.close()


def _imported(port: int, lines: str, at: float) -> None:
    """Write `lines`, in the exposition format, to the store at `port` as of `at`, and make them searchable."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=STORE_TIMEOUT)
    try:
        connection.request('POST', f'/api/v1/import/prometheus?timestamp={int(at * 1000)}', body=lines.encode())
        response = connection.getresponse()
        body = response.read()
        assert response.status < 300, body
    finally:
        connection.close()
    _ = _got(port, '/internal/force_flush')


def _sample(exposition: str, metric: str) -> float:
    """The one sample of `metric`, a series with no label, in `exposition`."""
    (value,) = [float(line.rsplit(' ', 1)[1]) for line in exposition.splitlines() if line.startswith(f'{metric} ')]
    return value


def _vmalerts_counts(exposition: str) -> dict[str, float]:
    """Each series vmalert counts evaluations in, and its value."""
    return {
        series: float(value)
        for series, value in (line.rsplit(' ', 1) for line in exposition.splitlines() if line.startswith('vmalert_'))
        if re.match(r'vmalert_((alerting|recording)_rules_errors|iteration)_total\{', series)
    }


@contextlib.contextmanager
def _every_place_taken(port: int) -> Generator[None]:
    """The store at `port` with each of its request places held, by an export nobody reads.

    A request holds its place until its answer is sent, and one series whose
    name is repeated beside each of its samples is more than the sockets
    between the two hold.
    """
    now = int(time.time()) - 3600  # noqa: TID251 -- the date: the store's retention reads the real one
    label = 'x' * 4000
    _imported(port, ''.join(f'filler{{of="{label}"}} 1 {(now + at) * 1000}\n' for at in range(3000)), now)
    query = urlencode({'match[]': 'filler', 'max_rows_per_line': 1, 'start': now - 1})
    with contextlib.ExitStack() as held:
        for _ in range(memory.RECENT_QUERIES_AT_ONCE):
            unread = held.enter_context(socket.socket())
            unread.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            unread.connect(('127.0.0.1', port))
            unread.sendall(f'GET /api/v1/export?{query} HTTP/1.1\r\nHost: store\r\n\r\n'.encode())
        _ = waiting.until(
            lambda: _sample(_got(port, '/metrics'), 'vm_concurrent_select_current'),
            'the exports take every place',
            within=STORE_TIMEOUT,
            holds=lambda taken: taken >= memory.RECENT_QUERIES_AT_ONCE,
        )
        yield


@pytest.mark.parametrize(
    ('busy', 'status', 'failing', 'reported'),
    [(False, 422, REFUSED, set(REFUSED)), (True, 429, (*ANSWERED, *REFUSED), {None})],
    ids=['past the bound of a query', 'every request place taken'],
)
def test_vmalert_counts_each_rule_the_recent_store_refuses_as_the_alert_reads_it(
    applied: Run,
    store_binary: Path,
    tmp_path: Path,
    busy: bool,
    status: int,
    failing: Sequence[str],
    reported: set[str | None],
) -> None:
    """The declared expressions, over what vmalert publishes, report each rule the store refused where it refused a few, and the one alert for all where it refused as many as that stands for.

    The store is started with the arguments the program gives the recent one,
    but that it keeps a request waiting for some milliseconds alone, and
    vmalert starts on its group at once. What
    vmalert counted once each refusal shows is written to the store as the
    growth of each minute of the longer span, and the store is asked the two
    expressions.
    """
    vmalert = Path(pinned_tools.located('vmalert-tool')).resolve().with_name(VMALERT_BINARY)
    group = tmp_path / 'rules.yaml'
    group.write_text(yaml.safe_dump({'groups': [{'name': WATCHED_GROUP, 'rules': list(WATCHED_RULES)}]}))
    serving = [
        str(store_binary),
        '-httpListenAddr=127.0.0.1:0',
        f'-storageDataPath={tmp_path / "store"}',
        *(f'-{flag}={value}' for flag, value in _values(applied)['vmsingle']['spec']['extraArgs'].items()),
        '-search.maxQueueDuration=20ms',
        '-loggerLevel=ERROR',
    ]
    unheard = process_sessions.DEVNULL
    now = time.time()  # noqa: TID251 -- the date: vmalert and the store read the real one
    with process_sessions.started(serving, stdout=unheard, stderr=unheard) as running:
        port = _listening(running.pid)
        _healthy(port)
        _imported(port, ''.join(f'wide{{pod="{number}"}} 1\n' for number in range(100)), now - 60)
        evaluating = [
            str(vmalert),
            f'-rule={group}',
            f'-datasource.url=http://127.0.0.1:{port}',
            f'-remoteWrite.url=http://127.0.0.1:{port}',
            '-notifier.blackhole',
            '-evaluationInterval=1s',
            '-group.maxStartDelay=1ms',
            '-httpListenAddr=127.0.0.1:0',
            '-loggerLevel=ERROR',
        ]
        with (
            _every_place_taken(port) if busy else contextlib.nullcontext(),
            process_sessions.started(evaluating, stdout=unheard, stderr=unheard) as evaluator,
        ):
            published = _listening(evaluator.pid)
            counts = waiting.until(
                lambda: _vmalerts_counts(_got(published, '/metrics')),
                f'vmalert counts a refusal of each of {failing}',
                within=STORE_TIMEOUT,
                holds=lambda counts: all(
                    any(f'"{name}"' in it and counts[it] > 0 for it in counts) for name in failing
                ),
            )
            states = json.loads(_got(published, '/api/v1/rules'))['data']['groups'][0]['rules']
        minutes = int(MANY_RULES_SPAN / dt.timedelta(minutes=1))
        for minute in range(minutes + 1):
            lines = ''.join(f'{series} {value * minute}\n' for series, value in counts.items())
            _imported(port, lines, now - 60 * (minutes + 1 - minute))
        found = [
            row['metric'].get('rule')
            for alert in (MANY_RULES_FAILING, RULE_EVALUATION_FAILING)
            for row in json.loads(
                _got(port, '/api/v1/query?' + urlencode({'query': alert.expr, 'time': now - 60, 'step': '5m'}))
            )['data']['result']
        ]

    assert len(found) == len(reported)
    assert set(found) == reported
    said = {rule['name']: rule['lastError'] for rule in states if rule['health'] != 'ok'}
    assert set(said) == set(failing)
    assert all(f'unexpected response code {status} ' in error for error in said.values()), said


# -- The scheduled-job family ------------------------------------------------------


#: The type the provider registers a Kubernetes provider under, which every
#: program that declares a CronJob opens.
KUBERNETES_PROVIDER = 'pulumi:providers:kubernetes'


def _cronjobs(*monitors: Recorder) -> dict[tuple[str, str], dict[str, Any]]:
    """Every CronJob the runs declare, by its namespace and its name: its spec."""
    declared: dict[tuple[str, str], dict[str, Any]] = {}
    for monitor in monitors:
        for job in monitor.of_type(CRONJOB):
            metadata = job.inputs['metadata']
            key = (metadata['namespace'], metadata['name'])
            assert key not in declared, f'two CronJobs declared as {key}'
            declared[key] = job.inputs['spec']
    return declared


#: A cron line's period, by which of its fields hold a value rather than `*`:
#: the minute alone is hourly, the minute and the hour daily, those and a day
#: of the week weekly, and those and a day of the month monthly (crontab(5)).
#: A month's period is its longest, 31 days: the most a run on one day of the
#: month waits for the next, so a job held to it is never reported stale for
#: a month of fewer days.
CRON_PERIODS: dict[tuple[bool, ...], dt.timedelta] = {
    (True, False, False, False, False): dt.timedelta(hours=1),
    (True, True, False, False, False): dt.timedelta(days=1),
    (True, True, False, False, True): dt.timedelta(weeks=1),
    (True, True, True, False, False): dt.timedelta(days=31),
}

#: The days every month has: a cron line that names a later day skips the
#: months without it, so that no one period spells it.
_DAYS_EVERY_MONTH_HAS = 28


def _period(schedule: str) -> dt.timedelta:
    """How often a cron line of one of `CRON_PERIODS`' shapes fires, each field it sets one number."""
    fields = schedule.split()
    assert all(field == '*' or field.isdigit() for field in fields), schedule
    shape = tuple(field != '*' for field in fields)
    assert shape in CRON_PERIODS, f'{schedule!r} is no cron line of a single period'
    day = fields[2]
    assert day == '*' or int(day) <= _DAYS_EVERY_MONTH_HAS, f'{schedule!r} skips the months without day {day}'
    return CRON_PERIODS[shape]


class _WiredDatabase(Component, pulumi_type='kluster:test:WiredDatabase'):
    """One database, declared as an application's component declares it at its land: a CronJob and its rules beside it."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        image = ImagePin('registry.example.invalid/an-image', 'v1', f'sha256:{"d" * 64}')
        _ = database(
            f'{name}-database',
            'a-database',
            1,
            conventions.STANDARD,
            namespace=WIRED_NAMESPACE,
            image=image,
            dbname='app',
            origin=Empty(),
            architecture='amd64',
            resources=Resources(
                Memory(request=256, limit=512), Cpu(request=100, limit=1000), Estimate("a test's figures")
            ),
            constraints=UNCONSTRAINED,
            writer_key=Ciphertext(
                conventions.sealed.writer_key(WIRED_NAMESPACE, conventions.BackupFamily.BARMAN),
                dict.fromkeys(conventions.WRITER_KEY_FIELDS, 'AgB-sealed'),
            ),
            drill=Drill(table='a_table'),
            drill_image=image,
            opts=self.child_opts(),
        )
        self.register_outputs({})


#: The namespace of the database `wired` declares beside the `apps` program.
WIRED_NAMESPACE = 'a-namespace'


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def wired() -> Recorder:
    """The `apps` program as its stack file holds it, and beside it a database, which declares a CronJob and its rules itself."""
    return await apps_program.declared(lambda: _WiredDatabase('wired'))


#: What a scheduled-job family rule selects its CronJob's series by.
_CRONJOB_SELECTOR = re.compile(r'\{namespace="(?P<namespace>[^"]+)", cronjob="(?P<cronjob>[^"]+)"\}')


def _watched(*monitors: Recorder) -> dict[tuple[str, str], list[str]]:
    """The family's alerts the runs declare, by the namespace and the CronJob each selects: the alerts' names."""
    watched: dict[tuple[str, str], list[str]] = {}
    for monitor in monitors:
        for declared in monitor.of_type(VM_RULE):
            for group in declared.inputs['spec']['groups']:
                for rule in group['rules']:
                    found = _CRONJOB_SELECTOR.search(rule.get('expr', ''))
                    if 'alert' in rule and found is not None:
                        watched.setdefault((found['namespace'], found['cronjob']), []).append(rule['alert'])
    return watched


def test_every_cronjob_a_program_declares_is_watched_by_the_family_and_every_family_rule_by_a_cronjob(
    applied: Run, wired: Recorder
) -> None:
    """A CronJob the family does not watch is a job nothing reports stopping, wherever its job's facts are spelled.

    Read off the two programs that open the cluster, `k8s-base` and `apps`,
    each with every sealed value in, which is when each declares its every
    CronJob, and a database beside `apps`, whose component declares its
    drill's CronJob and the family's rules over it. Each CronJob is watched by
    exactly one stale and one failed alert, whether `k8s-base` declares them
    from a row of `SCHEDULED_JOBS` or the declaring component beside it: a
    CronJob watched both ways, or by two rows, raises each alert twice, one
    per group. A family rule over a CronJob nobody declares is two alerts
    over no series.
    """
    for monitor in (applied.monitor, wired):
        assert monitor.of_type(KUBERNETES_PROVIDER), 'a run that opened no cluster'
    rows = [(job.namespace, job.cronjob) for job in schedule.SCHEDULED_JOBS]
    cronjobs = set(_cronjobs(applied.monitor, wired))
    watched = _watched(applied.monitor, wired)

    assert len(set(rows)) == len(rows)
    assert set(rows) <= cronjobs
    assert (WIRED_NAMESPACE, 'a-database-restore-drill') in cronjobs
    for key in sorted(cronjobs):
        alerts = watched.get(key, [])
        stale = [name for name in alerts if name.endswith('Stale')]
        failed = [name for name in alerts if name.endswith('Failed')]
        assert len(stale) == len(failed) == 1 and len(alerts) == 2, (key, alerts)
    assert set(watched) == cronjobs


def test_each_cronjob_runs_at_its_rows_period_and_is_cut_off_at_its_rows_deadline(
    applied: Run, wired: Recorder
) -> None:
    """The period is what the stale alert is held to and the deadline what the failed one waits for.

    A run is cut off at the deadline, which `Forbid` would otherwise let hold
    every later run back, so the failed alert finds the run either succeeded
    or failed by then. A run starts no later than the row's starting
    deadline, which the row holds inside its slack with the deadline, and a
    CronJob whose row has none sets none. Beside the rows of
    `SCHEDULED_JOBS`, the drill of the database wired beside `apps`, a
    monthly job, is held to its row.
    """
    drill = drill_job(WIRED_NAMESPACE, 'a-database')
    rows = {(job.namespace, job.cronjob): job for job in (*schedule.SCHEDULED_JOBS, drill)}

    # Any other CronJob whose component declares its rules beside it holds its
    # job's facts there, and that component's tests hold the CronJob to them.
    for key, spec in _cronjobs(applied.monitor, wired).items():
        row = rows.get(key)
        if row is None:
            continue
        starting = row.starting_deadline.total_seconds() if row.starting_deadline is not None else None
        assert _period(spec['schedule']) == row.period, key
        assert spec['jobTemplate']['spec']['activeDeadlineSeconds'] == row.deadline.total_seconds(), key
        assert spec.get('startingDeadlineSeconds') == starting, key
        assert spec['concurrencyPolicy'] == 'Forbid', key


def test_each_row_raises_a_stale_and_a_failed_alert_on_its_cronjob_naming_its_playbook(
    applied: Run,
) -> None:
    """Stale over `max_age` of the row's period, failed held for its deadline, on its CronJob alone.

    The expressions' behavior over kube-state-metrics' series is not read
    here: what holds is each rule's relation to its row.
    """
    declared = _declared_rules(applied)

    for job in schedule.SCHEDULED_JOBS:
        selector = f'{{namespace="{job.namespace}", cronjob="{job.cronjob}"}}'
        reading = {rule['alert']: rule for rule in declared if selector in rule['expr']}
        assert set(reading) == {f'{job.alert}Stale', f'{job.alert}Failed'}, job.cronjob
        stale, failed = reading[f'{job.alert}Stale'], reading[f'{job.alert}Failed']

        assert stale['expr'].endswith(f'> {conventions.duration(conventions.max_age(job.period))}'), stale['expr']
        assert 'for' not in stale
        assert _duration(failed['for']) == job.deadline

        for rule in (stale, failed):
            assert rule['annotations']['playbook'] == str(job.playbook)


def _kube_state_metrics_endpoint(run: Run) -> dict[str, Any]:
    """The one endpoint of kube-state-metrics' scrape, which publishes every CronJob's status."""
    (endpoint,) = _values(run)['kube-state-metrics']['vmScrape']['spec']['endpoints']
    return endpoint


def test_vmalert_evaluates_the_rules_declared_in_every_namespace(applied: Run) -> None:
    """A component that declares a CronJob and its rules beside it declares them in its own namespace.

    The operator selects every `VMRule` in every namespace it watches when
    `selectAllByDefault` is set and no rule selector narrows it
    (`VMAlert.spec`, at operator v0.74.0); a database's drill declares its
    rules in its application's namespace, and nothing else would read them.
    """
    spec = _values(applied)['vmalert']['spec']

    assert spec['selectAllByDefault'] is True
    assert 'ruleSelector' not in spec
    assert 'ruleNamespaceSelector' not in spec


def test_a_status_reaches_the_rules_inside_the_lag_every_deadline_leaves(applied: Run) -> None:
    """A CronJob's status is published at the next scrape and read at the next evaluation after it.

    Both intervals are read off what the program declares: the interval of
    kube-state-metrics' scrape, which publishes the status, and vmalert's
    evaluation interval.
    """
    scrape = _duration(_kube_state_metrics_endpoint(applied)['interval'])
    evaluation = _duration(_values(applied)['vmalert']['spec']['evaluationInterval'])

    assert scrape + evaluation < schedule.REPORT_LAG


#: The labels the operator gives a target of kube-state-metrics' scrape, from
#: the Service and the pod it finds it through, in the namespace
#: kube-state-metrics runs in (`vmservicescrape.go` at operator v0.74.0).
KUBE_STATE_METRICS_TARGET = {
    'namespace': conventions.MONITORING_NAMESPACE,
    'service': 'kube-state-metrics',
    'pod': 'kube-state-metrics-0',
    'container': 'kube-state-metrics',
    'endpoint': 'http',
    'job': 'kube-state-metrics',
    'instance': '10.244.0.10:8080',
}


def test_a_cronjobs_series_carries_the_namespace_its_rows_rules_select_it_by(applied: Run) -> None:
    """kube-state-metrics publishes a CronJob's series under the CronJob's namespace, which the target's own would replace.

    Without `honorLabels` a label the target carries wins, and the sample's is
    kept as `exported_<name>` (Prometheus' semantics, which vmagent follows),
    so every series would carry the namespace kube-state-metrics runs in. A
    row in that namespace would still match; a row in any other would match
    no series, and its alerts would never fire.
    """
    endpoint = _kube_state_metrics_endpoint(applied)

    for job in schedule.SCHEDULED_JOBS:
        sample = {
            '__name__': 'kube_cronjob_status_last_successful_time',
            'namespace': job.namespace,
            'cronjob': job.cronjob,
        }
        if endpoint.get('honorLabels'):
            scraped = {**KUBE_STATE_METRICS_TARGET, **sample}
        else:
            clashing = {
                f'exported_{name}': value for name, value in sample.items() if name in KUBE_STATE_METRICS_TARGET
            }
            scraped = {**sample, **clashing, **KUBE_STATE_METRICS_TARGET}
        series = _relabel(scraped, endpoint.get('metricRelabelConfigs', []))

        assert series is not None, job.cronjob
        assert (series['namespace'], series['cronjob']) == (job.namespace, job.cronjob)


#: The type the database shape declares a database's archive under.
OBJECT_STORE = 'crds:barmancloud.cnpg.io/v1:ObjectStore'

#: The prefix kube-state-metrics names a custom resource's series with where
#: its configuration sets none (`Resource.GetMetricNamePrefix` in
#: `pkg/customresourcestate/config.go` at kube-state-metrics v2.19.1).
CUSTOM_RESOURCE_PREFIX = 'kube_customresource'


#: A segment of a path that looks an entry of a list up by one of its fields.
_LOOKUP = re.compile(r'\[(?P<key>[^=\]]+)=(?P<value>[^\]]*)\]')


def _at(value: Any, path: Sequence[str]) -> Any:
    """What a path of kube-state-metrics' configuration reaches in an object: `None` where it reaches nothing.

    A segment `[key=value]` reaches the first entry of a list whose `key`
    holds `value`, and nothing where none does (`compilePath` in
    `pkg/customresourcestate/registry_factory.go` at kube-state-metrics
    v2.19.1); any other segment is a field of a map.
    """
    for part in path:
        lookup = _LOOKUP.fullmatch(part)
        if lookup is not None:
            entries: Sequence[Any] = cast('Sequence[Any]', value) if isinstance(value, list) else ()
            matching: list[Any] = [
                entry
                for entry in entries
                if isinstance(entry, Mapping) and cast('Mapping[str, Any]', entry).get(lookup['key']) == lookup['value']
            ]
            value = matching[0] if matching else None
            continue
        if not isinstance(value, Mapping):
            return None
        value = cast('Mapping[str, Any]', value).get(part)
    return value


def _number(value: Any) -> float:
    """A field as kube-state-metrics reads a series' value from it (`toFloat64` at v2.19.1).

    A number is itself; a string is 1 for `true` or `yes` and 0 for `false`,
    `no` or `unknown`, in any case, as a condition's status is read, and
    otherwise an RFC 3339 time, read as its Unix time.
    """
    if isinstance(value, str):
        word = value.lower()
        if word in ('true', 'yes'):
            return 1.0
        if word in ('false', 'no', 'unknown'):
            return 0.0
        return dt.datetime.fromisoformat(value).timestamp()
    return float(value)


def _custom_resource_series(
    state: Mapping[str, Any], obj: Mapping[str, Any]
) -> list[tuple[str, dict[str, str], float]]:
    """The series kube-state-metrics publishes off one object under its custom-resource state: name, labels and value.

    kube-state-metrics' semantics at v2.19.1 (`pkg/customresourcestate/
    registry_factory.go`, `docs/metrics/extend/customresourcestate-metrics.md`):
    a gauge whose path reaches a map yields a series per entry, labelled with
    the entry's key under `labelFromKey` and valued at `valueFrom` inside it,
    an entry lacking it yielding none; the resource's `labelsFromPath` are
    read from the object's root, a path reaching nothing adding no label;
    a version of `*` is each one the kind is defined at; and every series
    carries the resource's group, version and kind.
    """
    if not state.get('enabled'):
        return []
    group, version = str(obj['apiVersion']).split('/')
    kind = str(obj['kind'])
    found: list[tuple[str, dict[str, str], float]] = []
    for resource in state['config']['spec']['resources']:
        read = resource['groupVersionKind']
        if (read['group'], read['kind']) != (group, kind) or read['version'] not in ('*', version):
            continue
        base = {
            label: str(value)
            for label, path in resource.get('labelsFromPath', {}).items()
            if (value := _at(obj, path)) is not None
        }
        base |= {'customresource_group': group, 'customresource_version': version, rules.KIND_LABEL: kind}
        prefix = resource.get('metricNamePrefix', CUSTOM_RESOURCE_PREFIX)
        for metric in resource['metrics']:
            name = f'{prefix}_{metric["name"]}' if prefix else metric['name']
            gauge = metric['each']['gauge']
            reached = _at(obj, gauge['path'])
            entries = cast('Mapping[str, Any]', reached).items() if isinstance(reached, Mapping) else [(None, reached)]
            for key, entry in entries:
                value = _at(entry, gauge.get('valueFrom', []))
                if value is None:
                    continue
                labels = dict(base) | ({gauge['labelFromKey']: key} if key is not None else {})
                found.append((name, labels, _number(value)))
    return found


def _selects(rule: Mapping[str, Any], name: str, labels: Mapping[str, str]) -> bool:
    """Whether a rule's expression reads a series: a selector of its name whose every equality the labels hold."""
    return any(
        selector.name == name and _equalities(selector) <= set(labels.items())
        for selector in _vector_selectors(rule['expr'])
    )


def _scraped_series(applied: Run, obj: Mapping[str, Any]) -> dict[str, tuple[dict[str, str], float]]:
    """The series kube-state-metrics publishes off one object as its scrape stores them, by name: labels and value.

    The scrape keeps the labels kube-state-metrics publishes (`honorLabels`).
    """
    ksm = _values(applied)['kube-state-metrics']
    endpoint = _kube_state_metrics_endpoint(applied)
    assert endpoint.get('honorLabels')
    published: dict[str, tuple[dict[str, str], float]] = {}
    for name, labels, value in _custom_resource_series(ksm['customResourceState'], obj):
        scraped = _relabel({**KUBE_STATE_METRICS_TARGET, **labels}, endpoint.get('metricRelabelConfigs', []))
        assert scraped is not None, name
        assert name not in published, f'{name} published twice'
        published[name] = (scraped, value)
    return published


def test_a_database_the_program_declares_yields_the_series_its_class_reads_its_last_base_backup_from(
    applied: Run, wired: Recorder
) -> None:
    """A database's store, as the plugin records its base backups on it, yields series its class's rule alone reads.

    The store kube-state-metrics reads is the one the database shape declares,
    with the status the Barman Cloud plugin writes (`api/v1/objectstore_types.go`
    at plugin-barman-cloud v0.14.0): a server name's entry with a successful
    base backup and a failed one. Its series reach the store through
    kube-state-metrics' scrape, which keeps the labels it publishes. The backup's series carries its server name; the failure yields
    none, and the store's creation stands beside it.
    """
    (store,) = [
        declared.inputs
        for declared in wired.of_type(OBJECT_STORE)
        if declared.inputs['metadata']['namespace'] == WIRED_NAMESPACE
    ]
    created, backed_up = '2026-11-01T03:00:00Z', '2026-11-03T03:00:12Z'
    obj = {
        **store,
        'metadata': {**store['metadata'], 'creationTimestamp': created},
        'status': {
            'serverRecoveryWindow': {
                'a-database': {
                    'firstRecoverabilityPoint': '2026-11-02T03:00:09Z',
                    'lastSuccessfulBackupTime': backed_up,
                    'lastFailedBackupTime': '2026-11-01T03:00:05Z',
                },
            }
        },
    }
    published = _scraped_series(applied, obj)
    freshness = [rule for rule in _declared_rules(applied) if rule['alert'] == 'BackupStale']

    assert set(published) == {rules.BASE_BACKUP_TIME, rules.BASE_BACKUP_STORE_CREATED}
    assert published[rules.BASE_BACKUP_TIME][0][rules.SERVER_LABEL] == 'a-database'
    assert published[rules.BASE_BACKUP_TIME][1] == dt.datetime.fromisoformat(backed_up).timestamp()
    assert published[rules.BASE_BACKUP_STORE_CREATED][1] == dt.datetime.fromisoformat(created).timestamp()
    for name, (labels, _) in published.items():
        assert (labels['namespace'], labels['name']) == (WIRED_NAMESPACE, store['metadata']['name']), name
        reading = [rule['labels'][rules.CLASS_LABEL] for rule in freshness if _selects(rule, name, labels)]
        assert reading == [conventions.STANDARD.name], name


#: The type `claim` declares a backed claim's VolSync source under.
REPLICATION_SOURCE = 'crds:volsync.backube/v1alpha1:ReplicationSource'


def test_every_source_the_program_declares_yields_the_series_its_class_reads_its_last_sync_from(
    applied: Run, wired: Recorder
) -> None:
    """Each VolSync source, synced or not yet, yields series its class's rule alone reads, under its namespace and name.

    The sources kube-state-metrics reads are those the `apps` program
    declares, with the status VolSync writes, whose `lastSyncTime` is "the time
    of the most recent successful synchronization" (the definition's
    description, `packages/crds/crds.yaml`): a synced source's sync time
    stands beside its creation, and a source that has never synced has no
    `lastSyncTime`, its creation alone standing for it. A restic source is read
    by its class's rule alone; a source that backs nothing up, a seed's,
    carries no class and yields series no class's rule reads.
    """
    sources = [declared.inputs for declared in wired.of_type(REPLICATION_SOURCE)]
    assert sources
    freshness = [rule for rule in _declared_rules(applied) if rule['alert'] == 'BackupStale']
    created, synced = '2026-12-03T18:00:00Z', '2026-12-04T03:00:12Z'

    for source in sources:
        metadata: dict[str, Any] = {**source['metadata'], 'creationTimestamp': created}
        held = metadata.get('labels', {})
        expected = [held[conventions.RETENTION_LABEL]] if 'restic' in source['spec'] else []
        never = _scraped_series(applied, {**source, 'metadata': metadata})
        published = _scraped_series(applied, {**source, 'metadata': metadata, 'status': {'lastSyncTime': synced}})

        assert set(never) == {rules.BACKUP_SOURCE_CREATED}, metadata['name']
        assert set(published) == {rules.BACKUP_SYNC_TIME, rules.BACKUP_SOURCE_CREATED}, metadata['name']
        assert published[rules.BACKUP_SYNC_TIME][1] == dt.datetime.fromisoformat(synced).timestamp()
        assert published[rules.BACKUP_SOURCE_CREATED][1] == dt.datetime.fromisoformat(created).timestamp()
        for name, (labels, _) in published.items():
            assert (labels['namespace'], labels['name']) == (metadata['namespace'], metadata['name']), name
            reading = [rule['labels'][rules.CLASS_LABEL] for rule in freshness if _selects(rule, name, labels)]
            assert reading == expected, name


#: The type the certificates component declares a served zone's certificate under.
CERTIFICATE = 'crds:cert-manager.io/v1:Certificate'


def test_a_certificate_the_program_declares_yields_the_series_its_rule_reads_under_its_namespace_and_name(
    applied: Run,
) -> None:
    """A certificate, issued or not yet, yields the series `CertificateRenewalOverdue` reads, labelled by the certificate.

    The certificates kube-state-metrics reads are those the `k8s-base`
    program declares, with the status cert-manager writes
    (`pkg/apis/certmanager/v1/types_certificate.go` at cert-manager v1.21.1):
    an issued certificate carries its renewal time and expiry, and among its
    conditions a `Ready` one beside an `Issuing` one of another status and
    time, so the series read the `Ready` condition and no other. A certificate
    never issued carries no times, and its `Ready` condition alone stands for
    it.
    """
    certificates = [declared.inputs for declared in applied.monitor.of_type(CERTIFICATE)]
    assert certificates
    (overdue,) = [rule for rule in _declared_rules(applied) if rule['alert'] == rules.CERTIFICATE_RENEWAL_OVERDUE.alert]
    renewal, expiry = '2027-01-18T14:38:39Z', '2027-02-17T14:38:39Z'
    ready_since, issuing_since = '2026-11-19T10:19:05Z', '2026-11-19T14:38:41Z'
    issued_status = {
        'notBefore': '2026-11-19T14:38:40Z',
        'notAfter': expiry,
        'renewalTime': renewal,
        'revision': 2,
        'conditions': [
            {'type': 'Issuing', 'status': 'False', 'lastTransitionTime': issuing_since, 'reason': 'Issued'},
            {'type': 'Ready', 'status': 'True', 'lastTransitionTime': ready_since, 'reason': 'Ready'},
        ],
    }
    unissued_status = {
        'conditions': [
            {'type': 'Ready', 'status': 'False', 'lastTransitionTime': ready_since, 'reason': 'DoesNotExist'},
            {'type': 'Issuing', 'status': 'True', 'lastTransitionTime': issuing_since, 'reason': 'DoesNotExist'},
        ],
    }
    read = {rules.CERTIFICATE_RENEWAL_TIME, rules.CERTIFICATE_READY, rules.CERTIFICATE_READY_TRANSITION_TIME}

    for certificate in certificates:
        metadata = certificate['metadata']
        issued = _scraped_series(applied, {**certificate, 'status': issued_status})
        unissued = _scraped_series(applied, {**certificate, 'status': unissued_status})

        assert set(issued) == read | {custom_resources.CERTIFICATE_NOT_AFTER}, metadata['name']
        assert issued[rules.CERTIFICATE_RENEWAL_TIME][1] == dt.datetime.fromisoformat(renewal).timestamp()
        assert issued[custom_resources.CERTIFICATE_NOT_AFTER][1] == dt.datetime.fromisoformat(expiry).timestamp()
        assert issued[rules.CERTIFICATE_READY][1] == 1
        assert issued[rules.CERTIFICATE_READY_TRANSITION_TIME][1] == dt.datetime.fromisoformat(ready_since).timestamp()
        assert set(unissued) == {rules.CERTIFICATE_READY, rules.CERTIFICATE_READY_TRANSITION_TIME}, metadata['name']
        assert unissued[rules.CERTIFICATE_READY][1] == 0
        for name, (labels, _) in issued.items():
            assert (labels['namespace'], labels['name']) == (metadata['namespace'], metadata['name']), name
            assert _selects(overdue, name, labels) == (name in read), name


@pytest.mark.parametrize('phase', [None, 'Pending', 'Running', 'Failed'])
def test_each_runner_the_controller_makes_yields_the_series_the_runners_alert_reads(
    applied: Run, wired: Recorder, phase: str | None
) -> None:
    """A runner in any phase, or in none, is one that stands, and the one phase `Running` is a runner at a job.

    The runner is as its controller makes it, in the set's namespace, with the
    status it writes (`EphemeralRunnerStatus` in
    `apis/actions.github.com/v1alpha1/ephemeralrunner_types.go` at
    actions-runner-controller 0.15.1).
    """
    (rule,) = [
        rule
        for declared in wired.of_type(VM_RULE)
        for group in declared.inputs['spec']['groups']
        for rule in group['rules']
        if rule.get('alert') == runners.NOT_STARTING.alert
    ]
    runner = {
        'apiVersion': 'actions.github.com/v1alpha1',
        'kind': 'EphemeralRunner',
        'metadata': {
            'namespace': conventions.RUNNERS_NAMESPACE,
            'name': 'a-set-x7k2p-runner-9sd4h',
            'creationTimestamp': '2026-12-30T10:00:00Z',
        },
        **({'status': {'phase': phase, 'runnerId': 7}} if phase is not None else {}),
    }
    labels, _ = _scraped_series(applied, runner)[rules.RUNNER_CREATED]
    # A label the series does not carry is one a selector reads as empty.
    held = {*labels.items(), (readings.CLUSTER_LABEL, '')}
    selected = [_equalities(it) <= held for it in _vector_selectors(rule['expr']) if it.name == rules.RUNNER_CREATED]

    # The runners that stand, unless one of them runs.
    assert selected == [True, phase == 'Running']


def _row(
    *, period: dt.timedelta, deadline: dt.timedelta, starting_deadline: dt.timedelta | None = None
) -> schedule.ScheduledJob:
    return schedule.ScheduledJob(
        alert='Drill',
        namespace='a-namespace',
        cronjob='a-job',
        period=period,
        deadline=deadline,
        starting_deadline=starting_deadline,
        does='演练',
        means='演练没做成。',
        playbook=conventions.alert.Citation('docs/operations.md', '4'),
    )


@pytest.mark.parametrize('period', [dt.timedelta(hours=1), dt.timedelta(days=1), dt.timedelta(weeks=1)])
def test_a_deadline_past_what_its_period_leaves_is_refused_naming_the_cronjob(period: dt.timedelta) -> None:
    """A run that eventually succeeds is never reported stale, and the failed alert fires before the stale one.

    The stale alert fires one and a half periods after the last success; the
    next run starts at the latest one period after it, and its success takes
    `REPORT_LAG` to reach the rules. So a deadline may be half a period less
    the lag, and no more.
    """
    slack = period / 2 - schedule.REPORT_LAG

    assert _row(period=period, deadline=slack).deadline == slack
    for deadline in (slack + dt.timedelta(seconds=1), dt.timedelta(0)):
        with pytest.raises(ValueError, match="'a-job'"):
            _ = _row(period=period, deadline=deadline)


@pytest.mark.parametrize('period', [dt.timedelta(hours=1), dt.timedelta(days=1), dt.timedelta(weeks=1)])
def test_a_starting_deadline_takes_its_share_of_the_slack_and_one_that_starts_nothing_is_refused(
    period: dt.timedelta,
) -> None:
    """A run that starts as late as the starting deadline succeeds that much later, so the two share the slack.

    A starting deadline of nothing would skip every run, and is refused too.
    """
    slack = period / 2 - schedule.REPORT_LAG
    late = slack / 3

    assert _row(period=period, deadline=slack - late, starting_deadline=late).deadline == slack - late
    for deadline, starting in ((slack - late + dt.timedelta(seconds=1), late), (slack / 2, dt.timedelta(0))):
        with pytest.raises(ValueError, match="'a-job'"):
            _ = _row(period=period, deadline=deadline, starting_deadline=starting)


# -- The pull of OCI's volume and VNIC series ---------------------------------------

OCI_KEY = conventions.sealed.OCI_METRICS


def _named(run: Run, typ: str, name: str) -> list[dict[str, Any]]:
    return [it.inputs for it in run.monitor.of_type(typ) if it.inputs.get('metadata', {}).get('name') == name]


def _mounted_config_map(run: Run, pod: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The pod's one ConfigMap volume, by its name in the pod, and the ConfigMap under a generated name it is of."""
    (volume,) = [it for it in pod['volumes'] if 'configMap' in it]
    (config_map,) = [
        it.inputs
        for it in run.monitor.of_type(CONFIGMAP)
        if 'name' not in it.inputs['metadata'] and f'{it.name}-{AUTONAME_SUFFIX}' == volume['configMap']['name']
    ]
    return volume['name'], config_map


def _pull(run: Run) -> tuple[dict[str, Any], dict[str, Any]]:
    """The pull's CronJob spec and its ConfigMap's data."""
    (job,) = _named(run, CRONJOB, schedule.OCI_METRICS_PULL.cronjob)
    _, program = _mounted_config_map(run, job['spec']['jobTemplate']['spec']['template']['spec'])
    return job['spec'], program['data']


def _pull_pod(run: Run) -> dict[str, Any]:
    job, _ = _pull(run)
    return job['jobTemplate']['spec']['template']['spec']


def _settings(run: Run, tmp_path: Path) -> Any:
    """The pull's settings, read as the program reads them."""
    from kluster.components.monitoring import oci_metrics, oci_pull

    _, data = _pull(run)
    path = tmp_path / oci_metrics.SETTINGS_FILE
    path.write_text(data[oci_metrics.SETTINGS_FILE])
    return oci_pull.Job.read(path, credentials=tmp_path)


def test_the_pull_runs_hourly_one_run_at_a_time_apart_from_the_backups(applied: Run) -> None:
    """No run shares a minute with a store's backup; how long a run may take is its row's (the family's cases)."""
    job, _ = _pull(applied)
    minute, *every = job['schedule'].split()
    backups = {it['spec']['schedule'].split()[0] for it in _backup_jobs(applied).values()}

    assert every == ['*'] * 4
    assert minute not in backups
    assert job['concurrencyPolicy'] == 'Forbid'


def test_the_pull_runs_its_pin_on_the_program_and_settings_its_config_map_carries(applied: Run) -> None:
    """The image is the runtime alone; the program and its settings arrive as files of the mounted ConfigMap."""
    from kluster.components.monitoring import oci_metrics, oci_pull

    pod = _pull_pod(applied)
    volume, config_map = _mounted_config_map(applied, pod)
    data = config_map['data']
    (container,) = pod['containers']
    (mount,) = [it for it in container['volumeMounts'] if it['name'] == volume]
    files = [arg for arg in container['command'] if arg.startswith(f'{mount["mountPath"]}/')]

    assert container['image'] == VERSIONS_CONFIG['versions:image-oci-sdk']
    assert [Path(it).name for it in files] == [oci_metrics.PROGRAM_FILE, oci_metrics.SETTINGS_FILE]
    assert data[oci_metrics.PROGRAM_FILE] == Path(oci_pull.__file__).read_text()


def test_the_key_is_declared_where_the_pull_reads_it_as_the_files_the_program_opens(applied: Run) -> None:
    """The SealedSecret opens into the Secret the pod mounts, at the directory the program is told, a file per key."""
    from kluster.components.monitoring import oci_pull

    (secret,) = _named(applied, SEALED_SECRET, OCI_KEY.name)
    pod = _pull_pod(applied)
    (container,) = pod['containers']
    (key_volume,) = [it for it in pod['volumes'] if it.get('secret', {}).get('secretName') == OCI_KEY.name]
    (mount,) = [it for it in container['volumeMounts'] if it['name'] == key_volume['name']]

    assert secret['metadata']['namespace'] == conventions.MONITORING_NAMESPACE
    assert secret['spec']['encryptedData'] == SEALED[OCI_KEY.name]
    assert set(secret['spec']['encryptedData']) == set(oci_pull.CREDENTIAL_KEYS)
    assert container['command'][-1] == mount['mountPath']
    assert not [arg for arg in container['command'] if 'AgB-sealed' in arg]


def _census() -> set[tuple[str, str, str | None]]:
    """Every resource the census declares: each cloud node's boot volume and VNIC, and each node volume on its node."""
    return {
        *((conventions.OCI_BLOCKSTORE_METRICS, node, conventions.BOOT_VOLUME) for node in conventions.CLOUD_NODES),
        *(
            (conventions.OCI_BLOCKSTORE_METRICS, entry.attached_node, name)
            for name, entry in conventions.NODE_VOLUMES.items()
        ),
        *((conventions.OCI_VCN_METRICS, node, None) for node in conventions.CLOUD_NODES),
    }


def _published(target: Any) -> str:
    """The OCID `physical` published for a target as the program reads it: a volume's, or a node's VNIC's."""
    outputs = conventions.PHYSICAL_OUTPUTS
    if target.volume is None:
        return cast('dict[str, str]', PUBLISHED[outputs.vnic_ids])[target.node]
    return cast('dict[str, dict[str, str]]', PUBLISHED[outputs.volume_ids])[target.node][target.volume]


def test_the_pulls_targets_are_every_declared_resource_by_the_ocid_physical_published(
    applied: Run, tmp_path: Path
) -> None:
    """OCI names a volume and a VNIC by its OCID alone, so the settings carry the node, and a volume's name too."""
    targets = _settings(applied, tmp_path).targets

    assert {(it.namespace, it.node, it.volume) for it in targets.values()} == _census()
    assert all(_published(it) == ocid for ocid, it in targets.items())


def test_the_pull_reads_the_history_store_and_writes_through_vmagent_in_physicals_compartment(
    applied: Run, tmp_path: Path
) -> None:
    """The newest samples are the history's; the samples reach both stores the way a scraped series does.

    vmagent's address is the operator's Service for the stack's VMAgent, which
    the chart names as it names the recent store (`vmagent-<object>` on 8429,
    `vmagent_types.go` L567-572 and L615-619 at operator v0.74.0).
    """
    settings = _settings(applied, tmp_path)
    stack_object = f'{conventions.MONITORING_NAMESPACE}-victoria-metrics-k8s-stack'

    assert f'{settings.history}/api/v1/write' == _history_write(applied)['url']
    assert settings.importer == f'http://vmagent-{stack_object}.{conventions.MONITORING_NAMESPACE}.svc:8429'
    assert settings.compartment == conventions.OCI_TENANCY.compartments[conventions.PHYSICAL].ocid


def test_every_series_the_pull_writes_is_kept_by_the_history_store(applied: Run) -> None:
    """The pull names its series after the namespace its requests name, and the history's class keeps that prefix."""
    from kluster.components.monitoring import oci_pull

    relabeling = _history_write(applied)['inlineUrlRelabelConfig']

    for namespace, metrics in oci_pull.METRICS.items():
        volume = conventions.BOOT_VOLUME if namespace == conventions.OCI_BLOCKSTORE_METRICS else None
        target = oci_pull.Target(namespace, 'cp1', volume)
        for metric in metrics:
            series = {'__name__': f'{namespace}_{metric}', **target.labels()}
            assert _relabel(series, relabeling) is not None, series


def _all_volumes() -> dict[str, dict[str, str]]:
    """A volume map holding every volume the census declares."""
    return {
        node: {
            conventions.BOOT_VOLUME: f'ocid1.bootvolume.oc1.phx.{node}',
            **{
                name: f'ocid1.volume.oc1.phx.{name}'
                for name, entry in conventions.NODE_VOLUMES.items()
                if entry.attached_node == node
            },
        }
        for node in conventions.CLOUD_NODES
    }


def _all_vnics() -> dict[str, str]:
    """A VNIC map holding every cloud node's."""
    return {node: f'ocid1.vnic.oc1.phx.{node}' for node in conventions.CLOUD_NODES}


def _targets(volumes: dict[str, dict[str, str]], vnics: dict[str, str]) -> Any:
    from kluster.components.monitoring import oci_metrics

    return oci_metrics.targets(
        volumes,
        vnics,
        nodes=conventions.CLOUD_NODES,
        boot_volume=conventions.BOOT_VOLUME,
        node_volumes=conventions.NODE_VOLUMES,
    )


def test_a_declared_volume_physical_published_no_ocid_for_is_refused_by_name() -> None:
    """A targeted `physical` apply that left a volume uncreated would otherwise leave it pulled by nothing, silently."""
    (name, entry), *_ = conventions.NODE_VOLUMES.items()
    published = {
        node: {conventions.BOOT_VOLUME: f'ocid1.bootvolume.oc1.phx.{node}'} for node in conventions.CLOUD_NODES
    }

    with pytest.raises(ValueError) as refused:
        _ = _targets(published, _all_vnics())

    assert repr(name) in str(refused.value)
    assert entry.attached_node in str(refused.value)
    assert repr(conventions.PHYSICAL_OUTPUTS.volume_ids) in str(refused.value)


def test_a_cloud_node_physical_published_no_vnic_for_is_refused_by_name() -> None:
    """A node whose VNIC the map lacks would otherwise have its network's series pulled by nothing, silently."""
    unpublished, *_ = conventions.CLOUD_NODES
    vnics = {node: ocid for node, ocid in _all_vnics().items() if node != unpublished}

    with pytest.raises(ValueError) as refused:
        _ = _targets(_all_volumes(), vnics)

    assert unpublished in str(refused.value)
    assert repr(conventions.PHYSICAL_OUTPUTS.vnic_ids) in str(refused.value)


def test_a_resource_physical_published_that_the_census_does_not_declare_is_not_pulled() -> None:
    """Only what the census declares is a target; the maps' other entries are ignored."""
    volumes = _all_volumes()
    for node in volumes:
        volumes[node]['undeclared'] = f'ocid1.volume.oc1.phx.undeclared-{node}'
    vnics = _all_vnics() | {'not-a-cloud-node': 'ocid1.vnic.oc1.phx.undeclared'}

    targets = _targets(volumes, vnics)

    assert {(it.namespace, it.node, it.volume) for it in targets.values()} == _census()


# -- The state backend's checks -------------------------------------------------------

FRESHNESS_KEY = conventions.sealed.B2_FRESHNESS_DUMPS


def _check_pod(run: Run, row: schedule.ScheduledJob) -> dict[str, Any]:
    """The pod spec of the check `row` is the row of."""
    (job,) = _named(run, CRONJOB, row.cronjob)
    return job['spec']['jobTemplate']['spec']['template']['spec']


#: Each check, by its row, and the pin of the image it runs.
CHECKS = {
    schedule.STATE_BACKEND_DUMPS: 'versions:image-state-backend-dumps',
    schedule.STATE_BACKEND_CERTIFICATE: 'versions:image-oci-sdk',
    schedule.STATE_BACKEND_CHECKPOINT: 'versions:image-oci-sdk',
}


@pytest.mark.parametrize('row', CHECKS, ids=lambda row: row.cronjob)
def test_each_check_runs_its_pin_on_the_code_its_config_map_carries(
    applied: Run, tmp_path: Path, row: schedule.ScheduledJob
) -> None:
    """The image is the runtime alone; the code and the settings arrive as files of the mounted ConfigMap."""
    from kluster.components.monitoring import state_backend, state_backend_check, state_backend_checkpoint

    readers = {
        state_backend.SETTINGS_FILE: state_backend_check.Settings.read,
        state_backend.CHECKPOINT_SETTINGS_FILE: state_backend_checkpoint.Settings.read,
    }
    pod = _check_pod(applied, row)
    volume, configmap = _mounted_config_map(applied, pod)
    (container,) = pod['containers']
    (mount,) = [it for it in container['volumeMounts'] if it['name'] == volume]
    files = [Path(arg).name for arg in container['command'] if arg.startswith(f'{mount["mountPath"]}/')]
    source = Path(state_backend.__file__).parent

    assert container['image'] == VERSIONS_CONFIG[CHECKS[row]]
    assert files
    for name in files:
        if name in readers:
            path = tmp_path / name
            path.write_text(configmap['data'][name])
            assert readers[name](path).address == backend_settings.ADDRESS
        else:
            assert configmap['data'][name] == (source / name).read_text(), name


def test_the_dump_check_reads_the_key_its_row_seals_by_secret_key_ref(applied: Run) -> None:
    """The SealedSecret opens into the Secret whose keys the container's environment takes, in the row's namespace."""
    (secret,) = _named(applied, SEALED_SECRET, FRESHNESS_KEY.name)
    pod = _check_pod(applied, schedule.STATE_BACKEND_DUMPS)
    (container,) = pod['containers']
    references = [
        it['valueFrom']['secretKeyRef'] for it in container['env'] if 'secretKeyRef' in it.get('valueFrom', {})
    ]

    assert secret['metadata']['namespace'] == schedule.STATE_BACKEND_DUMPS.namespace
    assert secret['spec']['encryptedData'] == SEALED[FRESHNESS_KEY.name]
    assert {it['name'] for it in references} == {secret['spec']['template']['metadata']['name']}
    assert sorted(it['key'] for it in references) == sorted(secret['spec']['encryptedData'])


ADDRESS_READER_KEY = conventions.sealed.OCI_ADDRESS_READER


def test_the_checkpoint_reading_mounts_the_key_its_row_seals_as_the_files_the_program_opens(applied: Run) -> None:
    """The SealedSecret opens into the Secret the pod mounts, at the directory the program is told, a file per key the group reads."""
    from kluster.components.monitoring import state_backend_checkpoint

    (secret,) = _named(applied, SEALED_SECRET, ADDRESS_READER_KEY.name)
    pod = _check_pod(applied, schedule.STATE_BACKEND_CHECKPOINT)
    (container,) = pod['containers']
    (key_volume,) = [it for it in pod['volumes'] if it.get('secret', {}).get('secretName') == ADDRESS_READER_KEY.name]
    (mount,) = [it for it in container['volumeMounts'] if it['name'] == key_volume['name']]

    assert secret['metadata']['namespace'] == schedule.STATE_BACKEND_CHECKPOINT.namespace
    assert secret['spec']['encryptedData'] == SEALED[ADDRESS_READER_KEY.name]
    assert set(secret['spec']['encryptedData']) == set(state_backend_checkpoint.CREDENTIAL_KEYS)
    assert container['command'][-1] == mount['mountPath']
    assert pod['securityContext']['fsGroup'] == pod['securityContext']['runAsGroup']
    assert not [arg for arg in container['command'] if 'AgB-sealed' in arg]


def test_the_certificate_check_mounts_no_secret(applied: Run) -> None:
    """The handshake takes no credential, so the pod that makes it is handed none."""
    pod = _check_pod(applied, schedule.STATE_BACKEND_CERTIFICATE)

    assert [it for it in pod['volumes'] if 'secret' in it or 'projected' in it] == []
    assert pod['automountServiceAccountToken'] is False
