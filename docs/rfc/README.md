# RFCs

A design proposal, written before the change it proposes and approved
before any of it is built. Major structural work goes this way round
([framework/dispatch.md](../framework/dispatch.md) §3.1): the
milestone opens with an RFC, the
implementation issues are cut from the accepted text, and the milestone
closes with a review checkpoint against it.

**An RFC is history, not reference.** Once it is built, what the system
*is* belongs to the design documents — `docs/cluster/`, `docs/physical/`,
`docs/declarative/` — and the mechanisms belong to `docs/framework/`; the
RFC keeps the argument, the alternatives weighed, and the measurements
behind them. So an RFC names the documents its content must land in, and
a reader who wants to know how something works today reads those rather
than this directory.

**The process itself is [framework/rfc.md](../framework/rfc.md)**, where
mechanisms belong: when an RFC is required and when an ops issue is enough,
the sections one carries, the states it moves through and the labels that
carry them, the operator's review gate, how it is amended after acceptance,
and how it is numbered and named. Anyone about to write one reads that
first; anyone about to review one holds it to that document's §2. The
argument behind those rules — the conventions it replaced and the
mechanisms it weighed and rejected — is [rfc-004](rfc-004-rfc-process.md),
which is history like everything else here.

## The index

Every RFC, whatever its state, with the date in its own status header. A
proposal that is still a pull request appears without a link, because its file
is not on `main` yet.

| RFC | Subject | Status | Where its content lives now |
| --- | --- | --- | --- |
| [rfc-001](rfc-001-native-async-inputs.md) | Native async inputs for Pulumi Python components: `async_output`, `resolve`, preview safety. | Implemented | The mechanism is [framework/pulumi.md](../framework/pulumi.md) §1 and §2; the implementation is `src/putils/`. |
| [rfc-002](rfc-002-src-layout-and-the-gateway.md) | The source layout, the gateway as a component tree, custom providers, `conventions`, and the `physical` stack's configuration surface. | Implemented | Its own status header names them. |
| [rfc-003](rfc-003-dns-and-github-stacks.md) | The `dns` and `github` stacks under the style rules: census homes, the record tables as blocks, what each zone serves, the AdGuard rewrite provider, the forge's declarations. | Implemented | Its own status header names them. |
| [rfc-004](rfc-004-rfc-process.md) | The RFC process: when one is required, what it contains, its lifecycle and review gate, amendment, numbering. | Accepted | The mechanism is [framework/rfc.md](../framework/rfc.md); rfc-004 §11 names where the rest lands. |
| [rfc-005](rfc-005-threat-model.md) | The threat model: who can act on the installation, which of them it defends against, what it defends, and the test a security finding must pass to be worth fixing. | Implemented | The model is [threat-model.md](../threat-model.md); its own status header names the rest. |
| [rfc-006](rfc-006-state-backend-stack.md) | The state-backend appliance as one Pulumi stack: its state committed to this repository, `deploy/state-backend/` absorbed into `src/`, and one driver for the stacks an operator runs by hand. | Implemented | The appliance is [physical/state-backend.md](../physical/state-backend.md) and the operator stacks [framework/pulumi.md](../framework/pulumi.md) §3.3; its own status header names the code. |
| [rfc-007](rfc-007-k8s-base-and-apps.md) | The `k8s-base` and `apps` stacks: what each reads and when its preview passes, Cilium's datapath and its machine-configuration half, the front door and the balancer's workload listeners, sealed values, monitoring and the in-cluster alert legs, the first application. | Implemented | Its own status header names them. |
| [rfc-008](rfc-008-workload-migration.md) | The workload migration: build, land and cut per application, the order the deploy chain applies `dns`, `k8s-base` and `apps` in, the shared shapes the applications are built from, each wave's moves, and the homelab worker's memory across them. | Accepted | What has landed is in the documents rfc-008 §9 names, as its status header amends that list: the plan and its waves are [cluster/migration.md](../cluster/migration.md), the shapes the applications share are [declarative/workloads.md](../declarative/workloads.md) and [declarative/dns.md](../declarative/dns.md) §5, and the deploy order is [framework/ci.md](../framework/ci.md) §3; the applications' components are in `src/kluster/components/apps/`. Which applications have moved is in [sources-of-truth.md](../sources-of-truth.md) §2, rows R12 and R13, and rfc-008 §10.3 names the windows that move the rest. |
| [rfc-009](rfc-009-model-gates.md) | The model gates: one rule per gate over the change and its files, measured per pull request against past reviews and improved from them, the key, the brief gates. | Implemented | The mechanism is [framework/model-gates.md](../framework/model-gates.md); its own status header names the rest. |
| [rfc-010](rfc-010-dispatch-for-many-sessions.md) | The dispatch protocol for any number of sessions, in any harness and for any project: one queue for `main` that one session lands for all, claims between sessions that never meet, one channel between dispatchers that decides nothing, and the order in which it is built. | Implemented | The protocol is [framework/dispatch.md](../framework/dispatch.md), the roles are [framework/roles.md](../framework/roles.md), and the commands are `src/kluster/scripts/dispatch/`; its own status header names the rest. |
| [rfc-011](rfc-011-legacy-retirement.md) | The legacy estate's retirement: what the estate is once the waves' own retirements are in, the order of its retirement and the two steps that cannot be undone, what data is kept, the CI runners of a neighboring project as an application of the new cluster, the ported ciphertexts under the cluster's own key, kluster-code's and the VPS's ends, what the homelab host gives the worker, and where the documents of the transition end. | Accepted | Nowhere yet: rfc-011 §7 names where each part lands, and rfc-011 §8 the slices that land it. |
| rfc-012 | The model gates as sessions: a change held to each group of the rules' pages by an agent that sees what a session sees, the reviewer's ruling on what it finds, and the end of the gates that ask one question of a small model. It supersedes rfc-009. | Proposed, in [Aetf/kluster#1722](https://github.com/Aetf/kluster/pull/1722) | Nowhere yet: its §11 names where each part lands, and its §12 the slices that land it. |
