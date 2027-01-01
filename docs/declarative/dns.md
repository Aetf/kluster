# Declarative Design: the `dns` Stack + Co-located Records

How every DNS record — public and split-horizon — is declared. DNS
splits along ownership: a small **`dns` stack** owns the zones and the
base records that belong to no app, while **per-app records stay
beside their apps** (the co-location principle). There is no in-cluster
DNS controller (architecture.md §6.4); the standalone DNSControl repo
([Aetf/dns](https://github.com/Aetf/dns)) is absorbed and retired.

> **Status**: designed 2026-08-22, after a survey of Aetf/dns's
> dnsconfig.js (6 zones; roughly half the records are not
> cluster-related). Declared since 2026-08-25:
> `src/kluster/components/dns/` holds the record model and the block
> (`record.py`), the base records (`base.py`), the legacy VPS's own
> anchor (`legacy.py`, transitional — §6), the resolvers' rule list
> with the derivations that produce its rows (`rewrites.py`), the rest
> of what the resolvers are configured with (`resolver_settings.py`,
> `aliases.py`), and the two components that turn data into resources
> (`zone.py`, and `resolver.py` over the custom provider in
> `src/kluster/providers/adguard/`). The route rows themselves are a
> convention, `src/kluster/conventions/routes.py`, because `apps` and
> `dns` both read them (README.md §2). **A merge applies this stack**, the zones
> and the resolvers' configuration alike, through the deploy chain
> ([framework/ci.md](../framework/ci.md) §3). Rows R1 and R2 of
> [sources-of-truth.md](../sources-of-truth.md) hold the readings, and
> its note N1 the records the zones' cutover deleted.

## 1. Why a fourth stack

The DNSControl census: ZeroTier host records, Google Workspace mail
(MX/SPF/DKIM/DMARC per zone), site verifications, external hosts
(abacus), two family zones (jiahui.id / jiahui.love), and two parked
zones (peifeng.phd, ucw.phd) that this installation holds and does not
serve (§2). unlimitedcodeworks.xyz is a website co-host: it answers for
the same apex and `www` as the primary (unlimited-code.works), from the
same instance, and carries mail and site verifications on top. Its
other names are rows that `apps` publishes beside their application
(§5): the website's `www`, and the doors' `game` and `games`. It
publishes no name of the primary's applications and is not going to
(§2). None of the rest has an app to co-locate with — so it gets its
own stack with its own (rare) change cadence, and non-cluster DNS edits
never touch a cluster stack. Ordering: `dns` applies after `physical`,
which it references for anchor IPs, and beside `k8s-base → apps`. No
stack references `dns`, so neither waits for the other, and a failed `dns`
stops neither (framework/ci.md §3). So a name does not pass from `dns` to
a cluster stack in one push: Cloudflare refuses a CNAME beside another
record of the same name, and nothing orders the delete ahead of the
create. The delete is a push of its own, ahead of it.

**A record beside its app names its zone by the identifier Cloudflare gave
it**, which the zone's row in `conventions.ZONES` holds. Cloudflare never
changes it while the zone stands, and every zone is protected, so it is a
convention and no output (README.md §2). `dns` declares each zone and stops
where the identifier that the zone's resource has is not the row's
(`kluster.components.dns.zone.ManagedZone`), with nothing declared in that
zone. **A new zone's row has no identifier**, and the first apply that
creates the zone prints the one to record there. Until it is recorded, a
record of `apps` or `k8s-base` in that zone is refused, and the preview of a
pull request that adds one shows the refusal. So a new zone and its first
record beside an app are two pushes. The base records of the zone itself come
with it.

**A push that replaces a zone, or makes a lost one again, sets its row to
`None`**, and the next push records the identifier that its apply prints.
With the old identifier still in the row, the preview is green, since the new
one is not known there. The apply then deletes the zone with its records,
makes the new zone and stops, and the zone stays empty, its mail records
included, until another push. From the first of the two pushes until the
second has landed, `apps` and `k8s-base` are refused where they have a record
in that zone.

The `dns` stack owns: zone resources, the base records above, the
**anchors** (§2), a reusable per-zone mail component
(MX/SPF/DKIM/DMARC), and — per zone — **CAA records (§1.1) and DNSSEC
enablement**. Verified 2026-08-22: no ready-made Pulumi
SPF/DMARC tooling exists — the ecosystem offers only raw record
resources and officially recommends wrapping your own component — and
none is needed: the current SPF is a single include (no flattening) and
DMARC a static TXT. One implementation gotcha on record: quote TXT
values so SPF strings don't get split on spaces.

### 1.1 CAA is per zone, set by who issues

A CAA record set at the apex speaks for every name under it that has none
of its own, so it has to name every certificate authority that issues for any of them. Who
those are differs by zone, which makes the classification declared
data (`dns/base.py`, `ZONE_ISSUERS`) rather than something derived
from the records:

-   **Certificates the cluster obtains are all DNS-01 from Let's
    Encrypt** (cluster-infra.md §1.1). A zone whose names nothing but
    the cluster serves pins `letsencrypt.org` alone.
-   **A zone holding a Cloudflare-proxied name is served at the edge by
    a Cloudflare-issued certificate**, drawn from Cloudflare's partner
    set and not from the cluster's account. Such a zone authorizes that
    whole set — `letsencrypt.org`, `pki.goog` (Google Trust Services,
    with `cansignhttpexchanges=yes`), `ssl.com` and `sectigo.com` — or
    Universal SSL stops renewing. Let's Encrypt is a member, so those
    same records also cover the names in the zone that the proxy does
    not front, which the cluster serves itself. Cloudflare injects
    this set into responses
    for any zone carrying at least one CAA record, invisibly and only
    while it holds the certificate; declaring it is what makes the
    authorization outlive the edge.
-   **A zone whose names something outside this installation serves gets
    no pin invented for it.** jiahui.id's mail is forwarded by its
    registrar, so what serves the zone's names, and which authority a
    service there uses, is decided outside this installation, and the
    operator keeps the zone unpinned (`kluster-ops#703`). Two askers this
    installation knows of obtain certificates for it. The edge mints the
    pair — apex and `*.jiahui.id` in one certificate — from a member of
    its set, as it does for every zone it hosts, proxied or not. The
    legacy cluster, until it stops, obtains one for the apex alone from
    `letsencrypt.org` (§1.2). A pin of the edge's set would admit both,
    and refuse any other authority, which a service the zone's names point
    at might use; that reason stands with the legacy cluster or without
    it. The zone carries no CAA, so it keeps none, and no CAA is not a
    regression from no CAA.

Both tags are written out: `issuewild` does not inherit from `issue`,
and the LAN-only names are covered by per-zone wildcards (§4).

**Every host `kluster-ddns` maintains in `ucw.phd` has a set of its own,
and it lets no authority issue**: today `worker.wan.ucw.phd` and
`homelab.h.ucw.phd` (`conventions.hosts.ddns_entries`, §2), each with
`issue ";"` alone. An
authority climbs from the name it is asked for toward the root and obeys
the first set it finds, and at a `CNAME` it reads the target's
([RFC 8659](https://www.rfc-editor.org/rfc/rfc8659) §3;
[Let's Encrypt](https://letsencrypt.org/docs/caa/)). So the record covers
each dynamic-address host name, every name under it,
`home.front.unlimited-code.works` (a `CNAME` to `worker.wan.ucw.phd`), and
every name published at the home site's front, whichever zone that is in:
`library` in the primary is one. A set with no `issuewild` answers for
wildcards by its `issue`.

It is there because the home's addresses change hands. One the home has
given up can be a stranger's for as long as a record still names it,
until `kluster-ddns` on the site gateway writes the new address (§2).
The zone's own set would let that stranger pass an authority's check at
a dynamic-address host name or a name on the front, hold a real certificate
for it, and read the passwords sent there.

It refuses no certificate this installation asks for. Those are for a
zone's apex and wildcard, whose check starts at the zone and never meets
those host names; or for the names a raw port that serves its own TLS is
dialed at, none of which is published at this front (§4 item 2). Nor does
it refuse the edge's pair for
`ucw.phd`, which is checked at the apex. What Cloudflare injects is
served at the apex, and each host `kluster-ddns` maintains answers with its
own record.

The zones as classified: unlimited-code.works, unlimitedcodeworks.xyz,
peifeng.phd, ucw.phd and jiahui.love hold proxied names and take the
Cloudflare set; jiahui.id takes none. It is declared as such in
`conventions` (`ZONE_EXTERNALLY_ISSUED`), with that reason beside it, and
`ZONE_ISSUERS` leaves it out, pointing at that declaration.

### 1.2 The Certificate Transparency read

What holds `ZONE_ISSUERS` to the world is not a test: the edge set is a
copy of a list nothing here can see, and a test that fetched it would
put a network call in the gate. What can be held offline is held there
(`tests/test_dns_records.py`); what those tests and the edge's renewal
notification leave — a third party issuing under a zone this
installation holds — is this read, run by hand at each milestone's
review checkpoint beside the documentation audit
([dispatch.md](../framework/dispatch.md) §3.1). **Nothing in the
repository automates it**: no test, script or workflow takes it, so
the checkpoint issue is its only moment. `drill rebuild` queries Cert
Spotter, by the query and the rule given below for how far that has
read the logs, for a question of its own: how many certificates Let's
Encrypt has issued of late for each exact set of names the cluster
asks for ([operations.md](../operations.md) §3.5). It asks Cert
Spotter and not crt.sh because that question is of certificates still
valid and of the whole set of names on each, and it judges no issuer
and no shape. The read's outcome, the date it ran and the date its
coverage ends (below) go on that issue in one line,
because the next read's window is set from it: the window starts a week
before the date the previous read's coverage ends, whatever day that
read ran. The week is there because a certificate's not-before date can
precede its entry in a log, and one logged just after the coverage ended
would otherwise fall between two windows (the ids make the overlap
harmless). A first read has no previous date and takes
the certificates valid on the day it runs — `&exclude=expired` goes on
the URL for that read alone, which crt.sh filters on
`not_after >= now()`, and `since` is the empty string, which the window
comparison lets everything through (the read's own date lets nothing
through and records a clean read from nothing) — because that is the
question a read with no window asks; every later read takes what was
issued since, expired or not. Every read is two runs
of each query with the ids compared, and the union is the answer: the
endpoint sometimes returns a strict subset of its own rows, with nothing
in the response saying so.

**How far the read saw is read before any row or count is believed.**
crt.sh copies each log separately and can stand months behind in one, and
its answer then ends on a count line like any other. The newest row does
not show it, and neither does finding a certificate known to have been
issued: each speaks only for the logs that hold it, and another
authority's certificate is in others. What shows it is crt.sh's page of
the logs it monitors, which says of each how far crt.sh has read it. The
log furthest behind bounds the read, for every zone and every issuer
alike. From the root of the checkout:

    for i in 1 2 3 4 5; do
      page=$(curl -fsS -m 90 --retry 5 --retry-all-errors --retry-delay 20 https://crt.sh/monitored-logs) \
        && mise x -- jq -Rrs '[split("no longer monitored")[0] | split("<TR>")[]
            | split("</TD>") | map(gsub("<[^>]*>?|^\\s+|\\s+$"; ""))
            | "\(.[10])/\(.[12])" as $status
            | ($status | test("Usable|Qualified|ReadOnly")) as $accepted
            | select($accepted or (.[5] != "0" and ($status | test("Rejected|Retired"))))
            | [if .[5] == "0" then .[7][:10]
                elif .[6] == "00:00:00" then "0000-00-00"
                else .[6] | capture("^((?<d>\\d+) days? )?(?<h>\\d+):") // error("an age it cannot read")
                  | now - 86400 * (.d // 0 | tonumber) - 3600 * (.h | tonumber) | todate[:10] end,
                .[1], $status, $accepted]]
            | sort | (.[0], (.[1:][] | select(.[3] | not)) | .[:3] | join(" ")), "\(length) logs"' <<<"$page"
      sleep 20
    done

Each run prints first the date up to which crt.sh had read every log,
with the log that sets it and that log's status under Chrome and Apple,
and last how many logs the filter counted. A log with no backlog is read
up to crt.sh's last call to it, and any other up to the newest entry
crt.sh holds from it. The date `0000-00-00` is a log with a backlog of
which crt.sh has read nothing: a read it bounds has no date it surely
covers, and the next window starts from that date itself, which lets
every row through. crt.sh answers from more than one copy of its
database, the copies stand at different dates, and no answer names its
copy: hence five runs, and **the read's coverage ends at the earliest
date they print**. A run that does not end on its `<n> logs` line is no
reading and is taken again. crt.sh refuses many requests with a 502, a
404 or a 429, which the loop retries, so it can run for ten minutes and
more.

**The logs that count** are those Chrome or Apple accepts, and one they
have since retired or rejected for as long as it has a backlog and crt.sh
lists it as monitored, since what is left in it may be from when they
accepted it. A run prints each of the second kind on a line of its own,
and the read's line on the checkpoint's issue names it with its date and
status, because its coverage may never move: a log its operator has
turned off cannot be read further. Such a log stops counting when crt.sh
has read the rest of it, or when crt.sh moves it to the page's table of
logs no longer monitored. So one that the previous read's line names and
no run prints is looked up in that table, and one that stands there with
a backlog is named on the read's line as never read to its end.

**A read is complete when its coverage ends no earlier than the day
before it ran.** Any other read is incomplete, whatever its rows say, and
its line on the checkpoint's issue opens
`CT read <date>: incomplete, coverage ends <date>`. The next window then
starts from that coverage date, by the rule above, so what this read did
not see is asked for again. The read is taken once and recorded with its
line, complete or not, and accepting a checkpoint whose read is
incomplete is the operator's, as accepting any checkpoint is
([dispatch.md](../framework/dispatch.md) §3.1). An incomplete read also
asks Cert Spotter, below.

**What is read.** For every zone in `conventions.ALL_ZONES`, every
certificate a public log holds for the apex or any name under it, from
crt.sh's JSON endpoint — which caps an identity search at 10,000
matched identities, a few thousand certificates, and says nothing in
its JSON when it does, so a count in the thousands is itself a finding.
From the root of the checkout:

    Z=<zone>; out=$(curl -fsS "https://crt.sh/?q=$Z&match=ILIKE&output=json&deduplicate=Y") \
      && mise x -- jq -r --arg z "$Z" --arg since <window start> '[.[]
          | select(.not_before >= $since)
          | .name_value |= (split("\n") | map(select(. == $z or endswith("." + $z))) | join(" "))
          | select(.name_value != "")]
          | (.[] | [.id, .issuer_name, .name_value, .not_before] | @tsv), "\(length) rows"' <<<"$out"

`match=ILIKE` is a substring match over each certificate's identities,
so it reaches the apex and every name under the zone; left unset, crt.sh
infers the mode from the term, and a term with a hyphen — the primary —
gets a full-text match that finds the pair and not a name under the
zone. The `jq` suffix guard is what makes a substring match exact.
`%25.<zone>` is the same search either way, since crt.sh drops a leading
`%.` before matching. `deduplicate=Y` folds the two entries one issuance
leaves in a log into one row. `exclude=expired` is not passed on a
windowed read: a certificate issued and expired between two checkpoints
is exactly what the read exists to see. The window is applied locally on
`not_before`, because the endpoint's `minNotBefore` does not apply to an
identity search. The columns are the crt.sh id, the issuer's name, the
certificate's names under the zone — crt.sh lists the identities the
search matched, not the whole subject alternative name set, which is why
the guard runs over what it lists — and the not-before date.

**An incomplete read asks Cert Spotter for the certificates still
valid.** Its [issuance API](https://sslmate.com/help/reference/ct_search_api_v1)
answers without an account, for a zone and every name under it, with
every unexpired certificate it has found, however long ago that was
issued. It never returns an expired one, so it does not complete the
read: a certificate logged after the coverage ends and expired by the day
of the read is in neither answer, and only a later crt.sh read can show
it. Cert Spotter monitors every log that Chrome, Apple or Android
accepts, by [its own account](https://sslmate.com/resources/certspotter_stats),
and publishes how far it has read each, which is read first:

    out=$(curl -fsS https://feeds.sslmate.com/ct_logs.csv) \
      && mise x -- jq -nRr 'def row: rtrimstr("\r") | split(",");
          (input | row) as $names
          | [inputs | [$names, row] | transpose | map({(.[0]): .[1]}) | add
            | select(.enabled == "true")
            | .to = (.verified_max_timestamp | if . == "" then 0 else tonumber / 1000 | floor end)]
          | (.[] | select(.num_sth_attempts_1 == .num_sth_errors_1
                or (.verified_position != .max_sth_size and .to < now - 86400))
              | [.name, (.to | todate)] | @tsv),
            "\(length) logs, newest entry \(map(.to) | max | todate)"' <<<"$out"

The passing answer is the last line alone, dated the day of the read. A
row above it is a log that Cert Spotter stands more than a day behind in,
or got no answer from in the past day, with the date of the newest entry
it holds. Such a log and its date go on the issue's line too, because
Cert Spotter does not speak for that log after that date. A run that does
not end on its `<n> logs` line, with that newest entry after it, is no
reading. Then, for each zone:

    Z=<zone>; out=$(curl -fsS "https://api.certspotter.com/v1/issuances?domain=$Z&include_subdomains=true&expand=dns_names&expand=issuer") \
      && mise x -- jq -r --arg since <window start> 'length as $all | map(select(.not_before >= $since))
          | (.[] | [.id, .issuer.name, (.dns_names | join(" ")), .not_before] | @tsv),
            "\($all) unexpired, \(length) rows"' <<<"$out"

The columns are the ones above, except that the id is Cert Spotter's and
the names are the whole certificate's, and the rows are judged the same
way. The hourly allowance is the `x-ratelimit-limit` header of the
answer, ten today, and one query a zone stays inside it. An answer that
is full, 100 certificates today, is continued by the same query with
`&after=<its last id>`, until one comes back empty.

**A run that does not end on its `<n> rows` line is no reading.** An
empty answer passes, and it is also what a failed fetch would hand
`jq`, so the fetch is kept apart from the count: `curl -f` fails on
an HTTP error rather than passing an error page on, `jq` runs only on
what `curl` fetched, and what fails prints its error in place of the
count line. Such a run is taken again, and an answer of no rows is one
that ends on `0 rows`.

**The expected answer**, for every zone the read covers, is that every
row's issuer is a member of the zone's set, where `ZONE_ISSUERS` gives
the zone one, and every name is a name the declaration carries, in the
shape its asker mints: the pair — apex and `*.<zone>` in one certificate
— from any permitted issuer, since the edge mints one for every zone it
hosts and the cluster for every zone in its scope (§4) and the log does
not say which asked; the wildcard *alone* for each zone the gateway's
ACME scope names (`derived.GATEWAY_ACME_ZONES` — the primary alone,
whose `*.<ZONE_PRIMARY>` covers the console and resolver vhosts), since
the gateway asks for the wildcard and never the apex (§4,
`gateway/container.py`); and a single name a record block
(`dns/base.py`, `dns/legacy.py`) or a route row
(`conventions/routes.py`) declares; and, for a raw port of the route
census that serves its own TLS, the names it is dialed at, together in
one certificate from the cluster's issuer (§4 item 2). The hosts
`kluster-ddns` maintains (`conventions.hosts.ddns_entries`, today
`worker.wan.ucw.phd` and `homelab.h.ucw.phd`), the home site's front, and
every name published at that front, though record blocks and route rows
declare them, are not among them: no authority may issue for any of them
(§1.1), so a certificate for any of them alone is a finding. A lone `*.<zone>`
from a permitted issuer for a zone outside that scope is as much a
finding as a name nothing declares — only a token scoped like the
gateway's produces that shape.

**`*.lan.ucw.phd` alone is expected only where it was issued before Wave
D's cut** ([cluster/migration.md](../cluster/migration.md) §2), until which
the gateway's proxy asked for it (§4 item 3): one issued after the cut is a
finding, and the first read whose window starts after the cut deletes this
paragraph.

**Until the legacy cluster stops, the primary has one more expected
shape**: `<zone>`, `*.<zone>`, `*.hosts.<zone>` and `*.stats.<zone>`
together in one certificate from `letsencrypt.org`. The legacy cluster
asks for it and renews it, and its names are declared in kluster-code,
in the `certificates` list of `src/index.ts`, rather than here. The
shape retires when that cluster stops (item 2 of
[cluster/migration.md](../cluster/migration.md) §4): one issued after
the stop is a finding, and the first read whose window starts after the
stop deletes this paragraph, and with it what §1.1 says of that cluster
and jiahui.id. The certificate that cluster asks for over the apex of
jiahui.id alone, from the same list, needs no shape of its own: it is a
single name a record block declares.

The log shows issuance, not use: a permitted issuer's certificate for a
declared name is expected even when nothing serves it, and the read
draws no conclusion from one. The issuer column is a distinguished name
and the set holds CAA identities, so the comparison is to the domain the
authority publishes as its CAA identity, and membership is by the domain
before any parameter (`pki.goog; cansignhttpexchanges=yes` is
`pki.goog`). The set's members, as both sources print them:

-   `O=Let's Encrypt` is `letsencrypt.org`.
-   `O=Google Trust Services` and `O=Google Trust Services LLC` are
    `pki.goog`.
-   `O=Sectigo Limited` is `sectigo.com`, and so is
    `O=COMODO CA Limited`, the same authority under its former name —
    why its former identity `comodoca.com` is not in the set and not a
    finding, and why the set is narrower than what the primary's
    responses carry, is
    [rfc-003](../rfc/rfc-003-dns-and-github-stacks.md) §4.4.
-   `O=SSL Corp` is `ssl.com`.

An intermediate named for its customer maps to its operator's identity,
not the customer's. An issuer not listed here is resolved from its
Certification Practice Statement, or from the Cloudflare
certificate-authorities page `base.py` cites where it is one of the
edge's. A zone absent from `ZONE_ISSUERS` has no set to compare against,
so every issuer counts as permitted there, and its rows are judged by
their shapes alone: in jiahui.id the edge's pairs are expected, and a
name nothing declares is a finding. Its rows also say who issues for it,
which is what a pin would have to name (§1.1).

**A finding** is a row whose issuer is outside the zone's set, or which
matches no shape the expected answer lists for the zone, by its names
and, where the shape names an issuer, by its issuer. Findings are filed
as issues in the ops repository (dispatch.md §4), one per distinct
issuer-and-names pair rather than per row, since a renewal repeats the
row every cycle: the issue names the issuer and the names and lists its
rows' ids, each with its source, and not-before dates. It is never
resolved by widening the set to fit: whether the set is behind who
legitimately issues, or the certificate is one nobody here asked for, is
the issue's question.

### 1.3 A zone's DS, and taking it away

The stack signs each zone (`ZoneDnssec`, in `components/dns/zone.py`);
what makes the signature count is the DS at the zone's parent, which is
in no stack: the zone's registrar puts it there. A DS that matches the
zone's key-signing key makes every answer from the zone validated;
**a DS that matches no key fails the whole zone for every validating
resolver**, until it is removed and the parent's TTL for it has run
out. So the removal is the way back from any DS change, the first
entry included, and it is also the first step of anything that stops
signing a zone.

**Who enters and removes the DS is the registrar's question.**
jiahui.id is registered at Namecheap, Cloudflare Registrar not offering
`.id`, and its DS is entered and removed there by hand. Every other
zone of `conventions.ALL_ZONES` is registered at Cloudflare Registrar,
which manages the DS of a zone it both registers and signs:

-   **Cloudflare enters the DS.** It publishes a signed zone's DS in the
    zone itself, as `CDS` and `CDNSKEY` records, and the registrar scans
    those at regular intervals and sends what they carry to the
    registry. The first DS after signing is turned on takes one to two
    days, and its timing cannot be controlled
    ([Enable DNSSEC](https://developers.cloudflare.com/registrar/get-started/enable-dnssec/)
    in Cloudflare's Registrar documentation;
    [DNSSEC](https://developers.cloudflare.com/dns/dnssec/), under
    "Roll back DNSSEC").
-   **Turning DNSSEC off withdraws it, and does not stop the signing.**
    A zone whose DNSSEC status is set to `disabled` goes to
    `pending-disabled`: Cloudflare still signs it and serves its
    `DNSKEY`, and sets its `CDS` and `CDNSKEY` to the deletion signal of
    RFC 8078 §4, which tells the registrar to take the DS away. The zone
    reads `disabled` once the DS is gone from the registrar
    ([DNSSEC states](https://developers.cloudflare.com/dns/dnssec/dnssec-states/)).
    Cloudflare's rollback steps give that disable, for a domain at
    Cloudflare Registrar, in place of removing the DS at the registrar,
    and keep the zone signed until the DS's TTL has run out at the
    parent ([DNSSEC](https://developers.cloudflare.com/dns/dnssec/),
    under "Roll back DNSSEC"). The dashboard has the switch under the
    domain's **Configuration** in **Manage Domains**
    ([Enable DNSSEC](https://developers.cloudflare.com/registrar/get-started/enable-dnssec/)).
    How long the registrar takes to act on the deletion signal is not
    established: the documentation gives no figure for it. The parent's
    own server shows when the DS is gone, below.

**Removing a DS** is, for jiahui.id, the record deleted on the domain's
Advanced DNS page at Namecheap, its DNSSEC section, and for a zone at
Cloudflare Registrar, DNSSEC turned off as above. Either way the zone
stays signed and goes back to unvalidated. Validating resolvers recover
once the parent's TTL for the removed record has run out, which the
parent's own server prints beside the record:

```sh
z=<the zone>
tld=${z##*.}
pns="$(drill NS "$tld" | awk '/^;/ {next} $4 == "NS" {print $5; exit}')"
drill DS "$z" @"$pns"      # before: the record and its TTL; after: no DS in the answer
```

**The order never stops signing first.** What stops it is the deletion
of the zone's DNSSEC records, Cloudflare's `deleted` state, in which the
zone serves no `DNSKEY` and no signature
([DNSSEC states](https://developers.cloudflare.com/dns/dnssec/dnssec-states/)).
A delete of the zone's `ZoneDnssec` ends there: the provider sets the
status to `disabled` and then deletes the records
(`internal/services/zone_dnssec/` in the Terraform provider that
pulumi-cloudflare bridges). A zone whose parent holds a DS keeps
signing until the removal's TTL has run out: stopping the signing first
leaves a DS that no key matches, and that is the same outage as a wrong
one. Cloudflare refuses the deletion until the zone reads `disabled`,
which its state table ties to the DS being gone from the registrar and
not to the parent's TTL for it having run out; its own guidance waits
one and a half times that TTL after the removal before deleting the
records
([Troubleshooting](https://developers.cloudflare.com/dns/dnssec/troubleshooting/),
under "Delete remaining DNSKEY records after disabling DNSSEC").
Entering a DS waits the other way round, for the zone's server to
answer the key it is for, which at Cloudflare Registrar the scan of the
zone's own records ensures. physical/gateway-cutover.md §8.4 enters
jiahui.id's DS in that order, and reads the DS in place for any zone.

## 2. Naming hierarchy (formalizing the existing conventions)

-   **A name's suffix says its layer.** `<service>.<zone>` is a service,
    something to use wherever it runs (§5). `*.zt.<zone>` is a member's
    overlay address and nothing else. `*.h.<zone>` is a home host's own name.
    `*.front.<zone>` is the name of a
    front that several services share. `*.hosts.<zone>` holds one other
    name of a public address, the legacy VPS's `archvps.hosts`.
-   **An anchor is a name that exists to hold a public address**, with a
    low TTL, in either of those last two labels. **A public address is written
    only at an anchor**, and two clauses name where it may sit outside
    one: **at a host `kluster-ddns` maintains**, whose address is the
    machine's own (`<host>.h`, below), and **at a zone apex**, where the
    web origin is an address. In each
    zone an `Apex` row of the exposure census (§5) names
    (`conventions.routes.apex_zones`), it is an `A` and an `AAAA`
    carrying the addresses of `kluster.front`; in the parked zones it is an
    `A` at the legacy VPS. An application publishes nothing for its
    `Apex` row: the row's record is this web origin, which the `dns`
    stack derives from the row.

    The address at an apex is this installation's choice and not a limit
    of Cloudflare's. DNS allows no CNAME there, since a CNAME stands
    alone at its name and an apex holds the zone's SOA and NS (RFC 1034,
    section 3.6.2). Cloudflare takes one all the same and answers it with
    addresses, never with the CNAME
    ([CNAME flattening](https://developers.cloudflare.com/dns/cname-flattening/)).
    An alias would spare only the update of the apex's own records when
    the balancer's addresses change, which the anchor's `up` makes as
    well, and a change to one has a cost:

    -   **The answer is the same.** The web origin is proxied, so a
        client is given the edge's addresses under either record
        ([Example diagram](https://developers.cloudflare.com/dns/cname-flattening/cname-flattening-diagram/)).
    -   **No address is stated twice.** A served apex's records are
        copies of the records of `kluster.front`, made where those are
        built, and a parked zone's apex reads the constant the legacy
        VPS's anchor reads, so an apex and its anchor cannot differ.
    -   **The change leaves the apex with no address for a time.** The
        provider changes no record's type in place, and Cloudflare
        refuses a CNAME beside an address record of its name
        ([Records with the same name](https://developers.cloudflare.com/dns/manage-dns-records/troubleshooting/records-with-same-name/)),
        so the address records have to go before the CNAME is created,
        and a resolver that asks in between may hold the empty answer
        after it. Rewriting the row does not do that: a record's state
        key holds its type (`Record.resource_key`), so the CNAME is a new
        resource, which the engine creates before it deletes the old
        ones. Cloudflare refuses it, and the preview does not say so.

    The cluster's anchor:
    `kluster.front` → the NLB, an A *and* an
    AAAA because the load balancer is dual-stack and serves every port
    it forwards on both families (architecture.md §3.2, physical.md §1).
    It reads `physical`'s outputs rather than
    literals: `cluster_endpoint` and `cluster_endpoint_v6`. Dropped at
    import: `abacus.hosts` (the machine no longer exists — its
    dependents, the Abacus overlay entry and the jupyter/mc records, went
    with it). `archvps.hosts` is **not** dropped: every CNAME that still
    names the VPS targets it, and it is deleted in Wave F, before the
    VPS is cancelled (§6).

    The home site's anchor: `home.front` in the primary
    (`home.front.unlimited-code.works`) → a direct `CNAME` to
    `worker.wan.ucw.phd` (`conventions.hosts.WORKER.public_name`), where the
    Gateway `wan-gw` answers (cluster/architecture.md §3.3). It is direct
    at `conventions.ANCHOR_TTL` (300 s), with neither `A`, `AAAA`, nor
    `CAA` at `home.front.unlimited-code.works`: RFC 1034, section 3.6.2
    forbids `CAA` beside `CNAME`, and RFC 8659, section 3 follows the
    `CNAME` chain to the `CAA` (`issue ";"`) of `worker.wan.ucw.phd` (§1.1),
    while `kluster-ddns` on the site gateway maintains `A` and `AAAA` at
    `worker.wan.ucw.phd` (below).

    The state-backend micro deliberately gets
    **no anchor**: clients pin its IP (`verify-full`, SAN = IP literal)
    so the state backend's hot path never depends on this stack
    (physical/state-backend.md §3).
-   **An anchor is declared in one zone**: the primary
    (`unlimited-code.works`), for both `kluster.front.unlimited-code.works`
    and `home.front.unlimited-code.works`, as well as the legacy VPS
    anchor `archvps.hosts`. Because `home.front.unlimited-code.works` is
    a static `CNAME` to `worker.wan.ucw.phd` rather than a dynamic address
    record, `kluster-ddns` writes only to `ucw.phd` and its Cloudflare
    token reaches no record of the primary
    ([credentials.md](../credentials.md) §3). An app
    publishing in several zones gets a CNAME in each, and every one of
    them targets its front in the primary, so an address that moves
    changes none of them. The legacy VPS anchor
    `archvps.hosts` is in the primary zone alone for the same reason:
    every CNAME that names the VPS, in every zone, targets that one
    record, and it goes before the machine is cancelled.
    Declaring `kluster.front` and the apex of each zone an `Apex` row
    names, which carries its addresses, reaches across a StackReference,
    and nothing else in this stack does. Each address
    is checked where it is read: one `physical` has not published, or one that is not an
    address of its record's family, stops the run naming the output, in
    a preview and an update alike. What stands between those records and
    a value is `physical`'s own apply, and `dns` runs after it.
    Publishing the AAAA is not the same as it working — that the
    balancer answers on the address is the NLB's dual-stack
    verification (physical.md §6).
-   **A front has a name only where several public names share its
    address, and only a CNAME points to it.** `kluster.front` names the
    cluster's balancer, and `home.front` names the home site's front,
    where `library` is published (§5); both live in the primary
    (`conventions.dns.FrontName`). The dedicated VIP
    serves hath alone, which needs no DNS, so it has no name:
    the address is `physical`'s output `vip1`.
-   **`*.zt.ucw.phd`** — the overlay host block, unchanged as a
    convention (private IPs in public DNS, deliberate and existing
    practice). The label stays `zt` because it is a published DNS name
    and ZeroTier is the target system's own word; what this repository
    calls it — `conventions.OVERLAY_LABEL`, `conventions.OVERLAY_ZONE`,
    and the two functions that build the block — is our own. It is not a
    table: it is one A record per entry of the
    overlay roster, `conventions.overlay.ROSTER`, which is the same table the
    `physical` stack declares the membership from (physical/gateway.md
    §2.1). A device joins the overlay and gets its name here by one
    declaration, and a device that leaves loses both — so the legacy
    VPS's record goes when its roster entry does, in Wave F. The block
    is declared in `ucw.phd` (`conventions.ZONE_SHORT`) alone, beside
    `*.h.ucw.phd` and `*.wan.ucw.phd`, so private machine addresses stay off
    the primary zone and are published once. Nothing here crosses the
    StackReference:
    an entry carries
    the member's name and its overlay address together, so the whole
    block is code, and it is declared identically before and after
    `physical` is applied. The block sits under `zt.ucw.phd`, whereas the
    network's managed-DNS search domain is `h.ucw.phd`
    (physical/gateway.md §2.7), so an overlay member is dialed at its
    full name (`<label>.zt.ucw.phd`). Alice and bob answer such a
    name from a rule of their own (§3), one per roster entry, derived
    from the same entry as the record, so the rule and the public record
    are one name and one address whichever of them answers. A home
    client, whose resolver is alice or bob for every name, gets the
    rule's answer too, and every other device resolves the block
    through the public records.
-   **`<host>.h.ucw.phd`** (`conventions.HOSTS_ZONE`) is a home host's
    split-horizon name, for a person who dials the machine and not a
    service on it, and **never a target of a non-split public `CNAME`**.
    **Every device with a hostname has a host name under `h.ucw.phd`, from
    its lease**, served by the gateway's own resolver across the home
    networks in one domain: the VLAN and the firewall separate the
    networks, and a device that moves keeps its name (§4 item 1). **A row
    in `conventions.hosts` is for what a lease cannot give**: a shorter
    canonical label, split answers on the overlay, an ordered address
    list with overlay fallback, or a public record. A `Host` with
    `internet_ssh` (today `homelab.h.ucw.phd`) answers in public DNS with
    the home's global addresses (maintained by `kluster-ddns` below),
    while every other declared host under `h.ucw.phd` that carries an
    overlay membership (today `gw.h.ucw.phd` and
    `xps.h.ucw.phd`) publishes its overlay `A` record direct in `ucw.phd`
    (`conventions.overlay.ROSTER`), so away from home without the full
    tunnel its name resolves to its overlay address from public DNS.
    A `Host` that is neither (today `haos.h.ucw.phd`) has no public
    record, and away from home its name resolves on the full tunnel
    alone. Every declared host with an overlay membership keeps its
    `*.zt.ucw.phd` record beside it as an overlay roster member.
-   **`<host>.wan.ucw.phd`** (`conventions.WAN_ZONE`) holds non-split
    public site uplinks (`conventions.hosts.UplinkHost`, today
    `worker.wan.ucw.phd`), **never rewritten by AdGuard Home**, so public
    DNS, LAN clients, and overlay clients all receive the same dual-stack
    answer. `home.front.unlimited-code.works` is a direct `CNAME` to
    `worker.wan.ucw.phd`, and no public record is declared at
    `worker.h.ucw.phd`. Keeping non-split public `CNAME` targets out of
    split-horizon `h.ucw.phd` avoids cache contamination on caching stub
    resolvers, which share one resource-record-set cache across `CNAME`
    chains and direct lookups: if a non-split public `CNAME` pointed into
    `h.ucw.phd`, the LAN rewrite and the public uplink answer would share
    one cache key. Each declared host `kluster-ddns` maintains
    (`conventions.hosts.ddns_entries`: today `worker.wan.ucw.phd`, an
    `UplinkHost`, and `homelab.h.ucw.phd`, a `Host` with `internet_ssh`)
    follows the same dynamic-DNS rules:

    -   **`kluster-ddns` on the site gateway is the sole writer of both `A`
        and `AAAA`** (physical/gateway.md §4.2 rules 9 and 10). It watches
        kernel address changes over `AF_NETLINK` and writes Cloudflare with
        capped exponential retry delays on failure, moving `A` within
        seconds of a new WAN lease and moving `AAAA` in place with `PUT`
        when the ISP rotates the delegated prefix. If a token expires or an
        out-of-band edit drifts a record, the gateway's daily check says so.
    -   **This stack declares neither `A` nor `AAAA` at these hosts.**
        No address record may be added or imported here: Cloudflare's
        provider creates a record as a new one and reads, updates and
        deletes it by its identifier alone
        (`internal/services/dns_record/resource.go` in the Terraform
        provider that pulumi-cloudflare bridges), so a record this stack
        did not create is in no plan of it. What this stack declares at
        each such host is only the `CAA` (`issue ";"`) of §1.1.
    -   **Both records are direct.** Cloudflare proxies every address
        record of a name once one of them is
        ([Proxy status](https://developers.cloudflare.com/dns/proxy-status/#mix-proxied-and-unproxied)),
        so neither `A` nor `AAAA` is proxied.
-   **Apps are CNAMEs to a front**: `<app>.<zone>` → `kluster.front.…`,
    or `home.front.unlimited-code.works` for a row at the home's front
    (§5), declared inside the app
    component. An address of the cluster's that moves touches the
    records of `kluster.front` and of the served apexes, previewed in
    `dns`, and one of the home's is updated by `kluster-ddns` at each
    host it maintains (`worker.wan.ucw.phd` and `homelab.h.ucw.phd`);
    neither touches an application's record.
-   **A public record needs a listener and a certificate.** A public
    record is published in a zone only where a listener and a
    certificate answer for the name. A route's zone set is what serves
    the application, and the default is the primary; a name that
    resolves is a promise the origin has to keep. **No zone mirrors
    another**, and an application could not be mirrored even with DNS
    and a certificate in place: every forward-auth application shares
    one SSO cookie domain and one portal URL, every OIDC application
    registers its redirect URIs against a hostname, several hold an
    absolute origin of their own, and a federated matrix server's name
    is immutable. A second hostname for any of them is a login that
    loops or is refused.
-   **The unit is the block, and the per-zone view is derived.** A block
    is the records that appear together, in every zone of one set, and
    the zone set is the block's first column rather than a field on each
    record — a mail exchanger that had wandered into a different zone set
    is a state a per-record field would make writable, and a block header
    does not. What one zone carries is `zone_records(zone, blocks)`,
    derived in front of the zone component rather than inside it, because
    Cloudflare's API is per zone and the component is generic. It is the
    same principle as the overlay roster (one entry per member, not one
    per network object) and `Exposure` (what reachability *is*, not which
    resources it produces), and it is stated for tables generally in
    [style/pulumi.md](../style/pulumi.md).
-   **Zone sets, not copy-paste**: `conventions` names the zone sets a
    route row is declared against and a record block names in its header.
    `PRIMARY_ONLY` is the primary alone — every route's default, the
    public fronts (`kluster.front` and `home.front`), and the legacy
    VPS's anchor. `WEB_ZONES` is the zones whose
    apex and `www` are served: the primary and the website co-host.
    `PARKED_ZONES` is the pair whose apex and `www` are held and not
    served (below).
    `ALL_ZONES` is every zone the stack declares, which is what the
    program loops over: the names of the rows of `ZONES` (§1). A zone
    set only one block names is declared beside that block instead:
    `MAIL_ZONES`, the two Google Workspace domains, is in `base.py`. An
    application's row is published in the primary unless it names
    another zone, and naming one is what says that zone serves the
    application too; its records fan across whatever the row names
    (§5).
-   **A parked zone's apex and `www` are held and not served.** In
    peifeng.phd and ucw.phd they are copies of the primary's names
    addressed at the legacy VPS, answered by that machine's own catch-all
    with a redirect to the primary, and no certificate has ever been
    issued at an origin for one. No application is published in either
    zone. What each carries is the apex and `www` and the CAA set, and the
    apex and `www` go before the machine they address is cancelled (§6)
    rather than being repointed, since the cluster serves nothing at them.
    **The end state is that both apexes are dark**: an old
    link that used to land on the primary's front page stops resolving
    rather than arriving somewhere else. peifeng.phd is
    held because a domain in hand is cheaper than a domain reacquired.
    ucw.phd is in use besides: it holds the split-horizon declared hosts
    under `*.h.ucw.phd`, the non-split public site uplinks under
    `*.wan.ucw.phd`, and the overlay host block under `*.zt.ucw.phd`
    (above).
-   **A record published direct says why, at its declaration.** Every
    record of a type Cloudflare's proxy can front — A, AAAA and CNAME —
    is proxied unless it carries a reason not to be, in the record's
    `unproxied` field, and `proxied` is derived from that rather than
    written beside it. The reasons are the census's, not lore in
    comments: large uploads (photos), ports and protocols the proxy does
    not carry (the syncthing ports at `syncapi`), the home site's front,
    which is reached past the proxy (`library`), an address the edge
    cannot reach (the overlay block and the overlay `A` records of
    overlay-only declared hosts), and the anchors, each handing
    out an origin's address that the names aliased to it resolve through
    — a name is proxied when any record on its CNAME chain is, so a
    direct name is direct only while its anchor is. The zone component
    sends nothing for the reason's wording, and the dashboard's
    explanation stays the record's comment.

## 3. The resolvers: AdGuard, both instances, no sync

LAN clients must resolve split-horizon apps to their `lan` VIPs,
never the cloud path. Which clients the rewrites steer is defined in
architecture.md §3.4: those whose resolver is alice/bob for the name
asked — every LAN lease, and an overlay member that holds the tunnel and
applies its resolver, which is a home client by then (physical/gateway.md
§2.7). Service rewrites keep one home view: the overlay is a path into
the home audience and not an audience of its own (architecture.md §3.3),
so no service rewrite answers an overlay client differently from a home
one. **A declared label wins over a device's own, and a host's name,
alone among names, is answered by where the asker is.** Where a
declared host (`homelab`, `xps`) is itself an overlay member, dialing its
LAN address across the full tunnel creates an asymmetric flow through
the gateway (physical/gateway.md §2.2). Alice and bob therefore split
such a host's answer on `conventions.overlay.SUBNET`:

-   **Stationary hosts on the overlay (`homelab`, `conventions.hosts.Host`)**:
    clients outside the overlay subnet (`client=~10.144.0.0/16`) receive
    the host's home IPv4 and EUI-64 ULA; clients inside it
    (`client=10.144.0.0/16`) receive the host's overlay IPv4 alone
    (answering `AAAA` with an empty `NOERROR`).
-   **Stationary hosts off the overlay (`haos`, a `conventions.hosts.Host`
    with no `overlay`)**: clients on every network receive the host's
    home IPv4 and EUI-64 ULA without a client scope. A device on the full
    tunnel reaches it as a home client does. From away that is by IPv4,
    the one family the tunnel carries, and a client that dials the ULA
    first meets what it meets for every service's name
    (cluster/architecture.md §1.3).
-   **Roaming hosts (`xps`, `conventions.hosts.RoamingHost`)**: clients
    outside the overlay subnet (`client=~10.144.0.0/16`) receive the
    host's reserved home IPv4 addresses in declared order followed by
    its overlay IPv4 as fallback when away, for a client that is itself
    on the overlay (physical/gateway.md §4.2 rule 11) — wired dock
    (`192.168.80.169`), built-in Wi-Fi (`192.168.80.6`), then overlay
    (`10.144.175.24`) — and no `AAAA` (empty `NOERROR`), because both
    home interfaces run `stable-privacy` IPv6 rather than modified
    EUI-64; clients inside the overlay subnet (`client=10.144.0.0/16`)
    receive the overlay IPv4 alone.
-   **Uplink hosts (`worker`, `conventions.hosts.UplinkHost`)**:
    rewritten only at `<label>` and `<label>.h.ucw.phd` (`worker` and
    `worker.h.ucw.phd`), where clients on every network receive the
    host's fixed site IPv4 (`192.168.70.10`) without a client scope and
    empty `NOERROR` for `AAAA` (the cluster VLAN carries no ULA, and the
    worker holds no overlay identity). Its public name under
    `wan.ucw.phd` (`worker.wan.ucw.phd`) carries no rewrite, so alice
    and bob forward it to their upstream resolvers over DNS-over-TLS.
-   **The gateway (`gw`, `conventions.hosts.FixedHost`)**: clients on
    every network receive the proxy's address (`10.0.5.180`) first and
    the gateway's own container-VLAN leg (`10.0.5.1`) second, so HTTP
    lands on the proxy's redirect to the console while SSH falls through
    to the gateway's shell (physical/gateway.md §1).

Reserved labels (`wpad`, `wpad.h.ucw.phd`) are answered `NXDOMAIN` so no
LAN or IoT device lease can claim them under `h.ucw.phd`. The AdGuard
pair (alice/bob) lives on the UDM, and this stack declares each
instance's whole configuration, the split-horizon rewrites among it.

-   **Mechanism: one dynamic resource per instance over the
    administration API**, applied **directly to both instances**
    (`src/kluster/providers/adguard/`). Each instance's
    `AdGuardConfiguration` holds its whole configuration, a section per
    subsystem: the rule list, the DNS server with its protection switch
    and access lists, the filtering switches with safe search and
    blocked services, the filter lists, the persistent clients, and the
    query-log and statistics settings. Every key the API can set belongs
    to exactly one section, apart from those left undeclared below. A
    `diff` calls no instance, so a preview costs neither resolver
    anything; a `read` dials, and reports what the instance holds as the
    inputs, so a refreshing preview renders a hand edit as a property
    diff on its section; and a create or an update converges — it reads
    the instance and writes each section that differs from what the
    instance holds, whole, so an instance that already holds the
    declaration is written nothing, and an update also repairs a hand
    edit its diff did not name. What a dynamic provider is, and the
    rules a `diff` here obeys — among them that its two property bags
    are not symmetrical, so the comparison names its keys instead of
    walking a bag — are [framework/pulumi.md](../framework/pulumi.md)
    §5. The instances' login is that section's provider credential:
    `adguardUsername` and `adguardPassword` on this stack, read in the
    provider's own `configure` and declared by no resource, so no
    resource carries it into state. It is an admin login because
    AdGuard has no scoped API token, and that residual is on record as
    M6 (cluster/security-audit.md). A rotation is visible all the same —
    the resource is stamped with the door it was written through, the
    endpoint and a short digest of the login — so the preview names
    what changed. Each operation that dials an instance classifies it
    once, before it sends the login, so a wrong password costs one
    refused login per instance, against an instance that blocks the
    caller for fifteen minutes after five.
-   **No two instances restart their DNS listeners at once.** A write
    of the DNS server's settings restarts that instance's listener, and
    any converge may make one, so on every update each instance's
    configuration waits for the instance before it in
    `conventions.gateway.RESOLVERS`: the LAN keeps resolving through
    whichever instance is not restarting, which is the rule `physical`
    keeps for the resolvers' machines too. A resolver whose
    configuration failed therefore holds the next resolver's
    configuration until the next run (physical/gateway.md §3).
-   **The rule list is generated, and written whole.** No rule on
    either instance is written by hand: every line of the list is
    rendered by `rewrites.user_rules`, a header saying the stack
    declares it and then each block under a comment naming its source —
    the exposures' split-horizon rewrites, the declared hosts
    (`conventions.hosts.HOSTS`), the permanent host aliases (`nas`),
    the reserved names (`wpad`), the overlay members (§2), the
    gateway's own names at its proxy, the legacy names while their
    census has a row (§4 item 3), the transitional `home.arpa`
    rows retiring with `home.arpa` (§4 item 1), and the names blocked for
    the PS4 by rules of our own (`resolver_settings.SONY_NAMES`). Each
    instance's `AdGuardConfiguration` owns the list and replaces it in
    one request, so a line added, edited or reordered in the UI is
    drift. **A name is answered by one block**: the blocks come from
    different censuses and meet only in that rendering, which refuses a
    name a second block answers too, whatever its answer; an `Nxdomain`
    row also refuses any sibling rule for its name within the same
    block. An instance
    answers with every rewrite that matches, and a name with two sources
    would stay answered by one after the change that deletes the other:
    a cut that gives a route its `Bare` label and leaves the legacy row
    that answers the label at the proxy is refused rather than rendered.
    A rewrite or `Nxdomain`
    takes the exact anchor, `|name^`, so a bare label answers for
    itself and not for a top-level domain of its spelling; a rewrite's
    record type is its answer's, with `,client=<cidr>` or
    `,client=~<cidr>` when the row carries a `ClientScope`; and no rule
    narrows the query type, so a rewritten name answers every other type
    with an empty `NOERROR` and no query for it leaves the instance. An
    `Nxdomain` row renders `|name^$dnsrewrite=NXDOMAIN`. The **rewrite
    list**, the instances' other mechanism, is not used: the declaration
    holds it empty and switched off, a row added by hand is drift, and
    the list is refused before it is written while such a row stands.
-   **What is blocked is in lists that somebody else keeps**
    (`resolver_settings.FILTERS`), and each instance downloads its own
    copy of each that is turned on once a day. Beside them the rule list
    blocks for the PS4 a few names of Sony's that are known to be missing
    from them, each until they hold it. All the lists but one are of
    AdGuard's registry, and hold for every client. The other is the
    gateway's proxy's, of Sony's names for the PS4 (physical/gateway.md
    §1.7). A daily download that fails leaves the copy that the instance has. A
    list that is added is downloaded before the instance answers, and
    refused where that fails. The `up` goes on to the other lists, then
    fails naming each refused one, and is run again once those can be had,
    which writes what is left and nothing twice. A list whose server takes
    the connection and never answers is no refusal: the `up` stops at it
    after five minutes, and the lists after it wait for the next run. Once a
    list has been refused, the run takes no other out of force, since the
    refused one may be its replacement. What such a run wrote stands on the
    instance and not in the record. So a change that is taken back instead
    is undone by `ci-stack dns up --refresh`, and not by the deploy of the
    revert, which finds the record as it was and plans nothing.
-   **The lists are written last**, after the clients and the rule list,
    neither of which refers to one. So an instance set up afresh while a
    list is refused answers the home's names all the same, and lacks that
    list alone. Where one change takes a name out of our own rules and adds
    the list that holds it, the name is answered until that list is there.
-   **A list meant for one client reaches the instances through the
    gateway's proxy**, which lets names alone through and puts the client
    on each line. A list holds for every client that its lines do not
    narrow, no setting of the instance narrows it, and a published one
    names no client of ours.
-   **The PS4 is the one persistent client**
    (`resolver_settings.CLIENTS`), so its queries stand in the log under
    its name. AdGuard Home's own `playstation` service is blocked for it,
    which comes with the release and holds some names that the proxy's
    list does not. The client, the list and our own rules all name its two
    IPv4 addresses, `conventions.PS4`, since an instance sees no MAC
    address of a client on another network. **So an instance answers what
    the PS4 asks it over IPv6 as anybody's**, since none of them names the
    address that it comes from, and the gateway is what keeps such a query
    from it (physical/gateway.md §4.2 rule 12).
-   **What stays undeclared, and why.** The statistics and the query
    log are what the instance measures (their settings are declared);
    TLS is unused, since caddy terminates TLS for the instances' names
    (§4 item 4); DHCP is off, since every VLAN's leases are the
    controller's (§4 item 1); the UI's language, theme and session
    settings change no answer; and what the instance generates — list
    contents, ids, client UIDs, runtime clients — is regenerated by
    running it. The admin account is not a setting at all: no endpoint
    lists, changes or deletes one, and only the first-run setup makes
    one.
-   **Owned by this stack, not by `apps`.** Split-horizon is DNS, and
    the AdGuard pair is on the UDM: putting the resolvers'
    configuration here keeps the LAN reachability requirement — the
    ZeroTier join, the host route to each instance its join installs,
    and their availability as a dependency of every CI run that touches
    the stack — off the busiest stack in the repo and on the quietest
    one. `apps` then needs no LAN access at all.
-   **No synchronizer runs between the instances.** With every
    API-settable key written to both, a synchronizer carries nothing the
    stack does not write, and it would be a conflict source: it would
    overwrite bob's configuration with whatever alice held
    ([sources-of-truth.md](../sources-of-truth.md), note N2).
-   **A rebuilt instance is set up by this stack.** An instance whose
    state directory holds no `AdGuardHome.yaml` starts in **first
    run**: it answers no DNS, serves only its setup wizard, on port
    3000, and holds no account. Only the wizard's `install/configure`
    makes an account, so the instance's `AdGuardConfiguration` calls
    it with the stack's own login and the listen addresses it declares,
    and its converge then writes the configuration. A refreshing run
    reads a first-run instance as holding no configuration, so its
    refresh drops the resource and its update creates it again, setting
    the instance up first; a plain `up`,
    which is CI's deploy, reads no instance and so cannot notice one,
    and the `ci-dns` identity reaches the API's port alone
    (physical/gateway.md §2.3). The run that sets an instance up
    therefore goes from the checkout that holds `.credentials/`
    (physical/gateway.md §3). `physical` gives a resolver machine no
    configuration file (physical/gateway.md §1), so a new or rebuilt
    instance is in first run when it first starts, and every setting it
    is configured with comes from this stack.
-   **The account is the setup's, so a rotation is a reset.** An
    instance keeps the account its setup made, and no endpoint changes
    it: rotating the login, or recovering an instance whose account is
    not the stack's, takes a reset of each instance in turn — its
    `AdGuardHome.yaml` moved aside, its machine restarted — in the
    passes physical/gateway.md §3 gives, and no `up` may record a new
    login before the last of them. A rotation recorded without the
    reset is refused at the converge's classification, one refused
    login per instance, and nothing is written.
-   **Placement**: rewrites are emitted automatically for every row
    with a home side — `lan`, answered at the LAN VIP, or `media`,
    answered at the media VIP, with or without a public side, and a raw
    port's VIP host (§5) — so an app cannot forget its rewrite because
    it never writes it by hand. Crossing a stack boundary does not
    weaken that: an app's exposure is **plain data** in a module both
    stacks import (`kluster.conventions.routes`), so `apps` builds its
    routes from it and `dns` builds the rewrites from the same rows. A rewrite's
    answer is an address, or a name under the hosts' zone (`h.ucw.phd`)
    answered as a CNAME, which the instance resolves through the
    gateway's own resolver without applying its rules again: a target
    outside `h.ucw.phd` cannot be built, and no target may be a name a
    rule answers. One edit, two stack diffs, both previewable — rather than
    one edit and a second stack to remember. LAN ULA AAAAs are
    emitted alongside, and the ULA has to answer, since a client may
    dial it first (architecture.md §1.3).
    The overlay host block (§2) is rewritten the same way from the
    other census it is derived from: one rewrite per entry of
    `conventions.overlay.ROSTER`, `<label>.zt.ucw.phd` answered with
    the member's overlay address — never a `lan` VIP, since these names
    are hosts and not routes — and IPv4 alone, because the overlay is
    IPv4-only and the block's public record is an A.
-   **A pod reaches the portal's name where a home client does.** An
    OpenID Connect client's server calls the portal by its public name
    to finish a sign-in, since the issuer it validates is that name. The
    cluster's DNS holds no rewrite: it answers a pod's lookup of a
    Service by its name in the cluster, and passes a public name on to
    the public resolvers, Talos' defaults on the worker, which a pod at
    home reaches only through the uplink, as it does the proxy's edge
    their answer names, since the portal's row is proxied. So the portal's
    row has a home side on `lan`, without which its component refuses
    it (`conventions.sso.portal_row`), and every pod that serves a client
    carries a host alias of the issuer's name at the answer this stack's
    rewrite gives the name, the `lan` VIP in both families
    (`conventions.sso.issuer`, `kluster.components.apps.issuer_aliases`).
    The alias follows the rewrite through the cut: while the legacy VPS
    holds the portal's name, neither answers it.
-   **Where each instance is reached is derived, not configured.** The
    stack reaches the instance over plain HTTP at its address on the
    container VLAN: the API at the port
    `conventions.gateway.ADGUARD_API_PORT` names — the same constant the
    caddy vhost that proxies the instance, the setup's listen address,
    and the overlay flow rule that admits a `dns` run all meet on — and
    the setup wizard at `conventions.gateway.ADGUARD_SETUP_PORT`, the
    appliance's own. The overlay carries no route to that address: a run's join
    installs one through the gateway for itself (framework/ci.md §2).
    There is no endpoint key to set, and therefore nothing for a
    stale one to disagree with; `Pulumi.dns.yaml` carries the AdGuard
    login and nothing else about the pair. Dialing the instance's own
    public name instead would have the runner resolve a name that only
    a split-horizon rewrite answers, which is the thing the run is
    declaring.
-   **A resource is identified by its instance, not by its address.**
    `dns` declares one `ResolverConfiguration` component per entry of
    `conventions.gateway.RESOLVERS`, named after that entry and handed
    the one configuration both instances share, and every resource
    id and logical name under it is built from the entry's name —
    never from the address. Re-addressing an instance is then an
    update that writes nothing, rather than a replacement of every
    resource at the old address. The general rule is
    [style/pulumi.md](../style/pulumi.md)'s.

## 4. LAN DNS: three name planes

LAN-side naming is absorbed into the same design, split by what each
plane names:

1.  **Hosts' zone — `h.ucw.phd`**: every device with a hostname on the
    home networks gets `<hostname>.h.ucw.phd` from its DHCP lease,
    served by the UDM's own resolver; alice and bob forward `h.ucw.phd`
    to `10.0.5.1` (`resolver_settings.FORWARDED_ZONES`). One domain
    covers the home networks: the VLAN and the firewall separate them,
    and a device that moves keeps its name. Declared hosts
    (`conventions.hosts`), permanent host aliases (`nas`), and reserved
    labels (`wpad`) are answered by alice and bob ahead of forwarding
    (§3): a declared label wins over a device's own, host aliases answer
    directly as their target host (never by CNAME, since AdGuard
    resolves CNAME targets upstream without re-applying its user rules),
    and `wpad` answers `NXDOMAIN`. **A bare name means what
    `<name>.h.ucw.phd` answers, at home and on the tunnel**: every
    declared host, host alias, reserved label, bare route, and bare
    legacy vhost is emitted under both `<label>` and `<label>.h.ucw.phd`,
    so a client asking bare and a client appending the search domain
    receive the same answer. An `UplinkHost` (`worker`) follows the same
    rule on the LAN — rewriting `worker` and `worker.h.ucw.phd` to its
    site IPv4 — while leaving its public uplink name (`worker.wan.ucw.phd`)
    outside AdGuard rewrites so alice and bob forward it to their upstream
    resolvers over DNS-over-TLS. Transitional rows keep retiring `home.arpa`
    and `iot.home.arpa` names resolving while clients move to
    `h.ucw.phd`: declared hosts' old names (`aetf-arch-homelab.home.arpa`,
    `homeassistant.iot.home.arpa`, `dmse.home.arpa`,
    `aetf-arch-xps.home.arpa`, `nas.home.arpa`) answer directly as their
    target host, bare routes and bare legacy vhosts keep a `.home.arpa`
    row, and undeclared devices CNAME to `<device>.h.ucw.phd`.
2.  **Service plane — public-zone names, resolved via AdGuard**:
    every LAN-reachable service uses its *public* hostname
    (`<app>.<zone>`); AdGuard rewrites (§3) steer LAN clients to the
    `lan` VIP, a device holding the overlay's tunnel among them
    (architecture.md §3.4). The home-only names sit directly under the
    primary, resolved through alice and bob on every tunnelled client
    that routes the primary zone or all queries to them
    (physical/gateway.md §2.7).
    **LAN-only services are rewrite-only**: the row yields
    the AdGuard rewrite (from `dns`, §3) and the `lan-gw` route (from
    `apps`, §5) but *no* Cloudflare record — public resolvers see
    NXDOMAIN, while cert-manager DNS-01 still issues real certificates
    for the name (challenge records don't require the name itself to be
    published). Issuance for these names is **per-zone wildcard
    certificates**, not per-name: every issued certificate lands in
    public Certificate Transparency logs, and per-name issuance would
    republish exactly the LAN-only service census that rewrite-only just
    hid. The zones the cluster issues for are its **served zones**: the
    primary, served by definition, since the cluster's own endpoints are
    names under it, and every zone a route or an apex of the exposure
    census names, held or not (`conventions.routes.served_zones`). Each has one certificate,
    for the apex and the wildcard together, from the cluster's one
    issuer, so a row in a new zone is a new certificate in the preview
    that shows the row (cluster-infra.md §2). The DNS-01 token
    cert-manager answers the challenges with is minted for the same set
    of zones ([credentials.md](../credentials.md) §3).
    **A raw port that serves its own TLS is the exception, by kind**:
    no Gateway terminates its TLS, so no zone's wildcard reaches it,
    and the wildcard's key stays with the Gateways rather than in a pod
    that needs one name of it (credentials.md §1 rule 4). Its
    certificate is its own, from the same issuer, for each name it is
    dialed at (`components.apps.exposure.dialed_names`). That
    certificate is issued per name, so the names it carries are in the
    logs and are therefore public. For a home-only name, the logs show a
    name with no public record and no address, which reaches nothing.
    Today's instances are the discovery server and emailproxy; every
    row the Gateways carry stays under its zone's wildcard.
    **Such a port takes no name published at the home site's front**: an
    authority asked for the name follows its `CNAME` chain through
    `home.front.unlimited-code.works` to the `CAA` set of
    `worker.wan.ucw.phd`, which admits none, so the certificate is never
    issued (§1.1).
    The census does not refuse the pair, a `Port` whose `Vip` names the
    host of a `Route` at `SiteForward`.
3.  **`lan.ucw.phd` retires.** Its two historical roles are both
    superseded: split-horizon duplicates collapse into the rewrites on
    the public names, and LAN-only names become rewrite-only names in
    the public zones (with proper TLS, which `lan.` names never had
    cleanly). No entry of the zone is left: its census,
    `conventions.gateway.LEGACY_VHOSTS`, is empty, so every name under
    the zone gets the public answer, NXDOMAIN, rather than reaching the
    proxy. A row there, which only the way back of Wave D would restore
    (physical/gateway.md §1.5), is answered by a rule in the resolvers'
    list (§3), its name under the zone at the proxy's address, and the
    bare label with its `h.ucw.phd` form beside it where the proxy
    answers the bare label too (plus a transitional `.home.arpa` row
    while `home.arpa` retires).
4.  **Gateway-local TLS stays gateway-issued** (decided 2026-08-23).
    The UDM caddy's vhosts (UniFi console, AdGuard UIs) follow the
    same naming move — their `lan.ucw.phd` names become rewrite-only
    names in the public zones — but caddy **keeps issuing its own
    certificates** (DNS-01 with its own zone-scoped Cloudflare token,
    a device secret, cluster-infra.md §1.1) rather than
    consuming cert-manager's: the gateway's TLS must keep renewing
    when the cluster is down or mid-rebuild, and pushing certs from
    the cluster to the device would invert that survival dependency.
    Same wildcard discipline as item 2 (CT hygiene), and one site
    block for `*.<zone>` with the three vhosts matched inside it — so
    one certificate, for one identifier set. **The gateway asks for
    the wildcard alone and never the apex**: Let's Encrypt counts its
    duplicate-certificate limit by identifier set across accounts, so
    two issuers requesting the same set share one weekly window and a
    crash-looping renewal on either side can lock the other out. The
    cluster's issuer serves the apex publicly and its certificate
    carries apex and wildcard together; the gateway serves none of
    those public names, so the way to keep the two sets apart is for
    it to ask for less.

Which anchor a client of these names verifies against, the gateway's
vhosts included, is [credentials.md](../credentials.md) §5.

## 5. The exposure declaration, and its one helper

> **The declaration, its helper and the records are built.**
> `conventions.routes` holds the types and the census, `EXPOSURES`, and
> the `dns`, `physical` and `k8s-base` stacks read it. `expose`, on the
> `apps` stack's application base, emits everything below. The
> `apps` program wires the mail relay, which has no row; the portal
> and Wave A2's applications, whose rows are cut, so `apps` publishes
> their records: the blog's `www` among them, while its apexes publish
> no record, since each is the web origin's (§2, §6); hath, which
> serves from the cluster, and whose one row is a raw port at the
> dedicated node's address and publishes no record; and Wave B's
> applications: a relay to each of Home Assistant, the UPS card and
> thread-dashboard, the doors, golinks, emailproxy and spoolman. Of
> those, `ups`, `thread` and `go` are on `lan` alone, and so is
> emailproxy's raw port, dialed at `imap`, so `dns` rewrites each name
> to the `lan` VIP, with the bare label `go` and `go.h.ucw.phd` beside
> it (plus a transitional `go.home.arpa` row), and `lan-gw` redirects
> the bare label to the full name; and `haos`, `spool` and the doors' `game` and
> `games` are cut, so `apps` publishes their records and `dns` rewrites
> `haos` and `spool` to the `media` VIP. Beside the waves' it wires the
> memory service, whose one row, `memory`, no legacy record holds: it is
> on `internet` alone, so `apps` publishes its record, and home takes
> the public path. Of no wave either is the library, whose one row,
> `library`, is the one at the home site's front: `apps` publishes its
> record, direct, and `dns` rewrites nothing for it, so a client at home
> takes the public records too. Cut too is `mon`, the row
> `k8s-base` declares Grafana's route from: `k8s-base` publishes its
> record, and `dns` rewrites it to the `lan` VIP. The doors' apex in
> `jiahui.love` publishes no record: it is that zone's apex record,
> which `dns` holds at the balancer's addresses (§2, §6). Of Wave C,
> the program wires immich and jellyfin, whose `photos` and `tube` rows
> are cut, so `apps` publishes both records, `photos` direct and `tube`
> through the proxy, and `dns` rewrites `photos` to the `lan` VIP and
> `tube` to the `media` VIP; and shoko, on `lan` alone, whose name `dns`
> rewrites to the `lan` VIP and which publishes no record. Jellyfin's
> discovery port is heard, so it has no name. Of Wave D, it wires
> qbittorrent and seedwatch. No legacy record holds qbittorrent's `bt`,
> so it is not held: `apps` publishes its record, through the proxy, and
> `dns` rewrites it to the `lan` VIP. Its peer port, at the worker's own
> address, has no name. `seedwatch` is on `lan` alone, so `dns` rewrites
> it there and nothing publishes a record.

**An application has one `Exposure`, and it has two dimensions** —
the two questions deploying an application answers
(cluster/architecture.md §3.6). *Which audience* is three peer fields,
`internet`, `lan` and `media`, the same fields on every row where they
mean something. *How* is the row's type:

| Row | What it is | `internet` | `lan` | `media` |
| --- | --- | --- | --- | --- |
| a `Route` | HTTPS by name, in each zone it names, with an optional gate | `Proxied`, `Direct` with its reason, or `SiteForward` | `Rewrite`, `Bare`, or `Ungated` with its reason | `Rewrite`, or `Ungated` with its reason |
| a `Passthrough` | TLS the pod terminates, on 443, by name, in the primary | `Direct` | `Rewrite` | `Rewrite` |
| a `PortRedirect` | HTTPS on 443, by name, in the primary, answered with a redirect to the same name at a raw port of its exposure | `Direct` | `Rewrite` | `Rewrite` |
| an `Apex` | a website's apex, in each zone it names | set by the type, its address the web origin's (§2) | none | none |
| a `Port` | a raw port, at a Gateway's address | `Balancer`, with the names it is dialed at, `Dedicated` or `SiteForward` | `Vip`, with its name, or `Heard` | `Vip`, or `Heard` |

A field that is set puts the row on one Gateway of that audience
(`conventions.GATEWAYS`): `lan` on `lan-gw`, `media` on `media-gw`, and
`internet` on the one its value names. The field's type carries what
only that audience and that way of reaching it mean, so a combination
that means nothing cannot be written: a reason to publish direct is a
value of `internet` alone, a gate a field of a `Route` alone, a reason to
leave it off a value of a home field on a `Route`, a bare
name a value of `lan` on a `Route`, a heard
side a value of a home field on a `Port`, and a row at the cluster's
front and the home's at once is two values of one field. The rule
behind the shape is style/pulumi.md's ("Data").

**The value of `internet` says which front the internet reaches the row
at.** `SiteForward` is the home site's, the worker's own addresses,
which a client reaches past every cloud node and past Cloudflare: a
`Route` is answered there by `wan-gw`, behind the row's gate, and a
`Port` by its Service, beside that Gateway. Every other value is the
cluster's front, where `internet-gw` answers a `Route`, and `Proxied` and
`Direct` say whether its record is behind the proxy. So no row is behind
Cloudflare and at the home at once, and a `Route` at the home's front has
no route on `internet-gw`: a request for its name that reaches a cloud
node is answered `404`.

**A `Route` that names its `paths` is answered at those, and at its
`parts` (below), and nowhere else**: each path matched whole, on every
Gateway it is on, gated or not, and any other path answered `404`. It is
for an application whose server answers something the row is not to
publish: the memory service's names the endpoint it is called at and the
document that says who issues its tokens, and leaves out its health
answer. A row that names none is answered at every path.

**A path of a name that another Service answers is said in the row, and
stands where the rest of the name does.** It is one of the `parts` of the
`Route`: a path and all under it, by whole segments, so `/api` takes
`/api`, `/api/` and `/api/v1`, and leaves `/apis` to the row's own server.
The application's component names the Service of each part beside its own,
and `expose` refuses a set that is not the row's. A part is one more rule
in each of the row's routes, with the filters of the rest: behind the
row's gate where the row has one, and open where the rest of the name is
open.

-   **What the row says of a request, it says of a part's too.** So a row
    that holds a request open has its parts held to their errors alone as
    well, since the readings find such a route by the namespace of its
    Service, and leave out every route of that namespace.
-   **`paths` is what the row's own server answers**, and the parts are
    answered beside them. A path under a part is refused there, and so is a
    part under another, so the row gives no request two servers.
-   **Its requests are counted under the Service that answers it**, since
    the readings count by the Service a request is forwarded to
    (`kluster.lib.monitoring.readings`). So each server has its errors and
    its latency to itself, and an alert names the one it is about, as
    `<namespace>/<service>:<port>@<gateway>`.

**Of a part and the rest of the name, the part takes a request that is
under it.** The Gateway API gives a request to the longest prefix it
matches, and Cilium hands Envoy the rules in that order. Envoy normalizes
the path before it does anything else with the request: as Cilium builds
it, it decodes an encoded letter, digit or dot, resolves `.` and `..`, and
reads `\` as `/`, and it leaves an empty segment and an encoded slash as
they are. What it normalized is what the server gets. For a part at
`/api/v2` of a row that names no `paths`:

| Answered by | The path the client sends |
| --- | --- |
| the part's server | `/api/v2`, `/api/v2/`, `/api/v2/info`, `/api/./v2`, `/page/../api/v2`, `/%61pi/v2`, `/api/v2/..%2Fpage` |
| the row's own | `/api/v2x`, `/API/v2`, `/api//v2`, `/api%2Fv2`, `/api/v2%2Finfo`, `/api/v2/../page`, `/api/v2/%2e%2e/page` |

**A part says who answers a path, and guards none.** A server may read an
empty segment or an encoded slash as a plain one, and so answer a path of
its own that the declaration gives to the other. Where the row has a gate,
it stands before both servers alike, and asks for such a path as for any
other. Where the row has none, each server guards itself at every path it
has.

**What a type cannot say is refused where the row is constructed**, so
the module holding a census that breaks it does not load: a row that sets
no audience, and an `Exposure` with nothing in it; an `Ungated` side on a
`Route` with no gate, or whose gate would then stand nowhere; `lan` and `media` on
one row, since a name has one rewrite and the media VIP already answers
every home network the LAN VIP does; two `Route`s in one `Exposure`, one
on `internet` alone and one on a home Gateway alone, held or not, which
is one service under two names; a `device` beside anything but
`Route`s, held or not, since its relay forwards to one port; a heard
side on a port not served on UDP alone, since a packet is what is
heard; a `PortRedirect` whose port is no TCP `Port` of its `Exposure` that
serves every Gateway the redirect is on at the redirect's host — at the
balancer for `internet`, at a `Vip` of that host for a home side —
since its client would be sent to an address that does not serve the
port; a path or a part of a `Route` that no route of the Gateway API
matches, one that is named twice, a part that ends in a slash, and a path
or a part under a part of the same row; an empty reason, an empty zone
set, and a host that is empty or `@`.

**What is a relation between rows is an invariant of the census**, held
in `tests/test_conventions.py` against the census and against a census
that breaks it: each zone a row names is declared by the installation;
a port is claimed once on each front, the Gateways' ports
(`conventions.GATEWAY_PORTS`) counted on every front;
a row is held exactly while a legacy record holds its name (below); and
**one host, one answer** — rows that share a host publish one record and one rewrite,
so they agree on both. A raw port's `Host` shares a name only with a
row published `Direct`, since a proxied record would hide the raw port
and the home's front does not serve it, every home side on the name
answers at one VIP, and any other shared name is refused. The discovery server's `syncapi` is the case it
exists for: the peer port, the discovery server's `Port` and its
`PortRedirect`, one direct record, the redirect's, and one rewrite to the
LAN VIP. **The census with every `Held` taken off holds too**: a held
name publishes nothing, so two exposures that will both publish it pass
every other check until the cut, and the census tests take each wrapper
off and hold that census to one exposure per name and one answer.

**A service reachable from home and from outside has one name.** Outside
it resolves to the public address; at home the rewrite resolves the same
name to the VIP of the home Gateway its row is on, and the client never
sees the difference, which is what a rewrite is for. A row on `internet`
alone takes the public path at home under the same name, to the
cluster's front or the home's as its value says. A `Route` has
one `host`, and its audiences are fields of that row, so one name is what
a row says by default; a second name takes a second row, and the
constructor refuses the pair. No row keeps a `lan.ucw.phd` name (§4).

**A client that names a raw HTTPS port's server with no port is
answered on 443, by name, with a redirect to that port.** That is a
`PortRedirect` row beside the `Port`: on each Gateway it is on, the
Gateway ends TLS on the zone's wildcard certificate and answers every
request with a `308` to the same name at the port, path and query kept,
forwarding to nothing and asking no gate. A client certificate is
presented on the raw port's leg alone, where the pod asks for it. It is
how the discovery server keeps the address every device holds,
`https://syncapi.<primary>` with no port
([rfc-008](../rfc/rfc-008-workload-migration.md) §4.1,
[Aetf/kluster-ops#723](https://github.com/Aetf/kluster-ops/issues/723)).
The row stands in for a `Passthrough`, which Cilium cannot serve beside
the zone's wildcard listener, and becomes one when the pinned Cilium can
(the comment on its pin in `versions/k8s-base.yaml`).

**A gate is the row's, and stands on every Gateway the row is on.** It is
the `gate` of a `Route` — the portal's session, or HTTP Basic for a
client that cannot follow a redirect — declared on the row, so the census
says which names are gated (cluster-infra.md §2). A browser at home signs
in at the portal's own name, whose row has a home side, so signing in there
needs no uplink. A row at home alone may have a gate,
which is what a page there with no sign-in of its own takes, as
`seedwatch` does.

**A home side that stays open says why.** Its value is then `Ungated`, with
the reason, as `Direct` holds the reason a name is published past the
proxy. It is for a client that can neither follow a redirect nor present
an account at the portal: `spool`'s is open to the printer, which has none,
and `bt`'s to the applications that sign in at the server itself.
`internet` takes no such value, so a gated row is gated there always.

**A password stops at the gate, and a browser's session does not.** Behind
the gate a row's routes take the `Authorization` header off, with no
exception, so the application is not handed the password of a client that
signed in by Basic (cluster-infra.md §2). A browser's session at the portal
is one cookie for the whole zone, which the browser sends to every name of
it. Each application there is sent it beside the cookies of its own, gated
or not, and that is as intended ([threat-model.md](../threat-model.md) §4).

**Whether a name is gated and how its record is published are
independent**: the gate is a filter on each of the row's routes, which
asks the portal whichever way a request reached the Gateway, so a row
published `Direct` or at the home's front takes a gate as a `Proxied` one
does, and what reads the one never asks the other.

**A held row is the legacy VPS's until its cut.** `Held` wraps a
`Route`, a `Passthrough`, a `PortRedirect`, or a raw port's `Host` while a
record of this stack still points its name at the legacy VPS: by the
VPS's address or its anchor (`legacy.IP_ARCHVPS`,
`legacy.ANCHOR_ARCHVPS`), in an application's block of `legacy.py` or
in the parked zones' web origin. A held
row's route attaches to its Gateways and publishes no record and no
rewrite, and neither does a VIP host that a held row shares, so the
name keeps resolving where the legacy VPS publishes it while the new
application is verified (§6). It still counts toward the served zones,
since that verification needs the zone's certificate. The relation is
the invariant above in both directions: a row on `internet` is held if
and only if such a record holds its host in one of its zones, and a row
on a home Gateway alone publishes no record to collide with and is
never held. An `Apex` has no held state: adding the row is itself what
moves the apex of each zone it names to the balancer (§2), so any other
address record of that apex is deleted in the same change: a zone
refuses two records under one state key (`ManagedZone`). The `Held`
wrapper leaves with the last such record, and the class, the branch in
each derivation that reads it, and its invariant go with it, with no row
changing shape.

**Every rewrite derives from the rows** (`rewrites.rewrites`, §3). A
row by name with a home side is rewritten to that
Gateway's VIP in each zone it is published in, and `Bare` adds the bare
label and the label under `h.ucw.phd`, the hosts' zone (§4 item
1), plus a transitional `.home.arpa` row while `home.arpa` retires. A
client that resolves a single label only under its search domain,
as `systemd-resolved` does by default and Windows does over DNS, asks
for the `h.ucw.phd` spelling while still sending the bare label as its
`Host`. `lan-gw` has a single plain HTTP listener on the bare label and
redirects it once to the full name over HTTPS. That
redirect's `Location` carries `:443`, as the Gateways' redirect off
plain HTTP does, until the Cilium pin carries cilium/cilium#49888. A
raw port's `Vip`
rewrites its host in the primary to its Gateway's VIP, and a heard side
has no host and no rewrite: its client never dials a name, and a relay
on the host carries what it hears to the VIP
([rfc-008](../rfc/rfc-008-workload-migration.md) §4.1). Both families
are written.

**Every record derives from the rows** too. The names come through
`conventions.routes.public_names`: a row on `internet` publishes a
CNAME in each zone it names, to the cluster's front, proxied, or direct
with the reason `Direct` carries, or to the home's front
(`home.front.unlimited-code.works`, §2), direct. A raw port's `Host` publishes one to
the cluster's front, direct, in the primary. The home's front is not
behind the proxy and a raw port cannot cross it, so neither row states a
reason. An apex's record is the web origin (§2), in the
zones `conventions.routes.apex_zones` reads off the `Apex` rows. A row
published direct, and every record it
aliases, holds the chain relation of §2, and the website co-host
carries no name of the primary's applications, from a row as from a
block (`tests/test_dns_records.py`). The certificates follow
`served_zones` (§4): the zones of every `Route` and `Apex`, held or
not, and the primary; a `Passthrough` and a `Host` take none, and a
`PortRedirect` is answered on the primary's.

**`expose(exposure)` is the one helper**
(`kluster.components.apps.exposure`, which the app component base
re-exports), and it takes the application's `Exposure`
from the census, not a host string a reader would have to match against
the census by eye — so an application publishing a name `dns` never
rewrites cannot be written. From that it emits the coherent set: an
`HTTPRoute` per Gateway each `Route` is on (`route`), each behind the
row's gate but that of a home side that is `Ungated`, with a rule for each
of the row's parts, and a redirect for a bare name at the bare-label
listener of `lan-gw`; an `HTTPRoute` per Gateway each `PortRedirect` is on (`redirect_routes`),
whose one rule redirects to its port, with no backend;
an `HTTPRoute` at `internet-gw`'s apex listeners for an `Apex`;
and for each `Port`, a Service for each Gateway it is on, at that
front's addresses, with one allow for the world on its port and
transports. A held row's routes attach all the same. It refuses a
`Passthrough` by name, as the Gateways do: Cilium drops a passthrough
listener together with the zone's wildcard listener on the same port
(cluster-infra.md §2), so such a pod is reached at a raw port, and by
name through a `PortRedirect` to it (above).
For each name the exposure publishes (`public_names` over that
exposure alone) it declares one CNAME in the name's zone, to the front
its row is at, proxied exactly where the row is, through the Cloudflare
provider of the program that declares the exposure and by the
identifier in the zone's row (`conventions.ZONES`, §1)
(`public_records`). Each application's
exposure declares its own, so two exposures one program wires never
publish one name: the program refuses them, naming it
(`published_once`). The records are not
`route`'s, which sees a row with its `Held` wrapper taken off and never
a raw port's `Host`. Every component that declares an exposure, in
whichever stack, does so through `expose`, and its program builds a
Cloudflare provider wherever the exposure
publishes a name. It never writes a rewrite, which is the split §3
describes.

**There is one helper, because the declaration already states the
exposure.** A helper per kind would make the call a second statement of
the same thing, and a call that can disagree with its row forces the
helper to rule on which of the two wins. "IoT devices may reach this
application" is a `media` side on its row, decided once on the census
row a reviewer reads (cluster-infra.md §2, physical/gateway.md §4.2).

**A raw port's listener is `physical`'s.** `apps` holds no OCI
credential (credentials.md §3), so the balancer's listener and backend
set for a `Balancer` port, one of each per family it holds, are
declared in `physical` from the same row (physical.md §1), and the
site's forward and pinhole for a `SiteForward` port likewise
(physical/gateway.md §4.2); adding such a port is a census row and a
`physical` apply before it is a Service in `apps`.

## 6. Migration shape

Per-app cutover falls out of the anchor design: an app's records point
at `archvps.hosts` until the app is cut, then its component declares
the same names against `kluster.front`, and its `legacy.py` block is
deleted (below). DNSControl holds no entry by then: Aetf/dns retired
at the zones' cutover, before any application migrates.

**An application moves in two pull requests, its land and its cut**
(cluster/migration.md §0 rule 1). Verification has to run against what
is deployed, and a merge is what deploys, so one merge cannot both
deploy the application and give it the name.

-   **The land** wires the component into the `apps` program and adds
    its rows to `conventions/routes.py`, a row on `internet` held
    (§5): the route attaches to the Gateways while the name still
    resolves where the legacy VPS publishes it, and the application is
    verified at the cluster's front door. A home-only row publishes no
    record to collide with, so it lands published, and where a rule on
    the resolvers' declared list already rewrites its name, the land
    deletes that rule, so the row's rewrite is the only one. An `Apex`
    row has no held state, so it lands with its cut (§5).
-   **The cut** deletes every legacy declaration of the name — its
    block in `legacy.py`, the web origin's address for an apex, a rule
    on the resolvers' declared list — and takes the row out of `Held`,
    so `apps` publishes the record and `dns` the rewrite. Where `dns` holds
    a record of the name, its delete is a push of its own ahead of the cut,
    since nothing orders the two stacks in one run (§1). A window's
    applications cut together, in one pull request. A row of the gateway proxy's `LEGACY_VHOSTS` goes after
    it, in a change of its own behind `physical`'s gate
    (physical/gateway.md §1.5).

**`legacy.py` holds the VPS's own anchor, and no application's name.** An
application that has not moved has no block there to delete and no row to
hold, so it lands published (cluster/migration.md §0 rule 1). The module
goes with the anchor in Wave F.

Base records import wholesale into the `dns` stack early. **The web
origin is two blocks, split by what answers.** In the zones whose apex
the cluster answers, it is the apex alone, an `A` and an `AAAA` at the
balancer's addresses (§2): in the website zones, unlimited-code.works
and unlimitedcodeworks.xyz, the blog answers there and `www` is the
blog's row, which `apps` publishes (§5); in jiahui.love a door answers
there, and the zone's other names alias the apex. In the parked zones,
peifeng.phd and ucw.phd, it is the apex and `www`, the **base records
that themselves reference the VPS**. The parked pair is deleted rather
than repointed (§2). It goes, and `archvps.hosts` with it, before the
VPS is cancelled: the cancellation waits until no zone holds a record of
the VPS's address, and its first step reads the zones for one
([cluster/migration.md](../cluster/migration.md) §4, item 1).
The DNSControl repo retired with a pointer commit at the zones' cutover
and is archived (the old-tracker rule, migration.md §0;
sources-of-truth.md, row R1).
