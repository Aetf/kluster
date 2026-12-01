"""The component that declares one resolver's whole configuration on that instance.

The configuration is the provider's `Configuration`, in the administration
API's own shapes (`kluster.providers.adguard`); the program builds one
(`resolver_settings.configuration`) and hands the same one to the component of
each instance, since the two do not differ in any setting.

`ResolverConfiguration` declares it on one instance, as the one
`AdGuardConfiguration` resource that sets the instance up from first run where
it has to and converges it on the rest. One component per instance rather than
one over the pair: as two sibling components, the resource tree says which
instance each resource configures.

**No two resolvers restart their DNS listeners at once**, the site's rule
for the set of them (`components.gateway.container`), since the LAN keeps
resolving through whichever one is up. A write of the DNS server's settings
restarts the instance's listener, and any converge may make one, since it
repairs whatever differs. So each instance's resource is actuated behind
`after`, the resource of the instance before it, which the program hands in
following the order of `conventions.gateway.RESOLVERS`. The order holds on
every update, not only on the first create; its cost is that a resolver whose
configuration failed holds the next resolver's configuration until the next
run. Dual-writing is also why no synchronizer runs between the instances: one
would overwrite whichever instance the stack wrote second.

The instance is taken as its census entry rather than as a URL, which leaves
`conventions.gateway.resolver_api_url` and `resolver_setup_url` the only
spellings of where it answers. The configuration and the addresses its first
run binds are taken as parameters for the opposite reason: deriving them in
here would be a component reaching for the data they are derived from. The
instances' login is not a parameter either: it is the provider's own, read in
`configure` out of the stack's configuration, so nothing on this side of the
boundary holds it.
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi

from kluster import conventions
from kluster.providers.adguard import AdGuardConfiguration, Configuration, Listen
from putils import Component

__all__ = ('ResolverConfiguration',)


class ResolverConfiguration(Component, pulumi_type='kluster:dns:ResolverConfiguration'):
    """One instance's whole configuration, written to it directly."""

    def __init__(
        self,
        name: str,
        *,
        resolver: conventions.gateway.BridgedService,
        listen: Listen,
        configuration: Configuration,
        after: Sequence[pulumi.Resource] = (),
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__(name, opts=opts)

        # The instance is named by its census entry and addressed separately:
        # the name is what identifies a resource, and the addresses are where
        # this run happens to reach the instance. Moving the instance is then
        # an update that writes nothing rather than a replacement.
        #: The resource the next instance's is actuated behind.
        self.configuration: AdGuardConfiguration = AdGuardConfiguration(
            f'{name}-configuration',
            instance=resolver.name,
            endpoint=conventions.gateway.resolver_api_url(resolver),
            setup_endpoint=conventions.gateway.resolver_setup_url(resolver),
            listen=listen,
            configuration=configuration,
            opts=self.child_opts(depends_on=[*after]),
        )

        self.register_outputs({})
