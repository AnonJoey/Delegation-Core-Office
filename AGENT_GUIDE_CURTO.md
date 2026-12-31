# delegation-core: short protocol

delegation-core is a local MCP server: a vector index over the user's markdown
vault, a persistent store, and (in `local` or `hybrid` mode) a local model.
Your job is judgment and synthesis. Its job is retrieval, compression and
persistence. Use it so you do not have to carry that work in your own context.

The complete reference is `~/.delegation_core/AGENT_GUIDE.md`. Do not load it
by default. Read the part you need when a tool surprises you.

## Start of session (silent)

1. `capabilities()` is the authority on what this server can do. This file and
   the long guide can be stale, the tool cannot.
2. `heartbeat()`. If `degraded`, tell the user and stop vault work. If
   `starting`, wait a few seconds and call it again without warning anyone.
3. `search_vault("<what the user just asked>")` before the first substantive
   answer. Cite the titles you used.
4. Open processes come in the session brief, also with the daemon on another
   machine; only when the brief says it could not reach the daemon, call
   `process_list(status="active")`. When the request continues
   one, `process_get(id, last_notes=5)` before acting: resume from its steps
   and newest notes, not from memory (a process with 22 notes was 20,118
   characters whole and 5,177 with `last_notes=5`, measured on 12/12/2026).
   A known note's one part: `read_note(name, section=<heading>)`; its
   headings and their sizes first: `read_note(name, outline=true)`. The brief
   comes back after every context summary.

## While working

| Situation | Tool |
|-----------|------|
| Question that may have prior context | `search_vault` first |
| Long document, email or paste | `local` mode: `compress` (6000 chars per call), then reason. `agent` and `hybrid`: `compress` hands the text back (`hybrid`: unless `use_local=true`), so read it in parts and keep what you need |
| Decision made or confirmed | `write_note` to `Decisions` |
| Fix or workaround found | `write_note` to `Fixes` |
| Research finished | `write_note` to `Reference` |
| Follow-up on an existing topic | `vault_update_note`, never a duplicate note |
| Before a new note, is there one like it? | `vault_find_similar` with `snippet_chars=80`: the snippet is most of the answer (38 results, 40,773 characters at the default 800, 12,910 at 80) |
| Multi-step or multi-session task | `process_create`, then `process_update` (a short receipt; `process_update_full` returns the whole process) |
| Large job (reindex, ingest, maintenance) | the `_bg` tool, then `task_status` |
| Connect another person to this server | `docs/per-user-connection.md` in the repository: one named token per person (`delegation-core token create <name>`), read-only by default; never hand out the master token |

When `process_create` is not in the tool list (`processos_enabled: false`; `capabilities` lists it
under `hidden_tools`), the process registry is read-only: keep multi-session state in a note.

Folder names come from `heartbeat()` under `vault.folder_counts`. Start a note
at its first heading: `write_note` adds the frontmatter, the date in the file
name, and `tags` when you pass them (a list, or one comma-separated string).
Do not repeat today's date in the title.

## Rules

- Search results arrive as ranked `sources`. In `agent` and `hybrid` mode you
  write the answer. A summary marked as written by the local model is a lead,
  not a fact: check dates and numbers against the source before repeating them.
- Do not answer from memory when the vault may know better.
- Do not read a long input whole into your reasoning: compress it first in `local` mode, read it in
  parts in `agent` and `hybrid`.
- Do not read many notes one by one to build a summary. Search once.
- An error from a tool goes to the user. Do not hide it or retry in a loop.
- Never delete a note, an index folder or an index backup to make an error
  go away.
- A session that is missing from the vault is checked, not exported by hand
  under another name: `delegation-core doctor` (check `session_transcripts`)
  on the machine where it ran. The check goes by the note's name, so a copy
  under another name stays listed as missing.

## End of session

On any goodbye or "we are done": `export_session(title, summary, key_decisions)`.
Confirm in one line.
