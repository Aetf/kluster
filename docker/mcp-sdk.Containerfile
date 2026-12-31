# vim: set ft=Dockerfile
#
# The runtime for this repository's Python that serves the Model Context
# Protocol from the cluster: the interpreter at the line `.python-version`
# names, FastMCP with what its server needs, and PyYAML. It carries no code of
# this repository; a consumer supplies its program at run time. A renovate
# bound keeps the base on that line, and the base moves with the bound in the
# pull request that moves `.python-version` (framework/ci.md §4).
FROM docker.io/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

ARG FASTMCP_VERSION
ARG PYYAML_VERSION
RUN pip install --no-cache-dir "fastmcp-slim[server]==${FASTMCP_VERSION}" PyYAML==${PYYAML_VERSION}
