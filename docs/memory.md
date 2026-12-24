# Connecting an Agent to the Memory Service

Every agent the operator uses shares one directory of notes,
`Notes/Claude/` in the vault, and each reads and writes it. An agent on
a machine that syncs the vault works on the files themselves. Any other
goes through the memory service, a remote MCP server at the address
below, which it signs in to through the portal.

For an agent that goes through the service, §2 connects Claude,
Antigravity or Gemini, and §3 adds a connector for anything else. For
one that works on the files, read §8. Why the service has the
shape it has is in
[declarative/workloads.md](declarative/workloads.md) §4 ("Resource
server"), and what a connector can reach is in
[threat-model.md](threat-model.md) §2.10.

## 1. The values to paste

| What the surface asks for | Value | Where it is set |
| --- | --- | --- |
| Server address, also called MCP server URL | `https://memory.unlimited-code.works/mcp` | `conventions.sso.audience`, from the `memhub` row of `conventions.routes.EXPOSURES` |
| Client identifier | the connector's name: `claude`, `antigravity` or `gemini` | `conventions.sso.CONNECTORS` |
| Client secret | shown once by the command of §2.1 | kept nowhere; one that is lost is drawn again |
| Scopes | `openid offline_access` | `SCOPES` in `kluster.components.apps.memhub.server` |
| Issuer | `https://auth.unlimited-code.works` | `conventions.sso.issuer`, from the `authelia` row of `conventions.routes.EXPOSURES` |
| Authorization endpoint | `https://auth.unlimited-code.works/api/oidc/authorization` | the portal's discovery document |
| Token endpoint | `https://auth.unlimited-code.works/api/oidc/token` | the portal's discovery document |
| Token endpoint authentication | Claude and Gemini: `client_secret_post`; Antigravity: `client_secret_basic` | `token_endpoint_auth` of the connector's row |

**Paste the server address exactly, with no slash at its end.** The
route answers `/mcp` and not `/mcp/`, and a token is good for that one
spelling of the address.

Most surfaces ask for the address, the identifier and the secret alone.
They find the rest by themselves, from the answer the service gives a
call that carries no token. To see that answer, from anywhere:

    curl -si -X POST https://memory.unlimited-code.works/mcp
    curl -s https://memory.unlimited-code.works/.well-known/oauth-protected-resource/mcp
    curl -s https://auth.unlimited-code.works/.well-known/openid-configuration

The first is a `401` whose `www-authenticate` header names the second
address. The second names the issuer. The third is the portal's
discovery document, which lists every endpoint of the portal.

## 2. Connect a surface that has a connector

Claude, Antigravity and Gemini have a row in `conventions.sso.CONNECTORS`
already, so nothing in the code changes. Each takes the same three
steps: draw the secret and paste it, merge what the command wrote, then
sign in. A surface in use keeps working through a deploy, unless its own
secret was drawn again.

**The account you sign in with has to be in the group `memory-users`.**
That is done once for a person, not for each connector. Add the group to
the account's `groups` in the portal's users file as
[operations.md](operations.md) §10.3 says ("An account signs an agent
surface in to the memory service"), whose commands also show that the
portal read the file. Run them with the `--kubeconfig` of §2.2. Then sign
out of the portal and in again: a browser that is signed in already keeps
the groups its session last read.

### 2.1 Draw the secret

Have the surface's settings open first, since the secret is shown once.
Gemini has one value more to record before the merge (§2.5).

Run the command at a terminal, from the root of a checkout of `main`, on
a machine that holds `.credentials/` and names the kit in
`$KLUSTER_KDBX` ([README](../README.md), "Working on it"). Give it the
name of the surface you connect, here `claude`:

    mise x uv -- uv run credentials derived connector-secrets generate --only claude

It prints the server address, the identifier and the secret, and writes a
digest of the secret, sealed, into `Pulumi.apps.yaml`. Paste the three
into the surface, then clear the terminal, with what it has scrolled past.

**A connector has one secret, and drawing it again replaces it
everywhere.** The command warns where one is drawn already. That is what
you want when the secret is lost, or for one more machine that runs
Antigravity: paste the new secret in every place that held the old one.
To back out, restore `Pulumi.apps.yaml` before it is committed.

### 2.2 Merge it, and wait for the deploy

Commit `Pulumi.apps.yaml` to a branch, open a pull request and merge it.
The portal knows the new secret once the `up-apps` job of the merge's
`deploy` run is green and the portal's pod has restarted, which follows
by itself. The first command gives the run's id, the second its jobs,
and the third the pod's age:

    mise x -- gh run list --repo Aetf/kluster --workflow deploy.yml --limit 3
    mise x -- gh run view <id> --repo Aetf/kluster
    mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n serving-system get pods

Until then the old secret is the one that works, so a sign-in with the
new one fails. After that, sign in as the surface's section says. The
portal asks for the password and the second factor, and then for consent.

### 2.3 Claude

One connector on the account serves the chat on the web, Desktop, the
mobile app and Claude Code's cloud sessions. Claude Code on a machine
shows it under `/mcp` too, when it is signed in with the same account
and not with an API key.

1.  Open [Connectors](https://claude.ai/customize/connectors), select
    **Add**, then **Add custom connector**.
2.  Enter the server address and a name such as `memory`, and click
    **Continue**.
3.  For the sign-in choose **OAuth**, or **Sign in now**. For the OAuth
    client choose **Your own OAuth client** (**Use your own OAuth
    client** in the other form of the dialog), even where another choice
    is marked **Detected**. Enter the identifier `claude` and the secret,
    and click **Add**.
4.  After the deploy, click **Connect** and sign in.

The sign-in settings of a connector cannot be changed once it is added.
For a new secret, remove the connector (three-dot menu, **Remove**) and
add it again.

Vendor's page:
[Add a connector that isn't in the directory](https://claude.com/docs/connectors/custom/add-unlisted).

### 2.4 Antigravity

The App, the CLI and the IDE on one machine share a file,
`~/.gemini/config/mcp_config.json`. Each machine has its own copy, and
each copy holds the same secret.

1.  Add the server to the file, beside any that are there:

        {
          "mcpServers": {
            "memory": {
              "serverUrl": "https://memory.unlimited-code.works/mcp",
              "oauth": {
                "clientId": "antigravity",
                "clientSecret": "<the secret>"
              }
            }
          }
        }

2.  Keep the file out of any repository, since it holds the secret.
3.  After the deploy, sign in. In the CLI, run `/mcp`, select the server
    marked `[Auth Needed]`, press Enter and choose **Authenticate**. In
    the App, open **Plugins**, then **Installed**, and click
    **Authenticate** beside the server under **MCP Servers**.
4.  The browser ends on a page that shows a code. Copy it back into the
    CLI or the App.

Remote agents sign in at an address of their own, which the row holds
too, and take the same three values.

Vendor's page:
[Model Context Protocol](https://antigravity.google/docs/mcp).

### 2.5 Gemini

Google offers custom apps to a personal account in the United States,
in English, with **History** on. A custom app is added on the web and
then works in the mobile app too.

**Gemini takes a redirect address too.** Google makes a new one each
time the app is added, and the portal accepts only the one it was told.
So an app added again needs a new secret and its new address.

1.  Draw the secret (§2.1):

        mise x uv -- uv run credentials derived connector-secrets generate --only gemini

2.  At [gemini.google.com](https://gemini.google.com), open
    **Settings**, then **Connected Apps**. Where it is not there, it is
    under **Personal Intelligence**. Under **Custom apps**, choose to add
    a custom app, and enter the server address. Beside **Advanced
    features**, click **Show more**, and enter the identifier `gemini`
    and the secret.
3.  Copy the redirect URI with the button the dialog has for it. Do not
    click **Next** yet, and keep the dialog open until step 6: the app is
    not saved, so closing the dialog loses the secret and the address. A
    new dialog makes a new address, so start again from step 1.
4.  Seal the address. The command asks for it and does not echo it:

        mise x uv -- uv run credentials derived connector-secrets record-redirect gemini

5.  Merge `Pulumi.apps.yaml`, which now has the digest and the address,
    and wait for the deploy (§2.2).
6.  Click **Next** in the dialog and sign in.

In a chat, enter `@` and select the app: Gemini does not load it by
itself. It also asks for a confirmation before each write.

The address names a connector of the operator's, and this repository is
public, so it goes into no commit, issue or pull request in the clear.

Vendor's page:
[Connect & manage custom apps](https://support.google.com/gemini/answer/17209137).

### 2.6 See that it works

Give the surface its standing instructions first (§5). Then ask it, in a
new conversation:

> Call `bootstrap` of the memory connector and tell me the first line of
> the index. Then write a note `connector-check.md`, at the top of the
> notes, that says which surface you are, read it back, show me what came
> back, and delete it. The note is a test and is gone at the end, so leave
> the index alone, whatever the answer to the write says.

It works when the note comes back with a `source` line that names the
connector, and the deletion says that no file links to it. The service
writes that line itself, from the token.

## 3. Add a connector that is not there yet

**Check §4 first.** It says what an agent must be able to do, and what
to do instead with one that cannot.

1.  **Find two facts in the vendor's documentation**: the redirect
    address it sends the browser back to, also called callback URL, and
    whether it sends the client secret in the form body
    (`client_secret_post`) or in the `Authorization` header
    (`client_secret_basic`). Where the second is not documented, start
    with `client_secret_post`. A wrong guess fails at the sign-in, and the
    portal's log then names the method the surface used (§7).

2.  **Add the row**, on a branch, to `CONNECTORS` in
    `src/kluster/conventions/sso.py`:

        Connector(
            'example',
            MEMORY_APPLICATION,
            redirects=('https://vendor.example/oauth/callback',),
            policy=_MEMORY_USERS,
            token_endpoint_auth=TokenEndpointAuth.POST,
        ),

    The name is the client identifier and the `source` of the notes the
    surface writes: lower-case words joined by `-`, used by no other
    connector and by no application in `CLIENTS`. List every redirect
    address the vendor names, each whole and exactly as written there.
    Where the vendor makes an address for each connector, as Google does,
    write `redirects=Redirects.SEALED` instead, and step 4 records it.

3.  **Run the tests.** Those that read the row follow the census, so none
    needs an edit. Those that run the portal's image are skipped where
    there is no `podman`:

        timeout 3600 mise x uv -- uv run pytest

    In the same change, name the vendor in
    [threat-model.md](threat-model.md) §2.6 where it is a new one, and
    give the surface a section beside §2.3 to §2.5 here, and its name in
    the opening lines of this page and of §2, in the rows of §1, and in the
    lists of §5, §6 and §7.

4.  **Draw the secret from this branch**, and paste it into the vendor's
    settings as it is shown:

        mise x uv -- uv run credentials derived connector-secrets generate --only example

    The command knows the connectors of the checkout it runs in. On
    `main`, before the row is merged, it answers `invalid choice:
    'example'`.

    **For a row with `Redirects.SEALED`, record the address too**, on this
    branch. Copy it where the vendor's settings show it. Where the vendor
    saves nothing before the sign-in, as Gemini does, keep its settings
    open until step 7. This takes the address:

        mise x uv -- uv run credentials derived connector-secrets record-redirect example

    Where the settings do not show it, the request that starts the
    sign-in carries it. Run the command first, and read what it prints
    before you paste: it says what has to be on before the sign-in, and
    what to do with an address too long for the terminal. Then open the
    browser's developer tools at **Network**, turn on **Preserve log**
    (**Persist Logs** in Firefox), and start the sign-in. The portal
    refuses it. Give the command the whole address of the request to
    `https://auth.unlimited-code.works/api/oidc/authorization`.

5.  **Commit the row and `Pulumi.apps.yaml` together**, in one pull
    request. The portal reads a digest for every row, so a row without
    its digest stops the `apps` stack. Such a pull request passes its
    tests, but its `preview (apps)` job fails with:

        sealedSecrets["connector-secrets"]["example-digest"] must be a non-empty string, and is NoneType

6.  **Merge it when `preview (apps)` is green**, and wait for the deploy
    (§2.2).

7.  **Sign in at the vendor**, and make the check of §2.6.

## 4. What an agent must be able to do

All of these:

-   call a remote MCP server over streamable HTTP;
-   sign in by OAuth's authorization code flow, with a person at a
    browser the first time;
-   take a client identifier and a secret you type in, for a client
    registered beforehand;
-   send a proof key for code exchange (`PKCE`) by S256;
-   be sent back to an `https` address at the vendor's own host.

That leaves some agents out:

| Agent | What refuses it | What to do instead |
| --- | --- | --- |
| A program on a laptop whose redirect address is `http://localhost`, or a scheme of its own such as `app://` | `vendor_redirect_fault` in `conventions.sso` takes a whole `https` address alone | Sync the vault to the machine, and let it read the files (§8). Claude Code on a machine without the vault uses the connector of the claude.ai account (§2.3) |
| One that takes only a fixed key or a header | `Tokens` in `kluster.components.apps.memhub.server` takes only an access token the portal signed, and that lasts an hour | Sync the vault |
| One that insists on registering itself (Dynamic Client Registration, or a Client ID Metadata Document) | The portal registers the rows of `conventions.sso.CONNECTORS` and offers no registration | Look for an advanced setting that takes your own client. Without one, sync the vault |
| One that takes an identifier and no secret | The portal registers every connector with a secret; `TokenEndpointAuth` has no other method | Sync the vault |
| One that speaks only the older SSE transport, or only runs local servers | The service answers streamable HTTP alone | Sync the vault |
| A job with no person to sign it in | The portal gives a connector no grant but the authorization code and the refresh token | Sync the vault to where it runs |

What syncing the vault takes, and what the agent then does, is §8.

## 5. What to tell the agent

Paste this into the surface's standing instructions:

> My memory is the `memory` connector. At the start of every
> conversation, before anything else, call its `bootstrap` tool and
> follow the rules it returns. When you learn something worth keeping,
> such as a decision of mine, a preference or a fact about my systems,
> search for a note on it and update that note, or write a new one if
> there is none. Use this memory only, and not a memory feature of your
> own.

Where that is:

-   Claude: **Settings**, the field for instructions to Claude
    ([personalization](https://support.claude.com/en/articles/10185728-understanding-claude-s-personalization-features)).
-   Antigravity: `~/.gemini/GEMINI.md` on each machine
    ([rules](https://antigravity.google/docs/rules)).
-   Gemini: **Settings**, **Personal Intelligence**, **Instructions for
    Gemini**
    ([help](https://support.google.com/gemini/answer/16598406)). Name the
    app with `@` in the chat all the same.

The tools:

-   `bootstrap` returns the operator's rules, then the index of the
    notes, `memory/MEMORY.md`, and the path, name and description of each
    note the index does not lead to. The index leads to the notes it
    links to, and to those that an entry note links to, which is a note
    whose line there is marked `【入口`.
-   `search` finds the notes that hold every word of a query.
-   `read` returns one note whole, with its hash.
-   `write` creates a note, or replaces one whole when it is given the
    hash `read` returned. A new note opens with front matter that has a
    `name` and a `description`.
-   `edit` replaces one passage of a note, given the passage as it stands.
    Another agent may have changed the rest of the note meanwhile, so the
    answer gives no hash: `read` the note again before a `write` or a
    `delete` of it.
-   `delete` takes a note away for good, given the hash `read` returned.
    Its answer names the files that still link to the note. A wiki link
    names a note by its name alone, so one of them may mean another note of
    that name, and stays.

The index is written like any other note. The answer to a `write` or an
`edit` says what is left to do. Where nothing leads to the note, it is to
give it a line in the index, or, for a rule every surface has to load, an
import in the rules' file. For the index itself, the answer says how full
it is, and to shorten it only where a session of Claude Code would not
load it whole: the lines of one subject move into an entry note, which
one line leads to.

## 6. Cut one off

**Draw a new secret and paste it nowhere**: draw it (§2.1), and merge
`Pulumi.apps.yaml` (§2.2). That ends a surface that is signed in, and
the only other thing that does is the removal of its row (below), until
a row of that name comes back with the old digest. Taking the account
out of `memory-users`, or changing its password, does not: the portal
reads the account at a sign-in alone, and a surface in use only
refreshes the one it has.

What still works, and for how long:

-   Until the portal has restarted on the new digest (§2.2), everything.
-   From then on no sign-in and no refresh succeeds, but an access token
    already issued works until it expires, at most an hour after it was
    issued (`CONNECTOR_ACCESS_TOKEN` in
    `kluster.components.apps.authelia`).
-   The notes it wrote stay. On a machine that syncs the vault, this
    lists the notes it was the last to write, from inside
    `Notes/Claude/`:

        grep -rlE '^source: "?claude"?$' --include='*.md' .

**When an hour is too long**, stop the service. That cuts every surface
off at once and leaves the files alone:

    mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n memhub scale deployment memhub --replicas=0

Start it again with `--replicas=1`, an hour after the portal has
restarted on the new digest. Until then the drift run reports the
Deployment.

Then remove the connector at the vendor, which drops the secret and the
tokens there: in Claude, **Remove** in its three-dot menu; in
Antigravity, **Sign Out** under `/mcp` and the entry in
`mcp_config.json`, on each machine; in Gemini, **Remove app** under
**More details**. That alone is not a cut: it does not reach a copy
somebody else holds.

**To remove a connector for good**, delete its row in `CONNECTORS` and
its keys under `connector-secrets` in `Pulumi.apps.yaml`,
`<name>-digest` and, where it has one, `<name>-redirect`, in one pull
request. The timing is the same. `tests/test_derived.py` needs one row
whose address is sealed, so removing Gemini's takes an edit there too.

Where another may hold its secret, **draw it again and merge that
first**, as above. The portal keeps a grant until it has gone unused for
30 days (`CONNECTOR_REFRESH_TOKEN`), and a revert that brings the row
back brings its last digest with it, which makes the grant work again
([threat-model.md](threat-model.md) §2.10).

## 7. When it does not work

The portal's log says why it refused a sign-in, and the service's log
says which connector wrote what:

    mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n serving-system logs deploy/authelia -c authelia --since=10m | grep level=error
    mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n memhub logs deploy/memhub --since=10m

| What you see | Cause | Fix |
| --- | --- | --- |
| The surface cannot reach the server or reports `404`, and no sign-in page opens | The address has a slash at its end, or no `/mcp` | Paste the address of §1 again |
| The surface reports `503` | The NAS does not answer, or the service is stopped | It comes back with the NAS. Where it was stopped by §6, start it |
| The portal shows an error before it asks for a password; its log says `did not match 'redirect_uri' value` | The surface sent a redirect address the row does not hold. For Gemini, the app was added again | Gemini: give the address the log quotes, without its quotation marks, to the command of §2.5, step 4, and merge. After the deploy, sign in again from the same app; one added again has a new address. Any other: correct the row |
| The same, and the log says `The requested OAuth 2.0 Client does not exist` | The identifier is misspelled, or the row is not deployed yet | Correct it, or wait for the deploy (§2.2) |
| You sign in, and the surface then reports `access_denied`; the log says `is not authorized to use this client` | The account is not in the group `memory-users`, or the browser's session at the portal is older than that | Add it (§2), then sign out of the portal and in again |
| You sign in and consent, and the surface then fails; the log says `The provided client secret did not match` | A wrong secret, or a new one that is not deployed yet | Wait for the deploy. If it still fails, draw it again (§2.1) |
| The same, and the log says `client registration does not allow this method` | The surface sends the secret the other way | Change `token_endpoint_auth` in the row. The secret stays |
| It worked, and now asks to sign in again | It was not used for 30 days (`CONNECTOR_REFRESH_TOKEN`), or its secret was drawn again | Sign in again, or paste the new secret |
| It asks to sign in again every hour | It did not ask for `offline_access`, so it holds no refresh token | Enter the scopes of §1 where the surface has a field for them |
| The surface lacks a tool that §5 lists | It keeps the list of tools it read before the service had that one | Have it read the list again, as below the table |
| `write` or `edit` answers ``the front matter needs `name` `` or `description` | A note with front matter needs both, a line each, of at most 100 and 1,000 characters | The agent adds them and tries again |
| `write` or `edit` answers that the note is over the bytes a note may have | A note is at most 128 KiB | Split it |
| `write` or `delete` answers `has changed since it was read` | Another agent or machine changed the note meanwhile, or the agent itself did, by an `edit` | The agent reads it again. It merges and writes with the new hash, or deletes with it if the note should still go |
| `edit` answers that `old_text` is not in the note, or is there more than once | The passage was changed since it was read, or was not copied exactly, its line ends among it; or it does not tell one place from another | The agent reads the note again and copies the passage, and a longer one where it is there more than once |
| `write` or `edit` answers `is a conflict copy` | A conflict copy is read and deleted, and not written | The agent reads it, puts what is worth keeping into its note, or into a new note of that name where the note is gone, and only then deletes it |
| `delete` answers `is loaded by every surface` | The index and the rules' own file are not deleted | The agent edits the file |
| `write` answers `there is no directory` | The service makes no directories | Use one that exists, or make it on a machine that syncs the vault |
| A tool answers `the memory directory did not answer` | The NAS is away or slow | Try again later. After a `write`, an `edit` or a `delete`, read the note first |

**To have a surface read the list of tools again**, with the sign-in and the
secret it has:

-   Claude, once for the account (§2.3): on the web, at
    [your connectors](https://claude.ai/customize/connectors/yours), select
    the connector, open its three-dot menu and click **Refresh tools list**
    ([vendor's page](https://claude.com/docs/connectors/building/mcp-apps/entry-points#refresh-the-tools-list-after-you-change-an-entry-point)).
-   Claude Code on a machine: make that refresh first. A session that was
    open keeps the tools it started with all the same. In it, run `/mcp`,
    select the server and choose **Reconnect**.
-   Antigravity, by the [vendor's page](https://antigravity.google/docs/mcp)
    alone: in the CLI, run `/mcp`, select the server, press Enter and choose
    **Restart**, which reconnects and reloads it. In the App, open
    **Plugins**, then **Installed**, and choose **Restart** under **More
    actions** beside the server.
-   Gemini, by the
    [vendor's page](https://developers.google.com/connected-apps/mcp/dev-mode)
    alone: on the web, open **Settings**, then **Gemini Apps Developer
    Mode**, and select the app. Under **Tool Schemas**, click **Sync
    schema**. The page does not say whether a chat outside that mode then has
    the tool.

## 8. An agent on a machine that syncs the vault

Claude Code on a workstation is the case in use. It reads and writes the
files under `Notes/Claude/`, with no connector, no sign-in and no
network. So it keeps its memory while the cluster is down.

**Point it at the files.** For Claude Code the steps, with the files they
go in, are in the vault itself, `Notes/Claude/README.md`, once for each
machine. They amount to two settings: the rules, imported at the start of
a session, and `autoMemoryDirectory`, which makes `Notes/Claude/memory/`
the directory its own memory feature writes. Any other agent that can
read files is told two things: start with `global/GLOBAL.md` and the
files it imports, and then `memory/MEMORY.md`, which is what `bootstrap`
returns, in that order; and look for other notes by the `description` in
their front matter.

**Let it use one way.** Claude Code signed in with the claude.ai account
has the connector's tools as well (§2.3), and the service tells whatever
connects to call `bootstrap` first. On such a machine, keep the connector
out of Claude Code with this entry in its user or managed settings, which
leaves the account's other connectors alone
([managed MCP settings](https://code.claude.com/docs/en/managed-mcp)):

    "deniedMcpServers": [{ "serverUrl": "https://memory.unlimited-code.works/mcp" }]

Do not give it the text of §5 either: its own memory feature writes these
very notes, and that text tells it not to use one.

**How the two ways meet.** The service writes the same files, on the NAS,
and the vault's sync carries them to each machine, in seconds while both
are online. What to know there:

-   **Both keep the one index**, `memory/MEMORY.md`. It is the file
    Claude Code loads at the start of a session, its first 200 lines or
    25 KB, whichever comes first
    ([How Claude remembers your project](https://code.claude.com/docs/en/memory),
    "How it works"), and the one `bootstrap` returns. Whoever creates a
    note gives it a line there, or links it from its entry note, and
    whoever loads the index may tidy it. A connector is told of a note
    that has neither when it writes it, and `bootstrap` lists each such
    note; nothing tells an agent on a machine.
-   **No change sees one the sync has not carried yet.** Two changes of one
    note on two sides, the second made before the sync carried the first
    across, leave the older of them in a copy named
    `<note>.sync-conflict-<date>-<time>-<device>.md`, whichever sides made
    them. `bootstrap` names such copies, and so does
    `find . -name '*.sync-conflict-*'` in `Notes/Claude/`. An agent on
    either side reads the copy, puts what is worth keeping into its note,
    and deletes it. **The note may be gone**, where the newer change was a
    deletion. The copy is then the only text left: it is read first, and
    kept as the note, under the note's own name, where it is worth keeping.
-   **On the NAS's own host there is no copy.** An agent there works on the
    very files the service writes, so the last change of a note replaces
    the one before it, and nothing says so. The service refuses to
    replace or delete a note that changed there since it was read, and an
    `edit` is made in the note as it stands. It looks at the note once more
    right before it changes it, so what it can still lose is a change made
    between that look and its own, which is one read of the note and one
    rename. No lock closes that, since no other program takes one.
-   **Nothing checks the front matter of a note written there.**
    `bootstrap` lists a note without a `name` and a `description` by its
    path alone, where the index does not lead to it, and `search` finds it
    only by the words of its body. A connector's `write` or `edit` of a
    note whose front matter lacks either is refused until it has both.

**A deletion through the service is final**: neither it nor the NAS keeps
the note, and the sync carries the deletion to each machine. A machine
that holds a change of the note the sync has not carried yet is the
exception: the newer of the two is kept, so the note comes back, or its
text is left in a conflict copy
([`WinsConflict`](https://github.com/syncthing/syncthing/blob/v2.1.2/lib/protocol/bep_fileinfo.go#L210-L227)
in syncthing's source).

On either side, whoever deletes a note takes its line out of
`memory/MEMORY.md` and out of any other note that links to it. `delete`
names those files. On a machine this lists the ones that spell the name
out, from inside `Notes/Claude/`:

    grep -rlF '<name of the file, without .md>' --include='*.md' .
