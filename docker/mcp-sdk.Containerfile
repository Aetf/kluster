# vim: set ft=Dockerfile
#
# The runtime for this repository's Python that serves the Model Context
# Protocol from the cluster: the interpreter at the line `.python-version`
# names, FastMCP with what its server needs, and PyYAML. It carries no code of
# this repository; a consumer supplies its program at run time. A renovate
# bound keeps the base on that line, and the base moves with the bound in the
# pull request that moves `.python-version` (framework/ci.md §4).
FROM docker.io/library/python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b

ARG FASTMCP_VERSION
ARG PYYAML_VERSION
RUN pip install --no-cache-dir "fastmcp-slim[server]==${FASTMCP_VERSION}" PyYAML==${PYYAML_VERSION}
