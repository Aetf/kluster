# vim: set ft=Dockerfile
#
# The runtime for this repository's Python that runs in a cluster job against
# Postgres: the interpreter at the line `.python-version` names, on the base
# `oci-sdk.Containerfile` uses, and the Postgres client of the state backend's
# major. It installs no Python package and carries no code of this repository;
# a consumer supplies its program at run time. A renovate bound keeps the base
# on that line, and the base moves with the bound in the pull request that
# moves `.python-version` (framework/ci.md §4).
FROM docker.io/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

# The client, from PostgreSQL's own repository, because a Debian release
# carries one major and the server's need not be that one. The server's image
# is built from the same packages under the same key, so copying the client out
# of it would trust nobody less, and would name its libraries by hand. The
# suite is the base's Debian release. The key is pinned by its checksum, and
# apt takes that repository under no other. Where PostgreSQL publishes the
# file anew, the build fails here: the new file is the key's where `gpg
# --show-keys` reads the fingerprint
# B97B 0AFC AA1A 47F0 44F2 44A0 7FCC 7D46 ACCC 4CF8 off it, and its checksum
# is then recorded. The client's own `bin` comes first on `PATH`, so `psql` is the client itself rather than
# `postgresql-client-common`'s wrapper, which picks a version and reads a
# configuration of its own.
ARG POSTGRES_MAJOR
ADD --chmod=644 --checksum=sha256:0144068502a1eddd2a0280ede10ef607d1ec592ce819940991203941564e8e76 https://www.postgresql.org/media/keys/ACCC4CF8.asc /usr/share/keyrings/pgdg.asc
RUN set -eu; \
    . /etc/os-release; \
    echo "deb [signed-by=/usr/share/keyrings/pgdg.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends postgresql-client-${POSTGRES_MAJOR}; \
    rm -rf /var/lib/apt/lists/*
ENV PATH=/usr/lib/postgresql/${POSTGRES_MAJOR}/bin:${PATH}

# The user a consumer's pod runs as. The build runs the client as that user on
# every architecture it builds and reads back its major, so an image whose
# client does not start, or is of another major than the tag says, is never
# published.
USER 65534:65534
RUN psql --version | grep -F "(PostgreSQL) ${POSTGRES_MAJOR}."
