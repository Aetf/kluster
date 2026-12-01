"""What a declaration puts in `__provider` for a provider that holds its login only in its process."""

from __future__ import annotations

import base64
import pickle
from ipaddress import IPv4Address

import pytest
import pytest_asyncio
from mock_monitor import Recorder, declaring, run_with
from pulumi.dynamic import ResourceProvider

from kluster.components.dns import resolver_settings
from kluster.providers.adguard import AdGuardConfiguration
from kluster.providers.adguard.configuration import AdGuardConfigurationProvider

INSTANCE = 'adguard-test'

#: The `__provider` each retired AdGuard resource holds in state, as its class
#: pickled it: the class's module and name, and an empty bag. The engine
#: unpickles each to delete the resource, so each has to name a class that
#: still imports.
RETIRED = {
    'kluster.providers.adguard.setup.AdGuardSetupProvider': (
        'gASVQgAAAAAAAACMH2tsdXN0ZXIucHJvdmlkZXJzLmFkZ3VhcmQuc2V0dXCUjBRBZEd1YXJkU2V0dXBQcm92aWRlcpSTlCmBlH2UYi4='
    ),
    'kluster.providers.adguard.user_rules.AdGuardUserRulesProvider': (
        'gASVSwAAAAAAAACMJGtsdXN0ZXIucHJvdmlkZXJzLmFkZ3VhcmQudXNlcl9ydWxlc5SMGEFkR3VhcmRVc2VyUnVsZXNQcm92aWRlcpSTlCmBlH2UYi4='
    ),
    'kluster.providers.adguard.dns_server.AdGuardDnsServerProvider': (
        'gASVSwAAAAAAAACMJGtsdXN0ZXIucHJvdmlkZXJzLmFkZ3VhcmQuZG5zX3NlcnZlcpSMGEFkR3VhcmREbnNTZXJ2ZXJQcm92aWRlcpSTlCmBlH2UYi4='
    ),
    'kluster.providers.adguard.filtering.AdGuardFilteringProvider': (
        'gASVSgAAAAAAAACMI2tsdXN0ZXIucHJvdmlkZXJzLmFkZ3VhcmQuZmlsdGVyaW5nlIwYQWRHdWFyZEZpbHRlcmluZ1Byb3ZpZGVylJOUKYGUfZRiLg=='
    ),
    'kluster.providers.adguard.filter_lists.AdGuardFilterListsProvider': (
        'gASVTwAAAAAAAACMJmtsdXN0ZXIucHJvdmlkZXJzLmFkZ3VhcmQuZmlsdGVyX2xpc3RzlIwaQWRHdWFyZEZpbHRlckxpc3RzUHJvdmlkZXKUk5QpgZR9lGIu'
    ),
    'kluster.providers.adguard.clients.AdGuardClientsProvider': (
        'gASVRgAAAAAAAACMIWtsdXN0ZXIucHJvdmlkZXJzLmFkZ3VhcmQuY2xpZW50c5SMFkFkR3VhcmRDbGllbnRzUHJvdmlkZXKUk5QpgZR9lGIu'
    ),
    'kluster.providers.adguard.log_settings.AdGuardLogSettingsProvider': (
        'gASVTwAAAAAAAACMJmtsdXN0ZXIucHJvdmlkZXJzLmFkZ3VhcmQubG9nX3NldHRpbmdzlIwaQWRHdWFyZExvZ1NldHRpbmdzUHJvdmlkZXKUk5QpgZR9lGIu'
    ),
}


@pytest_asyncio.fixture(autouse=True)
async def monitor() -> Recorder:
    return await run_with(Recorder(), stack='dns')


@pytest.mark.asyncio
async def test_an_adguard_configuration_carries_a_provider_that_pickles_to_an_empty_bag(monitor: Recorder) -> None:
    """The resource makes the instance's account from the login, and its `__provider` names a class and nothing else.

    Read back from the declaration, so what is asserted is what state holds:
    unpickled, it is the provider class with no attribute at all, so no login
    lands in state and a rotation changes no resource's pickle.
    """
    async with declaring():
        _ = AdGuardConfiguration(
            'configuration',
            instance=INSTANCE,
            endpoint='http://adguard.test:80',
            setup_endpoint='http://adguard.test:3000',
            listen={'web': {'ip': '0.0.0.0', 'port': 80}, 'dns': {'ip': '0.0.0.0', 'port': 53}},
            configuration=resolver_settings.configuration(blocks=(), gateway=IPv4Address('192.0.2.1')),
        )

    (declared,) = [
        each for each in monitor.declared if each.typ == 'pulumi-python:dynamic/adguard:AdGuardConfiguration'
    ]
    pickled = str(declared.inputs['__provider']['value'])
    revived = pickle.loads(base64.b64decode(pickled))

    assert type(revived) is AdGuardConfigurationProvider
    assert vars(revived) == {}
    assert len(pickled) < 256


@pytest.mark.parametrize('path', RETIRED)
def test_a_retired_adguard_resource_still_unpickles_to_a_provider_that_deletes_without_a_call(path: str) -> None:
    """The deletes of the resources `AdGuardConfiguration` replaced unpickle their provider first.

    A provider that does not unpickle fails the delete, and the stack's update
    with it; one that does is the base class's, whose `delete` calls nothing.
    """
    revived = pickle.loads(base64.b64decode(RETIRED[path]))

    assert f'{type(revived).__module__}.{type(revived).__qualname__}' == path
    assert isinstance(revived, ResourceProvider)
    assert type(revived).delete is ResourceProvider.delete
