# Declarative Design

How each layer of the system is *declared* in the Pulumi program — the
stack decomposition, per-layer resource models, and the boundaries
between them. Distinct from [cluster/](../cluster/) (what we're building
and why) and [framework/](../framework/) (the Python machinery it is
written with — how a stack program is dispatched and how a value
mechanically crosses a stack boundary is
[framework/pulumi.md](../framework/pulumi.md) §3).

Some of the decisions recorded here were proposed as RFCs first; the
[RFC directory](../rfc/) indexes those and states the process that governs
them.

## 1. The stacks

> **Status**: decided 2026-08-22 (interactive review; `dns` added the
> same day). The physical layer is one stack across both sites, not one
> per site: the two sites change at the same rate and reference each
> other, so a split by site would buy nothing and cost a boundary.

One project and one environment for every stack: the four CI deploys,
plus the operator stacks it does not apply
([framework/pulumi.md](../framework/pulumi.md) §3.3) — `github`, which
declares the forge those four are deployed by, and `state-backend`,
which declares the state-backend appliance.

| Stack | What it owns | Change cadence |
| --- | --- | --- |
| `physical` | everything that must exist before the Kubernetes API does | low, roughly monthly |
| `dns` | zones, the anchors, and the base records no app owns | low, and independent of the cluster |
| `k8s-base` | everything cluster-scoped that speaks the Kubernetes API | medium, mostly chart bumps |
| `apps` | every application, its namespace, storage, exposure and records | high — the daily driver |
| `github` | the repositories, their Environments and gates, branch protection | lowest, and an operator stack, which CI does not apply |

Boundary rules:

-   **The only hard boundary is "exists before the Kubernetes API
    does"** — `physical` against the rest. The base/apps split is a
    blast-radius and preview-hygiene boundary instead: a Cilium upgrade
    can never ride along inside an application deploy, and an
    application preview does not load the operator machinery. It pays
    for itself on frequency, since roughly 80–90% of all ups touch
    `apps` and nothing else.
-   **Namespaces belong to applications.** Each application component
    creates its own namespace; `k8s-base` owns only shared,
    cluster-scoped infrastructure.
-   **Deploy order is CI's job, not Pulumi's.** `apps` needs the
    operators and CRDs `k8s-base` installs, and no Pulumi construct
    expresses a dependency across stacks, so the pipeline orders the
    applies ([framework/ci.md](../framework/ci.md)).

## 2. What crosses a stack boundary

**Conventions are code, not stack outputs.** Gateway names, pool
labels, storage-class names and the ZeroTier roster live in a shared
`conventions` package that every program imports, and the singletons it
names have autonaming disabled, so the literal in the module is the real
name ([cluster-infra.md](cluster-infra.md) §0).

**An identifier that a provider assigns once, to a thing that no
operation here replaces, is a convention, where more than one stack names
it.** A program cannot know it before the first apply, and after that it is
as fixed as a name. A node or a volume is replaced in the course of its
life, and its successor has another identifier, so theirs cross as outputs
(below). Such a convention is recorded in the row of the thing it names, and
the stack that declares the thing stops where the provider's answer is
another. A row whose thing does not exist yet holds none, and what needs it
is refused as it is declared. A zone's Cloudflare identifier is one
(`conventions.ZONES`, [dns.md](dns.md) §1).

**A census lives with the programs that read it.** Count them — a
stack program or a script alike, and regardless of whether each
declares a resource from the table. One: the table is data in that
program's own area, beside the component that receives it and never
inside it. More than one: it is a convention, because `conventions` is
the only package a stack program and a script can both import. Which
program turns the table into resources does not enter into it. A roll
an operator supplies or rotates is stack configuration, not a census.

Tables here have several readers each: `physical` admits overlay
members by the roster while `dns` publishes the `*.zt` host block from
the same roster, `physical` opens the home's firewall and keeps `A` and
`AAAA` for each host the internet reaches by ssh (`conventions/hosts.py`)
while `dns` publishes direct overlay `A` records for the remaining
declared hosts that are overlay members and the resolvers' rules for all
declared hosts, and both `apps` and `dns` read the route census (`conventions/routes.py`) — so each is
stated once rather than imported across a package boundary. A script
counts as a reader because it can import `conventions` and `lib` and
nothing else (AGENTS.md's import contract), which is what makes this
package the only shared home.

A `StackReference` therefore carries only machine facts — values no
program can know until an apply produces them, and that a later apply may
change. All of them are the `physical` stack's outputs, enumerated in
[physical.md](physical.md) §0: the `dns` stack reads the cluster front's
addresses; `k8s-base` and `apps` read the addresses the `internet` pool
is made of, each read so that anything but an address stops the run,
`k8s-base` to declare the pool and `apps` to hand a cloud-side raw
port's Service the addresses of its front (rfc-008 §4.1); and `k8s-base`
reads the OCID
of each cloud node's volume and of its primary VNIC
([cluster-infra.md](cluster-infra.md) §0). The worker's live global
IPv6 address and the home's live delegated IPv6 prefixes do not cross a
`StackReference` into the cluster; `worker-gua-sync` reconciles both
directly from the worker's host interface over `AF_NETLINK`
([cluster-infra.md](cluster-infra.md) §2). A resource that deliberately keeps autonaming publishes its
generated name the same way, because a generated name is a machine
fact too.

## 3. The documents

Created as each area reaches detailed design:

-   **[physical.md](physical.md)** (written) — the `physical` stack:
    OCI resources + Talos day-1 via pulumiverse-talos (day-2 stays
    talosctl), the libvirt worker VM, the device files and unifi on
    the UDM, B2, bootstrap order + verification checklist. The physical
    *systems* it declares are designed in
    [../physical/](../physical/) (state-backend appliance, homelab
    host & VM) — this doc stays about how they're declared.
-   **[dns.md](dns.md)** (written) — the `dns` stack: zones + base
    records + anchors in `dns`, per-app CNAMEs in `apps` (zone sets
    replace the alias-domain copy-paste), split-horizon via direct
    dual-write to both AdGuard instances, with no synchronizer between them,
    one-line helpers; DNSControl repo absorbed and retired.
-   **[cluster-infra.md](cluster-infra.md)** (written) — the `k8s-base`
    stack: closed component list (Gateway API CRDs → Cilium →
    sealed-secrets → cert-manager → CNPG/VolSync → VictoriaMetrics →
    NFD/GPU plugin), secrets placement rules, the full Cilium
    configuration (pools, BGP,
    gateways, EGW), and what the stack deliberately does not do.
-   **[workloads.md](workloads.md)** (written) — the per-app component
    contract (workload/storage/backup/exposure/DNS/secrets/placement/
    policy/monitoring in one place), the shaped patterns (dedicated-VIP,
    split-horizon, bulk-egress, block-volume, CNPG), and the
    porting rule from kluster-code.

The `github` stack has no document here: what it declares is designed
alongside the forge it configures, in
[framework/github.md](../framework/github.md) §3 — and what it
deliberately leaves as console state, audited rather than declared, in
that document's §4.

## 4. Deliberately not pre-decided

Settled on first contact, in this order of appearance, because deciding
them earlier would be deciding them on no evidence:

-   **Version pins** for Talos, Cilium and the charts — renovate takes
    over after the first pin. Known floors: **Cilium ≥1.20.2** for the
    ExternalAuth route filter, which from that release fails closed on a
    backend it cannot use
    ([cilium/cilium#47929](https://github.com/cilium/cilium/pull/47929))
    rather than serving the route unauthenticated, ≥1.16 for
    tunnel-mode Egress Gateway, Longhorn ≥1.12 if it is ever adopted.
