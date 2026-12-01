"""An AdGuard Home instance's whole configuration, through its administration API.

AdGuard Home has no Terraform or Pulumi provider, so its configuration is
declared as a dynamic resource, **one per instance**: `AdGuardConfiguration`.
Its create and its update are one converge -- classify the instance, set it up
if it is in first run, read every section, write each that differs -- so one
operation configures an instance from whatever state it is found in, and an
instance found already holding the declaration is written nothing
(`configuration`).

**A section is one top-level property, in the API's own shape and names**, and
it has one read, one normal form and one write; the section modules hold those
and the `TypedDict`s that type them:

| Module | Sections | Write shape |
|---|---|---|
| `dns_server` | `dns`, `access` | one request per endpoint, every declared field |
| `filtering` | `filtering`, `safebrowsing`, `parental`, `safe_search`, `blocked_services` | whole object per endpoint |
| `filter_lists` | `filters`, `whitelist_filters` | per-list endpoints, reconciled as one set |
| `clients` | `clients` | per-client endpoints, whole client, reconciled as a set |
| `log_settings` | `querylog`, `stats` | whole object per endpoint |
| `user_rules` | `rules`, `rewrites_enabled`, and the guarded `rewrites` | one request each, the whole list |

AdGuard has no endpoint that reads or writes the configuration whole, and no
compare-and-set, so a converge reads each section's endpoint and writes each
section that differs through its own: a diff or a failure still names the
section. The inputs are typed with these `TypedDict`s and the outputs as plain
dicts and lists of them, because the SDK holds an output resolved in the program
to the annotation on the resource class and refuses a dict where that names a
`TypedDict`.

What this package leaves alone, the rest of the API reaches: the rewrite list's
rows, which `user_rules` guards and nothing writes; TLS, DHCP, the UI's
presentation, and any account but the one the first-run setup makes, since no
endpoint lists, changes or deletes one.

**A resource is identified by the instance, not by the address it answers on.**
`instance` is the caller's own name for the resolver, and it is what the
resource id is built from; `endpoint` is where this run reaches that instance's
API, and `setup_endpoint` its setup wizard, each a declared input like any
other. Re-addressing an instance is then an update that writes nothing.

**Before anything sends an instance the login, it is classified**
(`api.classify`), once per operation, so a refused login costs one failed login
per instance per command.

**The credential is an admin login, because that is the whole of what the
appliance offers.** AdGuard Home has no scoped API tokens: the account that
signs into the web interface is the account every call authenticates as. It is
read in `configure`, out of stack configuration, inside the plugin's process --
no caller declares it, no component passes it, and nothing pickles it. `check`
stamps the resource with `session` -- the address, and a short digest of the
login -- and `provider_version`, through `kluster.providers.configured`. The
first-run setup gives an instance that login as its one account, so the login
is drawn by the operator, and a rotation is a reset of each instance.

What an instance is configured with is the caller's business, not this
package's, apart from the rewrite list, which every `AdGuardConfiguration`
holds empty and switched off.
"""

from kluster.providers.adguard.clients import Client
from kluster.providers.adguard.configuration import (
    PASSWORD_CONFIG,
    USERNAME_CONFIG,
    Address,
    AdGuardConfiguration,
    Configuration,
    Listen,
)
from kluster.providers.adguard.dns_server import AccessLists, DnsSettings
from kluster.providers.adguard.filter_lists import FilterList
from kluster.providers.adguard.filtering import BlockedServices, FilteringSwitch, SafeSearch, Switch
from kluster.providers.adguard.log_settings import QueryLogConfig, StatsConfig
from kluster.providers.adguard.user_rules import RewriteListNotEmpty

__all__ = (
    'PASSWORD_CONFIG',
    'USERNAME_CONFIG',
    'AccessLists',
    'AdGuardConfiguration',
    'Address',
    'BlockedServices',
    'Client',
    'Configuration',
    'DnsSettings',
    'FilterList',
    'FilteringSwitch',
    'Listen',
    'QueryLogConfig',
    'RewriteListNotEmpty',
    'SafeSearch',
    'StatsConfig',
    'Switch',
)
