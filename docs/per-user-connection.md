# Connect a person to a shared server with their own token

For the agent (Claude Code, Codex or another) that connects a person to a
delegation-core running on a shared server, and for that person's agent on the
other side. Follow the steps in order. The same guide in Portuguese:
[CONEXAO-POR-USUARIO.md](CONEXAO-POR-USUARIO.md).

The rule in one line: **one person, one token with their name, read-only by
default, over the private network.** The master token (`server_token`) stays
with the server's owner.

## What was measured

On 12/12/2026, on the gss server, from another machine over the tailnet. That
server runs the delegation-core-agents fork; the `token` command and the
read-only refusal message are identical in this repository (compared line by
line on the same day).

| Step | Result |
|---|---|
| `delegation-core token create teste-conexao-12-12` | read-only token, 43 characters, accepted without restarting the daemon |
| `initialize` and `heartbeat` with that token | 200, server `healthy` |
| `list_mcp_clients` | lists `client:teste-conexao-12-12` |
| `write_note` with that token | `permission_denied: the token for client:teste-conexao-12-12 is read-only` |
| request without a token | 401 |
| `token revoke`, then a request with the revoked token | 401, no restart |

Not tested: Claude Desktop (the `mcp-stdio` bridge reads the `config.json` of
its own machine), Codex with a per-person token, and a client policy
(`delegation-core policy`) applied to a per-person token.

## 1. On the server (whoever administers it)

1. Check that the daemon is up: `delegation-core status`. The person will
   reach it over the private network, so the daemon has to listen on an
   interface that network reaches. On Linux with systemd socket activation,
   see `ListenStream` in `~/.config/systemd/user/delegation-core.socket`. If
   it listens outside loopback, `delegation-core doctor` reports it
   (`network_exposure`); see [operations-and-security.md](operations-and-security.md).
2. Create the token, as the same user that runs the daemon:

   ```
   delegation-core token create <name>            # read-only: search, note reading, graphs, history
   delegation-core token create <name> --write    # also writes: only with the server owner's ok
   ```

   - `<name>` is the person's name, lowercase, no spaces (`joao`, `saad`). A
     person with two machines can have `joao-laptop` and `joao-pc`, so one can
     be revoked without the other.
   - The token is shown **once**, at creation. It is stored in the server's
     `config.json`, written with mode 0600.
   - The daemon accepts the token without a restart.
3. Check: `delegation-core token list` shows the name, the scope and the last
   4 characters of each token.
4. Hand the token to the person through a private channel you both agreed on.

## 2. On the person's machine

1. **Join the private network.** The administrator invites the person (for
   example to a tailnet). To check that the server answers, a request without
   a token must come back 401:

   ```
   curl -s -o /dev/null -w '%{http_code}\n' -X POST http://<server>:<port>/mcp
   ```

2. **Register the server in the client.**
   - Claude Code:

     ```
     claude mcp add --transport http --scope user delegation-core \
       http://<server>:<port>/mcp --header "Authorization: Bearer <token>"
     ```

     If the machine already has its own delegation-core, use another name
     instead of `delegation-core` (for example `delegation-core-shared`), so the
     local entry is not overwritten. For the same reason, do not run
     `delegation-core clients --claude-code` afterwards: it rewrites the
     `delegation-core` entry with the local machine's master token. After the
     `add`, reconnect with `/mcp`.
   - Codex: in `~/.codex/config.toml`, the same shape that `delegation-core
     clients --codex` writes, with the server's address:

     ```
     [mcp_servers.delegation-core]
     url = "http://<server>:<port>/mcp"
     bearer_token_env_var = "DELEGATION_CORE_TOKEN"
     ```

     and the token in the person's `DELEGATION_CORE_TOKEN` environment variable.
   - Any other MCP client over HTTP: the same address and the header
     `Authorization: Bearer <token>`.
3. **Check.**
   - In the client, `heartbeat()` answers.
   - With a read-only token, a tool that writes comes back with
     `permission_denied: the token for client:<name> is read-only`. That is
     expected, not a defect.
   - On the server, `list_mcp_clients` shows `client:<name>`.

## 3. Revoke or replace

```
delegation-core token revoke <name>            # the next request with that token gets 401
delegation-core token create <name> --force    # replaces the person's token with a new one
```

Revoking one token does not affect the others, and neither command needs a
restart.

## Rules for the agent

- **Never** hand the master token (`server_token`) to another person or copy it
  to their machine. Each person has their own token, so it is known who called
  what and only that person can be cut off.
- Read-only by default. A write token only with the server owner's explicit ok;
  note who approved it and when.
- The token is shown once: show it only to the administrator, in their session.
  Do not write its value into a vault note, commit, issue, shared drive,
  spreadsheet, log or group chat.
- Do not open the server to the internet (tunnel, router port) to connect a
  person: the private network is enough. A cloud agent calling this MCP is a
  separate decision, with a different design, and is outside this guide.
- A read-only token reads the whole vault: there is no per-folder scope today.
  Someone who must not see part of the vault does not get a token.
