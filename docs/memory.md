# Connecting an Agent to the Memory Service

Every agent the operator uses shares one directory of notes,
`Notes/Claude/` in the vault, and each reads and writes it. An agent on
a machine that syncs the vault works on the files themselves (§8). Any
other goes through the memory service, a remote MCP server it signs in
to through the portal: §2 connects a surface that already has a row in
`conventions.sso.CONNECTORS`, and §3 adds a row for one that does not.
Why the service has the shape it has is in
[declarative/workloads.md](declarative/workloads.md) §4 ("Resource
server"), and what a connector can reach is in
[threat-model.md](threat-model.md) §2.10.

## 1. Where the connection values come from

Most surfaces ask only for the server address, the client identifier and
the client secret, all three printed by the command of §2.1. Surfaces
that ask for OAuth metadata by hand read it from the code or from the
live discovery endpoints:

| What the surface asks for | Source |
| --- | --- |
| Server address (MCP server URL) | printed by §2.1; derived by `conventions.sso.audience` from the `MEMORY_APPLICATION` row of `conventions.routes.EXPOSURES` |
| Client identifier | printed by §2.1; `Connector.name` in `conventions.sso.CONNECTORS` |
| Client secret | shown once by §2.1 and kept nowhere; one that is lost is drawn again |
| Scopes | `SCOPES` in `kluster.components.apps.memhub.server`, also advertised in the service's `401` challenge and protected-resource metadata |
| Token endpoint authentication | `Connector.token_endpoint_auth` on the surface's row in `conventions.sso.CONNECTORS` |
| Issuer and OIDC endpoints | `conventions.sso.issuer` and the portal's discovery document |

**Paste the server address exactly, with no slash at its end.** The
route answers at the exact path `conventions.sso.MCP_PATH`, and a token
is good for that one spelling of the address.

To inspect what the service and the portal advertise live, substitute
the server address and issuer from above:

    curl -si -X POST <server address>
    curl -s <protected-resource metadata URL from the 401 www-authenticate header>
    curl -s <issuer>/.well-known/openid-configuration

## 2. Connect a surface that has a connector

A surface that already has a row in `conventions.sso.CONNECTORS` needs
no code change. Each takes the same three steps: draw the secret and
paste it, merge what the command wrote, then sign in. A surface in use
keeps working through a deploy, unless its own secret was drawn again.

**The account you sign in with must belong to the group named in
`conventions.sso.CONNECTORS`.** That is done once for a person, not for
each connector. Add the group to the account's `groups` in the portal's
users file as [operations.md](operations.md) §10.3 says ("An account
signs an agent surface in to the memory service"), whose commands also
show that the portal read the file. Run them with the `--kubeconfig` of
§2.2. The group counts from the next sign-in of the surface on, in a
browser that is signed in at the portal already as well.

### 2.1 Draw the secret

Have the surface's settings open first, since the secret is shown once.

Run the command at a terminal, from the root of a checkout of `main`
(or from the branch when adding a new row in §3), on a machine that
holds `.credentials/` and names the kit in `$KLUSTER_KDBX`
([README](../README.md), "Working on it"), substituting the row's
`name` from `conventions.sso.CONNECTORS`:

    mise x uv -- uv run credentials derived connector-secrets generate --only <connector>

It prints the server address, the identifier and the secret, and writes a
digest of the secret, sealed, into `Pulumi.apps.yaml`. Paste them into
the surface, then clear the terminal, with what it has scrolled past.

**A connector has one secret, and drawing it again replaces it
everywhere.** The command warns where one is drawn already. That is what
you want when the secret is lost, or for one more machine running a
local client such as Antigravity: paste the new secret in every place
that held the old one. To back out, restore `Pulumi.apps.yaml` before it
is committed.

**For a row whose `redirects` is `Redirects.SEALED`, seal its redirect
address too** before merging `Pulumi.apps.yaml`. Copy the address where
the vendor's settings show it; where the vendor saves nothing before
sign-in, keep its settings open until the deploy finishes (§2.2):

    mise x uv -- uv run credentials derived connector-secrets record-redirect <connector>

Where the settings do not show the address, run the command first and
follow what it prints: open browser developer tools at **Network** with
**Preserve log** (**Persist Logs** in Firefox) on, and start the
sign-in. The portal refuses it; give the command the full URL of the
request to the portal's authorization endpoint.

### 2.2 Merge it, and wait for the deploy

Commit `Pulumi.apps.yaml` to a branch, open a pull request and merge it.
The portal knows the new secret once the `up-cluster` job of the merge's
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
    is marked **Detected**. Enter the identifier and secret from §2.1,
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

1.  Add the server to the file, beside any that are there, using the
    values from §2.1:

        {
          "mcpServers": {
            "memory": {
              "serverUrl": "<server address>",
              "oauth": {
                "clientId": "<client identifier>",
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

Remote agents sign in at their own callback address in the row and take
the same server address, identifier and secret.

Vendor's page:
[Model Context Protocol](https://antigravity.google/docs/mcp).

### 2.5 Gemini

Google offers custom apps to a personal account in the United States,
in English, with **History** on. A custom app is added on the web and
then works in the mobile app too.

**Gemini issues a fresh redirect address per app.** Adding the app again
requires a new secret and sealing its new redirect address.

1.  Draw the secret (§2.1).
2.  At [gemini.google.com](https://gemini.google.com), open
    **Settings**, then **Connected Apps** (or **Personal Intelligence**).
    Under **Custom apps**, choose to add a custom app, enter the server
    address, expand **Advanced features** (**Show more**), and enter the
    identifier and secret from §2.1.
3.  Copy the redirect URI with the button the dialog has for it. Do not
    click **Next** yet, and keep the dialog open until step 6: the app is
    not saved, so closing the dialog loses the secret and the address. A
    new dialog makes a new address, so start again from step 1.
4.  Seal the address with `record-redirect` (§2.1).
5.  Merge `Pulumi.apps.yaml`, which now holds the digest and the
    address, and wait for the deploy (§2.2).
6.  Click **Next** in the dialog and sign in.

In a chat, enter `@` and select the app: Gemini does not load it by
itself. It also asks for a confirmation before each write.

The redirect address names a connector of the operator's, and this
repository is public, so it goes into no commit, issue or pull request
in the clear.

Vendor's page:
[Connect & manage custom apps](https://support.google.com/gemini/answer/17209137).

### 2.6 ChatGPT

1.  Open [ChatGPT Plugins](https://chatgpt.com/plugins), select **Add**,
    then **Add custom MCP server**.
2.  Enter a name such as `memory`, choose **Server URL**, and paste the
    server address from §2.1.
3.  For **Authentication**, choose **OAuth**, open **Advanced OAuth
    settings**, select a pre-registered OAuth client, and enter the
    identifier and secret from §2.1. Keep the default scopes at
    `kluster.components.apps.memhub.server.SCOPES` and turn off the OIDC
    option under OpenID support: with it on, ChatGPT adds extra OIDC
    scopes from the portal's discovery document, which the portal
    refuses for a connector.
4.  Review the risk warning and select **I understand and want to
    continue**.
5.  After the deploy (§2.2), select **Create as a plugin**, complete the
    sign-in, and install the resulting plugin from your personal
    plugins.

In a chat, enter `@` and select the plugin. Write calls prompt for
confirmation by default.

Vendor's pages:
[Add custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server)
and
[Authentication](https://developers.openai.com/plugins/build/auth).

### 2.7 See that it works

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
    address it sends the browser back to (callback URL), and whether it
    sends the client secret in the form body (`client_secret_post`) or
    in the `Authorization` header (`client_secret_basic`). Where the
    second is not documented, start with `client_secret_post`; a wrong
    guess fails at sign-in and the portal's log names the method the
    surface used (§7).

2.  **Add the row**, on a branch, to `CONNECTORS` in
    `src/kluster/conventions/sso.py` following `Connector`'s contract
    there. List every fixed redirect address the vendor names, or use
    `Redirects.SEALED` where the vendor issues a per-connector address.
    Record any vendor-specific setup, instruction, removal or
    tool-refresh steps in §2, §5, §6 and §7 here.

3.  **Draw the secret from this branch** (§2.1), and paste it into the
    vendor's settings as it is shown. The command reads `CONNECTORS`
    from the checkout it runs in, so running it on `main` before the row
    is merged fails with `invalid choice`. For a row with
    `Redirects.SEALED`, seal its redirect address from this branch too
    (§2.1).

4.  **Run the tests** once `Pulumi.apps.yaml` holds the new digest
    (tests that run the portal's image skip where there is no `podman`):

        timeout 3600 mise x uv -- uv run pytest

5.  **Commit the row, the docs and `Pulumi.apps.yaml` together**, in one
    pull request. The portal reads a digest for every row, so a row
    without its digest fails `preview (apps)` and the sealing tests.

6.  **Merge it when `preview (apps)` is green**, and wait for the deploy
    (§2.2).

7.  **Sign in at the vendor**, and make the check of §2.7.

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
| A program on a laptop whose redirect address is `http://localhost`, or a scheme of its own such as `app://` | `vendor_redirect_fault` in `conventions.sso` | Sync the vault to the machine, and let it read the files (§8). Claude Code on a machine without the vault uses the connector of the claude.ai account (§2.3) |
| One that takes only a fixed key or a header | `Tokens` in `kluster.components.apps.memhub.server` accepts only short-lived portal access tokens (`CONNECTOR_ACCESS_TOKEN` in `kluster.components.apps.authelia`) | Sync the vault |
| One that insists on registering itself (Dynamic Client Registration, or a Client ID Metadata Document) | The portal registers `conventions.sso.CONNECTORS` alone and offers no registration | Look for an advanced setting that takes your own client. Without one, sync the vault |
| One that takes an identifier and no secret | Every connector is confidential (`TokenEndpointAuth`) | Sync the vault |
| One that speaks only the older SSE transport, or only runs local servers | The service answers streamable HTTP alone | Sync the vault |
| A job with no person to sign it in | A connector holds no grant other than authorization code and refresh token | Sync the vault to where it runs |

## 5. What to tell the agent

Paste this into the surface's standing instructions:

> My memory is the `memory` connector. At the start of every
> conversation, before anything else, call its `bootstrap` tool and
> follow the rules it returns. When you learn something worth keeping,
> such as a decision of mine, a preference or a fact about my systems,
> search for a note on it and update that note, or write a new one if
> there is none. Use this memory only, and not a memory feature of your
> own.

Where each vendor keeps standing instructions:

-   Claude: **Settings**, the field for instructions to Claude
    ([personalization](https://support.claude.com/en/articles/10185728-understanding-claude-s-personalization-features)).
-   Antigravity: `~/.gemini/GEMINI.md` on each machine
    ([rules](https://antigravity.google/docs/rules)).
-   Gemini: **Settings**, **Personal Intelligence**, **Instructions for
    Gemini**
    ([help](https://support.google.com/gemini/answer/16598406)). Name the
    app with `@` in the chat all the same.
-   ChatGPT: **Settings**, **Personalization**, **Custom instructions**
    ([custom instructions](https://help.openai.com/en/articles/8096356-chatgpt-custom-instructions)).
    Select the plugin with `@` in the chat as well.

The tools the service exposes, their contracts and the note and index
invariants are defined in `kluster.components.apps.memhub.server` and
`kluster.components.apps.memhub.store`.

## 6. Cut one off

**Draw a new secret and paste it nowhere**: draw it (§2.1), and merge
`Pulumi.apps.yaml` (§2.2). That ends a surface that is signed in, and
the only other thing that does is the removal of its row (below), until
a row of that name comes back with the old digest. Taking the account
out of the connectors' group, or changing its password, does not: the
portal reads the account at sign-in alone, and a surface in use only
refreshes the grant it already holds.

What still works, and for how long:

-   Until the portal has restarted on the new digest (§2.2), everything.
-   From then on no sign-in and no refresh succeeds, while an access
    token already issued works until it expires
    (`CONNECTOR_ACCESS_TOKEN` in `kluster.components.apps.authelia`).
-   The notes it wrote stay. On a machine that syncs the vault, this
    lists the notes a connector was the last to write, from inside
    `Notes/Claude/`:

        grep -rlE '^source: "?<connector>"?$' --include='*.md' .

**When waiting for `CONNECTOR_ACCESS_TOKEN` to expire is too long**,
stop the service. That cuts every surface off at once and leaves the
files alone:

    mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n memhub scale deployment memhub --replicas=0

Start it again with `--replicas=1` once `CONNECTOR_ACCESS_TOKEN` has
elapsed after the portal restarted on the new digest. Until then the
drift run reports the Deployment.

Then remove the connector at the vendor, which drops the secret and the
tokens there: in Claude, **Remove** in its three-dot menu; in
Antigravity, **Sign Out** under `/mcp` and the entry in
`mcp_config.json`, on each machine; in Gemini, **Remove app** under
**More details**; in ChatGPT, remove the custom server under
**Plugins**. That alone is not a cut: it does not reach a copy somebody
else holds.

**To remove a connector for good**, delete its row in `CONNECTORS` and
its keys under `connector-secrets` in `Pulumi.apps.yaml` in one pull
request. The timing is the same. `tests/test_derived.py` exercises the
sealed-redirect path through the census, so removing the last
`Redirects.SEALED` row takes an edit there too.

Where another may hold its secret, **draw it again and merge that
first**, as above. The portal keeps a grant until it has gone unused for
`CONNECTOR_REFRESH_TOKEN`, and a revert that brings the row back brings
its last digest with it, which makes the grant work again
([threat-model.md](threat-model.md) §2.10).

## 7. When it does not work

The portal's log says why it refused a sign-in, and the service's log
says which connector wrote what:

    mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n serving-system logs deploy/authelia -c authelia --since=10m | grep level=error
    mise x -- kubectl --kubeconfig "${XDG_CONFIG_HOME:-$HOME/.config}/kube/kluster" -n memhub logs deploy/memhub --since=10m

| What you see | Cause | Fix |
| --- | --- | --- |
| The surface cannot reach the server or reports `404`, and no sign-in page opens | The address has a trailing slash, or lacks `conventions.sso.MCP_PATH` | Paste the address from §2.1 again |
| The surface reports `503` | The NAS does not answer, or the service is stopped | It comes back with the NAS. Where it was stopped by §6, start it |
| The portal shows an error before asking for a password; its log says `did not match 'redirect_uri' value` | The surface sent a redirect address the row does not hold (for a `Redirects.SEALED` surface, the app was added again) | For a `Redirects.SEALED` row: pass the address the log quotes, without quotation marks, to `record-redirect` (§2.1), merge and sign in again from the same dialog. Any other: correct the row |
| The same, and the log says `The requested OAuth 2.0 Client does not exist` | The identifier is misspelled, or the row is not deployed yet | Correct it, or wait for the deploy (§2.2) |
| You sign in, and the surface then reports `access_denied`; the log says `is not authorized to use this client` | The account is not in the connectors' group | Add it (§2), and sign in again |
| You sign in and consent, and the surface then fails; the log says `The provided client secret did not match` | A wrong secret, or a new one that is not deployed yet | Wait for the deploy. If it still fails, draw it again (§2.1) |
| The same, and the log says `client registration does not allow this method` | The surface sends the secret the other way | Change `token_endpoint_auth` in the row. The secret stays |
| It worked, and now asks to sign in again | It went unused for `CONNECTOR_REFRESH_TOKEN`, or its secret was drawn again | Sign in again, or paste the new secret |
| It worked, and now fails or asks to sign in again; the log says `The requested resource is invalid` | Its refresh names the server's address as the `resource`, and the sign-in it refreshes named none | Sign in again |
| You sign in and consent, and the surface then fails; the log says `Rate Limit Exceeded` | The surface went on asking with a refresh token that is no longer good. The portal answers an address thirty such requests at once and a hundred in all, and then gives one back an hour. A request answered `429` counts as well | Have the surface signed out, so that nothing asks, and sign in an hour later. A restart of the portal ends the wait at once ([operations.md](operations.md) §10.3) |
| It asks to sign in again each time `CONNECTOR_ACCESS_TOKEN` elapses | It did not ask for `offline_access`, so it holds no refresh token | Enter `SCOPES` (§1) where the surface has a field for them |
| The surface lacks a tool `kluster.components.apps.memhub.server` exposes, or lists one that only reads among those that write | It cached the tool list from before the server's last change to it | Have it read the list again, as below |
| `write` or `edit` rejects the front matter | Missing or oversized `name` / `description` (`MAX_NAME`, `MAX_DESCRIPTION` in `kluster.components.apps.memhub.store`) | The agent fixes the front matter and tries again |
| `write` or `edit` rejects the note's size | Over `MAX_BYTES` in `kluster.components.apps.memhub.store` | Split the note |
| `write` or `delete` answers `has changed since it was read` | Another agent or machine changed the note meanwhile, or the agent itself did, by an `edit` | The agent reads it again, merges and writes with the new hash, or deletes with it |
| `edit` answers that `old_text` is not in the note, or is there more than once | The passage changed since it was read, was not copied verbatim, or matches more than one place | The agent reads the note again and copies a unique passage |
| `write` or `edit` answers `is a conflict copy` | A conflict copy is read and deleted, never written | The agent merges what is worth keeping into the note (or recreates it if deleted), then deletes the conflict copy |
| `delete` answers `is loaded by every surface` | The index and the rules file cannot be deleted | The agent edits the file |
| `write` answers `there is no directory` | The service creates no directories | Use an existing directory, or create it on a machine that syncs the vault |
| A tool answers `the memory directory did not answer` | The NAS is away or slow | Try again later. After a `write`, an `edit` or a `delete`, read the note first |

**To have a surface read the list of tools again**, with the sign-in and
the secret it has:

-   Claude, once for the account (§2.3): on the web, at
    [your connectors](https://claude.ai/customize/connectors/yours),
    select the connector, open its three-dot menu and click **Refresh
    tools list**
    ([vendor's page](https://claude.com/docs/connectors/building/mcp-apps/entry-points#refresh-the-tools-list-after-you-change-an-entry-point)).
-   Claude Code on a machine: make that refresh first. A session that
    was open keeps the tools it started with all the same. In it, run
    `/mcp`, select the server and choose **Reconnect**.
-   Antigravity, by the
    [vendor's page](https://antigravity.google/docs/mcp) alone: in the
    CLI, run `/mcp`, select the server, press Enter and choose
    **Restart**, which reconnects and reloads it. In the App, open
    **Plugins**, then **Installed**, and choose **Restart** under **More
    actions** beside the server.
-   Gemini, by the
    [vendor's page](https://developers.google.com/connected-apps/mcp/dev-mode)
    alone: on the web, open **Settings**, then **Gemini Apps Developer
    Mode**, and select the app. Under **Tool Schemas**, click **Sync
    schema**. The page does not say whether a chat outside that mode
    then has the tool.
-   ChatGPT, by the
    [vendor's page](https://developers.openai.com/plugins/deploy/connect-chatgpt#refresh-metadata)
    alone: open the connection at
    [ChatGPT Plugins](https://chatgpt.com/plugins), select **Refresh**,
    and start a new conversation.

## 8. An agent on a machine that syncs the vault

A local agent on a workstation reads and writes the files under
`Notes/Claude/` directly, with no connector, no sign-in and no network,
so it keeps its memory while the cluster is down.

**Point it at the files.** Per-machine setup lives in `Notes/Claude/README.md`
in the vault itself. Any local agent follows the same order `bootstrap`
uses: load `global/GLOBAL.md` with its imports, then `memory/MEMORY.md`,
and read individual notes by the `description` in their front matter.

**Let it use one way.** Claude Code signed in with the claude.ai account
sees the account's connector too (§2.3). On a machine with the vault,
keep that connector out of Claude Code with this entry in its user or
managed settings, substituting the server address from §1
([managed MCP settings](https://code.claude.com/docs/en/managed-mcp)):

    "deniedMcpServers": [{ "serverUrl": "<server address>" }]

Do not give a local agent the text of §5 either: Claude Code's own
memory feature writes these very notes, and that text tells it not to
use one.

**How the two ways meet.** The service writes the same files on the NAS,
and syncthing carries them to each machine while both are online:

-   **Both keep the one index** (`INDEX_FILE` in
    `kluster.components.apps.memhub.store`). Claude Code loads only the
    head of it (`LOADED_LINES` / `LOADED_BYTES`, matching
    [How Claude remembers your project](https://code.claude.com/docs/en/memory),
    "How it works"). Whoever creates a note gives it a line there or
    links it from an entry note, and whoever loads the index may tidy
    it. A connector is told of an unlinked note when it writes one, and
    `bootstrap` lists each such note; nothing tells an agent on a
    machine.
-   **Concurrent edits across machines leave conflict copies.** Two
    changes of one note on two sides before syncthing carries the first
    across leave the older change in a copy named
    `<note>.sync-conflict-<date>-<time>-<device>.md`. `bootstrap` names
    such copies, and so does `find . -name '*.sync-conflict-*'` in
    `Notes/Claude/`. Read the copy, merge what is worth keeping into the
    note (or recreate the note under its own name where the newer change
    was a deletion), and delete the copy.
-   **On the NAS's own host there is no copy.** Local edits there touch
    the same files the service writes, so the last write wins with no
    conflict copy (`kluster.components.apps.memhub.store` documents the
    compare-and-swap boundary).
-   **Local writes are not validated by the service.** A note without
    `name` and `description` is listed by path alone in `bootstrap` when
    unlinked and found by body text alone in `search`, whereas the
    service rejects a `write` or `edit` missing either.

**A deletion through the service is final**: neither it nor the NAS
keeps the note, and syncthing carries the deletion to each machine. A
machine holding a change of the note that syncthing has not carried yet
is the exception: the newer of the two wins, so the note comes back, or
its text stays in a conflict copy
([`WinsConflict`](https://github.com/syncthing/syncthing/blob/v2.1.2/lib/protocol/bep_fileinfo.go#L210-L227)
in syncthing's source).

On either side, whoever deletes a note removes its line from the index
and from any other note that links to it. `delete` names those files; on
a machine, from inside `Notes/Claude/`:

    grep -rlF '<name of the file, without .md>' --include='*.md' .
