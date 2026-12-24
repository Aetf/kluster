"""The pinned Fedora CoreOS release, and the renovate manager that moves it (rfc-006 ruling 7).

`kluster.lib.state_backend.settings` pins the release the `state-backend`
stack imports its image from and the digest its upload checks the download
against. Renovate moves the two as one pair, read from the stream's own
metadata through a custom data source.
"""

from __future__ import annotations

from pathlib import Path

from renovate_config import Pin, effective, group, pins_off, renovate_config

from kluster.lib.state_backend import settings

ROOT = Path(__file__).parent.parent


def _settings_path() -> str:
    """The settings module's path, relative to the checkout as renovate matches it."""
    return Path(settings.__file__).resolve().relative_to(ROOT.resolve()).as_posix()


def _pin() -> Pin:
    """The one pin the custom managers read the release off the settings as."""
    read = [pin for pin in pins_off(renovate_config(), _settings_path()) if pin.value == settings.FCOS_RELEASE]
    assert len(read) == 1, f'the custom managers read the release off the settings {len(read)} times, not once: {read}'
    return read[0]


def test_one_manager_captures_the_release_and_its_digest_together() -> None:
    # Apart, a bump would land the release with a digest the next upload refuses.
    assert _pin().digest == settings.FCOS_ARTIFACT_SHA256


def test_the_manager_reads_the_stream_through_a_data_source_of_its_own() -> None:
    # Renovate names a data source the configuration declares by this prefix.
    custom, _, declared = _pin().datasource.partition('.')
    assert custom == 'custom'

    entry = renovate_config()['customDatasources'][declared]
    assert entry['defaultRegistryUrlTemplate'] == settings.FCOS_STREAM_URL
    # The transform reads the release and the digest of the very artifact the
    # settings pin and the upload fetches: the compressed `oraclecloud` disk of
    # the x86_64 build, and when the stream last moved, which the release is
    # aged by.
    (template,) = entry['transformTemplates']
    artifact = 'architectures.x86_64.artifacts.oraclecloud'
    assert f'"version": {artifact}.release' in template
    assert f'"digest": {artifact}.formats.`qcow2.xz`.disk.sha256' in template
    assert '"releaseTimestamp": metadata.`last-modified`' in template


def test_a_release_bump_moves_the_url_the_upload_fetches() -> None:
    # The URL is built from the release, so the pair the manager moves is the
    # whole of what a bump changes.
    assert settings.FCOS_RELEASE in settings.FCOS_ARTIFACT_URL
    assert settings.FCOS_STREAM_URL.endswith(f'/streams/{settings.FCOS_STREAM}.json')


def test_the_manager_falls_in_the_appliances_group() -> None:
    # A bump imports a new image, so it travels with the appliance's other pins
    # rather than alone: a release of the stream takes the group a release of
    # the appliance's Postgres image does, read off the same file.
    config = renovate_config()

    def release(dependency: str, datasource: str) -> dict[str, tuple[str, ...]]:
        return {
            'matchDepNames': (dependency,),
            'matchPackageNames': (dependency,),
            'matchManagers': ('custom.regex', 'regex'),
            'matchFileNames': (_settings_path(),),
            'matchDatasources': (datasource,),
            'matchUpdateTypes': ('minor',),
        }

    pin = _pin()
    rule = effective(config, release(pin.name, pin.datasource), 'groupSlug')
    image = effective(config, release(settings.POSTGRES_REPOSITORY, 'docker'), 'groupSlug')
    assert rule is not None, 'no rule names the group a release of the stream travels in'
    assert image is not None
    assert len(group(rule)) == 2, 'the rule names a group and its slug'
    assert group(rule) == group(image)
