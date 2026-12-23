# The escrow

Age ciphertexts, one file per credential per generation. Everything here
is encrypted to the recipients in `RECIPIENTS`, whose private half is a
single key held offline and nowhere else. Publishing the ciphertexts is
the design, not an accident: what protects them is the key, and the key
is not in this repository.

    escrow/RECIPIENTS              the age recipients every file is written to
    escrow/<label>/<n>.age         generation n of the credential called <label>

The escrow covers every row of the credential register,
[`docs/credentials.md`](../docs/credentials.md) §3, whose Slot column
names the escrow. Those are secrets that a `credentials` command draws,
or takes in as they stand, and keys made in a provider's console, which
are kept here so that a lost slot costs no visit to that console. The
register's §2.2 gives the test a row passes to be here and lists the
labels, which `src/kluster/scripts/credentials/escrow.py` enumerates in
code.

A row that is absent here is not always one that can be lost for free.
What a Pulumi program generates is kept in that program's state instead.
The password of each restic repository is, and a new one opens no
snapshot taken under the old; so are the Talos machine secrets, the roots
of the cluster's certificates. The certificates issued under the
state-backend CA are absent because they are re-issued from it on demand.

The newest generation of a label is the current one, except for
`authelia/storage-key`. Authelia's database opens only with the
generation of that key it is encrypted under, which need not be the
newest here: a later one serves it only once the database has been
re-keyed to it. `credentials derived authelia-storage-key seal` seals the
generation from here into the Secret the server reads, and where there is
more than one it seals the one `--generation` names.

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
