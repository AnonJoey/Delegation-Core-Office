# Operations and Security

## Data residency: what stays local vs. what leaves the machine

- **Local by default**: the Obsidian vault, SQLite vector/lexical index (`indice.db`), BGE embeddings, ingestion registry (`~/.delegation_core/ingested_sources.json`), logs, and optional `llama.cpp` inference all run locally on your machine.
- **Network traffic only when explicitly triggered**:
  - Model downloads from Hugging Face during initial setup (`delegation-core setup`) or when fetching embeddings/models.
  - Updates from the git remote of the source checkout when you run `delegation-core update`.
  - Opt-in web search (`[web]` extra + `web_search_enabled=true`).
  - Any external MCP client (such as Claude or Gemini) naturally receives the tool responses returned to it during your session.

## Loopback binding, tokens, and secrets

- The HTTP daemon binds to `127.0.0.1` (loopback only). Do not expose the daemon port directly to a public network.
- The token guards against other local processes; it is not network isolation. If `server_host` is set to anything outside loopback, `delegation-core doctor` reports it (`network_exposure`): whoever holds the token on that network can call every tool, and `dag_run` runs shell commands as the daemon's user. Prefer an SSH tunnel or a private network; if the port must stay open, restrict it in the firewall and set a policy such as `delegation-core policy set '*' dag_run block`.
- `dag_run` is in the `destructive` class: a policy written for that class (`'*' destructive require_approval`) covers it, and MCP clients receive it with `destructiveHint`.
- The master bearer token (`server_token`) is stored in `~/.delegation_core/config.json` and written into client configurations by `delegation-core clients`. Per-person tokens are created with `delegation-core token create <name>`, shown once, and placed in that person's client by hand (`docs/per-user-connection.md`).
- Session transcript export (`hooks/session_export.py`) redacts known credential shapes before writing raw transcripts into `Sessions/`, but you should still rotate any secret that was pasted into a terminal session.
- Agent session roots (`~/.claude/projects`, `~/.codex/sessions`) are skipped by default during external folder ingestion unless explicitly listed in `ingest_sources`, preventing raw session dumps from polluting the index.

## Files written on disk

- **`~/.delegation_core/`**: `config.json`, `ingested_sources.json`, client tokens, SQLite index (`indice.db`), local task/process state, and logs.
- **Vault directory**: plain Markdown notes, `_inbox/`, `Sessions/` transcripts (when enabled), and generated code-graph articles under `Reference/graphs/` (when `graph_build` is used).

## Security map: what the daemon reads, writes and sends

A checklist for whoever reviews an install. Each line names the code that does it, so the claim can be checked
against the version you run. See also [Lean profile](lean-profile.md) to turn off what you do not use.

### What starts on its own

| What | When | Where it is registered | How to turn it off |
|---|---|---|---|
| The daemon (MCP server on loopback) | at login | `~/.config/systemd/user/delegation-core.service` (Linux), `~/Library/LaunchAgents/com.delegation-core.plist` (macOS), a scheduled task (Windows); `service.py` | `delegation-core service uninstall`, or remove the unit |
| Session hooks: brief at start, transcript export at end | every Claude Code and Codex session | `~/.claude/settings.json` and the Codex hooks file, written by `delegation-core clients` and again by every `update` (`clients.py`, `HOOK_EVENTS`) | remove the entries; `update` writes them back |
| Scheduled tasks inside the daemon | by cron, see [Scheduled tasks](reference/schedule.md) | `agenda_tarefas` in `config.json`, default list in `vigia.py` | `agenda_enabled: false`, or a shorter `agenda_tarefas` |
| Fact extraction on every note write | each `write_note` / `vault_update_note` | `fatos_vault.py` | `fatos_enabled: false` or `fatos_na_escrita: false` |
| Background jobs at the end of `update` | each `delegation-core update` | `cli.py` (`_resgate_no_update`, `_reordenador_no_update`) | they run only inside `update` |

### What it reads

- The vault folder (`vault_path`) and the folders listed for ingestion (`ingest_sources`, `ingest_folder`).
- Agent session transcripts, for the session-end export: `~/.claude/projects` and `~/.codex/sessions`
  (`hooks/session_export.py`). They are not ingested into the index unless listed in `ingest_sources`.
- `~/.claude.json` and `~/.claude/settings.json`, to register hooks and clients (`clients.py`).
- Its own folder, `~/.delegation_core/`.

### What it writes

- The vault: notes written through the tools, `Sessions/` transcripts, and generated notes when the dream pass,
  digestion, bulletin or graph build are on.
- `~/.delegation_core/`: `config.json`, the index (`indice.db`), tokens, `processes.json`, logs, note history,
  `update_history.json` and `chaves_ligadas_por_padrao.json`.
- `~/.claude/settings.json`, the Codex hooks file and the client configurations (hooks and MCP entries).
- The service unit or plist above.
- On `update`: `git pull` or `git checkout` in the source checkout, and `pip install` into the venv.

### What it sends over the network

| Destination | What triggers it | Code | Off switch |
|---|---|---|---|
| Hugging Face (`huggingface.co`) | downloading the embedding model or the reranker when not cached (the reranker also in the background at the end of `update`), the Kompress model in `kompress setup`, local model files in `setup` | `embeddings.py` (`prefer_offline` sets `HF_HUB_OFFLINE=1` once the model is cached), `downloader.py`, `cli.py` | download once, then it runs offline; `HF_HUB_OFFLINE=1` forces it |
| GitHub API (`api.github.com`) | fetching a `llama.cpp` release in `setup` | `downloader.py` | not called outside setup |
| GitHub (`github.com`) | `delegation-core ocr-setup` (Tesseract language files) | `cli.py` (`OCR_IDIOMAS_BASE`) | not called outside that command |
| The git remote of the source checkout | `delegation-core update`, and also `update --check` (it runs `git fetch`) | `installer.py` (`git_state`, `update`), `canais.py` (`git ls-remote` for the stable channel) | do not run either |
| PyPI (`pypi.org`, or the index pip is configured for) | `delegation-core update` and the installer (`pip install` of the package and its dependencies) | `installer.py` (`_pip_install`) | do not run `update` |
| GitHub releases, through the `gh` command | the installer, when `gh` is installed: downloads the dashboard app package | `installer.py` (`_download_release_asset`) | not called outside install; skipped when `gh` is absent |
| A delegation-core daemon on another machine | the SessionStart hook, when `~/.claude.json` points the delegation-core MCP entry at a non-loopback host: it asks that host for the open processes (`GET /api/processes`) with the MCP bearer token | `hooks/session_start_brief.py` (`_processos_do_daemon`) | point the client at a local daemon, or `processos_enabled: false` in the local config (set on the daemon only, the request is still made and the section is left out) |
| Google Workspace, through the `gws` command | exporting a code graph to Google Workspace, only when `gws` is installed | `graph/google_workspace.py` | do not run that export |
| A web search provider (`ddgs`) | `search_web` | `server.py` | off by default (`web_search_enabled: false`) |
| `api.anthropic.com`, `api.openai.com` (or the configured upstream) | the optional token-saving proxy, when a client is pointed at it | `proxy/servidor.py` | off by default (`proxy_enabled: false`) |
| `unpkg.com`, `cdn.jsdelivr.net` | opening a generated graph HTML page in a browser (the page loads its viewer script) | `graph/exporters/html.py`, `graph/callflow_html.py` | the daemon does not fetch them; the browser does |
| Loopback only (`127.0.0.1`) | the local model server, the dashboard, the MCP port | `engine.py`, `dashboard_api.py`, `daemon.py` | `server_host` stays on loopback unless you change it |

Checked in the code: the FastMCP update check (`pypi.org`) and Hugging Face telemetry are switched off at start
(`cli.py`, `hub_local.sem_telemetria`), and ChromaDB, when present, is opened with `anonymized_telemetry=False`.

### Before publishing a fork or a branch of your install

The repository is public. Keep machine paths, user names, client names and tokens out of commits, branch names and
test fixtures: search the diff (`git diff origin/master | grep -i -E "<your names and paths>"`) before pushing.
Something already pushed stays in the history after it is removed from the files; removing it from the history
means rewriting it, which breaks `git pull --ff-only` (and so `update`) on every installed machine.

## Known limitations and OS notes

- **`vault_dead_refs`**: currently parses POSIX-style paths only; Windows drive-letter paths in notes are not validated as dead references.
- **Windows consoles and WDAC**: background hooks and scheduled tasks use non-console launchers (`pythonw` / `CREATE_NO_WINDOW`) to avoid spawning visible terminal windows; environments with strict WDAC policies may require allow-listing the venv Python executable.
- **macOS (Apple Silicon)**: local embeddings and `llama.cpp` can use Metal acceleration; see [INSTALL_MAC_MLX.md](INSTALL_MAC_MLX.md) for macOS-specific notes.
- **Cross-machine vaults**: if the same vault is synced across Linux, macOS, and Windows, absolute local paths written in notes from one machine will appear as missing paths on another; do not bulk-delete dead references without checking machine origin.

For the full list of environment variables and error codes, see [Environment variables](reference/environment.md) and [Errors a tool can return](reference/errors.md).
