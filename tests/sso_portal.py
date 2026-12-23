"""The portal a run of every application declares, and what a client of it is handed beside it.

`test_apps_placement.py` declares every application component in one run,
each from `declared()` in its application's helper module, and holds a pod
that serves a client of the portal to the issuer's addresses. That relation
reads the run only when the portal and its clients agree: the portal's
`declared()` declares it at `PORTAL`, and each client's hands its
component `ISSUER`, the issuer the program derives from that row, and the
census's client of its name, `client`, whose host its route serves. A client
whose server starts after the portal is handed `portal()` in the issuer's
place.
"""

import pulumi_kubernetes as k8s

from kluster import conventions
from kluster.components.apps.startup import SignInPortal
from kluster.conventions.routes import PROXIED, REWRITE, Exposure, Route
from kluster.conventions.sso import Client, Issuer

#: The portal's row as its cut leaves it, on `internet` and at home: cut, so
#: the issuer it derives has the `lan` VIP's addresses.
PORTAL = Exposure(routes=(Route('auth', internet=PROXIED, lan=REWRITE),))

#: The issuer the program derives from `PORTAL` for each client.
ISSUER = conventions.sso.issuer(PORTAL)


def client(name: str) -> Client:
    """The census's client of the application of that name, which the program hands it."""
    return conventions.sso.client_of(name)


def portal(issuer: Issuer = ISSUER) -> SignInPortal:
    """The portal at `issuer`, as the program hands it to a client whose server starts after it.

    A Deployment under the logical name `portal` stands in for the portal's
    workload, so a client is declared with no portal beside it. It is in a
    namespace no component declares, so the run that declares every
    application reads its pod as no component's.
    """
    labels = {'app.kubernetes.io/name': 'portal-stand-in'}
    return SignInPortal(
        issuer=issuer,
        workload=k8s.apps.v1.Deployment(
            'portal',
            metadata=k8s.meta.v1.ObjectMetaArgs(name='portal-stand-in', namespace='portal-stand-in'),
            spec=k8s.apps.v1.DeploymentSpecArgs(
                selector=k8s.meta.v1.LabelSelectorArgs(match_labels=labels),
                template=k8s.core.v1.PodTemplateSpecArgs(
                    metadata=k8s.meta.v1.ObjectMetaArgs(labels=labels),
                    spec=k8s.core.v1.PodSpecArgs(containers=[]),
                ),
            ),
        ),
    )
