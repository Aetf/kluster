"""Desired-state files on a UniFi OS device, over SSH.

There is no API for most of what matters on the gateway — routing, the nspawn
services, the script that re-establishes both after a firmware update — but
there is a proven convention: files under `/data`, written idempotently, each
with a hook that runs after it changes. That is what this package drives.

Three modules: `provider` holds the resources and the provider behind them,
`sessions` the SSH sessions that the operations of one process share, and `ssh`
the transport that runs over them. There is no registry client here: a pinned
container image is fetched by the device itself, which runs `skopeo` and
`umoci` over the same session, so this package's whole business is the session.
The transport is `asyncssh` rather than a subprocess: many commands run at once
over one connection, on the one event loop that `sessions` keeps for them, it
ships its own type information, and pinning a host key is a parameter to it
rather than a `known_hosts` file assembled on the runner.

The session crosses an untrusted network, so the device's **host key is
pinned**: a first contact that accepted whatever answered would hand an
interposer root on the router.
"""
