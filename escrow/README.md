# The escrow

Age ciphertexts, one file per credential per generation. Everything here
is encrypted to the recipients in `RECIPIENTS`, whose private half is a
single key held offline and nowhere else. Publishing the ciphertexts is
the design, not an accident: what protects them is the key, and the key
is not in this repository.

    escrow/RECIPIENTS              the age recipients every file is written to
    escrow/<label>/<n>.age         generation n of the credential called <label>

The labels are listed in
[`docs/credentials.md`](../docs/credentials.md) and enumerated in code in
`src/kluster/scripts/credentials/escrow.py`. They cover the secrets no
provider mints — the Pulumi stack passphrase, `physical`'s own
passphrase, which only that stack's CI Environments hold, the operator
passphrase that encrypts the stacks no CI job runs, the state-backend CA key, the
identities the state-backend's database dumps are encrypted to, the
private key of each single-purpose GitHub App, the model gates' Claude
Console API key, the sealed-secrets controller's sealing key,
`sealing/key`, which opens every Secret `credentials` seals, and
Authelia's storage encryption key, `authelia/storage-key`, without which
no backup of Authelia's database opens. A database opens
only with the generation it was encrypted under, so a new generation,
drawn by `credentials derived authelia-storage-key generate`, serves
only an Authelia with no database yet.
`credentials derived authelia-storage-key seal` seals the newest
generation from here into the Secret the server reads, and seals it
again after a rebuild.
Certificates issued under that CA
are not here: they are re-issued from it on demand, so keeping a copy
would store a secret whose loss costs nothing.

## What the shape buys

Most credentials here are **random at creation**, and the file below one
is written in the same act that mints it — so no command can hand out a
generated secret the escrow does not carry. The rest existed before they
were filed, and are filed exactly as they stand: a key created in a
provider console that publishes no API for creating one, or a value in
use before the escrow held it, as generation 1 of `sealing/key` is, which
the cluster's controller drew. A console key and a sealing key are first
compared against what is already here, so filing one twice adds no
generation.

**Nothing is written here that the offline key in hand cannot open.**
Every command that files a generation derives that key's recipient and
refuses, before it draws or encrypts anything, unless `RECIPIENTS`
names it. A clone that predates a rotation of the offline key, or a
`RECIPIENTS` that dropped the key's line, is therefore refused rather
than filing a ciphertext only some other key opens. A line beside the
key's — a second custodian's recipient — is allowed, and every write
names it.

Rotating **one credential** adds a generation to its own directory, and
only the consumer of that credential is re-run. Rotating the **offline
key** re-encrypts every file here to the successor and changes no
plaintext at all, which is why replacing the key costs nothing in
production.

## Reading one back

Recovery needs this directory, the `age` tool, and the offline key —
that is the whole list, and deliberately so:

    age --decrypt --identity <key file> escrow/pulumi/passphrase/1.age

`credentials derived <row> recover` is the same thing with the key taken
out of the offline database instead of a file — a row being the label
with `-` for `/`, so `pulumi/passphrase` above is `pulumi-passphrase`
there. `credentials derived check` needs no key at all, only the `age`
tool: it reports missing labels, files that are not age files,
generations that skip a number, and lines of `RECIPIENTS` that `age`
does not parse as a recipient.
