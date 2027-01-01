"""qui: the torrents' page, beside the torrent server it is the page of (declarative/workloads.md §4).

qui lists and changes the server's torrents through the server's API, and
signs a person in through the portal: it is the client `qbittorrent` of
`conventions.sso.CLIENTS`, whose policy says who that is. The name's one path
that is not its own, the server's API, is the server's part of the same row
(`kluster.components.apps.qbittorrent`).

**What it answers with no session** is its page's files, its health, the
description of its API, and its sign-in. Everything else it refuses, its event
stream among it. Two things stand open by a key of their own beside the
session, its API and `/proxy/<key>`, which is the server's whole API: a key of
either exists once somebody signed in has made it, and goes with the pod.

**It keeps nothing.** Its state is a database in an empty directory, which an
init container makes at each start of the pod (`templates/set-up.sh`): one
local account, the server, with its API key, and the rules. So a new pod ends
every session, and with them that of a person who has left the client's group,
and forgets each change made on the page to qui itself. The pod takes no
request before that state is whole: where a step fails the init container does,
and its log's last line names the step.

**Its rules are the policy's that seedwatch reads** (`rules`), set at the pod's
start. Whoever is signed in can change them, and the server they run on, until
the next one. So a CronJob reads both back each hour and fails where they are
not what was given (`compare_rules.py`), and its alerts are declared beside it
(`rules_job`, operations.md §10.7).

**The local account is the program's alone** (`ACCOUNT`): qui takes its first
state through its API, and its API from somebody signed in. The init container
signs in with it, and the CronJob. Its password is drawn by the program. The
sign-in page shows no field for it, which `QUI__OIDC_DISABLE_BUILT_IN_LOGIN`
turns off, and `/api/auth/login` takes it all the same. qui takes five wrong
passwords at once and then five a minute, counted for everybody together, and
refuses the right one while they are spent, so whoever guesses there can hold
the account off, and the CronJob with it, and no sign-in through the portal.

**It tells a hard link by the seeding tree**, which it mounts read-only at the
path the server reports each file under, as seedwatch does: what the server
links into the library has more names than the torrents give it. So nothing it
is asked to do on disk changes a file there.

**It starts without the server and without the portal**, and tries each again.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

import pulumi
import pulumi_kubernetes as k8s
import pulumi_random as random

from kluster import conventions
from kluster.components.apps import declared_constraints, issuer_aliases, storage
from kluster.components.apps.pod import pod
from kluster.components.apps.qbittorrent import rules
from kluster.components.apps.qbittorrent.seedwatch import API_KEY_VARIABLE, DOWNLOADS, Policy
from kluster.components.apps.sign_in import SignIn, refuse_sign_in
from kluster.components.apps.startup import Store
from kluster.components.monitoring.operator_objects import operator_object
from kluster.components.monitoring.rules import RuleGroup, rule_group_spec, scheduled_job_rules
from kluster.conventions.alert import Citation
from kluster.conventions.schedule import ScheduledJob
from kluster.lib import templates
from kluster.lib.k8s import (
    UNCONSTRAINED,
    ApplicationNamespace,
    Cpu,
    Estimate,
    Memory,
    Resources,
    immutable_config_map,
    restricted_container,
    restricted_pod,
)
from kluster.lib.versions import ImagePin
from putils import Component

__all__ = ('ACCOUNT', 'LABELS', 'NAME', 'PORT', 'RULES_CRONJOB', 'USER', 'Qui', 'rules_job')

#: The application's name: its Deployment and its Service, in the server's
#: namespace.
NAME = 'qui'

#: The labels its pods carry and its Service selects.
LABELS: Mapping[str, str] = {'app.kubernetes.io/name': NAME}

#: The port it serves its page and its API on, qui's default, which its
#: environment states and its Service forwards to.
PORT = 7476

#: The user and group it runs as. The image starts as root and runs as
#: whoever the pod names.
USER = 1000

#: Its one local account, which the init container makes.
ACCOUNT = 'rules'

#: Where its state is: its configuration, which it writes itself, and its
#: database.
_STATE = '/state'

#: Where what the program renders is mounted: the init container's script and
#: the rules, and in the CronJob's pod the program that reads them back and the
#: rules. Both programs are files of this package.
_RENDERED = '/rendered'
_PACKAGE = 'kluster.components.apps.qbittorrent'
_SET_UP = 'set-up.sh'
_COMPARE = 'compare_rules.py'

#: The CronJob that reads the rules back, and when it does. A run is tried
#: again within itself (`_BACKOFF`).
RULES_CRONJOB = f'{NAME}-rules'
_SCHEDULE = '30 * * * *'
_JOB_LABELS: Mapping[str, str] = {'app.kubernetes.io/name': RULES_CRONJOB}


def rules_job(namespace: str) -> ScheduledJob:
    """The CronJob in `namespace` as its alerts read it."""
    return ScheduledJob(
        alert='QuiRules',
        does='种子清理规则核对',
        means='bt 页面（qui）上的清理规则可能被改过，或者读不到：该删的种子没人管，或不该删的会被删。',
        namespace=namespace,
        cronjob=RULES_CRONJOB,
        period=dt.timedelta(hours=1),
        deadline=dt.timedelta(minutes=10),
        starting_deadline=dt.timedelta(minutes=5),
        playbook=Citation('docs/operations.md', '10.7'),
    )


#: How often a run that fails is made again before the run of that hour counts
#: as failed: ten seconds after the first, and then after twice as long each
#: time, so for about five minutes. That is longer than qui takes to start, and
#: than its bar on signing in lasts once nobody guesses.
_BACKOFF = 5

#: The keys of its Secret: the local account's password, and what the portal
#: knows the client by.
_ACCOUNT_PASSWORD = 'account-password'
_CLIENT_SECRET = 'client-secret'

#: What qui holds fixed of its sign-in (`internal/api/handlers/oidc.go` at
#: v1.40.0): the path it is sent back to, under the address it is given, and
#: the scopes. It sends a PKCE challenge wherever the issuer says it takes
#: one, and proves itself by Basic where the issuer takes it, and in the
#: request's body where it does not.
_SIGN_IN = SignIn(
    paths=('/api/auth/oidc/callback',),
    scopes=(conventions.sso.Scope.OPENID, conventions.sso.Scope.PROFILE, conventions.sso.Scope.EMAIL),
)

#: What qui asks for and is held to, in the init container as in the other,
#: which run the same server over the same torrents. It holds what it has read
#: of each torrent in memory, and the files of each while the rules look for
#: hard links. So the memory request is its own memory at rest with its
#: binary's pages, and the limit leaves room for several times the torrents
#: that were read: under 128 MiB the kernel killed the init container, whose
#: qui reads the server's torrents as soon as it has the server. The CPU
#: request is the least that cluster/nodes.md §4.4 gives a container.
_RESOURCES = Resources(
    Memory(request=136, limit=512),
    Cpu(request=10, limit=1000),
    Estimate(
        'no reading on this cluster covers it. In the pinned image, on a workstation under one core of its i9, beside '
        'the pinned torrent server with 500 torrents made for it, of 20 files each: its own memory 24 MiB before it '
        'had read them, and 77 MiB at rest after, with its cgroup at 191 MiB at the highest, in the first run of the '
        'rules; its binary, whose pages that cgroup was not charged for, 55 MiB; each rule run in under 0.3 s, three '
        'pages open among them, and 0.0005 cores at rest. The init container took 2 s, 0.8 CPU-seconds and 139 MiB. '
        'The files were on a local disk, where the pod reads them over NFS'
    ),
)

#: What the CronJob's run asks for and is held to: one interpreter that reads
#: a few answers, and ends within two seconds.
_JOB_RESOURCES = Resources(
    Memory(request=24, limit=64),
    Cpu(request=10, limit=200),
    Estimate(
        'a run spans fewer than the two 30-second scrapes a rate needs (cluster/nodes.md §4.4). In the pinned image, '
        'on a workstation, it held 20 MiB at its highest'
    ),
)


def _value(name: str, value: pulumi.Input[str]) -> k8s.core.v1.EnvVarArgs:
    return k8s.core.v1.EnvVarArgs(name=name, value=value)


class Qui(Component, pulumi_type='kluster:apps:Qui'):
    """qui's Deployment and Service, its local account, its rules and the CronJob that holds it to them, and its mount of the seeding tree, in the torrent server's namespace.

    `namespace` is the namespace the server's component declared, and
    `namespace_name` its name as declared; `server` the server, whose Service
    it calls the API at by name, and `api_key` the Secret's key that holds the
    server's API key; `server_tree` where the server keeps the export, so that
    the seeding tree is mounted at the path the server reports its files
    under. `client` is its row of `conventions.sso.CLIENTS`, `client_secret`
    what the portal's component drew for it, and `issuer` the portal's;
    `image` its pin. Its rules are `policy`'s, and only say what they would do
    under `dry_run`; `python_image` is the image whose interpreter the CronJob
    runs under. The component that declares this one exposes its Service.
    """

    account: random.RandomPassword
    secret: k8s.core.v1.Secret
    downloads: storage.NasClaim
    set_up: k8s.core.v1.ConfigMap
    deployment: k8s.apps.v1.Deployment
    service: k8s.core.v1.Service
    comparison: k8s.core.v1.ConfigMap
    job: k8s.batch.v1.CronJob
    job_rules: k8s.apiextensions.CustomResource

    def __init__(
        self,
        name: str,
        *,
        namespace: ApplicationNamespace,
        namespace_name: str,
        server: Store,
        api_key: k8s.core.v1.SecretKeySelectorArgs,
        server_tree: str,
        client: conventions.sso.Client,
        client_secret: pulumi.Input[str],
        issuer: conventions.sso.Issuer,
        policy: Policy,
        dry_run: bool,
        image: ImagePin,
        python_image: ImagePin,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        # Refused before anything is registered.
        refuse_sign_in(client, _SIGN_IN)
        super().__init__(name, opts=opts)

        self.constraints = declared_constraints(None, namespace)
        self.tree = f'{server_tree}/{DOWNLOADS}'
        # Read off the namespace, so each object in it waits for it; the claim
        # takes the plain name, and waits for it through opts.
        in_namespace_name = namespace.namespace.metadata.name

        self.account = random.RandomPassword(
            f'{name}-account',
            length=48,
            # The script writes it into a JSON string and a line as it is.
            special=False,
            opts=self.child_opts(),
        )
        self.secret = k8s.core.v1.Secret(
            f'{name}-secrets',
            metadata=k8s.meta.v1.ObjectMetaArgs(namespace=in_namespace_name),
            immutable=True,
            string_data={_ACCOUNT_PASSWORD: self.account.result, _CLIENT_SECRET: client_secret},
            opts=self.child_opts(),
        )
        self.downloads = storage.nas_claim(
            f'{name}-downloads',
            f'{NAME}-downloads',
            DOWNLOADS,
            namespace=namespace_name,
            read_only=True,
            opts=self.child_opts(depends_on=[namespace.namespace]),
        )
        rendered = rules.rule_files(policy, dry_run=dry_run)
        self.set_up = immutable_config_map(
            f'{name}-set-up',
            namespace=in_namespace_name,
            data={_SET_UP: templates.load(_PACKAGE, f'templates/{_SET_UP}'), **rendered},
            opts=self.child_opts(),
        )
        self.deployment = k8s.apps.v1.Deployment(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=NAME,
                namespace=in_namespace_name,
                # Reloader rolls the pod when the server's API key changes: it
                # is written into the state at the pod's start alone.
                annotations={'reloader.stakater.com/auto': 'true'},
            ),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                replicas=1,
                strategy=k8s.apps.v1.DeploymentStrategyArgs(type='Recreate'),
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=dict(LABELS)),
                template=self._pod(image, server, api_key, client, issuer),
            ),
            opts=self.child_opts(),
        )
        self.service = k8s.core.v1.Service(
            name,
            metadata=k8s.meta.v1.ObjectMetaArgs(name=NAME, namespace=in_namespace_name),
            spec=k8s.core.v1.ServiceSpecArgs(
                selector=dict(LABELS),
                ports=[k8s.core.v1.ServicePortArgs(name='http', port=PORT, target_port='http', protocol='TCP')],
            ),
            opts=self.child_opts(),
        )

        self.comparison = immutable_config_map(
            f'{name}-comparison',
            namespace=in_namespace_name,
            data={_COMPARE: templates.load(_PACKAGE, _COMPARE), **rendered},
            opts=self.child_opts(),
        )
        job = rules_job(namespace_name)
        starting = job.starting_deadline
        self.job = k8s.batch.v1.CronJob(
            f'{name}-rules',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=in_namespace_name),
            spec=k8s.batch.v1.CronJobSpecArgs(
                schedule=_SCHEDULE,
                concurrency_policy='Forbid',
                starting_deadline_seconds=int(starting.total_seconds()) if starting is not None else None,
                successful_jobs_history_limit=1,
                failed_jobs_history_limit=3,
                job_template=self._comparing(python_image, server, job.deadline),
            ),
            # A run reads the qui that was given these rules, which the
            # Deployment's rollout puts there.
            opts=self.child_opts(depends_on=[self.deployment]),
        )
        self.job_rules = operator_object(
            f'{name}-rules',
            kind='VMRule',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=job.cronjob, namespace=in_namespace_name),
            spec={'groups': [rule_group_spec(RuleGroup(job.cronjob, scheduled_job_rules(job)))]},
            opts=self.child_opts(),
        )

        self.register_outputs({})

    def _from_secret(self, variable: str, key: str) -> k8s.core.v1.EnvVarArgs:
        return k8s.core.v1.EnvVarArgs(
            name=variable,
            value_from=k8s.core.v1.EnvVarSourceArgs(
                secret_key_ref=k8s.core.v1.SecretKeySelectorArgs(name=self.secret.metadata.name, key=key)
            ),
        )

    def _given(self, server: Store) -> list[k8s.core.v1.EnvVarArgs]:
        """What the init container gives qui and the CronJob reads back: the account, the server and where the rules are."""
        return [
            _value('ACCOUNT', ACCOUNT),
            self._from_secret('ACCOUNT_PASSWORD', _ACCOUNT_PASSWORD),
            _value('SERVER_NAME', server.host),
            _value('SERVER_URL', pulumi.Output.format('http://{0}:{1}', server.host, server.port)),
            _value('RULES', _RENDERED),
        ]

    def _comparing(self, image: ImagePin, server: Store, deadline: dt.timedelta) -> k8s.batch.v1.JobTemplateSpecArgs:
        """The CronJob's run: `compare_rules.py` against qui's Service, on any node."""
        container = k8s.core.v1.ContainerArgs(
            name='compare',
            image=str(image),
            command=['python3', f'{_RENDERED}/{_COMPARE}'],
            env=[
                _value('QUI_URL', pulumi.Output.format('http://{0}:{1}', self.service.metadata.name, PORT)),
                *self._given(server),
            ],
            resources=_JOB_RESOURCES.requirements(),
            security_context=restricted_container(),
            volume_mounts=[k8s.core.v1.VolumeMountArgs(name='rendered', mount_path=_RENDERED, read_only=True)],
        )
        return k8s.batch.v1.JobTemplateSpecArgs(
            spec=k8s.batch.v1.JobSpecArgs(
                active_deadline_seconds=int(deadline.total_seconds()),
                backoff_limit=_BACKOFF,
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=dict(_JOB_LABELS)),
                    spec=k8s.core.v1.PodSpecArgs(
                        restart_policy='Never',
                        automount_service_account_token=False,
                        enable_service_links=False,
                        **UNCONSTRAINED.pod_fields(),
                        security_context=restricted_pod(USER),
                        containers=[container],
                        volumes=[
                            k8s.core.v1.VolumeArgs(
                                name='rendered',
                                config_map=k8s.core.v1.ConfigMapVolumeSourceArgs(name=self.comparison.metadata.name),
                            )
                        ],
                    ),
                ),
            )
        )

    def _pod(
        self,
        image: ImagePin,
        server: Store,
        api_key: k8s.core.v1.SecretKeySelectorArgs,
        client: conventions.sso.Client,
        issuer: conventions.sso.Issuer,
    ) -> k8s.core.v1.PodTemplateSpecArgs:
        state = k8s.core.v1.VolumeMountArgs(name='state', mount_path=_STATE)
        common = [
            _value('QUI__PORT', str(PORT)),
            # The pin is what moves it.
            _value('QUI__CHECK_FOR_UPDATES', 'false'),
        ]
        set_up = k8s.core.v1.ContainerArgs(
            name='set-up',
            image=str(image),
            command=['sh', f'{_RENDERED}/{_SET_UP}'],
            env=[
                *common,
                _value('QUI__HOST', '127.0.0.1'),
                _value('QUI__LOG_LEVEL', 'WARN'),
                _value('STATE', _STATE),
                *self._given(server),
                k8s.core.v1.EnvVarArgs(
                    name=API_KEY_VARIABLE, value_from=k8s.core.v1.EnvVarSourceArgs(secret_key_ref=api_key)
                ),
            ],
            resources=_RESOURCES.requirements(),
            security_context=restricted_container(),
            volume_mounts=[
                state,
                k8s.core.v1.VolumeMountArgs(name='rendered', mount_path=_RENDERED, read_only=True),
            ],
        )
        serving = k8s.core.v1.ContainerArgs(
            name=NAME,
            image=str(image),
            command=['qui', 'serve', '--config-dir', _STATE],
            env=[
                *common,
                _value('QUI__HOST', '0.0.0.0'),
                # qui's default level is `DEBUG`.
                _value('QUI__LOG_LEVEL', 'INFO'),
                _value('QUI__OIDC_ENABLED', 'true'),
                _value('QUI__OIDC_ISSUER', issuer.url),
                _value('QUI__OIDC_CLIENT_ID', client.name),
                self._from_secret('QUI__OIDC_CLIENT_SECRET', _CLIENT_SECRET),
                _value('QUI__OIDC_REDIRECT_URL', f'{client.served}{_SIGN_IN.paths[0]}'),
                _value('QUI__OIDC_DISABLE_BUILT_IN_LOGIN', 'true'),
            ],
            ports=[k8s.core.v1.ContainerPortArgs(name='http', container_port=PORT, protocol='TCP')],
            readiness_probe=k8s.core.v1.ProbeArgs(
                http_get=k8s.core.v1.HTTPGetActionArgs(path='/healthz/readiness', port='http'), period_seconds=10
            ),
            liveness_probe=k8s.core.v1.ProbeArgs(
                http_get=k8s.core.v1.HTTPGetActionArgs(path='/healthz/liveness', port='http'),
                period_seconds=60,
                timeout_seconds=10,
            ),
            resources=_RESOURCES.requirements(),
            security_context=restricted_container(),
            volume_mounts=[
                state,
                k8s.core.v1.VolumeMountArgs(name='tmp', mount_path='/tmp'),
                k8s.core.v1.VolumeMountArgs(name='downloads', mount_path=self.tree),
            ],
        )
        return pod(
            self.constraints,
            labels=LABELS,
            user=USER,
            enable_service_links=False,
            host_aliases=issuer_aliases(issuer),
            init_containers=[set_up],
            containers=[serving],
            volumes={
                'state': k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='512Mi'),
                # A torrent's file sent to the page is staged here where it is
                # large.
                'tmp': k8s.core.v1.EmptyDirVolumeSourceArgs(size_limit='64Mi'),
                'rendered': self.set_up,
                'downloads': self.downloads,
            },
        )
