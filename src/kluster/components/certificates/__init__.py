"""cert-manager: its controller, the one issuer for names in a zone, and the Gateways' certificates.

-   **It is installed behind the sealing controller**, since the credential
    its ACME solver answers DNS-01 challenges with is a sealed value
    (declarative/cluster-infra.md §1, item 4).
-   **One `ClusterIssuer`, Let's Encrypt over DNS-01, and one certificate per
    served zone, for the apex and the wildcard together**: what each is, and
    how a renewal reaches the Gateways' listeners, is cluster-infra.md §2,
    "Listeners and certificates", and the zones are dns.md §4's.
-   **The issuer and the certificates are declared behind the chart**, whose
    readiness covers the admission webhook they pass (cluster-infra.md §1.2).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pulumi
import pulumi_crds as crds
import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.lib.k8s import Ciphertext, helm_chart, namespace, sealed_value
from kluster.lib.versions import ChartPin
from putils import Component

__all__ = ('ACME_DIRECTORY', 'ISSUER', 'CertManager', 'chart_values')

#: The one issuer of every cert-manager certificate the program declares for a
#: name in a zone: each served zone's, and each raw port's that serves its own
#: TLS (dns.md §4, item 2). A certificate a chart declares for TLS that only
#: the cluster speaks is from that chart's own issuer.
ISSUER = 'letsencrypt'

#: Let's Encrypt's production directory. The cluster obtains its certificates
#: for names in a zone from no other authority, and every CAA record set the
#: `dns` stack declares at a zone's apex names it. The set at the home site's
#: front names none, so no certificate is issued for a name published there
#: by itself (dns.md §1.1).
ACME_DIRECTORY = 'https://acme-v02.api.letsencrypt.org/directory'


def chart_values() -> dict[str, object]:
    """The chart's values: its definitions installed, and its start-up check, a hook, off (cluster-infra.md §1.2)."""
    return {
        'crds': {'enabled': True},
        'startupapicheck': {'enabled': False},
    }


class CertManager(Component, pulumi_type='kluster:certificates:CertManager'):
    """The cert-manager controller, its webhook and its definitions, its issuer, and one certificate per served zone.

    `after` is what the controller is installed behind. It is stated on the
    children rather than left to the component's own `depends_on`, which
    Pulumi does not push down to a component's children.

    `dns01_token` is the ciphertext the stack's configuration holds for
    `conventions.sealed.DNS01_TOKEN` (`kluster.lib.k8s.sealed_ciphertext`).
    `certificates` names, per served zone, the Secret the Gateways' listeners
    read that zone's certificate from, in `certificates_namespace`.
    """

    def __init__(
        self,
        name: str,
        *,
        chart: ChartPin,
        after: Sequence[pulumi.Resource],
        dns01_token: Ciphertext,
        certificates: Mapping[str, str],
        certificates_namespace: pulumi.Input[str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)
        behind = self.child_opts(depends_on=list(after))

        self.namespace = namespace(f'{name}-namespace', name=conventions.CERT_MANAGER_NAMESPACE, opts=behind)
        self.chart = helm_chart(
            name,
            pin=chart,
            namespace=self.namespace.metadata.name,
            values=chart_values(),
            opts=behind,
        )

        token = conventions.sealed.DNS01_TOKEN
        (token_key,) = token.keys
        # Behind the sealing controller, whose chart defines the kind, and
        # the namespace the value is sealed to.
        self.dns01_token = sealed_value(
            f'{name}-dns01-token',
            token,
            ciphertext=dns01_token,
            opts=self.child_opts(depends_on=[*after, self.namespace]),
        )

        # Instances of the chart's definitions, admitted through its webhook.
        after_the_chart = self.child_opts(depends_on=[self.chart])
        self.issuer = crds.cert_manager.v1.ClusterIssuer(
            f'{name}-issuer',
            metadata=k8s.meta.v1.ObjectMetaArgs(name=ISSUER),
            spec=crds.cert_manager.v1.ClusterIssuerSpecArgs(
                acme=crds.cert_manager.v1.ClusterIssuerSpecAcmeArgs(
                    server=ACME_DIRECTORY,
                    private_key_secret_ref=crds.cert_manager.v1.ClusterIssuerSpecAcmePrivateKeySecretRefArgs(
                        name=f'{ISSUER}-account'
                    ),
                    solvers=[
                        crds.cert_manager.v1.ClusterIssuerSpecAcmeSolversArgs(
                            dns01=crds.cert_manager.v1.ClusterIssuerSpecAcmeSolversDns01Args(
                                cloudflare=crds.cert_manager.v1.ClusterIssuerSpecAcmeSolversDns01CloudflareArgs(
                                    api_token_secret_ref=crds.cert_manager.v1.ClusterIssuerSpecAcmeSolversDns01CloudflareApiTokenSecretRefArgs(
                                        name=token.name, key=token_key
                                    )
                                )
                            )
                        )
                    ],
                )
            ),
            opts=after_the_chart,
        )
        self.certificates = {
            zone: crds.cert_manager.v1.Certificate(
                f'{name}-{zone}',
                metadata=k8s.meta.v1.ObjectMetaArgs(name=zone, namespace=certificates_namespace),
                spec=crds.cert_manager.v1.CertificateSpecArgs(
                    dns_names=[zone, f'*.{zone}'],
                    secret_name=secret,
                    issuer_ref=crds.cert_manager.v1.CertificateSpecIssuerRefArgs(
                        name=ISSUER, kind='ClusterIssuer', group='cert-manager.io'
                    ),
                ),
                opts=after_the_chart,
            )
            for zone, secret in certificates.items()
        }

        self.register_outputs({})
