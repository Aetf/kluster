# vim: set ft=Dockerfile
#
# Grafana's data source for VictoriaLogs, `victoriametrics-logs-datasource`, as
# its publisher releases it, and nothing else. The image starts nothing itself.
# It is mounted as a volume, and its root is what Grafana takes for a directory
# of plugins (`[paths] plugins`), one directory per plugin. So Grafana has the
# plugin at its start and downloads none, under a pin of its own. Grafana runs
# the plugin's binary out of the volume, in its own container, and a volume
# mounted `noexec` would break it.
#
# **The plugin is whole**, the binaries of every platform its release has among
# it. Grafana loads a plugin from outside its own image only where the signature
# over the plugin's manifest is good, and the plugin's files are the manifest's,
# each at its checksum: one missing, changed or added refuses the plugin
# (`Calculate` in `pkg/plugins/manager/signature/manifest.go` at Grafana
# v13.1.1). The build asks the same of the release, so one whose signature
# Grafana would refuse is never published.
FROM docker.io/library/alpine:3.25@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e AS build
RUN apk add --no-cache gpg gpgv jq

# The key Grafana checks a plugin's signature with, out of the source it is
# compiled in from, at the commit of its tag v13.1.1. Grafana Labs signs a
# publisher's plugin with it; the publisher holds no key.
ADD --checksum=sha256:010f8c4bc078a6b11be3f7a902c90a559a13e2e6f44c4d5632f01b9e8e6e68a2 https://raw.githubusercontent.com/grafana/grafana/a9cee6e1724a455676bb6c05eef7fc54aa4b19f4/pkg/plugins/manager/signature/statickey/static_retriever.go /tmp/key.go
ARG VICTORIALOGS_DATASOURCE_VERSION
ADD https://github.com/VictoriaMetrics/victorialogs-datasource/releases/download/v${VICTORIALOGS_DATASOURCE_VERSION}/victoriametrics-logs-datasource-v${VICTORIALOGS_DATASOURCE_VERSION}.tar.gz /tmp/plugin.tar.gz

# The signature is inside the archive, over the manifest alone, so the archive
# is unpacked first and nothing in it is run. `gpgv` writes the text the
# signature covers, and what is compared after it is that text: the plugin and
# the version it is for, which the plugin's own `plugin.json` has to repeat;
# that it is bound to no address, as a privately signed plugin is to the
# Grafana it was signed for; then every file, by its checksum and by being
# named.
RUN set -eu; \
    sed -n '/BEGIN PGP PUBLIC KEY BLOCK/,/END PGP PUBLIC KEY BLOCK/p' /tmp/key.go | tr -d '`' | sed 's/^const publicKeyText = //' > /tmp/key.asc; \
    gpg --dearmor --output /tmp/key.gpg /tmp/key.asc; \
    mkdir /plugins; \
    tar -xzf /tmp/plugin.tar.gz -C /plugins; \
    test "$(ls -A /plugins)" = victoriametrics-logs-datasource; \
    cd /plugins/victoriametrics-logs-datasource; \
    gpgv --keyring /tmp/key.gpg --output - MANIFEST.txt > /tmp/manifest.json; \
    jq -e --arg version "${VICTORIALOGS_DATASOURCE_VERSION}" \
        '.plugin == "victoriametrics-logs-datasource" and .version == $version' /tmp/manifest.json; \
    jq -e --arg version "${VICTORIALOGS_DATASOURCE_VERSION}" \
        '.id == "victoriametrics-logs-datasource" and .info.version == $version' plugin.json; \
    jq -e '(.rootUrls // []) == []' /tmp/manifest.json; \
    jq -r '.files | to_entries[] | "\(.value)  \(.key)"' /tmp/manifest.json | sha256sum -c -; \
    { jq -r '.files | keys[]' /tmp/manifest.json; echo MANIFEST.txt; } | sort > /tmp/signed; \
    find . ! -type d | sed 's|^\./||' | sort | diff /tmp/signed -

FROM scratch
COPY --from=build /plugins /
