# Changelog

All notable changes to the Delegation-Core Office project (v0.1.0 to v0.15.0) are documented in this file.
This changelog is derived directly from the canonical versioning recorded across the codebase and vault archives.

---

## Unreleased

### Security

- **A credential in a section title or in the name of an `_inbox` file is covered** before it becomes a file name, a title in the index and a line of the summary.
- **`embed-model --reindex` keeps the excluded patterns of each ingested folder.** Files left out at ingestion entered the index, and the pattern was removed from the registry.
- **Stripe test keys, Stripe webhook secrets and session cookies are covered** like the other credential formats.
- **A credential in the title of a note is covered before the title becomes a file name.** `write_note`, `export_session`, `vault_rename_note` and the digest of a session covered the text of the note, while the file name and the title in the index kept the credential. A `compress` answer with a credential in it is no longer kept in the result cache.
- **The API proxy sends a key only to the provider it belongs to.** `/v1/models`, `/v1/files`, audio, images and moderations with an OpenAI key went to the Anthropic address, key included. Outside the paths of a single provider, the credential now decides.
- **More credential formats are covered before text is saved**: GitLab, npm, SendGrid, DigitalOcean, Telegram, Google access tokens, Azure SAS signatures, `Authorization: Basic`, names ending in `token`, PGP private keys and a private key whose end is missing. A note that only quotes the `BEGIN` and `END` markers is no longer emptied between them.
- **A credential at the point where a long message is cut no longer reaches the exported transcript.** The message was cut at 8,000 characters before the credentials were looked for.
- **A credential in a local model task or in a memory record is covered before it is saved.** The prompt, the note and the answer went in clear to `local_tasks.json`; in `memory_capture` and `memory_upsert`, the start of the text became the file name and the summary became the title in the index, credential included. What was saved before this change is not rewritten.
- **A credential in a search question, a process or a note proposal is covered before it is saved.** The question went in clear to `recordacao.sqlite3`, and from there to the alerts and `recall_stats`; names, steps, notes and evidence went in clear to `processes.json`, and the new text of a proposal to `proposals.json`. The passage a proposal replaces stays as it is in the note, because it has to match. Entries saved before this change are not rewritten.
- **`extract_source_maps` writes only inside the output folder.** An absolute path in a map overwrote the source file it named. Two packages with the same relative path (`../src/index.ts`) no longer end up in one file, and a `null` source is skipped.
- **`graph_hook_install` writes the folder and the name as literal text.** A name with a quote ran as a command at every commit, and a `$` in the folder name was expanded. Run the install again in the same folder to replace the block of an existing hook; the block of another folder is left alone, with an error that says so.
- **An approval is spent once even while the command line is deciding another one.** The two programs wrote `approvals.json` with no lock between them, and an approval already used came back.
- **`config revert` no longer brings credentials back.** It wrote the whole older revision, so a client token revoked after that revision was valid again (measured on 29/12/2026). The master token, the client tokens and any other top-level secret key now keep their current value, and the command says which ones. With `config.json` unreadable the revert is refused, because the current credentials cannot be read: fix the file, or move it aside and revert, and the settings come back without credentials.
- **`tool_policies` stays in force when `config.json` becomes unreadable.** With the daemon running, one extra comma in the file released every blocked tool, with nothing in the log. The last policy read now stays in force and the log says so; a daemon that never read a valid policy from that file allows only read tools until it is fixed.
- **A private key and a bearer value on the next line are covered in the `logs` tool and in the dashboard log view.** A change made after v0.18.0 covered each line on its own, so the body of a private key and a bearer value on the next line were returned in clear. A key whose first or last line is missing from the part of the file that is read is still not recognized.
- **`export` and `backup` leave out the credentials of the registered MCP servers.** `mcp_workspaces.json` went into the package as it was, with the values of `env` and `headers`. They are now empty in the package and listed among the keys left out, and an import keeps the ones of the machine, with the `args`, `url` and `command` in which the export covered a credential. A token in `args` whose format is not recognized still goes in the package. Packages made before this change still hold them.
- **Saving a note in the dashboard no longer copies a credential, or a file outside the vault, into the note history.** The text sent was recorded as it came, while the note on disk had the credential covered; and a path outside the vault was refused only after the file had been recorded.
- **A credential typed in a command is covered in the saved outputs.** Only the output was covered; the command went to `saidas.sqlite3` as typed, and `recall_output` returned it. Rows saved before this change keep it until they expire (30 days).
- **A manual handoff goes only to the repository it was written in, with credentials covered.** The project is the name of the folder, so two repositories with the same name received each other's handoffs. Handoffs are off by default.
- **The configuration folder is readable by its owner only.** It was created with the default umask (0755 on most systems). It is now created with 0700, and the daemon removes group and other access from an existing one when it starts. Files inside keep their mode. On Windows the folder keeps the permissions it inherits.

### Added

- **Alerts for the digestion and for the local model queue.** `digestao_parada` opens when a digestion gives no signal for 30 minutes, when a stalled one lost its turn in the last 24 hours, when three runs in a row had pending transcripts and summarized none, and when transcripts left the queue after failing three times in a row. `fila_do_modelo_parada` opens for an hour when a request gave up waiting for a slot. These signs went only to the daemon log or to who made the request.
- **`doctor` checks the session transcripts.** `session_transcripts` counts, per client, the conversations of this machine without a transcript or newer than it, and the session brief shows one line when the automatic check left any. `python -m delegation_core.sessoes_sem_transcricao` lists them, `--exportar` exports the stopped ones now, and `--exportar <session id>` exports that one even if its transcript was deleted.

### Fixed

- **A session that did not close normally reaches the vault at the next session start.** The transcript was written only by the session-end hook, which does not run when the client crashes, and a session resumed after its export stayed with the old transcript. In `automatic` mode, the session-start hook now starts a check in a separate process: it compares the Claude Code and Codex conversations of this machine with the notes in `Sessions` and exports the ones idle for more than one hour that have no transcript, or have more messages than it. It starts no new export after 120 seconds; what did not fit is left for the next session start. Two checks are at least 10 minutes apart, except after one stopped by that limit. **The first check exports the history the clients still keep on the machine**, also from before the install or from a time in `manual` or `off`: set `session_transcripts` to `manual` or `off` if you do not want that; with either, nothing is checked or exported. A transcript you delete, move out of `Sessions` or rename is not exported again by the check, even if the conversation grew: the notes already seen or written are remembered in `~/.delegation_core/sessoes-vistas.jsonl`, also after the vault is renamed or moved. If that file cannot be written, nothing is exported and `doctor` says so. If you resume that conversation, the session-end hook writes its transcript again, as before. With the sessions folder missing or unreadable, nothing is exported. Details in `docs/INGEST_CONFIGURATION.md`.
- **`exported_at` in a transcript now has the UTC offset**, so it means the same instant on a machine in another time zone. Transcripts without it are still read as local time.
- **A file in the open project no longer runs in place of a standard library module** in the processes that the session hooks start (the check of the stopped sessions and the Codex session-end export). They started in the project folder, where a `json.py` was imported first.
- **The git hook of the code graph no longer runs a file of the repository in place of a standard library module.** Git runs it from the root of the repository, where a `json.py` was imported first. A hook already installed is still recognized, and keeps the old form until `graph_hook_install` runs again.
- **Linking a transcript that left the digestion queue does not bring it back.** The record of the transcripts that always fail, or that have nothing to summarize, included the lines written by note linking. Records already written stay valid and are updated at the start of the first run.
- **The summary of a resumed session is redone.** `digest_transcripts` skipped every transcript that already had a summary, so the part of the session after the first export was never summarized. The summary now records which text it was made from (`digere_assinatura`) and is rewritten in the same file when the transcript changes; the previous text goes to the note history when it is on. Links added to a transcript by note linking do not count as a change, also when the conversation itself had a `## Related` heading. A summary from before this change is redone only if its transcript was exported again after it.
- **A digestion stuck on one request no longer holds the queue.** The next runs answered `em_andamento` until the daemon restarted (54 minutes in the case measured on 22/12/2026). A run without a signal for 30 minutes now loses its turn to the next one, and stops without writing when it wakes up. `em_andamento` now says which transcript, which step and how long without a signal.
- **A request to the local model no longer waits for a slot for ever.** After `llama_queue_wait_sec` (900 by default) it fails with an error that says how many requests are running and waiting. Tools that wait for the local model can now return this error where they used to stay open.
- **The model speed is measured on the first request long enough to tell** when no calibration was recorded, so the estimated times and time limits do not stay on the default until `calibrate` is run.
- **The nightly heal keeps an edit made while the model was answering.** The text read at the start of the round was written over it; the note now waits for the next round.
- **Rebuilding a code graph no longer deletes a note you put in its folder.** Only notes marked `source: graph_build`, or listed in the graph registry, are removed.
- **A split document with a failed section goes to `_failed`**, not to `_processed`. The file name of a section note uses a hyphen between the document and the section, as its title already did.
- **`embed-model <current model> --reindex` reindexes.** It answered "already in use" and stopped, and it is the command the switch itself tells you to run.
- **Running the setup again and pressing Enter keeps the search model of the existing index.**
- **Evidence added after a process is done counts**, and the process leaves the list of those without evidence.
- **`logs` refuses an unknown level** (it was ignored), accepts `warn`, and keeps the traceback lines that follow an accepted line.
- **`process get`, `process list` and `compress` print brackets as written**, and `compress` says on stderr when the text is longer than what it reads.
- **A note that mentions `graph_build` is found by the word search again**, and `note update` without the daemon no longer adds a second `## Related`.
- **Renaming a note also repoints its links to itself**, does not bring back a note deleted meanwhile, and an undone rename keeps later edits.
- **A workflow with an empty `name:` runs**, and an ambiguous process id in the dashboard answers 400 with the candidates.
- **Renaming a note keeps an edit made while the vault was being read.** Every note is read before the first one is written, and an edit saved in between (Obsidian, the sync, another tool) was written over. Each note is now read again right before it is written.
- **A long text no longer truncates the others in its embedding batch.** When llama-server refused a batch for size, every text in it was cut in half. The batch is now sent one text at a time and only the text that does not fit is cut.
- **The index migration refuses to replace the SQLite index the running daemon uses**, also with `--from`. The daemon went on writing to the folder that had been moved aside.
- **The automatic note rescue runs again while some history entry could not be read.** An entry that was only in the cloud during the first run was never tried again.
- **Graph hook in a shared hooks folder**: `graph_hook_uninstall` removed the block of another repository and `graph_hook_status` said the hook was installed here; both now look at the folder the block names. A `post-commit` without execute permission returns a warning, and a hook that is not UTF-8 no longer stops the two tools and keeps its bytes.
- **An accent in `server_token` no longer stops `filter-output`**: the command runs without the daemon, as with any other connection failure.
- **A reindex in which the same notes fail every time warns once, also when the first failure came together with new notes.**
- **A generated note inside a `markdown` fence loses the fence also when the model adds a sentence before and after it.**
- **`delegation-core proposals` writes the unreadable file error to stderr.**
- **A code block near the start of a synthesised note keeps its fence**, and notes that never index raise the reindex failure
  once, not at every run.
- **`approvals` and `proposals` name the file when their JSON cannot be read**, instead of ending in a traceback, and a
  `status_cards.json` with the wrong shape is no longer replaced by an empty one.
- **`test-drive --dir` refuses a folder that belongs to another install**, keeps notes that were already there, and a failed `--from` copy leaves nothing half done.
- **A reindex in which no note could be written is a failure.** With the embedding server down or the disk full, the schedule and the job said "ok", `reindex` printed "0 notes indexed" with a check mark, and a pending rebuild of the index was marked as done. It counts when nothing was indexed and either every note failed or ten or more did; the notes stay for the next run.
- **`delegation-core policy set` refuses a tool that does not exist**, and suggests the closest names. A rule for `vault_forget` was saved and blocked nothing. `policy show` points out rules like that already in the file.
- **Save in Settings writes only what was changed, and stays off until the settings load.** When the load failed, Save wrote the defaults of the page over the whole configuration and said "Settings saved". A save with nothing changed turned `llama_ngl: 0` into 999 and rounded `search_threshold` to steps of 0.05.
- **`/api/config/update` checks every field before it applies any**, and answers 400 with the reason. A bad value in the middle left the earlier ones in the memory of the daemon and out of the file, and values such as `NaN` or a context below zero were written. A write that fails (disk full) also puts the memory back.
- **The dashboard opened from another machine, or on a changed port, talks to the address it was opened from.** It called port 8788 of the machine of the reader, and every tab was empty.
- **A late answer no longer replaces a newer one** in the process detail, the status filter, Search and Ask, the notes filter and the code graphs. Opening process B right after A could leave the buttons acting on A.
- **Saving a note with `content` that is not text answers 400.** `null` was written as the word "None" over the note.
- **A finished step keeps the time it was finished**, its box cannot be unticked, and a step number outside the process answers 400.
- **`[[R&D]]` opens from the note view.** The target was escaped twice, so any title with `&` or quotes was not found.
- **Start llama.cpp says when the binary or the model file does not exist**, and the Observatory link carries the token of the page.
- **`test-drive --dir` no longer removes a folder that already existed.** It deleted the whole folder on exit, with whatever was in it. Only a folder the command created is removed.
- **A synthesised note is no longer cut at a paragraph that starts with "This is", "Note that", "File:" or "Rules:".** Everything after it was dropped. Code blocks in the note keep their fences, and a heading that only has subsections stays.
- **A comment inside a code block does not split a file from `_inbox`.** `# install` in a script became the title of a note, and the block was broken in two.
- **On Windows the scheduled tasks are registered without the default 72 hour limit**, after which Task Scheduler stops the daemon, and also run on battery. Written from the Microsoft documentation and not yet run on a Windows machine; when the change is refused, `service install` says so.
- **The systemd unit and the launchd plist accept a path with spaces, `%`, `$` or `&`.**
- **Setup accepts a vault path pasted between quotes** and shows the default MLX model and the `[y/N]` hint, which the terminal formatting swallowed.
- **`export_session` answers with the reason when the note cannot be written** (disk full, folder without permission); the error went up as an exception.
- **The repair of notes made from empty sources passes over a note that is not UTF-8** and over the trash folder. One such note stopped the whole search.
- **One damaged byte in `search_feedback.jsonl` no longer hides every vote**, and a question with a Unicode line separator is read back whole.
- **Compacting old notes never removes the only copy of the text.** With the note history off or failing, the full text was replaced by its summary and existed nowhere else; such a note is now skipped, with the reason. A transcript waiting for its digest is compacted only after it.
- **A session with half an emoji in it is exported.** One such character left the whole session without a note and an empty `.tmp` file behind. A `:` in the working folder no longer breaks the frontmatter of the transcript.
- **A digest is not repeated for ever** when the transcript name ends in a quote or contains something shaped like a credential, and one very long line is split before it goes to the model.
- **A resumed session receives the handoff another session left**; it was refused as a closed session.
- **A note about a license is no longer discarded from the inbox as if it were the license.** The name of the license counts only when it is the title of the text.
- **`vault_rename_note` takes along the readings, the findings of the dream and the search records of the note.**
- **A question that found nothing counts as a gap**, a broken index is reported by `dream_run` and `status_cards` (it looked like a night without findings, and like notes that had disappeared), and a slow card no longer holds the others.
- **`graph_changed_notes` is not misled by a removed line that starts with `--`** or by a space in a file name, and a path the daemon has no permission to look at is not reported as dead.
- **One malformed entry in `client_tokens` no longer refuses the valid tokens after it.**
- **The classifier recognizes folder names with an accent or a space**, a bracket left open no longer joins the rest of a list, and a long camelCase name no longer ranks above a better match in `graph_query`.
- **The daemon starts when the model speed cannot be measured**, does not measure it in `agent` mode, and never records an invented speed. A model server that is slow to start is waited for, and not started twice.
- **Requests from different event loops no longer share one HTTP connection to the model server**; one of them closing it broke the other. A cancelled request gives its place in the queue back.
- **A model download that is not a model is refused.** A login page saved in its place was kept as the model; a damaged file already on disk is set aside as `.invalid` and downloaded again. Two downloads of the same model no longer write to one file, and Linux on ARM gets its own binary.
- **An embedding model that was only partly downloaded no longer turns offline mode on**, and an embedding server with the wrong model is refused on every call, not only on the first.
- **A search that runs while another program deletes notes from the index no longer fails.**
- **`git log -p` and `format-patch` output keep the right counts** with `commit < sha`, a patch signature or a file without a `diff --git` line.
- **A character outside UTF-8 in a client config or a command no longer stops the program**, and `clients --codex` prints the block with its `[mcp_servers...]` header.
- **The client config that holds the server token is readable only by its owner.** `clients --antigravity`, `--cursor` and `--opencode` wrote it readable by every user of the machine; running the command again fixes the file. The backup copy and a `~/.claude.json` with a token get the same mode. A config that is a symlink stays one, and a file with an unexpected shape is left as it is, with an error, instead of being replaced.
- **Install and uninstall**: the installer takes the newest local build of the panel (it took the first by name, an old version), replaces an AppImage that is open, and leaves no half-copied skill behind. A malformed Claude Desktop config no longer stops the upgrade. `uninstall` says "refused" when it refused (it printed "Uninstalled"), lists what stays in the folder, and removes the panel's menu entry.
- **`window_*` and `workspace_*` answer with an error when `~/.claude.json` cannot be read**, instead of failing with a raw exception.
- **`clients --codex` never leaves `config.toml` invalid.** It added a second table when ours was written in another form, did nothing when the name was only in a comment, and the setup showed a successful addition as a failure.
- **One wrong filter in `filters.toml` no longer takes the others down.** A missing field, a wrong type or a file that is not UTF-8 made every filtered command fail; the wrong filter is now skipped with a warning.
- **No command output is cut without a way back.** Below a certain cut the log, search and diff compressors gave no `hash` to recover the original, and `git log -p` lost the message of the commits with no notice. `grep: ...: Permission denied` and `Binary file ... matches` are now shown, a file with an accent in its name is counted apart from the one before it, and the file mode is the real one (it was always 100644). A removed line such as `-- a/x` is no longer taken for the name of the file.
- **Text typed while a note is being saved in the panel stays in the editor**, over the version just saved; it was dropped.
- **Relink, backlinks and merge skip a note they cannot read whole**, and relinking the vault root no longer touches `.lixeira`: a forgotten note got links and came back to the search.
- **`memory_upsert` keeps the version it replaces in the note history**, keeps the scope the record had (an agent that updated a company record took it for itself), and checks the whole list before the first write. A record that cannot be read, is in Windows-1252 or starts with a BOM no longer breaks `memory_list` or `memory_query`.
- **`dag_run` runs a `command` given as a list with all its arguments.** Only the first one ran, with `success`. A list with one item is still a shell line. `depends_on: build` means `[build]`, a run stopped by an exception is closed as `failed`, and a long output keeps its start and its end.
- **One malformed entry in `local_tasks.json` no longer discards the queue or stops the worker.** It is skipped, and the file as it was is kept in `local_tasks.json.corrupt`, one copy per damaged content. `local_task_list` returns long texts cut at 300 characters, with their size.
- **Document conversion and ingestion read more of the file**: text inserted with track changes and inside content controls in Word, the table of contents, tables in their place, `|` in a cell (`convert_to_markdown`), a workbook with a chart sheet, CSV separated by `;` or tab (a comma before a space, as in `Street X, 10`, does not count as the separator), and CSV cells above 131,072 characters. `convert_to_markdown` says which PDF pages have no text.
- **A text file that became empty leaves the search on the next ingest.** If a copy of its text is outside the folder being ingested, the answer names it, with its source, in `waiting_for_other_sources`. `ingest_folder` says which files already ingested still answer searches after a new `exclude`, and which tables were cut.
- **`search`, `note read` and `graph report` print the text as it is.** `[x]` disappeared and `[/etc/hosts]` stopped the command with an error.
- **`graph_changed_notes` finds files with an accent in the name** and works with `diff.noprefix`. `graph_affected` cuts the report at 300 lines, and the GraphML and SVG exports accept a control character and a `$` in a label.
- **The bulletin is written with an `agenda.json` edited by hand**, and says when the note history could not be read. `standup(project=)` finds a file name whose accent is stored apart from the letter, as macOS does.
- **A new link under `## Related` no longer lands between an item and its indented continuation.**
- **Two folders with the same name no longer share a graph.** Building the second one with `force`, or its commit hook, replaced the graph of the first. The build now answers with both paths and asks for a `name`; that name with `force=true` replaces on purpose. A folder inside the other counts as the same project.
- **The commit hook runs when the repository already has a `post-commit`.** It went to the end of the file, after an `exit 0`. It now goes right after the first line, and a hook that is not a shell script is left as it is, with an error that says so.
- **A slow expression in the `logs` filter no longer stops the daemon.** `(\w+\s?)+failed` held every other request. An expression with a repetition now runs in another process, with a limit of 5 seconds.
- **The dashboard editor keeps text that was not saved** when another note is opened and on New note and Restore: Edit on that note brings it back. Cancel and Save drop it. It is kept only while the page is open. Rename asks to save or cancel first.
- **Restore brings back the version that was clicked.** Versions were chosen by position, and a copy taken between the list and the click moved them. `vault_note_restore` accepts `version_id`, and the answer says which version came back.
- **`vault_correct_note` and an applied proposal cover only credentials that touch the changed passage.** A sample password in another paragraph was replaced with no notice. What was covered is in `secrets_redacted`.
- **`proposals apply --force` works on a stale proposal**, `proposals reject` on an applied one says that it was applied (exit code 1), and applying keeps the file mode of the note.
- **A note in cp1252 can be updated, corrected and receive a proposal**; it is saved as UTF-8, also from UTF-16. A note that mixes encodings is refused, and `relink` and merge skip it: they saved it with the text replaced. A note in another one-byte encoding, such as Windows-1251, is still read as Windows-1252; the file as it was goes to the note history first.
- **A title with `#`, `^`, `[` or `]` gives a file that a link can reach.** These characters become `_` in the name of new and renamed notes; the title keeps them. Existing files are not renamed.
- **A title or a list of aliases written over several indented lines in the frontmatter is replaced whole**; the rest of the old text stayed and the frontmatter no longer parsed. A `## Related` inside a ``` block is not taken for the section of the note.
- **A record edited by hand with the wrong shape no longer breaks `doctor` or `question_list`**, `process_watchdog` accepts a long chain of blocked processes, and a click on `[[note#section]]` opens the note.
- **A setting changed in the dashboard no longer overwrites a `config.json` that is being edited by hand.** With the file unreadable, the save used the copy loaded when the daemon started and the edit was lost from the file. The dashboard now answers 409 with the reason and keeps the previous value, and `config_history` also keeps a copy of a file that is not text.
- **`config.json` keeps only what was chosen.** Every save wrote all the settings, so the defaults of that day stayed frozen in the file and a later version could not change them; a key this version does not know was erased. A save now writes the keys already in the file, the ones that differ from the default and a short fixed list (keys other programs read directly, plus the embedding model and its search threshold), and gives unknown keys back as they were. A default frozen by an earlier version stays: with `"brief_processos_max_dias": 0.0` in the file, set it to 30 by hand if you want the new default.
- **A value of the wrong type in `config.json` is read or refused, not taken as is.** `"processos_enabled": "false"` kept the feature on, because a non-empty text counts as true. Text that reads as true, false or a number is converted, and a single text becomes a one-item list where a list of names is expected. `null` turns off a switch and four limits where 0 means off (`dashboard_port`, `local_idle_shutdown_sec`, `loop_watchdog_sec`, `brief_processos_max_dias`), and an `agenda_tarefas` that is neither a list nor `null` runs no task. A value that cannot be read stays in the file as written until that setting is changed; the setting runs with its default, except `tool_policies`: a running daemon keeps the last rules it read, and one that has read none allows only read tools. An empty value (`[]`, `""`, `false`, `null`) means no rules. `doctor` lists the values converted to another type (except a `null` read as off) and the ones it could not read; it shows a converted number or true/false, and only the type of anything else.
- **Two programs saving `config.json` at the same time no longer leave the file empty.** Both used the same temporary file, with no lock. The commands `token`, `policy`, `session mode`, `index-migrate` and `embed-model` now save only the settings they changed, so they do not undo another setting saved in between. `setup` and `config revert` still write the whole configuration.
- **The hooks cope with a hand-edited `config.json`.** `"session_transcripts": "off"`, `false` or `{"mode": "Off"}` turns capture off (it was read as `automatic`), and a file that is not a JSON object no longer raises an error in the hooks or passes the uninstall check.
- **On Windows, the daemon shuts down cleanly when the app that started it is gone.** The signal it sent to itself ends the process at once on Windows, so the index checkpoint and the session cleanup did not run.
- **A note saved as "UTF-8 with BOM" keeps its frontmatter.** Its title was the file name, the `client` filter did not find it and its aliases were not link targets. When delegation-core rewrites such a note, the mark is left out. Notes already indexed are read again after `delegation-core reindex --force` or their next edit.
- **The `folder` filter of `search_vault` finds a note in a subfolder after it is edited.** Each write path sent the index its own idea of folder and title: after a `vault_update_note`, a note in `Reference/clients/` was indexed under `clients` and the filter `folder: "Reference"` missed it, and so did the notes that received a link back. The index now takes the top folder from the path and the title from the frontmatter, for every write (with a folder such as `Reference/clients` listed in `vault_folders`, that entry is the folder, also in the word search). A row written the old way is corrected the next time its file is read by a reindex.
- **`vault_update_note` with `expected_hash` covers only the appended text, and says what it covered.** It rewrote the whole note through another path, so a credential-shaped text already in the note was replaced too, with no `secrets_redacted` in the answer. It now follows the same path as an append without the hash.
- **Notes with accents in the name are found whichever way the accent is stored.** A name that came from a Mac stores the accent as a separate character, and the same name typed elsewhere answered "Note not found". Links are compared the same way: a link to such a note no longer counts as broken, `vault_rename_note` rewrites it, and the dashboard graph draws it. A word search typed that way finds the note too.
- **A note saved in the old Windows encoding (cp1252) is read, indexed and counted.** One such note broke `vault_note_links` for every other note and the dashboard graph, and the note itself never reached the index. `vault_rename_note` on it answers with the reason. A link to a document of `external_link_dirs` also works: its full path is returned.
- **`vault_rename_note` with a backslash in the title writes the title that was asked for**, instead of a frontmatter that does not parse (`C:\Users`) or a tab (`C:\temp`). A `title:` line in the body of a note without frontmatter is left alone, and a path such as `./Decisions/x.md` no longer leaves the old name in the index.
- **`export_session` follows the title rules of `write_note`.** Today's date at the start of the title is not repeated, a line break becomes a space, an empty title is refused and a NUL byte does not reach the file.
- **`read_note` with `section` reaches repeated headings.** The answer that says several headings match now numbers equal ones (`## Notes#1`, `## Notes#2`), and those names are accepted. `## C#` keeps its `#`, a code fence inside a longer fence does not end it, a comment in the frontmatter is not a heading, and a note that starts with a `---` rule keeps the headings after it.
- **`update --rollback` goes back to another version after repeated updates.** An update that brought nothing recorded the current commit, and the rollback returned to it. A rollback to a version without the notice of new keys no longer ends in an `ImportError`.
- **`update` leaves a stopped daemon stopped.** Registering the service started it, also with `--no-restart`; the command now says that the daemon was not started. A daemon that was still loading, or stuck, when the update began is started again. On Linux without `systemctl` and with no daemon running, the update is no longer refused: it installs the code and ends with `service_not_registered` (exit code 1).
- **The stable channel ignores release candidates.** `v0.19.0-rc1` was taken as newer than `v0.18.1`. When the newest release is older than the current checkout, `update` says how many commits it goes back.
- **`update` names the files that block it, and shows the message of git when git fails**, which was counted as uncommitted changes; `update --check` does the same, with exit code 1. The service is registered with the program of the running installation, not with another one found first in `PATH`.
- **One malformed entry in `processes.json` no longer breaks `heartbeat` and `process_list`**. An entry that is not an object leaves the file at the next write, which first keeps a copy beside it (`processes.json.malformed-<date>`), and a text in the place of the steps or notes list becomes its only item. Several programs that create the file at the same time no longer lose a process. A `step_done` below -1 is reported as ignored.
- **An empty id no longer selects the only open question, proposal or approval request.**
- **An unreadable date in `agenda.json` no longer stops every scheduled task**, nor does an entry that is not an object, and two identical background jobs submitted at the same moment run once.
- **A nightly reindex or a digest that fails in the background counts as a failure of the task.** The schedule recorded `ok` when the work was handed over and cleared the count of failures, so a job that failed every night raised no alert. The status is now `em_segundo_plano` until the work ends, and then `ok` or `erro`. A digest in which every transcript failed also counts as a failure.
- **Prompts and instructions follow what the install has on.** The `ask` prompt points to `search_vault` where `ask_vault` cannot answer, `continue_process` does not ask for process tools when `process_update` is hidden, changing the engine mode in the dashboard also changes the server instructions, and the session brief leaves the process section out when the registry is off on a remote daemon.
- **Saving a setting in the dashboard does not move a running daemon to another vault or embedding model.** With `config.json` changed on disk since the daemon started (`embed-model`, `index-migrate` or an edit by hand), any save made the running daemon take those values without reopening the index. They now apply when the daemon restarts.
- **The first-open screen and the index quarantine save only their own settings**, so a client token created in between is kept.
- **`import --map` accepts a trailing slash**, and from Windows to Linux (or back) the rest of the path takes the separator of the destination. Also, `update --check` ignores files left by editors and by the system.
- **Maintenance does not write to files outside the vault.** A document in `_inbox` that repeated an ingested file was merged into that file, on the user's disk, or a `## Related` list was added to it.
- **`_processed` and `_failed` keep every original.** A second file with the same name replaced the first; it now gets `-2`, `-3`, and so on, and its `.meta.yaml` follows it.
- **In agent mode, a note made from `_inbox` keeps the whole text.** The text went through the cleanup meant for model output, where a paragraph starting with "This is" removed the rest of the note, and was cut at 10,000 characters, both without a notice. In the other modes, the note written when the model fails carries the whole text too.
- **The repair of low-quality notes keeps the frontmatter, the `## Related` list and what comes after it.** Text appended below the list was erased, with `client`, `tags` and `aliases`. In agent mode, where there is no model, notes are left alone. Notes too short or too long for the model no longer take the places of the run, and one that did not improve goes to the end of the queue.
- **`repair-empty-source --apply` changes only the note with the name of the source.** `plan.html` reached every note with "plan" in its name. When another source of the same name has text, nothing is changed and `ambiguous_sources` lists it. The change goes to the vault history, when that is on.
- **Notes in `Sessions` and the other never-merge folders do not receive a merge from a file sent to another folder.**
- **Text files in cp1252 and UTF-16 are read with their accents** in `_inbox`, ingested folders and `convert_to_markdown`.
- **Text shared by two ingested files stays in the search index when one of them changes.** When one of them is forgotten, it returns with the next ingestion of the source. Files indexed before this version without their repeated text need one `ingest --force` to gain this.
- **Two configured sources, one inside the other, no longer index the same files again on every run**, and `ingest_configured` lists the files that failed.
- **A broken link in a notes folder (the lock file of Emacs is one) no longer stops the reindex, `relink` and the note list.**
- **`relink` says how many notes it changed**, answers with an error when the folder does not exist, and leaves the originals in `_inbox` and `_processed` alone. A `folder_hint` with `..` is ignored.
- **A Markdown file split into sections gives its `client` and `tags` to every section**, and a spreadsheet cell with `|` or a line break no longer breaks the converted table.
- **A file that cannot leave `_inbox` (open in another program) becomes one note, not one per maintenance run.**
- **Text between two `---` rules at the start of a file stays in the note**, and a file that is valid UTF-8 is never read as cp1252.
- **A damaged list of questions, proposals, approval requests or MCP windows is no longer replaced by an empty one.** The commands that change it answer with the path of the file and write nothing.
- **Two Codex sessions opened within about a minute get one transcript note each.** Both used the first 8 characters of the session id, which in Codex are the time, and the second replaced the first. The second note now carries the whole id.
- **One malformed line in a session file no longer shortens the transcript already saved.** The reading stopped at that line, and the part before it replaced the complete note.
- **`vault_note_restore`, `vault_note_diff` and the compaction of old notes keep the accents of a note saved in cp1252.** The restored note had U+FFFD in their place.
- **The window and workspace tools keep the mode and the symlink of the client's configuration file**, which went from 0600 to 0644.
- **A digest that could not be written to disk counts as a failure and keeps the work done**, and notes whose fact extraction fails go to the end of the queue instead of holding it.
- **`dag_run` refuses two steps with the same id** (the first never ran and the answer was `success`), ends the whole process tree of a step at its timeout, and covers credentials in the recorded output.
- **A broken link in the vault no longer stops `standup` and `export --with-vault`**; the export lists what it could not read.
- **`ask_vault` answers while the local model queue is busy.** It received the `job_id` of the search summary in the place of the sources and answered `found: false`. For an ingested file it now reads the indexed text: a `.docx` was read as raw bytes.
- **A quote that cuts a number or a word no longer proves a claim in `ask_vault`.** "5 December" was accepted inside "15 December", and "was 12" inside "was 120".
- **`search_vault` with `since` or `until` finds a note behind many others outside the range.** The date was checked only on the first results, and the answer was that nothing matched. The search now reads up to 2,000 when the first ones do not fill the request.
- **A note without read permission no longer stops the word index**, and a result found by its words alone carries its own `client` and `subkind`.
- **`vault_rename_note` rewrites links written without the date, links inside a table and links in notes at the vault root.** The short name is left alone when another note answers to it.
- **`vault_find_notes` finds a note by a title with `/`, `:` or another character that the file name replaces**, and `vault_find_similar` shows an index error instead of an empty list.
- **A note cited by an alias or by its name without the date is no longer counted as an orphan.**
- **Tables and groups in a slide, and the columns beyond the first row of a spreadsheet, are no longer lost** in the conversion to text.
- **The dashboard** opens a note saved in cp1252, draws two notes with the same file name as two, and reads the text `"false"` as off. `feedback_report` ignores a line without a vote.
- **A healthy SQLite index is no longer set aside because of a permission, a full disk or too many open files.** Only a file that SQLite reports as damaged goes to quarantine and is rebuilt.
- **In the classic dashboard, opening a second note while the first loads no longer leaves one on screen and the other as the target of Rename.** A failed "Load more" keeps the notes already listed, and the Observatory shows a network error instead of an empty list.
- **A page with text among scanned pages of a PDF is indexed**, the pages without text are listed, and sections carry the real page numbers. An image with no text read is no longer sent to the model to be written up as a note, and a failure of `tesseract` is reported as one.
- **`compress_output` returns the whole text when the original cannot be saved**, and `recall_output` answers `unavailable`; both raised an error. A negative `from_line` starts at the first line, and an output with half an emoji no longer raises.
- **A dream run in which the model gave no usable answer says so.** It looked the same as a run that found no contradiction.
- **A scheduled reindex that joins one already running gets its outcome.** The task stayed as `em_segundo_plano`, so a failure was never counted.
- **A transcript whose `session_id` is written between quotes is updated in place**; the export created a second note for the same session.
- **The API proxy keeps text with U+2028 whole after a recovery.**
- **`doctor`** checks graphs built from a subfolder or a worktree, and one check that fails no longer ends the command. `usage_report` counts errors with a long message.
- **Documentation.** `compress`, `ask_vault` and search summaries are described for each engine mode, the network table includes PyPI and the dashboard download, the token paragraph says which token goes where, and `ocr-setup` is spelled as the command is.

---

## v0.18.1 (2026-12-29) - Maintenance: note writes, locks, schedule, secrets, update notices and the fixes since v0.18.0

### Fixed

- **A failed file lock no longer hangs every later write.** When the `.lock` file of the process registry (or of the open questions) could not be opened, or stayed busy past the limit, the thread lock taken just before it was never released: the next write hung, holding the lock shared by the MCP write tools, until the daemon was restarted. Both locks are now released together (`tests/test_trava_de_thread_nao_vaza.py`).
- **`heartbeat` and the `brief` prompt show the most recently updated processes.** They listed the first five of the file, the oldest ones, and ignored `brief_processos_max_dias` and `processos_enabled`. They now follow the same limit as the SessionStart brief, say how many were left out (`stale_count` in `heartbeat`), and list no process when the registry is off.
- **The update notice also covers the search reranker.** Since v0.18.0 `busca_reordenador_dispositivo: "auto"` uses the CPU on Apple silicon, where the reranker did not load before, and the notice looked only at `*_enabled` keys. It now lists `busca_reordenar` when `config.json` does not set it, and `docs/lean-profile.md` names the key. The update from v0.18.0 to this version lists every feature key that is on by default and not set in `config.json`, and every default routine when `agenda_tarefas` is not set, not only what is new, and so does the update after it.
- **A tool that `tool_policies` blocks for every client leaves the tool list.** It was still announced and answered `policy_blocked`. `capabilities` lists it with the rule that hides it, `tool_policy()` still reports it, and with `ask_vault` blocked the server instructions no longer mention it in any engine mode. The lean profile now blocks `ask_vault` this way. Allowing such a tool again with `delegation-core policy set` needs a daemon restart to bring it back to the list.
- **Scheduled routines.** `digestao-continua` no longer runs during working hours when the machine wakes up late (new per-task field `so_na_janela`), and a clock set back no longer silences the schedule. An `agenda_tarefas` that is not a list, an item that is not an object, a `ligada` that is not a boolean and an unknown action are reported as config errors, in `schedule_list` and in `doctor`, instead of failing or being ignored. A task already running in the daemon is not started a second time by `schedule_run`. An old failure of a task that was turned off or removed no longer keeps the alert, `doctor` and the bulletin reporting it.
- **The nightly fact extraction no longer empties the fact store when the vault folders are missing**, or while the reindex is holding back a mass disappearance. A note that could not be read does not count as deleted.
- **More credentials are covered when notes are written.** Azure Storage and Service Bus keys, Azure OpenAI and API Management keys, Entra client secrets, AWS secret keys and Stripe live keys, plus values that look like a credential after `password`, `senha`, `secret` or `api_key`. The covered text is replaced in the note itself; `redigir_segredos: false` turns this off, as before.
- **Stored command output is covered and expires.** `saidas.sqlite3` kept raw command output and compressor originals with no limit. Credentials are now covered before they reach the disk (same key), and each write removes entries older than 30 days, including the ones already there.
- **Concurrent writers of JSON state.** Proposals are read, changed and written under a lock shared by the daemon and the CLI, so a rejection is not lost; the temporary files of the proposals and of `gravar_json` have unique names, and the one used when a proposal is applied is hidden from the note editor.
- **A background job that returns `{"error": ...}` ends as `error`**, not `done`, and its duration is left out of the typical time.
- **The dashboard editor does not write over a note that changed after it was opened.** `GET /api/vault/note` returns a `hash`; a save that sends it as `expected_hash` gets 409 if the note changed. The editor keeps the typed text and says so. A client that does not send the hash is served as before.
- **Search and links.** Text appended below the `## Related` list is in the word index and in what the reranker reads, and a new related link goes to the end of that list instead of after the appended text; a note already indexed is read again when its file changes. An empty note name is refused instead of matching the only note of a vault. `search_vault` with `limit` below 1 returns one hit, and a negative `snippet_chars` is the default.
- **Export and import.** `import --apply --vault` keeps one backup per replaced note, by its path in the vault, instead of one per file name. `export --with-vault` without `vault_path` set no longer packs the current folder.
- **The update notice of new keys and routines is marked as seen only when it was printed.** Updates started by v0.16.1 or v0.17.0 recorded it without showing it. A record with an item that is not text no longer breaks the step, and with `agenda_enabled: false` the notice says the routines do not run.
- **CLI exit codes.** A command that returned a failure code still exited with 0, including a refused `update` and `post-install` without a source. The code now reaches the shell.
- **`config.json` and client configs saved with a byte order mark are read.** They were treated as invalid JSON, and the daemon, the hooks and the tool policy fell back to defaults. The desktop app reads `config.json` on its own and is not covered.
- **`doctor` no longer reports a shadow folder on disks that do not distinguish case**, where the folder it told the user to remove was the configured one.
- **Two notes created with the same title on the same day are both kept.** The file name was chosen by asking whether it existed (`unique_note_path`) and the note was written afterwards in mode "w", so a second writer could get the same answer in between: with that window widened to 50 ms, two `create_note` calls with the same title both answered `ok` with `Decisions/<date>-Mesmo titulo.md` and one file was left (measured on 29/12/2026). The tool write lock covers the MCP tools only, not the dashboard, the scheduled notes, the session export hook or another process. The name is now taken by the creation itself: `notes.criar_nota` opens the file with mode "x" and moves to `-2`, `-3` when the name is taken, and returns the path it created. `create_note` (and so `write_note`, the dashboard, the daily bulletin and the dream note), the session export, the transcript digest and the three places where the `_inbox` pipeline creates a note go through it. A write that fails removes the partial file. `tests/test_criar_nota_exclusiva.py` makes `exists()` answer False for note files, which is what the second writer of the race was told, and checks that each writer still produces two files.
- **A note write that fails halfway no longer leaves the note cut short.** Note writers used `Path.write_text`, which truncates the file and then writes. With the file size limit of a child process set to 4096 bytes, `save_note` of 10,000 bytes over a 10,000-byte note answered `Write failed: [Errno 27] File too large` and left a 4096-byte file with none of the original text (measured on 29/12/2026); after the change the same run leaves the 10,000 original bytes. `notes.gravar_nota` writes to a uniquely named temporary file in the same folder (`.nota-<random>.tmp`, which no `*.md` scan matches), syncs it and replaces the note through `arquivos_json.substituir`. It keeps what `write_text` did: UTF-8, the default newline handling, the note's permission mode, and a symbolic link stays a link. On Linux and macOS the extended attributes (desktop and Finder tags) and ACLs are carried over when the system allows it; on Windows they are not. A note that does not exist yet, a note with more than one hard link, a read-only note, a note of another owner or group, a folder where the process cannot create files and a replacement the system denies are written directly, as before. Because the file is replaced, its creation date on macOS and Windows can become the date of the write. `save_note`, the wikilinks added after a write, `rename_note` and its rollback, backlinks and `relink_folder`, the note restore, the heal pass, the weekly maintenance summary, the `_inbox` merge and the sibling links now use it, and `vault_update_note` uses the same helper instead of its own copy. `tests/test_gravar_nota_atomica.py` checks the note after a failed write, each of those properties, and that none of the twelve modules it lists calls `write_text` on a note. Notes written by `graph_build` still use `write_text`; `dream_apply`, `repair-empty-source` and the links added after `note write` in the CLI go through `gravar_nota`.
- **Notes created from `_inbox` files have secrets covered.** The `_inbox` pipeline wrote and indexed the extracted text as it came, while `write_note`, `save_note`, `vault_update_note` and `ingest_folder` covered secrets. A `.txt` holding a GitHub token dropped in `_inbox` became a note with the token in the `.md` and in the index, with `redigir_segredos` on (measured on 29/12/2026). The three places where the pipeline creates a note (a normal note, a no-text stub, a section of a split document) and the merge into an existing note now pass the text through `segredos.proteger`, which reads the same config key; in a merge only the incoming text is covered. What was covered is listed per source file in `secrets_redacted` in the maintenance result. `tests/test_inbox_cobre_segredo.py` checks the file and the indexed text on each path, and that `redigir_segredos: false` leaves the text as it came. The original file is still moved to `_processed/` as it is.
- **`vault_update_note` says when the index did not take the appended text.** `VaultManager.update_note` ignored the return of `index_note`, which is False when the rows did not land, and answered only `status: ok`. With an index stub that returns False the answer was `{'status': 'ok', 'path': ..., 'appended_chars': 10}` (measured on 29/12/2026). The answer now also carries `indexed: false` and a `warning` saying that the text is in the file and that search does not see it until the note is indexed again. `status` stays `ok` because the text was written, and an answer with the index up to date is unchanged. `tests/test_update_note_indice.py` checks both answers.
- **Renaming a note to change only the case of its title works on a disk that does not distinguish case, and a title that is a Windows device name no longer becomes the file name.** On a tmpfs mounted with `casefold`, `rename_note` from `plano` to `Plano` answered `A note named Plano.md already exists`, because the new name resolved to the note itself (measured on 29/12/2026). The note is now recognised as itself when the folder does not list the new name with that exact spelling and both paths are the same file, and the rename goes through an intermediate name, because on that disk a direct rename between two spellings returned without error and left the old spelling. A name that belongs to another note is still refused. `safe_filename` returned `CON`, `nul`, `COM1` and the other device names as they came; a file with such a name before the first dot is reserved on Windows (`os.path.isreserved` in the Python documentation). The name now gets an underscore after it (`CON_`, `nul_.backup`); the names covered are CON, PRN, AUX, NUL, CONIN$, CONOUT$, COM1 to COM9 and LPT1 to LPT9. Not run on macOS or Windows: the case-only rename was measured on Linux with `casefold`, and the test probes the disk it runs on. `tests/test_rename_so_a_caixa.py` uses `ntpath.isreserved` as the judge for the device names.
- **The session hooks read and write UTF-8 whatever the encoding of the pipe.** On Windows, before Python 3.15, Python opens a pipe in the ANSI code page (`sys.stdout` documentation: "Non-character devices such as disk files and pipes use the system locale encoding"), strict on output. `delegation-core-hook`, as registered for Claude Code, runs without `-X utf8`, so a process title or a note name with an emoji raised `UnicodeEncodeError` inside the brief, the hook swallowed it and the SessionStart brief came out empty; with accents only, the brief came out in cp1252, which the client reads as invalid UTF-8; and at SessionEnd a `transcript_path` with an accent arrived garbled (or, with a byte cp1252 does not define, the whole payload was dropped), so the session was not exported. `hooks/entrada.py` `main()` now reconfigures `stdin`, `stdout` (`errors="replace"`) and `stderr` (`errors="backslashreplace"`) to UTF-8 before reading or writing anything. Measured on Linux only, by reproducing the mechanism in a child process with `PYTHONIOENCODING=cp1252` and `PYTHONUTF8=0`: before, 0 bytes of brief with an emoji and byte `0xE7` with an accent; after, the brief in valid UTF-8 with both. On real Windows only the CI checks it. `tests/test_hooks_saida_utf8.py` requires the hook's answer (an empty output does not pass) for `session-start` and `codex-session-start`, the payload read from stdin, and stderr.
- **`delegation-core update` no longer reports success when the service could not be registered.** The `register_service` step was written `ok: True` whatever `service.install()` answered, so with `written_but_not_started` (systemctl or launchctl returned an error) or `failed` (on Windows, neither the scheduled task nor the Startup folder launcher) the update printed `OK register_service` and `Updated.` while the daemon was not registered to start at login. The step's `ok` now follows the answer: `installed` and `unsupported` (a system with no service integration, where there is nothing to register) count as done, anything else as failed. When the step fails, `update` returns `service_not_registered` with the service manager's own message and the command to retry, instead of `ok`; the daemon that was running is still started again. The commands `service.install()` runs are unchanged on the three systems. Checked with doubles only (`tests/test_installer_update.py`): no service was registered on any machine, and what `systemctl`, `launchctl` and `schtasks` return in each failure was not measured.
- **Schedule alerts reach the desktop on macOS, and the daemon log says when there is no desktop notification.** Alerts were shown through `notify-send` only, so on macOS and Windows they went to `alertas.log` with nothing saying that no notification had been shown. On macOS `vigia.avisar` now runs `osascript -e 'display notification "<message>" with title "<title>"'` (`man osascript`; AppleScript Language Guide, `display notification`). The alert text comes from user data (a note name, a process name, a path), so it is passed as one element of an argument list, never through a shell, with the backslash and the double quote of the AppleScript text literal escaped (Language Guide, class `text`, "Special String Characters"), line breaks written as `\n` and NUL bytes removed. On Windows nothing is run. When there is no way to notify (Windows, no `osascript`, no `notify-send`), one line in the daemon log says so, once per process, and the alerts stay in `alertas.log`. A `ValueError` from the launch no longer escapes the alert routine. Linux keeps the same `notify-send` command. Checked with doubles only: `tests/test_vigia_aviso_por_plataforma.py` compares the exact argument list per platform and reads the generated script back with the literal's grammar for hostile texts. No notification was shown on any machine, and `osascript` itself was not run: the macOS CI runs the same doubles, so the notification on a real Mac is still to be seen by a person.
- **The hourly `digestao-continua` runs outside working hours only.** Each run can keep the local model (about 10 GB) busy for up to 15 minutes, and on one install measured on 28/12/2026 it ran every hour from 08:27 on, during the working day, with 61 transcripts queued. Its default cron is now `27 0-7,19-23 * * *`: minute 27 from 19:00 to 07:59, local time, 13 runs a day instead of 24. The nightly `digestao-noturna` and the `digest_transcripts` tool are unchanged. A config with its own `agenda_tarefas` keeps whatever cron it wrote. `tests/test_digestao_continua.py` checks the hours the cron matches.
- **In `agent` mode the server instructions no longer tell the client to call `ask_vault`.** The text every MCP client receives at `initialize` said to call `ask_vault` (a fact) or `search_vault` (a topic) before answering about any person or company. In `agent` mode `ask_vault` does not start the local model (unless `local_em_modo_agent` is `true`) and answers with an error, so an install in that mode was told, in every conversation, to call a tool that could not answer (reported on 28/12/2026). `run_server` now sets the instructions from `engine_mode` before any transport starts: in `agent` they point to `search_vault` only. The `ask_vault` tool itself stays in the tool list. `tests/test_instrucoes_do_servidor.py` checks both texts and that `run_server` applies the one for the configured mode.
- **The SessionStart brief leaves out processes not updated for more than 30 days by default.** `brief_processos_max_dias` defaulted to 0 (no limit), so an install that updated to v0.18.0 without setting it opened every session with 8 active processes and a note of 10 more, whose next steps dated from August and November (measured on 28/12/2026; the brief went from 401 to 1,610 characters). The default is now 30, in `Config` and in the hook, which reads `config.json` directly when the key is absent; `0` written in the config still means no limit. Stale processes are counted in one line, as before. `tests/test_brief_processos.py` checks the default without the key and that the hook and `Config` hold the same value. The helper that runs the whole hook now writes `0`: its process dates are fixed in December 2026 and the hook compares them with the real clock, so with the new default it would start failing in January. `test_sem_limite_mostra_o_parado` writes `0` too, since an absent key no longer means no limit.
- **`delegation-core update` also lists scheduled routines that arrive in the default list.** A routine has no `*_enabled` key: it is a line in the default schedule (`vigia.TAREFAS_PADRAO`) and runs on every install whose `config.json` does not set `agenda_tarefas`. On one install updated from v0.16.1 to v0.18.0 (28/12/2026), the hourly `digestao-continua`, which runs the local model, and `baixar-notas-da-nuvem` started with no warning, because the v0.18.0 check looked only at keys. The record the update keeps (`chaves_ligadas_por_padrao.json`) now also holds the default routine names, and `update-finish` lists the new ones with their cron and action and how to choose the routines that run. A config that sets `agenda_tarefas`, even to an empty list, replaces the default schedule, so it gets no routine warning. On the first update with this check (or a record written by v0.18.0, which has no routine names) it lists every default routine, saying they are not necessarily new. Nothing in the config is changed. `tests/test_chaves_novas.py` covers the first check, the old record, one new routine, and the two configs that set `agenda_tarefas`.

- **Three paths that let a secret through.** The dashboard saved the whole config from the object loaded when the daemon started, so a `POST /api/config/update` wrote back what the CLI had changed since: a token removed with `token revoke` came back into force. It now saves only the fields the request changed, re-read under the config lock (`Config.save_changed`); the llama.cpp embedding setup does the same. `vault_update_note` without `expected_hash` appended text without the secret cover the other note writers apply, so a token reached the .md and the index; it is now covered, reported in `secrets_redacted`, and the note is written atomically. The `logs` filter ran on the raw line before redaction, so the filter itself answered whether a secret started with a given prefix (a 40-character secret rebuilt in 1,701 calls with a read-scope token); each line is now redacted first, and the MCP tool covers the client tokens as the dashboard already did.
- **Every dashboard POST ends with its body read.** A response sent before any route read the body (the 401 without a token, the 503 before first-run setup, the 404 of an unknown path) closed the socket with the body still unread, which makes the peer send a reset; on Windows the client then failed to read the answer it had already received (`WinError 10053`), and `test_o_painel_nao_aprova` failed that way once on the Windows CI. The handler now reads what is left of the body after the response, with the same 8 MB cap the 413 path uses; a route that read the body is not read again. The drain waits at most 5 seconds for bytes the client declared and did not send, so a stalled client does not hold a handler thread. `tests/test_dashboard_post_le_o_corpo.py` checks how much of the body is left unread over an in-memory buffer, and the timeout over a real socket.
- **Review of v0.18.0.** The dashboard's `POST /api/processes/create` and `/update` still wrote to the registry with `processos_enabled: false`; they now answer 403, like the CLI and the MCP tools. The SessionStart brief read the key as off only for a literal `false`, while the rest of the code reads any false value (`0`, `null`); it now reads it the same way. When every active process is older than `brief_processos_max_dias`, the brief no longer prints the "Resume from" line with nothing under it. A `NaN`, infinite or boolean limit counts as no limit. The update warning now prints one `"<key>": false` line per key, as the v0.18.0 entry said, and its record keeps the keys already shown, so an `update --rollback` to an older version does not make the next update warn about them again. In the docs: `update --check` does not follow the stable channel and does contact the remote; the security map gains the request the SessionStart hook makes to a remote daemon and the Google Workspace export.

## v0.18.0 (2026-12-23) - Process registry and nightly routines can be turned off per install, update warns about keys that arrive on, short process receipts, lean profile and security map, and the fixes since v0.17.0

### Licensing

- **The project now has a license: Apache License 2.0.** The README pointed to a `LICENSE` file that did not exist, so nobody outside could legally use the code. `LICENSE` is the official text and `NOTICE` names the four projects code was taken from. Apache-2.0 is the license of three of them (Graphify, Headroom, RTK) and accepts the MIT code of the fourth (ai-memory); it also carries the NOTICE mechanism two of them already require. The package metadata declares it (`license = "Apache-2.0"`), which raises the build requirement to setuptools 77.

### Added

- **Lean profile and security map.** `docs/lean-profile.md` is a ready `config.json` block for an install that keeps search, ingestion, note writing and the session export and turns off the local model, the process registry, the dream pass, digestion, fact extraction and the daily bulletin, with updates pinned to release tags (`update_channel: "stable"`); `tests/test_perfil_enxuto.py` fails if a key in the block does not exist or a kept task differs from the default. `docs/operations-and-security.md` gains a security map: what starts on its own, what the daemon reads and writes, and every network destination with the code that calls it and its off switch.
- **`delegation-core update` says which feature keys arrived already on.** A new feature usually ships with its `*_enabled` key defaulting to `true`, so an update could turn on a nightly routine or add tools to every session without the user seeing it; on one install that had turned the local model and its routines off on purpose (23/12/2026), the only guard was a manual check after each update. `update-finish`, which runs in the newly installed code, now compares the `*_enabled` keys that default to `true` with the ones recorded at the previous update (`chaves_ligadas_por_padrao.json` in the config folder) and lists the new ones that `config.json` does not set, with the line to turn each off. On the first update with this check there is no record, so it lists every default-on key the config does not set. Nothing in the config is changed.
- **The process registry can be turned off per install, and the SessionStart brief can leave stale processes out.** On one install measured on 23/12/2026, `process_update` and `process_get` answers were 57% of the characters the daemon returned to conversations over 30 days, and 12 of the 18 active processes had not been updated for more than 50 days while the brief opened every session with them. `processos_enabled: false` removes `process_create`, `process_update`, `process_update_full` and `process_claim` from the tool list, makes `delegation-core process create` and `process update` refuse, and drops the process section from the brief; `process_get`, `process_list` and `process_watchdog` stay, so the history can still be read. `brief_processos_max_dias: N` leaves out of the brief any active process not updated for more than N days and counts them in one line. Both default to the old behaviour (`true` and `0`).
- **Complete Grimstone Solutions v3 frontend port for Delegation-Core-Office (dark and light themes, standalone daemon lifecycle, 10 Office tabs, and strict Tauri CSP).**
  - **Visual identity and desktop shell**: Redesigned `dashboard/src/` (`index.html`, `styles.css`, `main.js`) on the Grimstone v3 palette (`#0b0b0b` / `#ffffff`, `#e86828` accent, 0px corners, embedded `Saira`, `IBM Plex Sans`, and `IBM Plex Mono` fonts, tombstone header emblem and SVG favicon, unified bottom statusbar, and dark/light theme toggle synced with the Observatory via `dc.observatorio.tema`). Replaced all 16 Tauri app icons in `dashboard/src-tauri/icons/` with the Grimstone tombstone emblem. Ported standalone daemon startup and graceful SIGTERM stop in `dashboard/src-tauri/src/lib.rs` (attaches to running daemon, launches `delegation-core run` with `DELEGATION_CORE_DONO=app` and `DELEGATION_CORE_PAI_PID`, or opens the First Open setup screen on an unconfigured machine), and tightened `tauri.conf.json` CSP (`connect-src` includes `ipc:` and `http://ipc.localhost`; zero inline styles or `onclick` handlers).
  - **Dashboard API and Office views**: Added 8 dashboard routes (`GET/POST /api/first-run`, `GET /api/instancia`, `GET /api/logs`, `GET /api/vault/activity`, `GET /api/calls`, `GET /api/approvals`, `GET /api/cores/selfhosted`) and optional MCP-port proxying (`dashboard_behind_mcp` in `config.json`, forwarding `/api/*`, static assets, and `/grimstone/*`). Exposed 10 honest Office tabs backed by Office's 4 real cores (`Notes`, `Tasks`, `Search`, `Fleet`, `Skills`, `Documents`, `Host Telemetry`, `Vigia`, `Logs`, `Instance`), including the read-only pending approvals table, MCP tool usage by client (`por_cliente`), last tool calls waterfall, secret-redacted log viewer, 26-week vault activity heatmap, cross-platform system RAM telemetry, context pruning benchmark with CCR hash preview, and the filterable Self-Hosted Reference Catalog.
  - **Core upgrades and guard suites**: Ported empty-query alphabetical listing and FTS5 fallback hardening in `SkillsRegistry`, 18 MIT-licensed `blader/humanizer` audit sections in `PromptSanitizer` (`THIRD_PARTY_LICENSES/humanizer-LICENSE-MIT`), honest `NO_TEXT_EXTRACTED` reporting with optional `ocrmypdf` CLI fallback for scanned PDFs (`ocrmypdf_cli.py`), cross-platform `memory_ram` metrics in `HardwareSupervisor`, loaded-checkout commit tracking in `versao_em_execucao.py`, and full contract, CSP, Grimstone identity, no-invented-data, and headless browser E2E (`scripts/painel_e2e.py`) test suites.
- **Guide to connect a person to a shared server with their own token** (`docs/per-user-connection.md`, and in Portuguese `docs/CONEXAO-POR-USUARIO.md`). Step by step for the administrator's agent and the person's agent: `token create <name>` (read-only by default), joining the private network, registering the server in Claude Code or Codex, checking, and revoking. Measured on 12/12/2026 on a server running the fork, whose `token` command and refusal message are identical to this repository's: read works, `write_note` returns `permission_denied`, a request without a token and a revoked token both get 401, with no restart. `docs/guides.md`, `AGENT_GUIDE.md` and `AGENT_GUIDE_CURTO.md` point to it.
- **`vault_find_similar(snippet_chars=...)`.** Each neighbour came with an 800-character snippet, and the snippets were most of the answer: in the real calls of one session on 12/12/2026, 4 calls averaged 24,945 characters; recomputed on those answers, 38 neighbours came to 40,773 characters at 800, 21,505 at 300 and 12,910 at 80. `snippet_chars` now caps the snippet (0, the default, stays 800, as in `search_vault`), and the short guide says 80 is enough to spot a duplicate. Port of delegation-core-agents #296.

- **`read_note(path=...)` and the other swapped argument names of the note tools now go through.** In the session
  transcripts of one PC (51 sessions, counted on 2026-12-12), 17 calls were refused for an argument name, each with a
  validation error and a round trip; 8 were `read_note(path=...)`, because `path` is the field `search_vault` returns.
  The new `sinonimos_de_argumento_mcp.py` middleware turns `path`, `note`, `name` or `title` into `note_name`,
  `note_name`, `path` or `name` into `note`, and `content`, `append` or `text` into `append_content`: only when the
  tool has the right name, it was not sent, exactly one synonym was, and the synonym is not a parameter of that tool.
  Anything else reaches validation as it came.
- **With the daemon on another machine, the SessionStart brief lists its open processes.** It only said "call
  `process_list`", one more call in every session and after every context summary. The hook asks `/api/processes`
  through the MCP port, with the `Authorization` of the MCP entry in `~/.claude.json`, 1.5 s timeout; measured from
  a PC to a server over the tailnet on 12/12/2026: 84 ms and 640 characters, with 2 active and 21 paused processes.
  Any failure falls back to the old notice. `DELEGATION_CORE_BRIEF_REMOTO=0` turns it off, and the suite runs so.
  Port of fork PR 288.
- **`read_note(note_name, outline=True)` returns only the headings, with the size of each section.** To pick a
  `section` without reading the note: until now the only way was to ask for a section that does not exist and read
  the headings in the error, which the call book also counted as an error. Each heading carries its level and the
  exact size of what `section` returns for it; `before_first_heading` gives the frontmatter and opening. Refused
  together with `section`. Port of fork PR 287.
- **`read_note(note_name, section=...)` returns one section of the note, by heading.** On a server's call book (7 days
  to 12/12/2026), `read_note` returned 7,570 characters per call on average, up to 39,395, always the whole note. The
  section runs from the heading to the next one of the same or a higher level; case and accents do not matter, an
  exact title wins over a partial one; a part of several returns `candidates`, none returns `headings`. A comment inside
  a code block is not a heading. New module `secao_da_nota.py`.
- **`heartbeat` says which code the daemon loaded: `version`, with the package version, the short commit, the branch
  and whether the install is editable.** The commit is read once at startup (`run_server`) and kept, so a checkout
  changed without a restart, or a restart that failed, does not mislead a deploy check. It also comes in the
  `starting` answer. New module `versao_em_execucao.py`.
- **`process_get(process_id, last_notes=N)` returns only the newest N notes and N evidence items**, plus
  `notes_total` and `evidence_total`. Measured on 12/12/2026 on a server's `processes.json`: a process with 22 notes
  came back at 20,118 characters; with `last_notes=5`, 5,177. The default (0) still returns everything. The output
  no longer escapes accented letters (only 3% smaller on the same process).

### Fixed

- **The dashboard now ships inside the installed package, so it opens in a browser after `delegation-core update`.**
  The daemon looked for the screens only in `dashboard/src`, next to the source code. pip never copied that folder, so
  on a regular (non-editable) install `http://127.0.0.1:<dashboard_port>/index.html` answered 404; measured on
  2026-12-23 with the package built from `master`, against 200 from the checkout. A small `setup.py` now copies the
  folder to `delegation_core/painel_web` when the package is built, and the build stops if the folder is missing. The
  daemon reads that copy, and `dashboard/src` in a checkout or an editable install, as before. `update --check` compares
  the screens too. The desktop app is not affected: it carries its own copy and still has to be rebuilt to change.
- **`update --check` no longer reports a `.DS_Store`** that Finder left in the source folder as a difference.
- **Office dashboard: keyboard, contrast and layout fixes, measured in a browser before and after** (10 tabs, a sample
  vault, 2026-12-23; contrast on both themes at 1280x800, keyboard and layout on the dark theme, also at 1100x760 and
  at the app's own window sizes).
  - **Narrow window.** The app opens at 1100x750 and goes down to 900x600, and beside a fixed 260 px navigator and a
    fixed 380 px graph the content was 402 px wide in the first and 202 px in the second. It now keeps 480 px: the
    graph gives way first, then the navigator, and under 1018 px the graph starts closed (content 587 px at 900x600)
    and, opened by hand, takes the navigator's place. The saved choice, which is about the wide window, is untouched.
  - **Dock handles.** Dragging the left one left it 48 px ahead of the pointer (the width of the ribbon). It now
    follows it, and both handles take the keyboard: arrows 16 px, Shift 64, Home and End to the limits.
  - **First open.** Tab left the setup screen for the 27 controls hidden behind it, and Enter in the folder field did
    nothing. Tab now stays on the screen and Enter sets the vault up.
  - **Vault tree.** Every row was a tab stop (19 of them, 33 with one more folder open), the arrow keys did nothing,
    and opening a folder with Enter dropped the focus to the page body. The tree is now one tab stop: Up, Down, Home
    and End move between rows, Right opens a folder or enters it, Left closes it or goes to its parent, Space opens
    the row, and the focused row keeps the focus when the list is redrawn.
  - **Dialogs.** Settings and New process did not take the focus, let Tab leave them, ignored Escape and left the
    focus on the page body when closed. They now declare `role="dialog"`, keep Tab inside, close on Escape and hand
    the focus back to the button that opened them. While one is open, the page behind does not answer Ctrl+1 to 9,
    Ctrl+Tab or Ctrl+\.
  - **Readable gray.** Status bar labels, placeholders, the folder under a filter result, the path and source of a
    search card, and the meta lines of a process were drawn in the decoration gray: at most 2.94:1 on the dark
    theme and 2.52:1 on the light one, by surface. Eight rules now use the reading gray (5.56:1 to 7.8:1 on
    the three surfaces of both themes). The decoration gray stays on ornament, icons, a step already done and a broken
    link.
  - **Field names.** Seven fields had a placeholder as their only name (vault search, skills search, sanitizer
    input, document path, pruner input, facts search, log filter) and the note editor had none. Each has an
    `aria-label` now.
  - **Empty dock column.** Vigia, Instance and Logs had no dock panel, so a 260 px column stood beside them with
    nothing but its title. Vigia and Instance now list their sections there (8 and 4), each a jump to its card; Logs
    gives the column to the log, which goes from 532 to 797 px wide at 1280x800.
  - **Note header.** With the graph pane open at 1280 px the six actions stacked in four rows beside a title cut to
    one line (header 122 px tall). The title now takes up to two lines, with the whole title in its tooltip, and the
    actions sit in one row under it (98 px).
  - **Status strip.** The up and the missing marks were two near hues (1.29:1 apart on the dark theme); the missing
    mark is now hollow. In agent mode, which runs with no local model, Binary, Model and llama.cpp no longer carry
    the fault mark. "Notes" is now "Indexed", which is what the number counts.
  - **Smaller ones.** Vigia and Instance cards asked for 420 px in a page that is 402 px wide at 1100x760 and sat
    behind a horizontal scrollbar; they now shrink to the page. The Telemetry dock said "265.9 GB free (71.1%)" for
    a disk 71.1% used; it now says "used". The Logs filter showed the browser's default field colours. A disabled
    button looked the same as a working one; it is dimmed now.
  - Guards: `tests/test_painel_acessibilidade.py` (10 tests; 9 fail on the code before this change, the other keeps
    the palette contrast) and 11 keyboard, focus and window size steps in `scripts/painel_e2e.py`.
  - Left as it is: the Observatory draws text in the same decoration gray in 16 rules. That is a decision about the
    visual identity, not a fix.
- **A process id that is empty, or a prefix that matches more than one process, no longer changes the first process
  (`process_get`, `process_update`, `process_update_full`, `process_claim`).** An ambiguous prefix now returns
  `invalid_input` with `candidates` and nothing is changed (before, the first match won). An empty id no longer
  matches the first process: it comes back as not found and nothing is changed.
- **A `processes.json` that exists and cannot be read is no longer overwritten.** `process_create`, `process_update`,
  `process_update_full` and `process_claim` (and the release of a claim) answer an error and nothing is written
  (before, the next `process_create` wrote a list with a single process over it); `process_get` and `process_list`
  behave as before. A write that fails is no longer reported as success. A file that parses as JSON but is not a
  list still counts as empty and is replaced by the next write, as before.
- **`delegation-core process ...` and the dashboard show the process tracker's error.** In the CLI the error is one
  line on stderr with exit code 1 (before, a traceback). In the dashboard, 400 with candidates, 503 or 500 depending
  on the case (before, a generic 500).
- **`run_maintenance`, `ingest_folder` and `ingest_configured` (the synchronous tools) refuse when a job of the same
  family is already running or queued.** They answer `unavailable` with the `job_id` of the job in the way. The `_bg`
  tools do not refuse: they queue, or join the job in progress when the arguments are the same.
- **Two identical `run_maintenance_bg` requests now join instead of running maintenance twice.** The second request
  returns the first one's job. A `run_maintenance_bg` requested while the synchronous `run_maintenance` runs also
  joins it, instead of queueing and running afterwards.
- **A background job that exits with `SystemExit` ends as an error and frees its family.** Before, the job stayed
  `running` forever and the next job of the same exclusive family never ran.
- **Scheduler: a task with an impossible cron date does not stop the others, and an interrupted run does not stay
  "rodando".** A cron expression whose day no requested month has (February 31), with the weekday left as `*`, is
  refused when read; a run interrupted by `SystemExit` or `CancelledError` closes its state as a failure; and when
  the write of the start is denied, the task is due again in the next cycle instead of staying stuck until the
  daemon restarts.
- **The scheduler thread no longer ends on `SystemExit`.** An exception that is not `Exception` leaving a cycle is
  logged and the loop moves on to the next cycle; `KeyboardInterrupt` still rises. Before, the thread ended and the
  scheduler stopped until the daemon restarted.
- **Alerts: a rule that raises no longer "resolves" its open alert, and a denied state write no longer loses the
  notice.** With the write denied, the round is undone and the notice goes out in the next round that writes.
- **Session-start hook: the inbox mark is written only after maintenance really started (or the inbox is empty).**
  `last_check` stays where it was while a new note waits for its reindex turn, so the same note can show up in two
  briefs in a row.
- **The synchronous `graph_build` honours `exclude`.** The `_bg` tool already did.
- **Local queue: a task interrupted by `CancelledError` or `SystemExit` ends as an error, and the queue thread goes
  on to the next task.** Before, the task stayed `running` and the thread ended, leaving the next tasks queued.
- **`status_cards.json`, `graphs_registry.json` and `ingested_sources.json` are no longer written over after a failed
  read.** A file that exists and cannot be read counted as empty, and the next write replaced it. `status_card_save`,
  `status_card_delete` and `status_cards` now answer an error (`unavailable` for a denied read, `failure` for
  content that cannot be read), and so do ingest and forget, which stop before embedding or before deleting from
  the index. `graph_build` answers that the graph was built but the registry could not be updated. Not covered: the
  rebuild of the ingest registry from the index (`delegation-core ingest-registry` and the index recovery) still
  starts from an empty registry when the file cannot be read.
- **Output filters no longer report success for a command that failed.** The pytest summary counts `error` (it said
  only "passed" with exit 1); a TOML filter's ready answer ("ok", "no changes detected") gives way to the original
  output followed by `[exit code N]` when the exit code is not 0; `filter_output` for git and gh returns the error
  text of a failed command; and a failed ruff no longer comes out as "All files formatted correctly" or "No issues
  found".
- **`find` and `fd` through the output filters no longer die with a `TypeError`.**
- **Compression: a diff with more than 20 files and a search with a file left out now say so.** The diff summary
  counts every file and lists each omitted one (", N files omitted"), and in both cases the original goes to the
  store with the recovery hash.
- **Document conversion: CSV and HTML no longer lose content.** A CSV with a title line keeps its columns and `|` in
  a cell is escaped. HTML keeps tables, text directly in `<div>` and `<h4>`, and nested lists come out once and
  indented. HTML nested too deeply for the tree walk comes out as running text, without structure.
- **Transcripts that always fail now leave the digest queue even when nothing else is in it, and a rewrite with the
  same body does not bring them back.** On a Mac on 2026-12-15, 4 transcripts were tried every hour from 09:29 to
  13:27 and failed each time, with the failure count on disk unchanged since 09:36. A failure only counted when another transcript succeeded in
  the same run, so a queue made only of failing ones never emptied. When a whole run fails, the digest now sends the
  model one small known piece: if it answers, the failures count; if it does not, or the server is stuck, they do not.
  The second cause was the signature, `size:mtime`: a daily routine rewrote 79 of 1,634 transcripts, and two already
  out of the queue came back, with the same size and a new mtime. The signature now carries a hash of the body without the
  frontmatter and without the `Exported automatically at` line that the session hook writes in the body. It also
  covers the transcripts with nothing to summarize and the saved progress of a long one. State in the old format
  stays valid until the file is rewritten.
- **Search by words no longer depends on the reranker or on the default scope.** A routine searched for the subject of
  a session and got none of its notes in the first 10 results (reported on 16/12/2026). The BM25 results were dropped
  in three cases: without the reranker (paused, off, not downloaded), when it failed in the middle of a search, and in
  the scope `notes+external`, the default once more than half of the vault is generated articles. With the reranker,
  it read only the beginning of each note, which in a transcript is the header, and reciprocal rank fusion left
  dense-only hits out of the 10 candidates of the Mac profile. Now the candidates are the dense and the BM25 lists
  alternating, the dense one first, in the scopes `notes`, `notes+external` and `all`; the reranker orders them, and
  reads a note that fits whole, or its beginning plus the passage with most of the query terms. `quality.retrieval`
  says `"hybrid"` when the results were not reordered. Measured on a copy of one vault (2,914 notes in the BM25
  index), any note of the right session in the first 10, before and after, for 60 transcripts by two common words of
  their subject: scope `notes`, 20 to 52 without the reranker, 47 to 52 in the Mac profile, 31 to 39 on the GPU; scope
  `notes+external` without the reranker, 15 to 52. 36 questions written by people: 35 to 36, 33 to 36, 36 to 36 and 35
  to 36. The costs, in `notes+external`: 60 sentences from ingested files went from 36 to 32 (35 with the reranker on
  the GPU), because the BM25 list of that scope has only notes, and a search there now pays for the reranker. The
  transcript queries were taken from the text itself, which favours the lexical side, and the Mac profile was run on
  an NVIDIA GPU, not on a Mac: it measures the hits, not the time.
- **The first search after a pause waits up to 1 second for the BM25 index of the notes to catch up.** It answered
  with the outdated index and synchronized in the background, so a routine that writes notes and then searches did not
  find them by words the first time. If the synchronization takes longer, the next search finds them.
- **Old code graph reports no longer enter the BM25 index as handwritten notes.** Only the name says that they are
  generated, as dense search already knew. They were 557 of the 3,471 notes with text in that index.
- **Search no longer recreates a vault folder that is missing**, returns as many results as asked when the BM25 index
  still has notes deleted from the disk, and says `"dense"` when that index fails instead of an empty word list.
- **The dashboard search and `delegation-core search` without the daemon also search by words.** They used dense search
  alone and missed notes that `search_vault` finds. They do not load the reranker. A result found only by its words has
  no similarity: the dashboard shows "word match" and the CLI "words" instead of 0.
- **`update --check` no longer reports a file that `update` cannot fix.** `versoes_entregues_docs.json` was in
  `src/delegation_core` but not in the package data, so pip never copied it and every check said the installed package
  differed; on that Mac each Claude Code session ran `update` and restarted the daemon because of it. A test now
  requires every data file of the package to be in `package-data`.
- **On Apple silicon the search reranker pauses and comes back, instead of staying off until the daemon restarts.**
  After two slow searches in a row (over `busca_reordenador_prazo_s`) search runs without it for 15 minutes, then the reranker
  tries again; each new pause with no search within the limit since the last one doubles, up to 4 hours. On the CPU,
  searches now score one at a time: simultaneous ones shared the same cores. On a Ryzen 7 7700X with the reduced
  load, one search takes 3.0 s and two at once took 5.7 to 5.9 s each, enough to pass the 5 s limit twice; one at a
  time, they finish in 6.0 s. Waiting for the turn does not count.
- **On Windows, `gravar_json` retries an `os.replace` that was denied.** It is denied (PermissionError, WinError 5)
  while the destination is open, whatever the sharing mode of whoever opened it (bpo-46003), and there is a reader
  without the lock: `perguntas.listar` reads the file without it, and the cards lock is a thread lock another process
  does not see. A reader in the middle made the write fail. `arquivos_json.gravar_json` now tries up to 12 times, with
  a wait of 0.01 s doubling up to 0.25 s (1.81 s in all; how long an antivirus or the indexer holds the file was not
  measured), and leaves no temporary file when it gives up; on POSIX, and on the server's loop (main thread, marked by
  `run_server` before `mcp.run`), where sleeping would stall every session, it stays one attempt. The CLI and
  background threads with their own loop still retry. The test that measures the denial with a reader open runs only on Windows.
- **Every file replace in the core retries on Windows, not only `gravar_json`.** The retry above becomes a public
  `arquivos_json.substituir(origem, alvo)`, and the direct calls go through it: 15 `os.replace` in 13 modules
  (config.json, read by every session hook, job durations, process and client tracking, attention, memory, ingest
  registry, notes, calibration, approvals, the index, recovery, client config on Windows), 17 atomic
  `tmp.replace(destination)` in 12 modules (the local queue among them), the llama.cpp and embeddings log rotations, the move of a corrupt local
  queue and the `.part` of a downloaded model (a parallel download finishing first made `os.rename` raise
  `FileExistsError` on Windows). A test refuses a new direct `os.replace`, `os.rename`, `Path.replace` or
  `Path.rename` outside `cores/` and `graph/`; the exceptions say why (`notewriter.rename_note` and
  `recuperacao.pos_em_quarentena` rely on `os.rename` refusing an existing destination). Port of fork PRs 313 and 314.
- **llama.cpp closes the log handle of its previous start before rotating, and a denied rotation does not stop it.** On
  Windows the process held its own log and the rotation never went through; with the retry it failed after 1.81 s and
  llama.cpp did not start. Now a rotation still denied only logs a warning and appends to the big log; the embeddings
  server rotation does the same (a denied one stopped the embeddings server, and search with it).
- **The local queue no longer loses tasks on a read that fails.** Any `OSError` on reading the store was treated as
  corruption and moved it to `.json.corrupt`; with the retry that move went through, emptying a healthy queue. Only
  a corrupt file moves now (broken JSON, or bytes that are not UTF-8, which raised `UnicodeDecodeError` before). On a
  denied read, readers get the last copy read; writers never write over the queue a list built from it:
  `local_task_submit` and `local_task_cancel` return `unavailable` with `retryable`, the worker claims nothing that
  round, and an answer whose finish is denied stays in the worker and is written before the next task. A replace
  still denied inside `claim_next` or `requeue_orphans` no longer ends the worker thread, a replace denied in
  `_write` leaves no `.json.tmp`, and the two tools return `unavailable` for it too. When the worker stops, it tries the
  kept answers once more and names in the log the tasks it could not write.
- **With the replace denied, the heartbeat still shows the attention items and no `.tmp` stays.** `para_cliente`
  raised, the server swallowed it and returned an empty attention, and `atencao_vistas.json.tmp` stayed; the items now
  show and come back next time. `atencao.gravar` removes its `.tmp` and raises, as before. Port of fork PR 314.
- **The `## Related` added after the search no longer erases what entered the note during it.** `post_write_links`
  (after `write_note` and `vault_update_note`) and `relink_folder` read the note, ran the semantic search (BGE and
  Chroma, tenths of a second to seconds) and wrote the copy they had read plus the links. Measured in the fork on
  13/12/2026: an append made during the search was gone, and the note kept only the `## Related`. FastMCP runs a sync
  tool in a pool thread by default, so two `vault_update_note` on the same note run together; Obsidian and the sync
  write too. The note is now read again right before the write, and `relink_folder` does not repeat a link the note
  gained meanwhile. And `post_write_links` adds only the links the note does not have yet, inside the `## Related` it
  already has: each `vault_update_note` left a new section with the same links.
- **An environment variable that is set but empty does not become the current folder.**
  `os.environ.get("DELEGATION_CORE_HOME", default)` returns "" when the variable is set and empty, and `Path("")` is
  the current folder: `dag_runner` put `dag_executions.db` there (measured in the fork on 2026-12-13, where 8 more
  places had the same form). It now uses `os.environ.get(...) or default`, and `tests/test_variavel_vazia.py`
  refuses `Path(os.environ.get(X, default))`.
- **A numeric environment variable that is set but empty means the default.** `int(os.environ.get(X, "2"))`
  with X empty raises ValueError: measured on 2026-12-13, DC_GRAFOS_EM_MEMORIA empty broke the import of the
  graph engine and GRAPHIFY_GOOGLE_WORKSPACE_TIMEOUT empty broke every Google Workspace export. Both now read
  `os.environ.get(X) or default`, and the gate in `tests/test_variavel_vazia.py` also covers `int()` and
  `float()` (except a read inside a `try` that catches ValueError).
- **Two graph builds at once no longer erase each other's entry in the registry.** `build_graph` read
  `graphs_registry.json`, filed the notes into the vault (minutes on a large vault) and saved the copy it had read:
  measured on 2026-12-13 in the fork, two builds of different repositories at once ended with one entry, both
  answering ok. The registry's read-modify-write now runs under `locking.ler_modificar_escrever`
  (`registro_grafos.atualizar_registro`). A registry failure (lock not acquired in time, disk) is an error in the
  answer, and one in the second save no longer passes for a filing failure: the notes are in the vault, and the
  answer says their paths are not in the registry. Two builds of the SAME name: the second save also keeps the paths
  the other build saved after its read, so no note is left in the vault with no rebuild to clean it up; the entry's
  metadata is the last build that registered.
- **Text between processes is UTF-8: agent hooks and text-mode subprocess calls.** The case that matters is
  Windows, where a pipe uses the ANSI code page (cp1252) with strict errors (per the `sys.stdin` and `subprocess`
  documentation). The 11 hook scripts read and wrote the host's JSON in that code page, and a command containing
  "Á" (0x81 in UTF-8, undefined in cp1252) made the hook exit with code 1 before reading the payload (measured
  with `PYTHONIOENCODING=cp1252`); they now reconfigure stdin and stdout to UTF-8. And 31 calls with `text=True` in
  17 files decoded the child's output in the locale's code page: in a locale that is not UTF-8 (measured with
  `LC_ALL=C` and `PYTHONUTF8=0`; with `LC_ALL=C` alone, Python turns on its UTF-8 mode), `git_local._git` on a
  commit titled "Ação “citada”" raised `UnicodeDecodeError`. They now pass `encoding="utf-8", errors="replace"`
  (the two of the dashboard installer on Windows, msiexec and NSIS, which write in the ANSI code page, pass
  `mbcs`), and the children that are Python get `PYTHONIOENCODING=utf-8`. The gate in `test_encoding_explicito.py`
  now refuses any call with `text=True` and no `encoding`, also through `sem_janela(...)` and `asyncio.to_thread`.
  `service._run` outside Windows now reads UTF-8 (the same as before in a UTF-8 locale). A Windows console program
  that writes in the OEM code page (the `cmd` of `dag_runner`) shows U+FFFD in place of an accent.
- **The local API listens with the system's connection queue instead of socketserver's 5.** `ThreadingHTTPServer`
  inherits `request_queue_size` from `socketserver.TCPServer`, "usually 5" per its documentation, which also says
  that once the queue is full further clients get "Connection denied"; Python 3.15 changed that default to
  `socket.SOMAXCONN`. The thin client gives the daemon 0.25 s to accept and runs the command locally when it does
  not. Measured on a Linux PC on 2026-12-13, 12 concurrent clients with a 0.25 s connect timeout against a server
  that holds the GIL on each request: 14 of 360 connections failed with a queue of 5, 0 of 360 with 128 (48
  clients: 105 of 240 against 0). On this repository's Windows CI (run 49134644250), 4 processes running 30 rounds
  each of the 24-client thin client test: with a queue of 5, 61 of 120 rounds lost outputs, which went to the
  client's own HOME after its connect to `/guardar` also timed out; with `ServidorHTTP`, 0 of 120. That is the
  failure of the Windows CI of PR 108 (23 of 24 outputs stored). The same run showed that this Windows runner does
  not refuse a connect when the queue is full: it waits until the timeout, like Linux and macOS.
  `servidor_http.ServidorHTTP` is used by both dashboard API servers and by the ten test files that serve
  `dashboard_api._Handler`, whose fixture had kept the queue of 5. Tests check that `listen()` receives
  `SOMAXCONN`, that no server in the package is built straight from `ThreadingHTTPServer`, and that no test
  builds the local API that way.
- **Tests no longer put a wall-clock ceiling on "did not wait".** The master CI went red on Windows after the merge
  of PR 108: the search sync test measured 1.29 s against its 1 s ceiling with correct code. Ten tests now prove
  it without the clock: by event (`tests/_espera.py`: the slow work is held until the test releases it, and the
  test asks whether it has finished), by a spy on `time.sleep`, or by what the code left behind; and `tests/test_testes_sem_teto_de_relogio.py` refuses a new ceiling on a clock difference inside
  an assert unless the test is listed with its margin (one is: the mute daemon call, 20 s against a 1.5 s
  timeout). Each rewritten test was seen failing with the defect it guards put back. The local worker stop test
  never reached the idle wait it was written for (it stopped the worker right after starting it), and passed with
  that wait replaced by a 30 s sleep; it now waits for the worker to find the queue empty.
- **The index folder rename in the registry tests retries on Windows while it is denied.** It failed once with
  "[WinError 5] Access is denied" (run 48945370460). On Linux no file in the folder stays open after the fixture;
  the Windows cause was not measured, so this only retries, up to 50 attempts, and raises the same error if it
  persists.
- **A digest summary takes the session date from the frontmatter when the file name has none.** The session
  exporter writes `transcript-<id>.md` with the date only in the frontmatter: 305 of the 677 raw transcripts in
  the team server's vault on 2026-12-13. Their summaries got the date of the day the digest ran, so three November
  sessions became notes of 2026-12-12. The queue order uses the same date now; what enters the queue does not
  change. Port of the fork's fix of 2026-12-13.
- **`doctor` no longer reports an empty binary, model or vault path as present.** `Path("")` is the current
  folder, which exists, and an unreadable `config.json` falls back to defaults with those fields empty and
  `engine_mode` "local": the doctor said "binary and model present" and checked the vault folders in the current
  directory. Empty fields are now listed as missing. Port of the fork's fix of 2026-12-13.
- **With an empty `vault_path`, nothing is written into the current folder.** The vault root guard
  (`raiz_vault.presente`) got `Path("")`, the current folder, and let the write through: with the same unreadable
  config, `create_note` wrote `fixes/<date>-<title>.md` into the process's current folder and answered ok (the
  daemon's `write_note` reaches it before the index refuses; under a systemd user service that folder is the home).
  It held for `export_session`, the organizer, the history and the watcher's alert too. It is now an error that
  says `vault_path` is empty. Port of the fork's fix of 2026-12-13. A `vault_path` of `.` (or `./`) is refused the
  same way, because it is the same folder; the message says "empty or '.'", and `doctor` refuses both instead of
  answering ok for `.` (found by the review of this port).
- **An empty path in an MCP tool that reads the disk is refused.** `ingest_folder`, `graph_build`,
  `convert_to_markdown`, `extract_source_maps` and the rest resolved the path directly, and an empty string became
  the daemon's current folder: measured on 2026-12-13, `ingest("")` with no configured source indexed the current
  folder and answered ok. Under the systemd service that folder is the home. `caminho_vazio_mcp` refuses it with
  `invalid_input` before the tool runs; `"."` and vault-relative paths are unchanged. A test requires every
  path-named tool parameter to be classified as a disk path or a vault path. Port of the fork's fix of 2026-12-13.
- **With no llama binary configured, the dashboard's stop button does not pick another process.**
  `_find_llama_process` matched the binary name in argv[0], and `Path("").name` is "", which is in every argv[0]:
  with `llama_binary` empty any process with the port in its argv came back (measured on 2026-12-13 with an
  unrelated `python -c ... <port>`), and stop terminates what it returns. With no binary name it now returns
  nothing and stop answers `not_running`. Port of the fork's fix of 2026-12-13.
- **With no llama binary in the config, the session-end hook does not stop another process.** Its `find_pid`
  had the same `Path("").name` match: with `llama_binary` empty, an unrelated `python -c ... <port>` came back
  (measured on 2026-12-13 against the real `/proc`), and the hook sends SIGTERM, then SIGKILL, to what it returns.
  With no binary name it now finds nothing and stops at guard 5. Port of the fork's fix of 2026-12-13.
- **The compression pool test now warms every worker before it measures the event loop.** Its comment said it
  warmed the workers, but one call started one: `ProcessPoolExecutor` starts workers on demand (spawn and
  forkserver), so the other three started inside the measured window. Measured on a Linux PC on 2026-12-12: one
  warm-up call left 1 of 4 workers alive, and 4 short calls together left 2 of 4, because a worker that has finished
  is reused before a new one starts. The warm-up now runs long calls, one per worker, repeated up to five times
  until all workers are up (one round was enough in 5 of 5 tries with spawn and with forkserver), and the test
  asserts they are. With the old one-call warm-up it fails with "o aquecimento subiu 1 de 4 workers". Port of
  fork PR 298. Limit: on macOS and Windows it was not run outside this PR's CI.
- **The remote session brief no longer follows redirects.** The request to `/api/processes` carries the `Authorization` header of the MCP entry in `~/.claude.json`, and `urllib` forwards that header to the host a 3xx points to: measured on 12/12/2026 with Python 3.14.8, a 302 to another host delivered the token there. The daemon does not redirect, so a leak needed a configured host that redirects elsewhere. Every 3xx is now an error, and the brief falls back to the notice to call `process_list`. Port of delegation-core-agents #295.
- **The argument synonyms applied outside the note tools.** The middleware added in this release (`read_note(path=...)` becomes `note_name`) also turned `name`, `path` or `note_name` into `note` in any tool with a `note` parameter. In `process_update`, `process_update_full`, `local_task_submit` and `search_feedback` that `note` is free text: `process_update(..., name="x")`, which used to be refused, would have stored "x" as the process note. Only `read_note` and the `vault_*` tools rename arguments now; elsewhere the call goes to validation as it came. Port of delegation-core-agents #294.
- **The note of an image with no EXIF and no date in its name gave the file's time as the image's date.** `ler_imagem` fell back to the mtime, which is when the file was copied or downloaded, and the note wrote `- Data: <time>` just like an EXIF date. `ler_imagem` now returns `data_origem` (`exif`, `nome` or `arquivo`) and the note marks the file one: `- Data: 2026-07-05T12:00 (do arquivo: a imagem nao tem EXIF nem data no nome)`. Notes already ingested do not change. Port of delegation-core-agents #293.

- **`vault_find_notes` lists notes written by hand before generated graph articles.** After the exact names, every
  note written by hand comes before every generated article (`notes.classificar_caminho`), whatever their ranks;
  `match_rank` does not change. Measured on 2026-12-12 on a server vault where 78,055 of 81,560 files are generated,
  with the 44 distinct queries agents had sent (session transcripts of one PC): 5 left hand-written notes out of the
  first 10, 33 in all. "ClickUp" matched 14 notes and the first came 11th; "migra" matched 20 and the first came
  397th. With the new default of 10 results, they did not show. With this order, none is left out. An exact name
  stays on top even when it is a generated article.
- **`process_update(status="completed")` marks the process done.** In the session transcripts of one PC (2026-12-12),
  `completed` was refused 4 times and `blocked` twice. `completed`, `complete`, `finished` and `closed` become `done`;
  `canceled`, `cancelled`; `in_progress`, `active`; `on_hold`, `paused` (case-insensitive; hyphen and space count as
  `_`), also in the `process_list` filter. `blocked` is still refused, because blocking is `blocked_by`, and the error
  now says so and points to `paused`.

- **`write_note(folder="Decisoes")` writes to `Decisions`.** Refused twice in the same transcripts.
  `resolve_vault_folder`, already case-insensitive, accepts the Portuguese name of the default folders (singular or
  plural, with or without accents), only when no configured folder has the given name and the default one is
  configured.

- **Search snippets keep the text of a chunk that starts with an update separator.** `sem_frontmatter` removed the
  block between the first and second `---` of every chunk; in a chunk from the middle of a note that starts with the
  `---` that `vault_update_note` puts before each update, that block is text. It is now removed only when every line
  looks like frontmatter (a key, a list item, an indented continuation or a comment). Measured on the gss server
  index on 2026-12-12: 83,595 of 138,462 chunks start with `---`, and 10 of them held conversation text in the
  block, each checked by hand.

- **Vault configured through a symbolic link: a note asked for by path.** `resolve_in_vault` returns the resolved
  path, and the callers of `resolver_unica` call `relative_to` against the configured root. With the vault behind a
  link, `vault_update_note` by path returned an error, `read_note(outline=True)` too, and a plain `read_note` stopped
  recording the read (the error was swallowed). `resolver_unica` now returns the path under the configured root.

- **`vault_find_notes` returns 10 notes by default and says when more matched (`truncated`).** The default was 30
  and the answer did not say whether the cut left notes out. `truncated` is the name `vault_list_notes` uses; the
  dashboard keeps 30. Port of fork PR 288.

- **Three SessionStart hook tests depended on the machine.** They ran the hook with the real `~/.claude.json` and
  `processes.json`: on a PC whose daemon runs on another server, two `test_atencao.py` tests failed on master.

- **Accents as characters in every JSON tool answer, in one middleware.** The earlier port fixed four tools one by
  one; `write_note` still answered `padr\u00e3o`. The new middleware (`acento_sem_escape_mcp.py`, inside the typed-error
  one) turns each `\uXXXX` of a non-ASCII character into the character, only in an answer that is a whole JSON document
  (`read_note`'s raw text never changes), and returns the original if the JSON read back is not equal.

- **An unreadable `config.json` is no longer overwritten with defaults.** Reproduced on 12/12/2026: with broken JSON
  or a file truncated into binary, the server start (`ensure_server_token()`) saved the defaults over it, with an empty
  `vault_path` and a new token; the binary one did not even reach `config_history`. `load()` still returns the
  defaults, but `save()` raises `ConfigIlegivel` while the unreadable file is in place, and says where the earlier
  versions are.

- **The `search_vault` snippet and the `vault_find_similar` query start at the note body, without the frontmatter.**
  The first chunk of a note in the index starts with its frontmatter: with `snippet_chars=60`, the four results of a
  search on a server on 12/12/2026 came back with only `---` and `title:`. On that vault (81,559 notes) the
  frontmatter takes 149 of the first 800 characters on average. `vault_find_similar` searched with the note's first
  1000 characters, and on one note from 12/12 the frontmatter was 449 of them. New `sem_frontmatter()` in
  `cabeca_da_nota.py`.
- **`search_vault`, `vault_find_similar`, `vault_find_notes` and `heartbeat` return accented letters as characters,
  not as `\u00e9`.** On the first 800 characters of the notes of the same vault, the escapes added 5.3%.
- **`standup` lists a note updated on the cutoff day under `modified` again.** Without a file creation time (Linux),
  the file name decided alone: a note named with the cutoff day's date, updated after the cutoff hour, and a name
  with no date at all went to `created`. Measured on 12/12/2026: `standup(hours=30)` with 13 `vault_update_note`
  calls in the window returned an empty `modified`. On the cutoff day, the `*Updated YYYY-MM-DD HH:MM*` mark that
  `vault_update_note` writes now decides.
- **`vault_find_notes` ranks a match at the start of a word before one in the middle of a word, inside each rank.**
  "GSS" returned 40 generated graph articles ("settingsstore" has "gss" inside) before the notes named "GSS em
  11-12". `match_rank` keeps its four values. The name search moved out of `vault.py` (which would pass its size
  ceiling) to `nome_de_nota.achar_por_nome`.

### Fixed

- **`delegation-core update` finds the source checkout on Windows.** Measured on 11/12/2026 on a Windows install of
  0.17.0 (commit `b20570c`): `update --check` answered "This install has no recorded source directory"
  (`cannot_locate_source`), but `direct_url.json` existed with
  `{"url": "file:///C:/Users/<user>/Downloads/Delegation-Core-Office", "dir_info": {}}`. `source_root()` cut off the
  `file://` prefix as text, which left `/C:/Users/...`, and `is_dir()` on that path is False. `source_root()` now
  parses the URL with `urllib.parse.urlparse` and `urllib.request.url2pathname` (`Path.from_uri` only exists from
  Python 3.13), which gives `C:\Users\...` and also decodes `%20`. The test built the URL as `f"file://{path}"`,
  which on Windows is `file://C:\...`, a form pip never writes, so the Windows CI did not see the defect. The tests
  now build it with `Path.as_uri()`, as pip does, and a new test covers a path with a space.

- **A large transcript no longer starts over, and no longer holds the digest queue for hours.** Reported from a
  Mac running mlx_lm.server on 11/12/2026: the first transcript in the queue was 3,605 KB (the median of the 168
  pending was 39 KB), about 370 requests to the model before any summary is written. The server got stuck halfway,
  and the next run started that transcript from its first piece again. The hourly task's deadline (900 s) was only
  checked between transcripts, and the log did not say which transcript was in progress. Now:
  - each map answer is appended to `~/.delegation_core/digestao-progresso/<transcript>.jsonl`, and the next run
    skips the pieces already there. The first line records the transcript's size and mtime and the piece size; if
    either changed, the saved progress is dropped. A line cut short by a crash loses only that piece. The file is
    removed once the transcript is summarized or found empty;
  - the deadline is checked before every new piece, after at least one new piece per run. When it runs out, the
    result carries `interrompida_pelo_prazo` and the transcript stays in the queue, not counted as a failure. The
    reduce step is not interrupted, since none of it is saved;
  - the log says which transcript started, in how many pieces and how many came from an earlier run; every 25
    pieces, where it is; and how it ended (summarized, deadline, stuck server or failure);
  - when the fact lists together exceed one piece (10,000 characters), the reduce runs in groups and then over the
    group summaries, at most 6 rounds. Before, all lists went in one request: about 370 of them for that transcript.
    Ported from delegation-core-agents, where a 274,412-character transcript (36 pieces) was refused by llama.cpp
    six nights in a row for this reason.

  Limit: not run against the real 3.6 MB transcript or the Mac's model; the quality of a summary reduced in rounds
  was not measured.

- **The Chroma to SQLite migration wrote into the source Chroma's files.** The export child (and the one of
  `index-compare`) opened the source in place: opening Chroma rewrites `chroma.sqlite3`, and reading
  and querying rewrote the HNSW files (`data_level0.bin`, `length.bin`; measured on 11/12/2026 with chromadb 1.5.9,
  with or without `close` in the child). In this repository's Windows CI, once, the source was unreadable after the
  migration ("Error creating hnsw segment reader: Nothing found on disk"), in the test that promises it does not
  change. Both now read a copy of the source in the work folder, removed at the end; the migration needs free space
  the size of the Chroma folder. New tests compare the bytes of every source file before and after. Ported from
  delegation-core-agents (PR 274 there). Limit: the Windows failure was not reproduced; that the copy removes it is
  inferred (the source is no longer opened).

- **`update` stopped the daemon and then failed at the pull when the checkout had no upstream.** On a detached
  HEAD (after `git checkout <commit>`) or a branch that tracks nothing, the path without a ref is `git pull
  --ff-only`, which fails: the daemon was stopped, the pull failed, and the old version was started again. It now
  refuses before stopping anything (`refused_no_upstream`, naming the commit or branch and the ways out: a branch
  that tracks a remote, or `--channel stable`), and `update --check` answers `no_upstream` instead of `up_to_date`
  (`behind` is None without an upstream). With a ref (stable channel, `--rollback`) nothing changes. Ported from
  delegation-core-agents (PR 273 there), where the server's checkout was found in this state on 11/12/2026. New
  tests include one with a real repository on a detached HEAD.

- **Ported from delegation-core-agents (fork PRs 188 to 262), one commit per PR.** Each item names the fork PR; the
  numbers were measured on the fork's server vault (81,500 notes) unless said otherwise.
  - **Input errors came back as `failure`** (PR 188): `vault_facts` with a malformed `as_of` and `relink_folder(_bg)`
    with a folder outside the vault now answer `invalid_input`, which tells the agent to change the request.
  - **`search_vault` with a blank query** (PR 189) returned the nearest neighbour of an empty vector with confidence
    "high". It is now refused as `invalid_input`.
  - **Out-of-range limits** (PR 191): `vault_find_similar` returned more than `limit` when the note itself was not
    among the hits; a negative `limit` in `vault_health_detail` cut the last item of each list; the Paperclip memory
    and `cores_skills_search` passed the raw value on (in SQLite, `LIMIT -1` is "no limit"). Each is now clamped.
  - **`local_task_submit` compared `run_after` as text** (PR 192): `07:50-03:00` sorted before `08:50+00:00` and ran
    two hours early, and `tomorrow 3am` stayed scheduled forever. It is stored as a UTC instant, an unreadable value is
    refused, and an unknown `task` is refused with the valid names.
  - **`heartbeat` and the default search scope waited for the whole vault health pass** when its 5-minute cache had
    expired (PR 193). The expired result is now returned at once, with `stale_seconds` and `refreshing: true`, and
    recomputed in a background thread.
  - **The dead-paths summary came back every time one more path died** (PR 219): the client saw the same summary
    for 738, 739 and 740 paths. The alert key now changes only when the count moves by 25%. Dead paths now name the
    machine the check ran on (`checked_on`, `dead_refs_checked_on`): with the daemon on one machine and notes written
    on another, 321 of 591 "dead" paths existed on the machine the notes came from (two fork commits of 08/12).
  - **`ingest_forget` of a file left its stamp in the source's `files` map** (PR 253), so `ingest_status` kept
    reporting it missing and asking for the same forget (19 files on the fork's server, 10/12). Office change on top
    of the fork: forgetting a subfolder also matches the Windows separator, which the Linux-only fork did not need.
  - **`write_note` doubled today's date** (PR 249) when the title started with it (`2026-11-24-2026-11-24 ....md`;
    24 notes on the fork's server). Today's date is removed from the start of the title; another date stays.
  - **`update --channel stable` could install a tag from another remote** (PR 259): it took the newest `v*` tag of
    `git tag --list`, which mixes the tags of every fetched remote. It now reads the tags of the remote the checkout
    follows (`git ls-remote`), and a local tag of the same name on another commit is an error, not overwritten.
  - **Merging joined different parts of the same transcript** (PR 262): the similarity threshold alone does not tell a
    near-duplicate from a sibling (70.8% of the notes on the fork's server have another note at 0.88 or more, and its
    3 recorded merges joined different transcript parts). `try_merge` now skips a target that holds less than half of
    the incoming text's 5-word sequences. Limit: siblings sharing more than half of their text still merge.

- **The dashboard installer left its download in the temp folder.** Without a local build, `install_dashboard`
  downloaded the release package (the `.dmg` on macOS, the `.msi` or setup `.exe` on Windows, the Linux package) into
  a `mkdtemp` folder that was never removed, on every install and update; the tests that pass through it left an empty
  folder per run (151 in one machine's `/tmp` on 11/12/2026). The download folders are now removed in a `finally`,
  after every branch has used the file. Ported from delegation-core-agents (PR 272 there). Limit: the new test runs
  the Linux AppImage branch; the macOS and Windows branches were not run here.
- **`vault_rename_note` left links written with the folder (`[[Reference/note]]`) pointing at the old name.** Only the
  bare-stem link was repointed, and `links_rewritten` counted only those. On the delegation-core-agents server vault,
  measured read-only on 11/12/2026, 39,156 folder-prefixed links pointed at existing notes, in 37,448 notes, for 208
  distinct notes (one of them cited that way 36,911 times); renaming any of the 208 would have left those links
  pointing at a file that no longer exists. `_retarget` now gets the note's vault-relative path and also repoints a
  link whose target, without `.md`, is that path, case-insensitively, keeping the folder as written and the `.md` when
  present. The same stem in another folder is another file and is left alone. Ported from delegation-core-agents
  (PR 266 there).
- **The Claude Desktop system prompt fixed the confidence cut-offs at 0.80 and 0.65, which only hold for `bge-base-en-v1.5`.** The code takes them from the measured profile of the embedding model (`MODEL_PROFILES` in `embeddings.py`), and for `bge-m3` they are 0.62 and 0.50: its scores sit on a compressed scale (correct answers between 0.518 and 0.677 in the measurement in that file). With `bge-m3`, the "append when similarity > 0.80" rule almost never fired, so the agent created a new note where it should have appended. The prompt now reads `quality.confidence`, the label that already uses the right profile, and names `quality.top_similarity` as the raw score. `versoes_entregues_docs.json` regenerated, so the installer replaces an unedited copy.
- **Opening the index, the Paperclip memory and restoring a deleted note from its history still recreated a missing vault folder.** The rename guard covered the session-end export, maintenance, `write_note`, `export_session` and the scheduled tasks, but three other paths ran `mkdir(parents=True)` inside the vault: `VaultManager._init` (the index lives in `<vault>/.indice_sqlite` when the vault is not in a cloud folder), the Paperclip memory writer, and `historico_vault.restaurar` for a note that no longer exists. Measured with a renamed vault outside a cloud folder: opening the index brought the old root back with only `.indice_sqlite` in it. Opening the index now fails with `init_error` (the next call tries again, and opens once the folder is back), the Paperclip memory tools return an `unavailable` error, and the restore returns an error, all without creating the folder. Four index tests opened a `VaultManager` on a vault folder they never created and relied on that `mkdir`; they now create it, as the setup does.
- **A stuck local model server held the transcript digestion for 21 hours.** The engine waited 3600 s per attempt, 3 attempts per request, and the `/health` of `mlx_lm.server` 0.32.2 answers 200 while its generation thread is alive, even when it no longer answers anything; on one Mac the queue for the local model stayed blocked for every other tool too. The read timeout of each request now comes from the measured speed (calibration), the prompt size and the answer budget, between 120 s and the old 3600 s; without a measured speed it stays at 3600 s. After a timeout, a 1-token request tells slow from stuck: if it answers, the next attempts wait 3600 s as before; if not, the engine raises `ServidorTravado` with the command to restart the server. The digestion stops its batch on that error and does not count it against the transcript.
- **An empty answer because the model wrote a tool call was blamed on the reasoning channel.** No request from the daemon offers tools, but `mlx_lm.server` 0.32.2 moves everything the model writes after its tool-call marker into `tool_calls` whenever the tokenizer knows tool calling, and drops what it cannot parse. The engine ignored `tool_calls`, and the error said the budget had gone to reasoning. On one Mac, 22 transcript summaries failed this way (`finish_reason='tool_calls'`, `completion_tokens` from 39 to 254). The error now names the call (tool name and the start of its arguments, within the first 200 characters the digestion keeps), or says the server dropped a call it could not read. The reasoning case keeps its own message.
- **After the vault folder was renamed, delegation-core created a new, empty one under the old name.** The session-end export (`hooks/session_export.py`) and maintenance (`organizer.run`) created folders inside the vault with `mkdir(parents=True)`, which also created the vault folder itself when it was missing. Measured on 5fb432c with a fake home: after renaming the folder, the end of one session recreated `Business_Vault/` holding only `Sessions/`, and maintenance recreated it with `_inbox`, `_processed` and `_failed`. Health then saw a vault that exists and is empty, and anyone looking for the vault found that folder. On one Mac, on 24/11/2026, a new and empty vault was moved over the old one after a folder rename, and the old one was lost (who moved it was not established). The vault folder is now only created by `setup`. When it is missing, the session-end export writes nothing and says why on stderr (the transcript stays where the client keeps it), maintenance returns `vault_missing` and skips the repair pass, `write_note` and `export_session` return an error, and the scheduler runs only `alertas` (the other tasks are skipped, not counted as runs or failures, and run on the first cycle after the folder is back). The new `vault_ausente` alert (`critico`) says the folder is gone; health already answered `vault_unreadable`, but no rule read it. Subfolders of a vault that exists are still created as before. Each of the nine guards was switched off in turn, and its test failed.
- **The `disco` alert broke when the vault folder was missing.** `shutil.disk_usage` raised `FileNotFoundError`, so the alert engine reported "a regra disco quebrou" instead of the real problem. It is now silent in that case, and `vault_ausente` reports it.
- **Transcript summaries only came from the nightly `digestao-noturna` task, 5 per night.** A vault with 1,234 pending transcripts would take more than 8 months, and the loop that sped it up was an external script that stopped silently when the daemon restarted. The new default task `digestao-continua` runs at minute 27 of every hour with `maximo` 6 and `prazo_s` 900: `digerir` stops starting new transcripts once that many seconds have passed. It does nothing when the queue is empty. It runs in its own thread (`em_segundo_plano`), because the scheduler runs one task at a time and a 15-minute digest held the 10-minute alerts back. Only one digest runs on the machine at a time (a file lock in `CONFIG_DIR`): the hourly task, the `digest_transcripts` tool and an external loop each computed the same queue, and the same transcript could get two summary notes; a second caller now returns at once with `em_andamento`. A config with its own `agenda_tarefas` list does not get the new task until it is added there.
- **The weekly prune of the note history deleted every stored version its database did not mention.** On a vault in OneDrive the history database got corrupted and was recreated empty, and the next prune would have deleted every version saved before that, which can be the only copy of notes the cloud lost. `podar` now deletes only the blobs it freed itself; any other unreferenced blob stays and is counted in `blobs_sem_versao_mantidos`. The new test fails against the old code.
- **The note history lived inside the vault even when the vault was in a cloud-synced folder.** A sync client copying `versoes.sqlite3` and its `-wal` mid-write corrupts it, which is what happened. Like the index (`sqlite_path`), the history now goes to `~/.delegation_core/historico` in that case (`historico_dir` sets another place). On the first open there, the versions found in `<vault>/.historico` are copied over: missing blobs, an intact database through SQLite's backup API, a damaged one kept aside in `banco-da-pasta-antiga/` for a manual `.recover`. A database that could not be read at that moment (only in the cloud, locked) is not called damaged: it is downloaded first, tried again on the next open, and when the new database already exists its versions are merged in date order. Each open copies for at most 60 s (`prazo_s`), so a folder of blobs only in the cloud no longer holds every history operation behind a 5 s wait per blob; the rest is copied on later opens. The old folder is left in place, and `doctor` names it. Outside the cloud, the hourly history is also a local copy of the notes the cloud may lose.
- **A reindex removed from the index every note that had vanished from disk, however many.** When a cloud client took hundreds of notes off the disk at once, the next reindex deleted their text from the index too. Above `reindex_sumico_minimo` (50) notes and `reindex_sumico_fracao` (10%) of the index, the removal is now held and recorded, and the new `sumico_retido` alert says so; `delegation-core reindex --accept-mass-removal` or `vault_reindex_bg(accept_mass_removal=True)` releases it. One deleted note still leaves the index as before. Three of the four new tests fail against the old reindex.
- **The session-end export missed secrets that only the package's patterns know.** The hook kept its own list, without the Google API key prefix, while the vault alert uses `segredos.PADROES`; a Google key reached a transcript and was flagged only afterwards. The hook, still standard-library only, now also applies `segredos/padroes.py`, loaded by file path. A drift test requires every sample in `test_segredos.AMOSTRAS` to disappear in the hook.
- **On a Mac with Apple silicon the search reranker never loaded in `auto`.** The choice only looked at CUDA, so search stayed dense (R@1 0.433 against 0.717 with the reranker) and raw transcripts could outrank curated notes. `auto` now picks CUDA with 1.5 GB free and otherwise, on Apple silicon, the CPU with a reduced load: 10 candidates of 1,000 characters instead of 20 of 2,000. Not the Apple GPU: one Mac crashed three times in under a day (03 and 04/12/2026) with a Metal failure inside PyTorch, which takes the whole daemon down, so an explicit `mps` is also run on the CPU, with a warning in the log. Measured on the CPU of a Linux PC: 6.5 s per search with the full load, 1.5 s with the reduced one; on GitHub's virtual Mac (3 cores) the full load with 30 candidates took 58.5 s. Not measured on a real Mac, and the quality cost of the reduced load was not measured. A guard covers the slow case: when two searches in a row spend more than `busca_reordenador_prazo_s` (5 s) scoring with the reduced load, the reranker is off until the daemon restarts and the status says why. Only the scoring counts, not the model load nor reading the candidate notes from disk (a note the cloud is slow to hand over is not the reranker's fault), and an explicit `cpu` is never turned off.
- **Nobody downloaded the reranker model.** No command fetched it, so on a fresh install search stayed dense until someone did it by hand. `update` now starts the download in a detached process when the model is missing (the update's last step has 300 s) and reports "baixando em segundo plano". Only where search can use it: with CUDA, on Apple silicon or with an explicit device, and with hybrid search on; a laptop without a GPU outside the Mac would download 2.2 GB it never loads. The model counts as present only with its weights, not just `config.json`, which an interrupted download leaves behind.
- **Search results whose source file is gone came first like any other.** Hits whose file no longer exists (an ingested file deleted, a note the cloud took away) now come after the ones that exist, marked `source_missing`. Nothing is deleted: the index may be their last copy.
- **With `compress_code_ast` on, code in a language without a grammar made the daemon download a 264 MB model in the middle of a call.** The AST compressor's fallback called Kompress with downloads allowed (Headroom's default for direct use), although the model is only meant to arrive through `delegation-core kompress setup`. The fallback now passes `allow_download=False`: without the model in cache the code comes back whole. Found with an audit hook (`sys.addaudithook`) on every process of the test suite, which was downloading the model on each run on a machine without the cache.
- **Kompress in `auto` could pick the Apple GPU.** The AST compressor's fallback builds Kompress with `device="auto"`, which on a Mac without onnxruntime chose MPS, outside the lock the embeddings use there. `auto` now means CUDA or CPU; `mps` still has to be asked for.
- **`reindex --accept-mass-removal` was lost when another reindex was running.** The arguments were baked into a `functools.partial`, so every reindex had the same job key and the request with acceptance was merged into the running one, which ran without it. They now go through `jobs.submit`; two identical requests still merge.
- **A cache-only read from the Hugging Face cache still resolved `huggingface.co`.** huggingface_hub 2.5.0 queries `/api/agent-harnesses` whenever it builds request headers, including for `local_files_only=True`. The CLI now sets `HF_HUB_DISABLE_TELEMETRY` at startup, next to the fastmcp update check, unless the operator set the variable (`hub_local.py`).
- **`dag_run` was classified as an ordinary write.** It runs shell commands as the daemon's user, so it is now in the `destructive` class: a policy for that class reaches it and MCP clients receive `destructiveHint` and `openWorldHint`. Nothing changes without a policy.
- **A test rewrote the systemd unit and the client hooks of the machine running the suite.** `test_update_estavel_registra_e_rollback_volta` reached `update-finish` in a child process, which no monkeypatch covers: it wrote `~/.claude/settings.json`, `~/.codex/hooks.json` and the unit with the suite's Python and ran `systemctl --user enable --now`. The step has a test double and the safety net in `conftest.py` now compares the content of those files.
- **The test suite kept every temporary Chroma index open until the end.** chromadb caches one system per path in a class-level dictionary and never drops it. Measured on Linux: the suite ended with 632 open file descriptors (the default limit is 1,024), 186 after `conftest.py` stops those systems when each test ends.
- **`master` was red on macOS because of a test that relied on `time.sleep`.** `test_interativa_de_outro_laco_passa_na_frente_do_lote_que_espera` ordered three threads with 50 ms sleeps while the job holding the only slot lasted 0.25 s; on a slow runner the interactive request queued after the slot had already gone to the batch one. Each step now waits for the previous one to have happened, and the slot is released only with both requests queued.
- **Two tests depended on the machine**: `test_ls_de_verdade` on a `022` umask, and `tests/test_rtk_python_ruff.py` used syntax that only parses on Python 3.12 while the package declares `>=3.11`. CI now checks `tests/` and `scripts/` for syntax errors too.
- **The Windows installer failed on upgrade before installing anything.** `install.py` upgraded pip by running the venv's `pip.exe`, and Windows does not let a running `pip.exe` replace itself, so the very first step exited with `ERROR: To modify pip, please run ... python.exe -m pip` and the package stayed at the old version. Measured on 23/11/2026 upgrading v0.16.0 to v0.17.0. Every pip call now goes through `python -m pip`; `tests/test_install_py.py` checks the command.
- **`clients --claude-desktop` wrote to a file the Microsoft Store build of Claude Desktop does not read.** The Store app is an MSIX package and Windows redirects its `AppData/Roaming` to `AppData/Local/Packages/Claude_<id>/LocalCache/Roaming`; the command wrote to the real Roaming, answered `already-configured`, and Desktop kept loading its other MCP servers but not delegation-core. `claude_desktop_config_path()` now uses the package's folder when it exists, which also covers `post-install`, the wizard and the client registry. `tests/test_claude_desktop_da_store.py`: 2 of its 5 cases fail without the fix.
- **A clean Windows 11 stopped at the finishing step with `WinError 126` on `c10.dll`.** PyTorch (used for embeddings) needs the VC++ Redistributable, and the installer only said it was "usually not required". It now installs it with `winget` (`Microsoft.VCRedist.2015+.x64`) when missing, checks again, and otherwise prints the download link and reports it as MISSING. Measured on a Windows 11 VM on 24/11/2026.
- **Console windows popping up on Windows.** A console program started with `DETACHED_PROCESS`, or by a process without a console (pythonw), gets a new visible console, and its own children inherit nothing hidden. On Windows, importing `delegation_core` now installs a guard on `subprocess.Popen` (which also covers `run`, `check_output`, `os.popen` and asyncio) and on `os.system`: `DETACHED_PROCESS` becomes `CREATE_NO_WINDOW`, `CREATE_NO_WINDOW` is added when the parent has no console, and `CREATE_NEW_CONSOLE` is respected. `engine.py` and `embed_llama.py` no longer ask for `DETACHED_PROCESS`. On the Windows 11 VM: a detached grandchild opened a window without the guard and none with it. `tests/test_guarda_janela_windows.py`; 7 mutations of the guard are caught.
### Added

- **`comando_reinicio_servidor`: the daemon restarts a stuck local model server itself.** Reported from a Mac on
  11/12/2026: mlx_lm.server got stuck at 22:36, the digest noticed within 15 minutes and stopped, as it should,
  and nobody restarted the server until 09:41, 11 hours later. `launchctl kickstart -k` brought it back, and a
  5-token request answered in 8 s. With the new setting (a command as a list, run without a shell), when a request
  runs past its deadline and the 1-token probe does too, the engine runs the command, waits up to 300 s for the
  server to answer a probe, and repeats the request with at least one more attempt. At most one restart every 30
  minutes per process; a command that fails or a server that does not come back ends in `ServidorTravado` with the
  reason. Empty (the default), nothing changes: the engine only reports, and the message now names the setting.
  Limit: not run against a real launchd service; why that server gets stuck (0% CPU, 17 MB of memory) is unknown.

- **`delegation-core recover-notes`** reads the note history's blobs, with or without its database, and writes into a separate folder the notes the vault no longer has: by original path when the database knows it, otherwise grouped by title plus the frontmatter date (when there is one) with the newest version by blob date, under `_sem_caminho/`. Files are written byte for byte as stored, so CRLF and notes that are not UTF-8 come back as they were. Without `--write` it only counts. It never writes inside the vault and never overwrites the destination, and it also reads a hand-made copy of an `objetos/` folder.
- **Alert `notas_so_na_nuvem`** (macOS): notes the cloud client left without a copy on disk (`SF_DATALESS`). It only reads the `stat` flag.
- **`scripts/experimentos/gpu_apple.py`** tests, on a real Mac, whether two threads using the same model on the Apple GPU crash the process or corrupt vectors, whether the lock prevents it, whether the daily bulletin crossing a burst of note writes and searches crashes it, and how long the reranker takes per search on the CPU and on the GPU. Each attempt runs in a child process with a temporary home. GitHub's macOS runners could not run the GPU part: PyTorch refuses their virtual GPU.
- **Scheduled task `baixar-notas-da-nuvem`** (every 30 minutes, macOS): asks the cloud client to bring back up to 200 of those notes per run, within 120 s, so search and reindex see them again without anyone opening the files.
- **Automatic recovery after `update`, for a vault in a cloud-synced folder.** When the note history holds notes the vault no longer has, `update` starts a detached process that writes them to `~/Notas recuperadas pelo delegation-core/`, with a `LEIA-ME.txt`, outside the vault, and the alert `notas_recuperadas` says how many and where, for a week. It runs again when the number of stored blobs changes and only adds what the folder does not have. Notes in `.lixeira/` (deleted on purpose) are not treated as lost. Outside a synced folder it does not run: there a missing note was almost always deleted on purpose, and `recover-notes` is still there.
- **Observatory**: a second, read-only view in the dashboard (`dashboard/src/grimstone/`), opened by the star button of the classic ribbon or at `/grimstone/` on the dashboard port. Three views: the vault graph as a star chart with a timeline that replays the vault by note date; the code by source repository (lines per module, the origins declared in `THIRD_PARTY_LICENSES/README.md`, the 127 MCP tools with their class), generated from the repository by `scripts/gerar_mapa_do_codigo.py`; and server status. It issues only GET requests and loads nothing from the network. Checked against the real dashboard API with a headless browser on a test vault of 330 notes; that run found and fixed a layout that collapsed when the warning banner was hidden and view keys that stopped working after the timeline slider took focus. Not measured: inside the Tauri window, on Windows or macOS, or on a vault larger than the 1,500 notes the graph endpoint returns.
- **The Observatory carries its own fonts.** Saira, IBM Plex Sans and IBM Plex Mono are bundled in `dashboard/src/grimstone/fontes/` (8 WOFF2 files, 299 KB, SIL Open Font License 1.1). The page does not use the network, so before this only people with the three families installed saw the identity and everyone else got the system font. The dashboard port serves `.woff2` from that folder as `font/woff2`.
- **`doctor` check `network_exposure`**: warns when `server_host` is outside loopback, says whether `dag_run` is allowed and whether one token is shared by every client, and gives the commands to close it. `config.py` always said the token is a guard against local processes, not network isolation; nothing warned when the key was changed.
- **The test suite refuses to leave the machine** (`_sem_rede_de_verdade` in `conftest.py`): a connection or name lookup outside loopback is refused in the shape of "no network" and the test fails by name.
- **AST code compressor** (backlog 6.3.1): a port of Headroom's `CodeAwareCompressor` (`compressao/headroom_py/transforms/code_compressor.py`, Apache 2.0). It keeps imports, signatures and error handling, trims function bodies, and only returns output that still parses; the original goes to the CCR store, so `recall_output` brings it back. The only logic change from the original: grammars come from the `tree_sitter_<language>` packages the code graph already installs (Python, JavaScript, TypeScript, Go, Rust, Java) instead of `tree_sitter_language_pack`, which is not a dependency here; a language without a grammar takes the original's fallback path. `compress_output(kind="code")` always uses it; automatic detection only with the new `compress_code_ast` option, off by default as in Headroom, which points to the code-graph tools instead. If it does not compress, Kompress tries, as in the original.
- Checked against the original running with the same grammars (a shim `tree_sitter_language_pack`) on 72 real files from this machine, 12 each of Python, JavaScript, TypeScript, Go, Rust and Java, with random languages hints and contexts: identical output, validity and detected language. Tokens on that corpus: Python 29,756 to 12,334, JavaScript 31,221 to 21,731, Java 18,101 to 9,893, Go 37,932 to 23,054, TypeScript 32,643 to 23,098, Rust 66,254 to 53,362; in 5 files the compression would break syntax and both return the input.

### Changed

- **The test suite runs in parallel** (`pytest-xdist` in the `dev` extra; CI runs `-n auto`). Measured on the
  server on 11/12/2026 on this tree: 8 processes, 61.6 s and 62.0 s, two green runs (4267 passed). The Ubuntu CI
  took 5 to 6 minutes serially. Windows and macOS are checked only by the CI itself.

- **Ported from delegation-core-agents, for the cost of each write and each status call.**
  - **`index_note` reuses the stored vector of a piece whose text is already in the index** (PR 233), so a note that
    changed in one place is not re-embedded whole; `reindex_vault(force=True)` still re-embeds everything (after a
    model, backend or `embed_max_seq_length` change). The direct call to the model goes through the same Apple GPU lock
    as every encode.
  - **Notes are cut at the end of a line, at a point chosen from the text around it** (PR 254,
    `vault_chunk_at_line_end`, on by default), so an edit in the middle of a long note changes one or two pieces, not
    every piece after it. On a 2.07-million-character note edited at 39.4%: 436 of 719 pieces to re-embed with the
    fixed cut, 1 of 845 with the new one. A note stored with the old cut stays valid until its text changes, so the
    switch does not re-embed the vault.
  - **A renamed note reuses the vectors of its old path** (fork PR 266, the half that PR 99 here could not take
    without the reuse above): of the 15 notes renamed on the fork's server on 10/12, 23 pieces took 13.8 s to embed
    in full and 15 pieces 8.2 s with only the title piece re-embedded.
  - **`get_stats` (and so `heartbeat`) counts files from the last result** (PR 224), fresh for 60 s and recounted in
    the background when older (new field `files_counted_s_ago`): with another daemon thread busy, the walk took
    26.2 s instead of 0.18 s on the fork's server.
  - **A stale lexical index syncs in the background** (PR 226); only the first sync of the process runs inline. A
    search had waited 12.9 s behind the walk.
  - **`vault_find_notes` and the vault listing slice the path string** (PRs 194 and 221) instead of calling
    `relative_to` per file (1.94 s against 0.03 s on 81,527 notes), and the cloud-files rule of the watcher returns
    early where `stat` has no `st_flags` (Linux, Windows), where it could never fire.
- **The vault health section moved from `vault.py` to `saude_vault.py`** (fork PR 199), as the fork did: the ports
  above took `vault.py` from 1,893 to 1,986 lines, past the 1,900 ceiling of the size test. The bodies are unchanged
  except `self` becoming `vault`; `VaultManager` keeps the five methods, which only forward.
- **`process_update` returns a short receipt** (fork PR 198): `id`, `name`, `status`, `steps_done`, `steps_total`,
  the counts of `notes` and `evidence`, `updated`, and `verification`, `owner` or `blocked_by` when set. The whole
  process was 4,000 to 6,000 characters per call on one install. `process_update_full` makes the same update and
  returns the whole process.
- **`write_note` takes `tags`** (fork PRs 250 and 251), a list or one comma-separated string, written as `tags: [...]`
  in the generated frontmatter without a leading `#`. Both agent guides say so.
- **The `search_vault` docstring says to read the order of the sources, not `similarity`** (fork PR 218): a source
  found only by the lexical index has `similarity` 0.0, and with the reranker on the order does not follow it.

- **Dependency floors raised to the first versions without a known advisory** (`pip-audit`, 27/11/2026): `fastmcp>=3.4.10` and `pypdf>=6.21.4`. An existing install keeps what it has until `delegation-core update` reinstalls; with the old floors (`>=3.4`, `>=4.0.0`) it never moved.
- **`shell`, `recall` and the `filters hook` go through the daemon, and the daemon is the only writer of `saidas.sqlite3`** (backlog 6.1.2). Each Bash command the agent runs through the hook becomes a new `delegation-core shell` process. Measured on 23/11/2026: 65 to 76 ms per `shell` and 65 ms per hook, 50 ms of which was importing the CLI and building the argparse of every subcommand, plus about 20 ms loading the TOML filters again. The `delegation-core` entry point is now `entrada_rapida`, which recognizes those three forms exactly and asks the daemon (`cliente_fino`, stdlib only, raw HTTP to the local API with the bearer token). The command still runs once, in the agent's own process, directory and environment; the daemon only plans how to run it and filters the captured output. Measured with a test daemon: `make all` 76 to 23 ms, `echo` 75 to 21 ms, hook 65 to 15 ms. `git`, `gh`, `ls`, `grep` and `wc` keep running locally (their modules call the tool more than once) and gain only the faster entry, 67 to 51 ms, with their recall store written by the daemon.
- **Before, three kinds of process wrote `saidas.sqlite3`:** every `shell`, the daemon (MCP tools and proxy), and each worker of the compression pool, which stored the reversible original (CCR) on its own. Now the workers collect what they would store and the daemon writes it when the result comes back, before handing the compressed text, which points at it, to the caller.
- **Any failure of the daemon falls back to the previous local path**: daemon down, wrong port or token, a 413 above 32 MB of output, a truncated or non-200 answer, a timeout. A failure after the command ran never runs it again: the output is filtered locally. `DELEGATION_CORE_SEM_DAEMON=1` forces the local path.
- New local API routes, all behind the bearer token: `POST /api/saidas/plano`, `/api/saidas/exibir`, `/api/saidas/guardar`, `/api/saidas/ccr`, `/api/saidas/recall` and `/api/filtros/reescrever`.
- **One priority gate for the whole daemon, and the proxy goes through it** (backlog 6.1.3). The compression pool had one priority gate per event loop. The proxy runs on its own loop (uvicorn, another thread) and did not use the pool at all: it called the router directly in a thread, holding the daemon's GIL, so its `INTERACTIVE` class never competed with anything. The gate is now shared across threads (`call_soon_threadsafe` hands the slot to the waiter's loop; a waiter that gave up, or whose loop closed, passes it on), and the proxy compresses through the pool as `INTERACTIVE`. Measured on 23/11/2026, 8 large search results compressed by the proxy while an MCP loop ticks: the MCP loop's worst stall went from 920 ms (p95 457 ms) to 1 ms, and the 8 compressions from 23.9 s to 6.0 s.
- **Kompress only in the daemon process.** Pool workers never load it (unchanged); the proxy's Kompress now runs in the daemon through the pool's in-process step, where the model stays loaded once. New option `shell_kompress` (off): the daemon may also run Kompress over `delegation-core shell` output that goes to the compressor. Measured on CPU with the model loaded: 0.76 to 0.97 s for 7,600 characters, 17% smaller; first call 4.5 s. That is added to the agent's Bash command, so it stays off until someone decides.
- **The usage ledger records how long each call waited for a compression worker** (`espera`, seconds; added to existing ledgers without touching old rows, which stay null: null is not zero). The report shows median, p95 and max per tool, over the calls that actually queued. MCP tools record it through the ledger middleware; the proxy records it per request.
- **The proxy can recover compressed originals by itself** (backlog 6.3.3, Headroom's CCR; option `proxy_ccr`, off). Before, only the MCP `recall_output` followed a `Retrieve more: hash=...` marker, so an agent without the MCP saw a pointer it could not use. With the option on, a request whose markers point to an original actually in the store (`Retrieve more`, `Retrieve original` and `<<ccr:`; a marker of the same shape from another tool is not advertised) gets a `delegation_core_retrieve` tool; when the model calls it, the proxy answers with the original in a continuation, up to 3 rounds, and the client only sees the final answer. Anthropic Messages and OpenAI Chat Completions, with and without streaming. Where it differs from the original on purpose: the original holds a stream until it ends (or for 10 KB) before deciding, and re-sends the text when the call comes after the first 10 KB; here the client's blocks flow as they arrive, only the retrieval call is held, and the continuation is spliced into the same stream with block indexes renumbered. Nothing is written into `system` (byte-stable for the prompt cache). Same as the original: a call mixed with a client tool goes back to the client unchanged, and a failed continuation returns what there was. Checked against the original on 300 random SSE streams (block reconstruction, thinking signatures included) and 200 continuations (Anthropic and OpenAI). Not covered: OpenAI Responses gets no tool, since its calls would not be handled; token usage in a spliced stream is the continuation's.
- Refuted while doing this: `roteador._kompress` loads the config on every call, which looked like a cost. Measured: 0.05 ms per call. Left as is.
- Limit: the output-filter hook is not registered by the installer, so on a machine where nobody registered it by hand only explicit `delegation-core shell` calls take this path.

## v0.17.0 (2026-11-23) - Port of the TEST fork into Office (except OSINT), official English documentation, cores that reported work they never did removed, ingestion fixes

### Removed (cores that reported work they never did)

- **OCR, audio transcription, speech synthesis and diagram generation** in the multimodal core. OCR and transcription returned the same fixed text for any file (the "transcript" of any audio read "Aprovado pelo operador", 42.5 s), the diagram was the same for any request, all marked SUCCESS. `cores_multimodal_ingest` now converts documents only, and a file it cannot read is an error with the reason instead of a SUCCESS with a placeholder table.
- **`cores_platform_session`**: it ran no agent and no prompt (fixed toy code graph, a voice step that returned metadata only).
- **`cores_selfhosted_route`**: it answered `FORWARDED_OK` without sending any request. `cores_selfhosted_catalog` stays, described as the static list it is.
- **`telemetry_summary`** and the whole `cores/orchestration` package (task queue, a "CI runner" that reported 48 of 48 tests passing without running any, telemetry of a demonstration pipeline). The real workflow runner, `dag_run`, is separate and stays.
- The browser and workspace tools of the agent harness, the platform's dead-code sweeper, voice engine, toy graph and agent locks, and the dashboard's orchestrator tab, diagram panel and lock card.
- Host metrics no longer label every disk "Corsair MP600 NVMe, @home (Btrfs)" nor report a fixed HEALTHY; load is `null` on Windows instead of zeros.

### Added

- **`ingest_forget` acha a fonte registrada por caminho com link simbolico.** `forget` so procurava a grafia resolvida (`resolve()` segue o link); no servidor gss `/home/joey` e um link para `/home/GrimstoneSolutions`, e as 19 fontes mortas respondiam `registry_entry_removed: false` e continuavam no `ingest_status`. Agora casa as duas grafias, nas linhas do indice e no registro.
- **Reparo do frontmatter ilegivel** (`reparo_frontmatter.reparar_frontmatter`). Tres causas com reparo seguro: item de lista de fluxo sem aspas (`tags: [a, @b]`), valor simples com `: ` no meio, e linhas `- ...` soltas, que voltam como `aliases:`. Corpo da nota intocado; sem reparo seguro devolve a nota igual com o motivo. `sanitize_note` usa como rede de seguranca. Script de uso unico: `~/.delegation_core/scripts_manutencao/reparar_frontmatter_do_vault.py` (simulacao por padrao, copia da original com `--aplicar`).
- **Aliases gravados e lidos pelo YAML.** `ensure_aliases` so punha aspas quando o alias tinha `:#[]` e nao escapava aspas internas, e a leitura arrancava aspas que fazem parte do texto e devolvia um conjunto sem ordem. Medido em 04/11/2026: `@x`, `*x`, `!x`, `%x`, `'x`, `>x`, `|x`, `` `x `` e `Decisao: servidor "x"` quebravam o frontmatter da nota inteira; origem das 62 notas ilegiveis fora de `Reference/graphs`. Teste: `tests/test_alias_block_yaml.py`.
- **Doctor avisa de chave desconhecida no `config.json`** (`check_config_keys`). `Config.load` descarta em silencio toda chave que nao e campo; no servidor gss o `llama_parallel` estava no arquivo e nao existia como campo. O aviso nomeia a chave e sugere o campo parecido (`llama_ctxx`, quis dizer `llama_ctx`?).
- **`llama_parallel`** (padrao 1): quantos pedidos o llama-server atende ao mesmo tempo, enviado como `--parallel` quando maior que 1, e ajustavel pelo painel. Vinha de uma edicao sem commit no checkout antigo do Office do servidor.
- **Reindex incremental compara o texto, nao so a data.** Quando a data de modificacao difere, o reindex compara os trechos que `index_note` gravaria com os que o indice ja tem; se forem iguais, so carimba a data nova e nao reembute. Medido no servidor gss em 04/11/2026: 41.685 de 81.478 notas com data de 28 a 29/10 (relink em massa) e BGE-m3 na CPU a 1,18 trechos por segundo, mais de dez horas de trabalho para texto que nao mudou. Trecho a mais ou a menos no indice, nota sem linhas e `force=True` seguem o caminho de sempre. Teste: `tests/test_reindex_por_conteudo.py`.
- **Teste que confere o que o git versiona** (`tests/test_fonte_versionada.py`): todo `.py` do pacote tem que estar no indice do git. Nasceu de `.git/info/exclude` com `skills/`, que escondia o pacote `cores/agent_harness/skills/` e quebrava o clone limpo e o servidor.

- **Consolidação dos 5 Núcleos Unificados do Servidor (`src/delegation_core/cores/`)**:
  - **Agent Harness Core (`cores/agent_harness/`)**:
    - Catálogo SQLite FTS5 de skills/regras de agentes com busca full-text e ranking ponderado (`SkillsRegistry`). O catálogo é construído na máquina (`skills/ingester.py`, em `~/.delegation_core/skills.db`) e não vem no repositório: o do fork reunia texto de repositórios de terceiros sem licença conferida.
    - Motor heurístico anti-slop de purificação de prompts e remoção de clichês sintéticos de IA (`PromptSanitizer`).
    - Analisador estático de código por AST (`ReverseEngTool`), adaptadores de navegador (`BrowserTool`) e workspace (`WorkspaceTool`).
  - **Multimodal Media Core (`cores/multimodal/`)**:
    - Ingestão multiformato integrada via motor nativo `MarkItDown` (PDF, DOCX, XLSX, PPTX, CSV, HTML, TXT).
    - Camada de OCR Tesseract (`OCREngine`).
    - Transcrição de áudio via Whisper (`SpeechToTextEngine`) e síntese neural de voz TTS via Audiblez/Kokoro/Piper (`TextToSpeechEngine`).
    - Geração declarativa de diagramas Mermaid SVG (`DiagramGenerator`).
  - **Orchestration Core (`cores/orchestration/`)**:
    - Motor assíncrono de execução de DAGs (`DAGEngine`) e suporte a workflows YAML com retries e resolução de dependências (`DAGRunner`).
    - Fila distribuída de tarefas com ordenação por prioridade para múltiplos agentes (`AgentTaskQueue` / Multica + Fleetbase).
    - Agente de validação e correção autônoma de Pull Requests (`AutonomousCIRunner` / Pullfrog).
    - Tracing e observabilidade de tokens LLM e latência (`LLMTelemetryTracker`) integrado com a persistência SQLite da `Telemetria`.
  - **Local Platform Core (`cores/platform/`)**:
    - Poda de contexto e redução de tokens com armazenamento reversível CCR via `ccr.Guarda` (`TokenPruningEngine`).
    - Controle atômico de concorrência com verificação de PID/TTL em disco e controle de orçamento de iterações (`AgentExecutionGuard` / Paperclip + Hermes).
    - Grafo de código em memória com suporte a consultas Cypher (`CodeGraphEngine`).
    - Telemetria de hardware do host Corsair em tempo real (espaço Btrfs NVMe, carga de CPU) via `HardwareSupervisor`.
    - Síntese de áudio para feedback de agentes (`VoiceboxEngine`) e faxina de artefatos mortos (`CodeSweeperAndNet`).
  - **Homelab Gateway Core (`cores/self_hosted/`)**:
    - Catálogo e gateway centralizado para 29 microserviços homelab mapeados em 14 domínios funcionais (`HomelabServiceGateway`).
    - Despacho de requisições autenticado via token local e normalização case-insensitive de rotas.
  - **Fachada Unificada e Ferramentas FastMCP**:
    - Ponto de entrada centralizado `UnifiedCoresBridge` em `src/delegation_core/cores/unified_facade.py` coordenando os 5 núcleos.
    - 8 ferramentas registradas no FastMCP em `server.py`: `cores_unified_status`, `cores_skills_search`, `cores_sanitize_prompt`, `cores_multimodal_ingest`, `cores_platform_session`, `cores_prune_context`, `cores_selfhosted_catalog`, `cores_selfhosted_route`.

### Changed / Refactored

- **Deduplicação e Fusão de Módulos com a Mesma Função**:
  - `cores/multimodal/documents/markdown_converter.py` fundido com `delegation_core.markitdown` (eliminação de stub e conversão com parsers nativos).
  - `cores/orchestration/telemetry/tracker.py` fundido com `delegation_core.telemetria` (gravação de spans no banco SQLite WAL central).
  - `cores/orchestration/dag/engine.py` fundido com `delegation_core.dag_runner` (persistência em `dag_runs` e `dag_step_runs` em SQLite).
  - `cores/platform/pruner/token_reducer.py` fundido com `delegation_core.compressao.ccr` (reversibilidade do texto podado via chave CCR hash).
  - `cores/platform/guard/agent_guard.py` fundido com `delegation_core.adaptador_paperclip` (travas de concorrência atômicas em `.delegation_core/locks/`).
  - `cores/agent_harness/tools/reverse_eng.py` fundido com `scripts/classify_repository.py` (extração estruturada de métodos assíncronos, docstrings e classes via AST).
- **Auditoria Completa e Recursiva**:
  - Relatório estruturado gerado em `docs/AUDITORIA_COMPLETA_RECURSIVA_DELEGATION_CORE_TEST.md`.
  - Varredura de 1.342 arquivos (784 módulos Python, 124.267 linhas de código útil, 3.511 testes unitários coletados).
  - 100% dos módulos Python compilando sem erros sintáticos no Python 3.14.8.
  - Validação de 43 testes unitários específicos cobrindo todos os módulos fundidos sem quebra de retrocompatibilidade.

- **ai-memory merged in, as a selective port ([ai-memory](https://github.com/akitaonrails/ai-memory), MIT,
  revision `584ab792`; `docs/ai-memory.md`)**: five mechanisms the delegation-core lacked, all **off by
  default** (`envelhecimento_enabled`, `passagem_enabled`, `resumo_niveis_enabled`, `autoridade_enabled`).
  A literal merge is impossible (about 470k lines of Rust against a Python MCP daemon), so each mechanism
  was read in the original, rewritten in Python and checked against the original compiled from the same
  revision.
  - **Forgetting** (`vault_forget_sweep`, `vault_note_feedback`): a note that is not read goes cold
    (`salience * exp(-lambda * age)` plus a reinforcement per read that fades); a cold note becomes a
    summary plus the durable facts mined from it (paths, URLs, error codes, identifiers; no model), and
    `expires_at:` expires a note anywhere in the vault. Never deletes: the full text goes to note history
    first and `vault_note_restore` brings it back (a restore counts as a read). Only `Sessions` goes cold by
    default; pinned notes never do. Dry run unless `apply=true`.
  - **Handoff** (`handoff_create`, `handoff_pickup`, `handoff_list`, `handoff_cancel`, and the session
    hooks): a typed "where we stopped" snapshot, accepted by exactly one next session (atomic
    compare-and-set; of two racing sessions one gets it), manual ones project-wide and beating the automatic
    one the session-end hook extracts from the transcript (no model). Injected text is fenced as untrusted
    data and metadata-only until accepted.
  - **Tiered session-start brief** (`resumo_niveis_enabled`): each recent note shows an L0/L1 excerpt (or its
    body when it fits) instead of just its path, pinned notes deepened first, coverage before depth.
  - **Authority in search** (`autoridade_enabled`, `autoridade_forca`): decisions, procedures and `canonical`
    notes rise, sessions and `superseded`/`historical` notes sink, bounded to 0.55 to 1.50. Acts on the RRF
    rank as in the original, not on cosine similarity; "what did we do last session" questions are routed so
    sessions are not buried.
  - **Verification**: `scripts/oraculo_ai_memory` holds the original functions verbatim, compiled;
    `scripts/paridade_ai_memory.py` runs 33,000 random cases through both and requires identical results
    (floats bit for bit), and injects 25 known defects into the port, all caught. Four Rust/Python dialect
    differences that changed the output (what a space, a line, a letter and a length are) are handled in
    `texto_bytes.py`. Not taken: the SQLite/FTS5 stack, cold-cluster DBSCAN dedup, observation and ledger
    pruning, workstreams, the auto-improve loop (`docs/ai-memory.md`, section 3).
- **Read lifecycle in the API proxy (Headroom's `read_lifecycle`)**: a `Read` result whose file was
  edited or written afterwards (stale: the content in context is no longer what is on disk) becomes
  a short marker with the key of the original, which `recall_output` returns; with
  `proxy_read_superseded` a `Read` re-read in full later does too. Fresh reads and anything under
  512 bytes are never touched. Unlike cross-turn dedup this REPLACES bytes of earlier turns (once, at
  the turn the edit appears), so it is off by default: `proxy_read_lifecycle`. Anthropic
  `tool_result` with text content and OpenAI Chat `role: tool`. The Headroom module is copied
  verbatim; the CCR store is the delegation-core one. Parity: 400 random conversations (with and
  without superseded) identical to Headroom's `ReadLifecycleManager`; 3 deliberately injected defects
  in the glue caught. Completes item 6.3.2.
- **Cross-turn de-duplication in the API proxy (Headroom's `cross_turn_dedup`)**: a span of a tool
  output that already appeared verbatim in an earlier tool output of the same request becomes a short
  in-context pointer (`[↑3L same as msg 2: 'def foo...']`), also when an edit shifted the line numbers
  by a constant. Cache-safe (a block is only compared with earlier ones, so appending a turn never
  changes an earlier turn's bytes) and lossless (the first occurrence is never rewritten). Off by
  default: `proxy_cross_turn_dedup` in `config.json`. Covers Anthropic `tool_result` and OpenAI Chat
  `role: tool`; web fetch/search, `view` and `recall_output` results and anything with `cache_control`
  are only references, never rewritten. The Headroom module is copied verbatim; the message pass is
  adapted. Parity: 250 random conversations identical to Headroom's own `ContentRouter` (built from
  source), 3 deliberately injected defects caught. The read lifecycle, the other half of item
  6.3.2, is the entry above.
- **Priority in the compressor pool (`compressao/pool.py`)**: when every worker is busy, waiting
  calls are served by priority (`INTERATIVA` before `LOTE`, arrival order within each) instead of
  plain arrival order, so a burst of batch work no longer queues an agent behind it.
  `pool.comprimir(..., prioridade=pool.LOTE)`; the default is `INTERATIVA`, so the existing MCP
  tools behave as before. A cancelled waiter hands its slot on, and the slot is released before the
  thread fallback. No caller uses `LOTE` yet: the proxy and batch jobs come with items 6.1.2 and 6.1.3.
- **RTK `wc` and `ls` modules, ported to Python (`filtros_saida/modulos/system`)**: `wc` as
  `30L 96W 978B` (or a bare number, or a table without the common directory); `ls` as one line per
  entry, directories first, sizes humanized, permissions as octal under `-l`, noise directories
  (`node_modules`, `.git`, `target`...) hidden unless `-a`/`-A`, anything past 50 entries or hidden
  kept in the recall store behind a hint. Parity against a real RTK binary: 3,000 of 3,000
  commands on a tree with setuid and sticky entries, FIFOs, symlinks, UTF-8 names, old and new
  mtimes and 2 MiB files; 12 deliberately injected defects are all caught.
  `scripts/paridade_rtk_sistema.py`.
- **RTK `grep` and `rg` module, ported to Python (`filtros_saida/modulos/system/search.py`)**:
  matches grouped by file with RTK's caps (200 results, 25 per file, 80 columns), the rest
  kept in the recall store behind a hint; `-l`, `-L` and `--files` fold their common directory
  into a header; piped stdin is rewritten line by line as it arrives. Runs the exact engine the
  agent typed. Parity against a real RTK binary over a file tree built to break groupers: 4,000
  of 4,000 commands (stdout, stderr, exit code) with `/dev/null`, a pipe and a regular file as
  stdin; 13 deliberately injected defects are all caught. `scripts/paridade_rtk_busca.py`.
  Modules that serve more than one executable now receive the typed command (`comando=`).
- **RTK `git` and `gh pr` modules, ported to Python (`filtros_saida/modulos/git`)**:
  `git status`, `add`, `fetch`, `diff`, `log` and `show`, and `gh pr` list, view,
  checks, status, create, merge, diff, comment and edit. RTK's git module runs git
  several times per command, so these export `rodar(args, amb)` (RTK's `run_*`)
  next to `filtrar`, and `delegation-core shell` hands them the command. The other
  git subcommands and `gh issue|run|repo|api` stay as before. Also ported: RTK's
  argument tokenizer (POSIX dialect), `compact_diff` and the `run_filtered` line
  normalization. Parity against a real RTK binary: 5,850 of 5,850 git commands
  across 13 repository states (rebase, merge conflict, detached HEAD, large and
  Latin-1 blobs, remotes...), and 4,000 of 4,000 `gh pr` runs on a fake `gh`,
  which also exercises `compact_diff` on synthetic diffs; mutation-tested.
  `scripts/paridade_rtk_git.py`, `scripts/paridade_rtk_gh.py`.
- **SmartCrusher (Headroom's JSON compressor, ported from Rust)**: arrays of
  objects become a schema-plus-CSV table when that saves at least 15%
  (no row lost); otherwise the analyzer picks a sampling strategy (smart
  sample, top-N, cluster, time series) that keeps errors, outliers, change
  points and query matches, and the cut rows go to the CCR store behind a
  `<<ccr:hash N_rows_offloaded>>` marker that `recall_output` resolves. Large
  base64 and HTML strings become markers too. `compress_output` routes JSON to
  it (`kind=json`), and so does the API proxy. Parity with Headroom's Rust core
  built from source: 8,128 of 8,128 crushes identical across eight
  configurations, 1,196 of 1,196 document compactions; mutation-tested.
- **API proxy (Headroom's proxy, merged into the daemon)**: off by default
  (`proxy_enabled`, port 8789). Compresses large tool outputs in Anthropic
  Messages, OpenAI Chat Completions and OpenAI Responses requests with
  delegation-core's compressors, deterministically so the provider's prompt
  cache keeps hitting; responses, streaming included, pass through
  byte-for-byte. Cut originals go to the CCR store and come back through the
  `recall_output` MCP tool (no injected retrieval tool). Savings land in the
  usage ledger; `proxy_stats`; `delegation-core proxy env|status|run`. Never
  logs request bodies or auth headers.
- **Kompress (Headroom's ModernBERT text compressor)**: copied verbatim with
  small glue modules (CCR store mapped to delegation-core's, telemetry a
  no-op). `compress_output` uses it for prose after lossless compaction, on
  CPU by default, only when the model is already cached; `delegation-core
  kompress setup|status`. Measured: a 3,295-token architecture doc to 1,954.
- **Agent hooks in Python (ported from RTK's hooks)**: one script per host
  (Claude Code, Codex, Cursor, VS Code, Copilot CLI and IDE, Gemini,
  Antigravity, Vibe, Trae, Droid) plus a Hermes plugin, all answering in
  the host's own format; TypeScript shims for OpenCode and Pi call the same
  Python decision through `delegation-core rewrite`. Unlike RTK, a hook never
  grants permission. `delegation-core hook <host>`. RTK's 69 Rust command
  modules are annotated (`rtk_modulos.json`) and routed to delegation-core's
  compressors in `filter_output` and `delegation-core shell`.
- **Headroom compressors (headroomlabs-ai/headroom, Apache 2.0)**: log, diff and
  search compressors plus the adaptive sizer and keyword signals, ported from
  Headroom's Rust core; its content detector and reversible lossless
  compaction copied verbatim from its Python. One tool, `compress_output`,
  detects the type and routes; cut originals go to a CCR store that
  `recall_output` reads. Parity against the Rust core built from the same
  source: diff and search identical on every input tested (218 diffs, 160
  rg/grep outputs), log 1006/1029 (the rest differ only in cut size, miniz
  vs zlib).
- **RTK output filters (rtk-ai/rtk, Apache 2.0)**: the 62 TOML filters copied
  verbatim and RTK's filter engine, lossiness, recall store and "never worse"
  guard ported from Rust (`filtros_saida`). All 151 RTK inline tests pass;
  against a real RTK binary, 408 of 420 outputs are identical, recall hashes
  included (the other 12 are `dotnet build` and `uv sync`, which RTK routes to
  dedicated Rust modules). Tools `filter_output`, `recall_output`; CLI
  `delegation-core shell`, `recall`, `filters list|verify|hook`.
- **From REA (morluto/rea, MIT)**: MCP tool annotations derived from the
  scope classification; `doctor` reports each MCP client registration as
  aligned, stale, missing, invalid or not installed; open-question registry
  (`question_*`) where answering needs vault evidence and every update
  carries the expected revision; progress notifications on the five long
  synchronous tools; `tools/list` hides tools disabled in config or missing
  the `[graph]` extra, listed with reason and fix in `capabilities()`;
  exact-input cache for local `compress`; three argument prompts with
  `completion/complete`; generated, test-guarded catalog of user-visible
  errors (`docs/erros-visiveis.csv`, `delegation-core errors-catalog`).
- **REA itself as a window**: `window_open("rea")` mounts `rea-agents@3.2.1`
  through npx; `rea_import_evidence` turns a REA evidence bundle into a vault
  note and its open unknowns into open questions. Tested against a bundle
  produced by REA 3.2.1 over MCP.
- **Paperclip memory provider**: `memory_capture`, `memory_upsert`,
  `memory_query`, `memory_list`, `memory_get` and `memory_forget` follow the
  `MemoryAdapter` contract of Paperclip's memory plan (company scope required,
  agent and project visibility, cursor paging, `usage`), stored as vault notes
  under `Reference/paperclip/<company>/`. `integracoes/paperclip-plugin/` is a
  plugin skeleton for Paperclip's alpha SDK; its MCP client was run against a
  test-drive daemon, the plugin itself was not run inside Paperclip.
- **Install operations (from Paperclip's CLI)**: `update --channel
  branch|stable` (stable = newest `v*` tag by version order) and
  `update --rollback` to the commit recorded before the last update, both in a
  detached HEAD, never rewriting history; `update_channel` in config.
  `test-drive` runs a throwaway daemon with its own HOME, vault (sample notes
  or a copy via `--from`), port and CPU embeddings, refusing any directory that
  resolves into the real install. `clients --cursor --opencode`.
- **Status cards and standup (from Paperclip)**: saved searches with a
  per-reader fingerprint of result paths and mtimes, so `status_cards`
  reports only what changed for the calling client; `standup` gathers notes,
  processes, watchdog, approvals, proposals and usage for the last N hours.
- **Process ownership and verification (from Paperclip issues)**: atomic
  `process_claim` across processes (file lock, covered by a 12-process race
  test that fails without it), `parent` and `blocked_by`, `evidence` on
  updates with `verification` set on done, and `process_watchdog` for stale
  work, forgotten claims, done-without-evidence, bad blockers and cycles.
- **Search evaluation and feedback (from Paperclip's search rubric)**:
  `delegation-core eval-search` (ported from master PR 23) now takes graded
  relevance 0 to 3 and reports nDCG@k and p50/p95 latency, with `--gate`
  targets MRR 0.95 and nDCG 0.90. `search_feedback` votes and
  `feedback_report`; `delegation-core feedback export` turns useful votes into
  evaluation questions.
- **Memory operations (from Paperclip's memory plan)**: `written_by`
  provenance on `write_note`; optimistic concurrency with `vault_note_hash` and
  `expected_hash`; `vault_forget_note` (moves to `.lixeira/`, unindexes, keeps
  history, restorable); `vault_correct_note` (exact single-occurrence passage,
  dated correction line); `vault_propose_edit`/`vault_proposals` plus
  `delegation-core proposals` so low-trust agents propose and a person applies.
- **Config revisions (from Paperclip)**: every config change keeps the previous
  file (last 30, mode 0600); `delegation-core config history|revert` and the
  read-only `config_history` tool, with secrets masked.
- **Install portability and backups (from Paperclip)**: `delegation-core export`
  packs config without secrets plus small state files, with sha256 per file;
  `import` is a dry run unless `--apply`, rewrites path prefixes with `--map`,
  and copies every file it replaces to `import_backup/` first. `backup` keeps a
  rotating set; `doctor` warns when the newest is older than 7 days, on invalid
  `tool_policies`, and on pending approvals.
- **Tool governance (from Paperclip)**: a `destructive` class on top of
  read/write, and per-client `tool_policies` (`allow`, `block`,
  `require_approval`, `rate_limit:N/S`) by tool or by class. Approval is
  human-only through `delegation-core approvals`, single-use, bound to the
  argument hash, and expires. New tools `tool_policy` and `approval_list`.
- **Declarative ingestion configuration**: Added `ingest_sources` and exclusion
  patterns to configure allow-listed external document sources, per-source
  settings, and safe exclusions before ingestion.
- **Ingestion configuration guide**: Documented when and how to configure
  recurring external sources after the initial setup.

### Fixed

- **`filter_output` no longer holds the daemon's event loop**: its work (ported RTK modules, TOML
  filters, the SQLite recall store) now runs in a thread, as `compress_output` already did.
  Measured with the M5 script on a ~700 KB `ps aux`: the longest loop stall fell from about 24 ms
  to about 5 ms (from 20 ms to 6 ms with 8 simultaneous calls). What remains is GIL contention,
  not blocking; with a 300 ms stall simulated in the work, the loop went from 310 ms stopped to
  under 100 ms. Test: `tests/test_filter_output_fora_do_laco.py`.
- `test_export_tira_segredo` looked for the client token `T2` in the export,
  which also matches the `created` timestamp between 20:00 and 23:59; the
  token is now distinctive.

- **Exclusive background jobs with different arguments were dropped**: two
  `ingest_folder_bg` calls for different folders returned the same job id and
  only the first folder was indexed; the second reply even named its own
  folder. Exclusive jobs now coalesce only on identical arguments; others wait
  in a `queued` state and run one at a time. Also present in production.
- **`python -m delegation_core` exit code**: it always exited 0, because
  `__main__.py` discarded `main()`'s return value. The installed
  `delegation-core` script was not affected. Found by the `shell` test.
- **Hybrid search after a note disappears**: a note deleted, moved or
  forgotten within the 30 s between lexical index syncs made `search_vault`
  fail with `FileNotFoundError`. The hit is now skipped and the path dropped
  from the lexical index; `vault_forget_note` drops it immediately. Found by
  the end-to-end test-drive run.
- **Ingestion registry race**: The registry read-modify-write is now held under
  a cross-process lock. Atomic writes already prevented torn files, but not
  lost updates: on 2026-08-31 two concurrent ingests each read the registry,
  each added its own entry, and the last writer erased the other, silently
  dropping two indexed sources. Covered by a test that spawns two real
  processes and fails without the lock. New self-contained `locking.py` module
  (POSIX `fcntl`, Windows `msvcrt`).
- **Windows automatic startup**: Recreated the Startup launcher through the
  virtual environment Python runtime instead of the blocked legacy executable.
- **Cross-platform service checks**: Made service definition tests select the
  platform-specific launcher behavior.
- **Vault index reporting**: Distinguished physical Markdown files, indexed
  documents, and ChromaDB chunks in startup metrics.
- **Configuration permission handling**: Saved configuration permissions using
  a filesystem path compatible with Windows.

### Changed

- **Repository hygiene**: Organized `.gitignore` rules into documented blocks.

---

## Nao lancado (producao, ate o PR 24)

### Fixed
- **Mac com MLX: toda geracao local falhava.** O engine mandava `"model": "local"` fixo, e o `mlx_lm.server` trata o nome como um repositorio a carregar: medido em 06/10/2026 com mlx-lm 0.32, toda chamada voltava "Cannot find an appropriate cached snapshot". Com o servidor fora do ar, o engine ainda tentava subir o llama-server com `--ctx-size` e `-fa`, que o `mlx_lm.server` recusa. Novo campo `motor_local` (`llamacpp` ou `mlx`): com `mlx`, o pedido leva `"default_model"` (o modelo que o servidor subiu com `--model`), e o engine sobe o proprio `mlx_lm.server` com `--model`, `--host`, `--port` e `--chat-template-args`, esperando ate 300 s. `llama_model` aceita o id do repositorio no Hugging Face. Testado de ponta a ponta contra o `mlx_lm.server` real, com o servidor ja no ar e com o engine subindo-o. O `mlx-lm` 0.32 ja traz as arquiteturas novas (`qwen3_5`, `gemma4`, `gpt_oss`, `llama4`, `mistral4`); `docs/INSTALL_MAC_MLX.md` atualizado.

## Nao lancado - A API do dashboard na 8788 passa a exigir o bearer token, e a sondagem do daemon deixa de depender de uma unica leitura

### Security
- **Toda requisicao a API do dashboard exige `Authorization: Bearer <server_token>`, o mesmo segredo da porta MCP.** Medido em 14/10/2026 contra o daemon real: `GET /api/status`, `/api/processes` e `/api/vault/tree` responderam 200 sem credencial, e as rotas POST (`/api/vault/note/save`, `/api/llama/start`, `/api/config/update`) so tinham como defesa o loopback e a lista de Origin. Isso nao protege de um processo local qualquer, e nao protege de nada quando `server_host` deixa de ser `127.0.0.1`, que e o caso do daemon num servidor. O preflight CORS continua isento (o navegador o envia sem credencial e ele nao concede nada), a comparacao e em tempo constante e sobre bytes (um cabecalho nao ASCII dava `TypeError` com `str`), e um `_token` vazio rejeita tudo em vez de admitir tudo. O 401 leva o cabecalho CORS para o webview conseguir ler o erro. `tests/test_dashboard_api_auth.py` cobre sem credencial, errada, malformada, esquema em minuscula, token vazio e o preflight, e com a checagem desligada 9 dos 12 testes falham. O app Tauri le o token do `config.json` e o entrega ao webview pelo comando `get_api_token`.

### Changed
- **O CLAUDE.md global passa a importar um guia curto (`AGENT_GUIDE_CURTO.md`, 2,4 KB) em vez do `AGENT_GUIDE.md` completo (47 KB).** Relato do Mac de um colega em 04/11/2026: o guia completo entrava em toda sessao com uns 10 mil tokens, e a pessoa trocou por uma versao de 3 KB a mao. Medido nesta maquina: 48 KB carregados por sessao; com o guia curto, 3 KB (simulado com uma copia do CLAUDE.md, sem tocar no arquivo real). O guia completo continua instalado, para consulta. `update` entrega o guia curto e respeita edicao do usuario como faz com os outros documentos; **o `update` nao reescreve o `CLAUDE.md` de ninguem**, quem ja importa o completo recebe o aviso do `doctor` abaixo. A tela final do wizard manda importar o curto. Teste em `tests/test_wizard_fluxo.py`; com a troca desfeita, falha.
- **A busca em modo local rotula o resumo.** Mesmo relato: o resumo do modelo local inventou uma data e so o verificador percebeu. `search_vault` agora devolve `summary_source: "local_model"` e `summary_warning` quando o texto veio do modelo local, e o `doctor` diz no check `engine_mode` que, em modo local, todo resumo vem dele. `tests/test_search_resumo_local_rotulado.py`; sem o campo, 2 de 3 falham. Nao medido: a taxa de resumos errados, o relato cita um caso.

### Added
- **`doctor` check `context_weight`: quanto o `~/.claude/CLAUDE.md` carrega em toda sessao, contando os `@imports`.** Avisa acima de 16 KB. Medido aqui: 48 KB (`AGENT_GUIDE.md` 47 KB). `tests/test_doctor_peso_do_contexto.py` (8 testes); com a leitura dos imports removida 3 falham, e um mutante que le `@` no meio da linha e pego.
- **`doctor` check `ingest_registry` agora avisa fonte parada e fonte que falha em massa.** Parada: ultima carga ha mais de 14 dias. Falha: erros de pelo menos 25% da ultima carga. Relato de 04/11/2026: `Documents/Work` parada desde 29/09, com 791 erros, sem aviso algum. Entradas reconstruidas do indice nao tem data e sao ditas como "sem data", sem alarme. `tests/test_doctor_fonte_parada.py` (7 testes); cada limiar mutado e pego.

### Fixed
- **Aliases gravados e lidos pelo YAML.** `ensure_aliases` so punha aspas quando o alias tinha `:#[]` e nao escapava aspas internas, e a leitura arrancava aspas que fazem parte do texto e devolvia um conjunto sem ordem. Medido em 04/11/2026: `@x`, `*x`, `!x`, `%x`, `'x`, `>x`, `|x` e `Decisao: servidor "x"` quebravam o frontmatter da nota inteira; origem de 62 das 352 notas ilegiveis do vault. Teste: `tests/test_alias_block_yaml.py`.
- **Reparo do frontmatter ilegivel** (`reparo_frontmatter.reparar_frontmatter`): quota item de lista de fluxo e valor simples com `: `, recupera linhas `- ...` soltas como `aliases:`, nunca toca o corpo e desiste com o motivo quando nao ha reparo seguro. `sanitize_note` usa como rede de seguranca.
- **Em `engine_mode: agent` o delegation-core subia o modelo local de 12B a cada nota escrita e o deixava carregado.** Medido em 04/11/2026: `write_note` e `vault_update_note` agendam a extracao de fatos (`fatos_vault.apos_escrita`), que chamava `perguntar_local` com `force_local=True` e subia o `llama-server`: 10 GB de VRAM ocupados, GPU em 0%, mais de 10 minutos depois da ultima chamada. A descarga por ociosidade (`local_idle_shutdown_sec`) so conhece o processo do `LocalTaskWorker`, e cada `perguntar_local` criava um motor descartavel que ficava dono de um processo que ninguem parava; os jobs noturnos de fatos, digestao e sonho faziam o mesmo. Decisao do usuario: em modo agent o servidor local fica desligado e, se a tarefa for grande, o job diz e pergunta. Agora `modelo_local_liberado(cfg)` e falso em modo agent, e a extracao na escrita, `fatos`, `digestao` e `sonho` adiam devolvendo `{"skipped": "agent_mode", "pending": N, "offer": ...}` com quanto falta e como autorizar. `local_em_modo_agent: true` e a autorizacao: o modelo sobe, o motor passa a ser um por porta (dono do processo) e um temporizador o desliga apos `local_idle_shutdown_sec` sem fila. Em local e hybrid nada muda. `tests/test_modo_agent_sem_modelo_local.py` (17 testes); onze mutantes de comportamento pegos, mais dois do temporizador e do motor compartilhado. Nao medido: o ganho de VRAM com a autorizacao ligada (o caminho foi testado com um motor falso, nao com o gemma).
- **A digestao resumia a mesma transcricao varias vezes e resumia os proprios resumos.** Medido em 04/11/2026 rodando o job: das 15 notas criadas, so 12 fontes distintas; uma transcricao foi resumida 3 vezes e 2 resumos eram resumos de resumo. Causa: o nome do resumo herda o titulo da transcricao ("Resumo da sessao - Session Transcript ..."), casa com o filtro de transcricao bruta e entao nao era reconhecido como resumo; a original seguia pendente e o resumo entrava na fila. Junto, a troca do travessao (`replace`) rodava no corpo inteiro e adulterava a chave `digere:` e o wikilink de um stem com travessao, e a transcricao voltava a ser resumida. Agora o resumo se reconhece pelo cabecalho (`digere:`), nunca pelo nome, e a troca vale so para o texto que o modelo escreveu. Tres testes novos; dois mutantes pegos. As 15 notas de hoje foram saneadas a mao (as duplicadas e os resumos de resumo, movidos para fora do vault).
- **`vault_rename_note` falhava para qualquer nota porque dez notas do vault nao sao UTF-8.** Achado em 04/11/2026: `'utf-8' codec can't decode byte 0x92`. A varredura de links so tolerava `OSError`, e um `UnicodeDecodeError` (rascunhos de certificados em Windows-1252, em `Reference/.../LD POST DRAFT`) abortava a renomeacao inteira. Agora essas notas ficam de fora da varredura, sem serem reescritas, e o resultado traz `skipped_unreadable` com os caminhos; um link que apontasse para a nota renomeada dentro de um desses arquivos nao e reapontado. `tests/test_rename_note.py`, mutante pego.
- **A digestao criava notas com travessao no titulo, nos aliases e as vezes no nome do arquivo.** Em 04/11/2026, 14 das 15 notas criadas tinham o travessao do titulo da transcricao (o titulo da daily de 05/08, com dois travessoes separando data e parte), 3 delas tambem no nome; so o corpo era limpo. Travessao e meia-risca no titulo viram hifen. Teste e mutante pego.
- **A digestao noturna ficava presa nas mesmas 5 notas-indice e nunca andava.** Medido em 04/11/2026 rodando o job de verdade, com o modelo local autorizado: `pendentes_antes: 357, feitos: 0, falhas: 5, restam: 352`, noite apos noite, desde pelo menos 28/10. As cinco da frente da fila eram notas-indice de reuniao dividida (1,3 a 1,7 KB, so links para `<nome>-parte-1` e `-parte-2`, onde esta a fala); o modelo respondia NOTHING em 0,4 s a cada uma, a falha nao era lembrada e as mesmas cinco consumiam a cota de `maximo` toda noite, deixando as outras 352 sem andar. Agora (1) a nota-indice nao entra na fila, porque suas partes ja estao nela; (2) nota em que o modelo nao acha o que resumir fica lembrada em `.digestao/vazias.json` (nome + tamanho + mtime, e volta a ser tentada se o arquivo mudar); (3) so resumo feito e erro real gastam a cota de `maximo`, com teto de 5 x `maximo` tentativas por execucao. O resultado leva `vazias`. `tests/test_digestao_fila.py` (7 testes); seis mutantes pegos. Medido na mesma execucao: o job de fatos extraiu as 94 notas pendentes (417 fatos, 0 falhas) em tres rodadas de 509, 384 e 130 s, com 12,15 GB de VRAM, e o modelo saiu sozinho 300 s depois do ultimo uso, sem zumbi (isso fecha o "nao medido" da entrada de modo agent).
- **A agenda guardava so a contagem das falhas da digestao.** `digestao-noturna` acusava `falhas: 5, feitos: 0` todas as noites e o motivo se perdia no `{k: len(v)}` da acao. Agora o resultado leva `motivos` com os tres primeiros. A causa das 5 falhas continua desconhecida: a proxima execucao com o modelo liberado a mostra.
- **O `doctor` dizia que o historico estava bem com o banco corrompido.** O agendador `historico-horario` falhou 166 vezes com `database disk image is malformed` e o check `note_history` so media o tamanho dos objetos. Agora ele roda `PRAGMA quick_check` em modo leitura e, se falhar, diz como reconstruir (`.recover`) e avisa para nao sincronizar `.historico/versoes.sqlite3*`: era um `rsync` bidirecional a cada 60 s que levava o banco vivo e o `-wal` de uma maquina para a outra. Tres testes.
- **Treze ferramentas de `cores/` estavam sem escopo, e seis testes ja falhavam.** `dag_run` (executa shell), `convert_to_markdown` e `cores_multimodal_ingest` (leem caminho arbitrario), `cores_osint_hunt` (rede), `cores_platform_session` e `cores_selfhosted_route` (chama Vaultwarden e outros, com `user_token` padrao `local-admin`) exigem `write`; as informativas ficam em `read`. Seis testes falhavam desde `5bd37af`: 26 imports e 2 achados reais do pyflakes em `cores/` (chave `name` duplicada no gateway, variavel sem uso), `subprocess.run` sem `sem_janela()` em `dag_runner`, catalogo de erros desatualizado, a copia vendorizada do Headroom (diferia por uma linha deliberada de `c9ba453`, agora declarada no teste) e o limite de linhas de `vault.py` (1811 contra 2020 do monolito original, limite subido a 1900).
- **`delegation-core update` instalava arquivos velhos do `build/` do checkout e podia quebrar o daemon.** Achado em 04/11/2026 ao atualizar esta maquina: depois do `update`, o `heartbeat` falhava com `module 'delegation_core.recuperacao' has no attribute 'reconstrucao_pendente'`. O pip constroi dentro do checkout e o setuptools reaproveita `build/lib`; um `build/` de 05/10 (ignorado pelo git) levava uma pasta `recuperacao/` que a fonte ja tinha trocado por `recuperacao.py`. O pip instalou as duas, a pasta venceu na importacao. Medido: com `build/` movido e o `update` repetido, a pasta sumiu do instalado e o `heartbeat` voltou. Agora `_pip_install` apaga so a saida do setuptools (`build/lib` e `build/bdist.*`) antes de instalar, e o fim do update (no codigo novo) confere o instalado: `verify_install` lista os `.py` que existem no pacote e a fonte nao tem, sem tratar como erro os arquivos que mudam em runtime (bancos). `tests/test_installer_update.py` (5 testes novos); cada um dos quatro mutantes testados e pego, depois de um teste fraco ser reforcado.
- **`ingest_folder` recusa as pastas de sessoes de agentes (`~/.claude/projects`, `~/.codex/sessions`) e as pula quando estao dentro de uma pasta maior.** Relato de 04/11/2026: 1.824 trechos de sessoes do Claude Code no indice e um arquivo de configuracao de sessao como primeiro resultado de busca. Essas transcricoes ja chegam a `Sessions/` pelo hook de fim de sessao. Uma pasta declarada em `ingest_sources` vence a regra, porque quem a escreveu quer o conteudo. O retorno lista `skipped_agent_sessions`. `tests/test_ingest_sessoes_de_agentes.py`; tres mutantes pegos. Nao tratei o que ja esta no indice: quem ja ingeriu essas pastas remove com `ingest_forget`.

- **A contagem de links quebrados tratava `[[` sem fechamento como link, e o `\|` de tabela deixava uma barra no alvo.** Medido em 19/10/2026 num vault de 39.878 notas: dos 103 links quebrados, 5 nao tinham ocorrencia fechada com `]]`, porque a expressao de `notes.py` so olhava o `[[`. Agora o alvo so conta se o link fecha com `]]` na mesma linha, e `[[a\|b]]` entrega `a`. Medido em 27/10/2026 no vault desta maquina (40.120 notas): a expressao nova descarta 86 extracoes que a antiga contava, e 1 alvo antigo terminava em barra. Nao recalculei o total de `broken_links`. Nao tratei a crase solta (os 4 casos de codigo em linha que a remocao de trechos nao tirou): o comportamento certo de uma crase sem par depende de decisao. `tests/test_wikilink_exige_o_fechamento.py`; com a expressao antiga, 3 de 5 falham.
- **`update --check` dizia "up to date" com o pacote instalado atras do codigo-fonte.** Achado em 27/10/2026 ao atualizar o daemon desta maquina: com o checkout na master e o pacote instalado sem as correcoes das PRs 59 e 60, o `--check` imprimiu "up to date". Causa, lida no codigo: ele compara o CHECKOUT com o upstream dele (`git rev-list`), e numa instalacao nao editavel o pip COPIA o pacote para o site-packages, entao a copia pode ficar atras do checkout sem que o git diga nada. Agora, fora da instalacao editavel, o `--check` compara arquivo a arquivo (sha256, fim de linha normalizado, sem `__pycache__`) o instalado com `src/delegation_core` da fonte; se diferem, o status vira `installed_differs` e o texto diz quantos arquivos e manda rodar `update`. Medido contra o pacote instalado desta maquina: a comparacao apontou so `cli.py` e `installer.py`, justamente os arquivos desta mudanca. Oito testes novos; sem a linha que troca o status, o teste do caso falha. Nao medido: Windows (o teste de fim de linha cobre o CRLF, mas nao rodou numa instalacao real).
- **A ingestao dizia "indexado, 0 erros" para o arquivo que o indice recusou.** Achado num ensaio da migracao para o indice SQLite em 26/10/2026: o daemon recusou os dois arquivos (`index_note: ... was NOT indexed (IndiceSqliteErro: ... dimension of 1024, got 768)`) e a CLI respondeu "2 files indexed, 0 skipped, 0 errors". `ingest.py` descartava o retorno de `index_note`. Agora a gravacao recusada entra em `errors` e o arquivo nao conta como indexado nem e carimbado. O carimbo errado nao chegava a esconder o arquivo da proxima ingestao (a conferencia do indice o reembute, medido em teste), entao isto nao explica por si so o PDF "sem mudanca" do retorno do Saad. `tests/test_ingest_conta_gravacao_que_falhou.py`; com a checagem removida 2 falham.

- **Um NUL no meio do texto de um documento corrompia o indice de busca textual (FTS5) do ChromaDB, e o `--rebuild-fts` so adiava o problema.** Retorno de um colega em 26/10/2026: o `doctor` deu "healthy" as 15:33, o indice voltou a corromper as 15:39 e as unicas linhas novas nesse intervalo vieram da reingestao de 5 PDFs (110 linhas); o reparo das 13:56 tinha funcionado. Reproduzido aqui sem concorrencia, com o chromadb 1.5.9: um documento de 12 caracteres com NUL no meio deixa o `integrity-check` em "database disk image is malformed" ja no `add`; com o NUL no fim nao acontece, no inicio acontece; o `rebuild` conserta mesmo com o documento ainda guardado, e um `upsert` do mesmo id sem o NUL tambem. Dos 396 PDFs desta maquina que o extrator leu, 1 devolveu texto com NUL. O indice SQLite proprio aceita o NUL sem dano (`verificar` ok, a busca acha o documento). `index_note` agora passa o texto por `texto_indexavel` (sem substitutos soltos, NUL vira espaco). O `doctor` conta os documentos guardados com NUL (so leitura): com o indice corrompido diz a causa, com o indice saudavel avisa. `tests/test_nul_no_texto_do_indice.py` (7 testes, um deles guarda o defeito do chromadb); com a limpeza removida 1 falha, com a troca do NUL removida 3, com a contagem do `doctor` removida 2. Nao medido: se os PDFs do Saad tem NUL (a consulta de leitura esta na nota de Fixes de 26/10).

- **O indice SQLite deixa de ir para dentro do vault quando o vault esta numa pasta sincronizada, e passa a respeitar `index_path`.** Achado no diagnostico de 26/10/2026 de uma maquina cujo vault esta no OneDrive e cujo indice do Chroma mora em `~/.delegation_core/indice`: `Config.sqlite_path` era sempre `vault/.indice_sqlite` e ignorava `index_path`, entao `index-migrate` poria o indice de volta onde ele ja se corrompeu duas vezes. Agora, com `index_path`, o SQLite fica ao lado dele (`indice_sqlite`); sem `index_path` e com o vault sincronizado, vai para `~/.delegation_core/indice_sqlite`; um indice SQLite que ja existe dentro do vault continua valendo onde esta. `index-migrate` recusa destino em pasta sincronizada sem `--force`. Quatro testes novos e um de migracao; os dois que guardam o comportamento reprovam quando a regra e removida.

- **Achados do diagnostico de 26/10/2026 (maquina macOS), os que sao codigo.** Cada um conferido antes de corrigir, com teste:
  - `index_note` limpa caracteres substitutos soltos (U+D800 a U+DFFF) antes de dividir e embutir. Reproduzido: o tokenizador levanta `TypeError: TextEncodeInput must be Union[...]` com `"a\\ud800b"`, e o PDF inteiro ficava fora da busca por um caractere.
  - `ingest_status` devolve `file_count` por fonte em vez da lista de arquivos (326 mil caracteres numa fonte de 1.269 arquivos, acima do limite do cliente); `detalhe=true` devolve a lista.
  - `AGENT_GUIDE.md` deixa de listar as pastas de um vault especifico e manda ler `heartbeat().vault.folder_counts`.
  - O hook de fim de sessao grava uma vez so a linha da guarda 3 quando o servidor local nao tem `/slots` (como o `mlx_lm.server`): eram 49 linhas iguais em 20 dias. A guarda segue valendo.
  - Cliente MCP desconectando (`ClosedResourceError` e parentes) sai como INFO e nao como ERROR; o traceback fica.
  - O aviso `clamping to 512` sai uma vez por modelo e valor, e diz qual `embed_max_seq_length` usar (eram 1.055 em 27 dias). O log do `pypdf` fica em ERROR e `fonttools` entra nas dependencias.
  - A linha final da reconstrucao do indice separa fontes reingeridas, puladas e ja feitas antes de retomar.
  - A ponte stdio se identifica como `delegation-core-stdio-bridge` com a versao, em vez de "mcp 0.1.0". O nome do cliente real (Claude Desktop) nao e repassado.
  - `heartbeat` responde `status: "starting"` na partida, sem esperar o indice abrir, que levava cerca de 25 s numa maquina de 108 mil linhas e passava dos cerca de 15 s que o Claude Code espera.
  - `update` troca `AGENT_GUIDE.md` e `CLAUDE_SYSTEM_PROMPT.md` quando a copia local e identica a uma versao que ja entregamos (hashes em `versoes_entregues_docs.json`, regerado por `scripts/regerar_versoes_dos_docs.py`); copia editada continua preservada com a nova ao lado em `.dist.md`.

- **`AGENT_GUIDE.md` ganha a secao "When something on this machine is wrong".** Diz a qualquer IA que se depare com um problema local como diagnosticar (`heartbeat`, `doctor`, `status`, `update --check`), as regras que valem para todo reparo (so o daemon segura o indice, nada de apagar indice, backup ou nota, indice fora de pasta sincronizada, nao editar o pacote instalado, duas tentativas e reportar), uma tabela de sintoma para acao e o que escrever numa nota `Fixes/` quando a causa e do codigo. Cada comando citado foi conferido contra a CLI.
- **`doctor --rebuild-fts` e `--clean-orphans` recusam com o daemon no ar**, como `index-migrate` e `recover-index` ja faziam: sao o segundo escritor no indice. A linha `fix` do check `fts_integrity` agora manda parar o daemon antes.

### Added
- **Multiple-path ingestion sources.** A declarative source can now use the
  legacy `path` form for one root or `paths` to group directories and files
  under one logical name, with recursion and exclusions per path. The
  configuration guide includes examples of both forms.
- **Configurable transcript policy.** `session_transcripts.mode` accepts
  `automatic`, `manual`, and `off`. In manual mode, `session capture-next
  --client claude|codex|any` authorizes only the next session for the selected
  target. The installer registers session-end hooks for Claude Code and Codex;
  Codex dispatches export to a local worker to respect its short hook timeout.
- **Codex session parity.** Codex now also receives the SessionStart vault
  briefing and protocol direction. The installer registers both local hooks and
  places the bundled delegation-core-office skill in `~/.agents/skills/`, preserving
  a same-named user-owned skill.

### Fixed
- **O modo `off` da captura de transcript ainda gravava o transcript cru quando a sessao era do Codex.** O hook de fim de sessao do Codex copiava o rollout, sem redacao, para `session_hook_payloads/` antes de consultar a politica, e deixava a copia la para sempre se o worker nao rodasse (reinicio, kill, falha ao iniciar). Medido: com `mode=off` e um worker que nao roda, a copia ficava no disco com o texto original. Agora a politica e consultada antes de copiar (`off`, ou `manual` sem pedido para o Codex, nao copia nada e o worker so recebe o que precisa para parar o modelo local), uma falha ao iniciar o worker apaga o que foi criado, e todo fim de sessao do Codex varre o que tem mais de um dia. `session-end-file` so aceita e so apaga arquivos dentro de `session_hook_payloads/`.
- **Os testes do instalador criavam o `~/.codex/hooks.json` real de quem os roda.** `conftest._sem_escrita_no_estado_real` isolava `CLAUDE_SETTINGS` mas nao `CODEX_HOOKS`, e como a constante e calculada no import, trocar `Path.home` nao a alcancava. Medido em 19/10/2026: rodar os testes do PR 47 criou o arquivo na home, com os dois hooks apontando para o venv do checkout, e o Codex da maquina passaria a dispara-los. O `conftest` agora reaponta `CODEX_HOOKS`, e `test_a_suite_nao_enxerga_o_hooks_json_real_do_codex` falha sem isso.
- **Quem instala o Codex depois do delegation-core encontra os hooks e a skill no lugar**, e isso agora tem teste (`test_os_hooks_do_codex_ja_estao_no_lugar_quando_o_codex_chega_depois` e o do `post_install` sem `~/.codex`) para que ninguem condicione o registro a presenca do Codex. O fim do wizard e `docs/INGEST_CONFIGURATION.md` dizem o que falta nesse caso: `delegation-core clients --codex` e `/hooks`.
- **O instalador copiava as 19 skills do repositorio para `~/.agents/skills/` do Codex, nao so a nova.** Agora so a `delegation-core` (`CODEX_SKILLS` em `installer.py`); as outras continuam em `~/.claude/skills`.
- **O `SKILL.md` da `delegation-core` mandava chamar `heartbeat` com objetivo e status**, mas `heartbeat` so aceita `force`. Corrigido, com `process_create` e `process_update` para o trabalho que dura varias sessoes.
- **A nota de transcript do Codex abria com o bloco `<environment_context>` como se fosse a primeira fala do usuario**, e dele saia o assunto da nota. O bloco que o proprio Codex grava deixa de entrar.
- **`trust_review_required` era sempre verdadeiro**, e o `post-install` mandava revisar o hook do Codex mesmo quando nada tinha sido escrito. `register_codex_session_hook` tambem deixa de aceitar o parametro `executable`, que nunca foi usado.
- **`index-migrate` reprovava uma busca correta quando trechos de nota igual empatavam no 10o lugar.** A verificacao comparava o CONJUNTO de ids do top 10 contra a busca exata; o mesmo texto em duas notas da o mesmo vetor, e qualquer desempate entre eles e valido, mas dois algoritmos corretos escolhem diferente. Uma instalacao reprovou duas vezes ("11 consultas diferem da busca exata", 39 de 50) com as 10.077 linhas identicas em texto, metadados e vetores, e ativou o indice a mao. Reproduzido com quase-duplicatas sinteticas (a verificacao antiga reprova 8 de 50 num indice correto) e medido num indice real (3,6% dos vetores repetidos; 11 de 1.049 consultas divergem, todas com a nota do 10o igual a do 11o). Agora a verificacao compara as NOTAS posicao a posicao (tolerancia 1e-5, float64 contra float32) e confere que a distancia que o indice declara e a do trecho que devolveu; o relatorio ganha `consultas_com_empate`, e uma reprovacao diz a maior diferenca de nota. Uma busca sabotada (sem o melhor resultado, ou com a distancia errada) continua reprovada.
- **O `doctor` chamava de "indice legado abandonado" o backup que o `update` e o `index-migrate` guardam, e o `--clean-orphans` o apagava sem aviso.** O aviso agora nomeia cada pasta e diz quais sao backup; `--clean-orphans` deixa os `.chroma*-backup-*` de fora (e o caminho de volta) e `--clean-orphans --include-backups` os remove de proposito.
- **A sondagem do daemon no dashboard lia 64 bytes numa unica chamada `read()`.** Uma leitura devolve o que ja chegou, nao o que foi pedido: um short read legitimo ("HTTP/1.") reprovava o `starts_with("HTTP/1.x 200")`, o daemon era dado como ausente e o app subia o proprio sidecar, uma segunda copia do BGE-m3 (2314 MiB de VRAM) para responder o que o daemon ja respondia. Agora le ate o fim da linha de status, com teto de 256 bytes. Os testes de `lib.rs` dividem a resposta em todos os tamanhos de leitura e usam um socket que responde em pedacos com pausas; com a leitura unica restaurada, 3 dos 5 falham. Quando nao ha token para apresentar ao daemon, o app cai no sidecar, que gera um, em vez de tratar um 401 como "respondeu".
- **No Windows, uma janela de console abria toda vez que o dashboard abria e outra ficava aberta para o daemon.** Tres causas, todas da mesma regra do Windows: um programa de console lancado por um processo SEM console ganha um console novo e visivel, mesmo com a saida capturada. (1) O dashboard (app Tauri, sem console) lancava `python.exe` com `Command::new` sem `CREATE_NO_WINDOW`; a janela ficava aberta enquanto o sidecar vivesse. (2) O daemon subia por `python.exe -m delegation_core run`, na tarefa agendada e no `.cmd` da pasta Inicializar, que rodava em primeiro plano; agora sobe por `pythonw.exe` (o mesmo interpretador do venv, sem console) e o `.cmd` so dispara o daemon e fecha. `delegation-core service install --visible` mantem a janela, para diagnosticar um daemon que nao subiu. (3) As 30 chamadas de `subprocess` que capturam saida (`schtasks`, `nvidia-smi`, `git`, `tesseract`, o `python -c` do doctor, `pip`...) piscavam uma janela cada quando o pai nao tinha console; todas passam a usar `procs.sem_janela()`, e `tests/test_sem_janela_de_console.py` reprova qualquer chamada nova que esqueca disso (as quatro excecoes sao ramos de Linux e macOS que escrevem no terminal).
- **Sem console o daemon nao subia.** Medido em 15/10/2026 simulando `pythonw.exe` (`sys.stdout` e `sys.stderr` valendo `None`): o uvicorn pergunta `sys.stdout.isatty()` ao montar o log e cai com `Unable to configure formatter 'default'`, o daemon sai com codigo 1 e o traceback some junto, porque o stderr nao existe. `stdio_nulo.garantir_stdio()` da destino a stdin e stdout (o nulo) e ao stderr (`daemon-stderr.log`, com teto de 5 MB e um `.1`), e e a primeira coisa que `main()` faz.
- **O launcher do `service start` no Windows abria um console novo e o deixava aberto.** Era `cmd /c start "" <launcher>`; agora o `cmd` roda oculto.
- **No Windows o stdout de um daemon sem console passava a ser o `NUL`, e `NUL.isatty()` e True** (medido no CI, Python 3.12): o uvicorn ligaria as cores e escreveria ANSI no nada. O sorvedouro agora e um objeto nosso, com `isatty()` False nas tres plataformas. Dois testes do PR do Windows dependiam do runner (um olhava o `sys.executable` real, e o runner do Windows tem `pythonw.exe` ao lado do `python.exe`; o outro supunha `isatty()` False no `NUL`) e deixaram o job do Windows vermelho; o primeiro agora monta o proprio venv falso.

## v0.16.1 (2026-10-12) - Busca exata sem copiar a matriz, textos do servidor sem ChromaDB, uma so partida do llama-server de embeddings e um teste que deixa de decidir pelo relogio

### Changed
- **A busca exata nao copia mais a matriz a cada consulta.** Medindo o indice SQLite em escala (41 mil a 400 mil trechos de 1024 dimensoes), a busca sem filtro saia mais lenta que a com filtro: `cache.matriz[idx] @ qn` indexa a matriz com um vetor de indices e isso copia as linhas escolhidas, 170 MB por busca com 41 mil trechos e 1,6 GB com 400 mil. Agora a pontuacao e calculada sobre a matriz inteira, sem copia, e so depois se escolhem as linhas permitidas. Resultado identico em 900 consultas; busca vetorial de 23,5 para 3,0 ms (41 mil trechos) e de 180 para 27 ms (400 mil), p50, com pico de memoria de 3,4 para 2,3 GB nos 400 mil. `tests/test_indice_sqlite_escala.py` falha se a consulta voltar a alocar uma fracao relevante da matriz.
- **`doctor` avisa quando o indice SQLite passa de 500 mil trechos**, com a memoria estimada da matriz e os numeros medidos (com 400 mil: abertura a frio de 4 s, 1,9 GB e 27 ms por busca). `docs/indice-sqlite.md` traz a tabela de escala completa e diz o que pesa: a busca lexical (BM25), com 206 ms no p50 aos 400 mil trechos.

### Fixed
- **Dois processos que pediam o BGE ao mesmo tempo subiam dois `llama-server`.** O daemon e o `reindex` do hook de sessao que acordam juntos viam a porta livre ao mesmo tempo, e a trava de `EmbedServer.ensure` era so de thread. Medido com um servidor falso que demora a ligar: dois pedidos, dois processos subidos (o segundo perde a porta, mas ja carregou o modelo). Agora a partida passa por uma trava de arquivo (`embed_llama.<porta>.start.lock`, em `~/.delegation_core`) e quem espera confere de novo e usa o servidor do primeiro: um pedido, um processo. `tests/test_embed_llama.py::test_dois_pedidos_ao_mesmo_tempo_sobem_um_servidor_so` falha sem a trava. O caminho `torch` segue com um modelo por processo (cerca de 2 GB cada); unificar esse exigiria rotear a CLI e os hooks pelo daemon e nao foi feito.
- **O teste dos escritores mortos com `kill -9` decidia pelo relogio e falhava num runner lento.** Rodava 8 s fixos e sorteava as mortes a cada volta; no Windows do CI de um PR so de documentacao cada volta levou segundos, deu menos de tres voltas e o teste falhou com "o teste nao matou ninguem", sem defeito no indice. Reproduzido emulando uma volta de 3,1 s. Agora o laco termina quando houve ao menos 6 mortes e mais de 40 lotes confirmados, com teto de 90 s; as afirmacoes finais nao mudaram.
- **O instalador deixa de exigir o `chromadb`.** A lista de pacotes que o wizard verifica ainda o tratava como obrigatorio, embora seja opcional desde a v0.16.0, e a instalacao falhava para quem nao usa o indice antigo. Correcao de Luiz Capelin (PR 39).
- **As descricoes das ferramentas MCP e o `--help` do CLI ainda falavam em ChromaDB depois da troca do indice.** `vault_stats` dizia "ChromaDB index size", `vault_reindex_bg` dizia "Rebuild the ChromaDB index", `write_note` explicava um detalhe de implementacao com o nome do Chroma, e o titulo do CLI e o `reindex` repetiam o nome. A descricao de uma ferramenta e o que um agente le para decidir o que ela faz, e o texto errado o faz raciocinar sobre o indice errado. Corrigido, com `tests/test_textos_do_indice.py`: nenhuma ferramenta MCP descreve o indice como ChromaDB, e o `--help` so o nomeia nos comandos cujo assunto e o indice antigo (migracao, comparacao, segmentos orfaos). O teste achou a `write_note`, que a busca por texto tinha deixado passar.
- **O painel passa a ler `indexed_notes`.** A API de status trazia a contagem de notas indexadas como `chroma_indexed_notes`, nome de quando o indice era o Chroma. O nome neutro entra, e o antigo continua na resposta para o painel ja instalado.

## v0.16.0 (2026-10-09) - Indice SQLite no lugar do ChromaDB, wizard revisado, fila local sem regravacao e o servico com stop, start e restart

### Changed
- **O indice vetorial deixa de ser o ChromaDB: agora e um arquivo SQLite com busca exata em numpy.** O ChromaDB 1.5.9, a ultima versao do PyPI, tem tres defeitos de corrupcao abertos no upstream (7510: `link_lists.bin` cresce sem limite; 7238: SIGSEGV ao carregar segmento danificado; 7678: compactacao travada depois de SIGKILL) e nenhuma correcao publicada. Ele guarda texto e metadados no SQLite e os vetores em arquivos HNSW a parte, dois repositorios sem atomicidade entre si. Medido em 07/10/2026 no cenario "longevo" (um processo segura o indice aberto e outro abre, escreve 1.200 linhas e sai, dez vezes): sete dos dez processos cairam com SIGSEGV e o indice terminou com 34.300 das 41.000 linhas esperadas. O mesmo cenario no indice novo: nenhuma queda e 53.301 de 53.301. O indice novo e `indice_sqlite.py`: uma fachada da API do ChromaDB sobre SQLite em WAL, com o texto, os metadados e o vetor na mesma transacao e a busca exata (10 a 20 ms com 41 mil chunks de 1024 dimensoes), que cada processo mantem atualizada pelo registro `mudancas`, sem reabrir cliente. O comportamento de borda foi medido no Chroma 1.5.9 e copiado (o `upsert` mescla metadados, `$ne` casa com chave ausente, `True` nao e igual a `1`), e `tests/test_indice_sqlite_diferencial.py` o compara com o proprio Chroma. Em 70 consultas reais, o indice novo nunca ficou pior que o Chroma e trouxe vizinhos mais proximos em 13 das 15 listas que diferiram: o HNSW e aproximado, o novo e exato.
- **`index_backend` escolhe o indice (`sqlite`, `chroma` ou vazio).** Vazio decide pelo que existe em disco: um indice do Chroma com dados nunca e trocado sozinho por um vazio, e uma instalacao nova usa sqlite. O indice novo mora em `.indice_sqlite/`, ao lado do `.chroma_bge/`, que nunca e tocado.
- **O embedder do BGE nao herda mais do chromadb.** `EmbedderSentenceTransformer`, em `embeddings.py`, gera vetores identicos aos do antigo (diferenca maxima 0,0 com o BGE-m3 real, conferida tambem contra vetores ja gravados no indice). `gpu.release_embeddings` esvazia o cache de classe dele.
- **`chromadb` virou extra opcional** (`pip install 'delegation-core[chroma]'`), so para ler um indice antigo e migrar. O caminho de busca e escrita do SQLite roda com o `chromadb` bloqueado (`tests/test_indice_sqlite_ciclo_de_vida.py`). Sem o extra e com um indice do Chroma no disco, o aviso diz o que instalar.
- **Um indice SQLite ilegivel vai para quarentena em vez de derrubar a abertura.** A pasta e renomeada (`.indice_sqlite-danificado-*`), nunca apagada, e o daemon reconstroi dos markdowns e das fontes ingeridas. Um banco ocupado por outro processo nao conta como dano. `recover-index` e `ingest-registry` passam a valer para o indice em uso.

### Added
- **Evals da busca, no CI.** `tests/test_evals_busca.py` mede o caminho de busca do indice SQLite (vetorial exata, lexical BM25 e hibrida RRF) sobre 40 notas e 40 perguntas, com linha de base em `tests/evals_busca/baseline.json`: o teste falha se qualquer metrica cair, e um teste de ordem de insercao evita empates que oscilariam entre sistemas. Nao mede o BGE-M3 (use `delegation-core eval-search`). Ver `docs/evals-de-busca.md`.
- **`delegation-core index-migrate` e `index-compare`.** `index-migrate` exporta o Chroma num processo filho (abrir um indice 1.5.x pode matar quem o abre), importa para uma pasta temporaria, verifica linha a linha (contagem, ids na mesma ordem, texto, metadados, vetores bit a bit, vizinhos contra a busca exata) e so entao troca a pasta; recusa rodar com o daemon no ar. Sem `--ativar` fixa `index_backend: chroma`, para o indice novo nao ser assumido. `index-compare` roda as mesmas consultas nos dois indices. Com os dados reais: 41.314 chunks em 28 s, identicos, 50 de 50 consultas iguais a busca exata. A exportacao neutra (JSONL e `.npy`) fica em `~/.delegation_core/migracao/`.
- **O indice SQLite acrescenta o que o ChromaDB nao tem:** `where_document` e `buscar_texto` (BM25) por FTS5 trigram, busca hibrida por fusao de ranques (RRF), backup online pela API de backup do SQLite, e `verificar()` (`PRAGMA integrity_check`, usado pelo `doctor`).
- **Testes:** diferenciais contra o ChromaDB, o `VaultManager` inteiro nos dois backends, escritores mortos com `kill -9` com um leitor de vida longa, o cenario longevo, o verificador contra quatro tipos de estrago, e o ciclo de vida (escolha do backend, indice danificado, `recover-index`). 13 de 14 mutacoes no modulo foram pegas; a outra e equivalente. Os testes cujo assunto e o Chroma fixam o backend com a fixture `backend_chroma`.

### Fixed
- **A ingestao pulava arquivos so pelo carimbo, mesmo com o indice vazio.** O carimbo do registro (mtime e tamanho) diz que o arquivo nao mudou, nao que o indice tem as linhas dele. Com o indice recriado, esvaziado ou trocado, `ingest` devolvia "0 files" sem reembutir nada. Agora o indice e consultado uma vez por fonte, e o arquivo carimbado cujas linhas nao estao la e reembutido; o resultado traz `reindexed_missing_from_index`. Se o indice nao puder ser consultado, vale o carimbo, como antes. `tests/test_ingest_confere_o_indice.py`.
- **`status` culpava o indice quando o daemon estava travado.** Um daemon vivo e travado ainda aceita a conexao (quem aceita e o sistema operacional); so a inicializacao da sessao estoura o tempo. Isso era tratado como "o daemon saiu": a CLI contava o indice sozinha e dizia "not initialized: run: delegation-core reindex", culpando um indice saudavel e recomendando horas de reindexacao. Novo erro `DaemonUnresponsive` (um `DaemonCallFailed`, entao a CLI nao tenta fazer o trabalho sozinha): tempo esgotado com a porta ainda aberta. Conexao recusada continua sendo `DaemonUnavailable`. A linha do `status` passou de "ChromaDB" para "Index". `tests/test_daemon_travado.py`, inclusive contra um daemon falso que aceita e nunca responde.
- **A carga do modelo de embeddings nao tinha prazo.** Num disco lento, com os pesos num OneDrive so na nuvem ou com a rede da Hugging Face pendurada, a carga nunca voltava, e tudo que precisava do indice esperava atras dela, o `heartbeat` inclusive. Agora ela roda numa thread com prazo (`embed_load_timeout_sec`, 600 s; 0 desliga): estourado, o motivo aparece no `init_error` do `heartbeat`, e a proxima chamada continua esperando a MESMA carga em vez de iniciar outra e dobrar a memoria. `tests/test_carga_do_embedder_com_prazo.py`.
- **`delegation-core service stop`, `start` e `restart` nao existiam, e o README, o guia do indice SQLite e quatro mensagens do proprio CLI mandavam rodar.** O argparse so aceitava `install`, `uninstall` e `status`: quem seguia a instrucao da migracao do indice recebia "invalid choice" no primeiro passo. `service.stop/start/restart` ja existiam (o `update` os usa); faltava ligar a CLI. Alem disso o `cmd_service` devolvia `1` numa falha e o `main()` descarta o retorno, entao `service` saia com 0 mesmo falhando; agora sai com 1. `tests/test_cli_service_acoes.py` tambem falha se um documento citar uma acao de `service` que nao exista.
- **A busca padrao escondia todo arquivo ingerido num vault dominado por artigos gerados.** O padrao adaptativo caia em `scope='notes'` quando os artigos gerados pelos grafos eram maioria, e o filtro de `notes` (`kind == "note"`) tirava, junto com os gerados, todo arquivo de `ingest_folder`. Num vault com 10.103 artigos gerados de 10.565 notas, "quem e o contato da Anthropic que o usuario conheceu no Dreamforce" voltava tres transcricoes sem relacao, com os documentos certos no indice. Novo escopo `notes+external` (tudo menos os artigos gerados, filtro `kind != "generated"`), que passa a ser o padrao nesse caso. Medido com 12 perguntas de resposta conhecida: `notes` 5 acertos, `all` 8 (perdia para artigos gerados), `notes+external` 9. Os escopos antigos nao mudam de significado. `tests/test_escopo_notas_e_externos.py` prende, contra o ChromaDB de verdade, que o `$ne` devolve as linhas sem `kind`.
- **O worker do modelo local regravava a fila inteira a cada 2 segundos, ocioso.** `claim_next` gravava o `local_tasks.json` inteiro com `fsync` mesmo quando nao havia nada para rodar nem tarefa agendada para promover. Com o arquivo de 2 MB medido em 06/10/2026, sao 43.200 regravacoes por dia num daemon parado. Agora so grava quando algo mudou.
- **Cada consulta a fila local relia o arquivo inteiro.** `local_task_status` e companhia parseavam o JSON todo a cada chamada: 5,9 ms com 545 tarefas. A fila guarda o ultimo conteudo em memoria e so rele quando o arquivo muda por fora (caminho, mtime e tamanho): 0,02 ms.
- **22 ferramentas MCP ainda rodavam no laco de eventos.** Eram `async` sem nenhum `await`, a mesma classe do travamento de 26/09 corrigido no PR 7; entre elas as `local_task_*`. Viraram `def` (threadpool), e as que gravam configuracao (`window_open/close`, `workspace_save/apply`, `graph_hook_install/uninstall`) levam a mesma trava de escrita das outras. `tests/test_ferramentas_fora_do_laco.py` falha se uma ferramenta async sem await voltar. Medido que o cliente continua identificado no threadpool com o fastmcp instalado (3.4.2); com fastmcp 4 ele se perde em toda ferramenta, async ou nao, e o pyproject segue travando `<4`.
- **Tarefa exclusiva com argumentos diferentes sumia.** Dois `ingest_folder_bg` seguidos, de pastas diferentes, voltavam com o mesmo `job_id`, e so a primeira pasta era indexada; a resposta do segundo ainda citava a propria pasta. Medido em 05/10/2026 com duas pastas de codigo. Agora uma tarefa exclusiva so se junta a outra com os mesmos argumentos; as demais esperam em `queued` e rodam uma por vez, mantendo a regra de nunca rodar duas ingestoes juntas. As respostas dos `_bg` dizem o estado real.
- **`update` rodava os passos finais com o codigo da versao anterior.** O processo do `update` importa os modulos antes do `git pull` e do `pip install`, entao tudo que ele chamava depois vinha da versao velha. No update para a v0.15.0 os hooks de sessao nao foram registrados e tiveram de ser registrados a mao. Agora os passos que vem depois do pip (docs, hooks, servico) rodam num interpretador novo, pelo comando interno `update-finish`. Se o filho falhar, os passos rodam no processo atual como antes, e o passo `finish_in_new_code` do relatorio diz qual dos dois aconteceu. A correcao vale a partir do update seguinte a esta versao: o update que instala esta correcao ainda roda o codigo anterior.

- **O wizard terminava sem daemon, sem clientes e com o formato MCP errado.** Medido em 06/10/2026 num HOME limpo: depois de um wizard completo existia so o `config.json`. O `post-install` entrega a instalacao nova ao wizard e para; o servico do daemon e a configuracao dos clientes so rodam quando ja ha config, e o wizard so registrava a unit do llama.cpp. A tela final mandava colar blocos `"args": ["run"]`, que fazem cada cliente subir o proprio daemon (briga pela porta, pelo indice e pela GPU). Novo passo 8: gera o token do servidor, registra o daemon e espera ele responder (reinicia um daemon ja no ar se o usuario confirmar), e liga os clientes encontrados (Claude Code com os hooks de sessao, Claude Desktop, Codex, Antigravity) no formato de cada um, com a falha de um nao impedindo os outros. A tela final resume o que foi feito e nao imprime mais o bloco stdio. Sem o token gerado aqui, os clientes saiam com `Bearer ` vazio e o daemon recusava tudo com 401. `tests/test_wizard_fluxo.py`, com mutacao.
- **Pastas padrao do wizard nao batiam com o `AGENT_GUIDE`.** O wizard criava `research` e nao criava `Procedures`, `Projects`, `Scratch` nem `Infrastructure`; as ferramentas mandam gravar nessas. Agora cria as nove pastas do guia, e `existing_dirs` ignora pastas que comecam com `.` ou `_`.
- **Indice dentro de pasta sincronizada.** Com o vault no OneDrive, Dropbox ou iCloud, o ChromaDB ia junto e corrompia. O wizard passa a mandar o indice para uma pasta local e avisa.
- **Teste de internet por `8.8.8.8:53`.** Falhava atras de proxy e em rede que bloqueia DNS publico, e abortava a instalacao. Agora testa Hugging Face e GitHub por HTTPS, respeitando `HTTPS_PROXY`, e deixa continuar se o usuario confirmar.
- **Mac Apple Silicon sem MLX no wizard.** O wizard oferece o `mlx_lm.server` (instala o `mlx-lm` no venv se faltar), grava `motor_local: mlx` e nao registra a unit do llama.cpp para ele. O BGE continua onde estava.
- **Tamanho do modelo de busca errado e sem escolha.** O texto dizia ~110 MB; o `bge-base-en-v1.5` baixa ~440 MB (medido na API do Hugging Face). Agora o passo mostra `bge-base` (~440 MB) e `bge-m3` (~2,3 GB), recomenda o `bge-m3` para vault em portugues, aceita Enter na recomendacao e grava o modelo antes do download.
- **Outros no wizard:** caminho de binario inexistente era aceito sem conferir; Ctrl+D/EOF dava traceback e agora cancela com mensagem; o passo do indice nao abre mais o ChromaDB com o daemon rodando (manda usar `delegation-core reindex`); no modo Agent a etapa de inicializacao perguntava e descartava a resposta; titulos dos passos ("of 7") atualizados.

### Added
- **BGE pelo llama.cpp (Mac Apple Silicon: MLX para o modelo, llama.cpp para o BGE). EXPERIMENTAL e opt-in: so foi validado em CPU no Linux, nunca com Metal; nada muda sem `delegation-core embed-llama setup`.** Novo backend de embeddings: `llama-server --embeddings --pooling cls` serve o GGUF do bge-base ou do bge-m3 numa porta propria (`embed_port`, 8182), ao lado do `mlx_lm.server`, sem torch/MPS (o caminho que derrubou o daemon por buffer na memoria unificada). Campos novos `embed_backend` (`auto`, `torch`, `llamacpp`), `embed_llama_binary`, `embed_gguf`, `embed_port`. Medido em 06/10/2026 contra o sentence-transformers com o bge-m3 em seis textos: GGUF f16 cosseno 0,99996 a 0,99999 (q8_0: 0,99862 a 0,99949), entao o padrao e o f16 e a colecao e a mesma dos dois backends: indice existente continua valido, sem reindexar, nos dois sentidos (testado com o ChromaDB real: a funcao se declara `sentence_transformer`, que e o que o ChromaDB grava e valida). `auto` so escolhe o llama.cpp quando binario e GGUF existem, para uma atualizacao nunca deixar um indice sem embedder. Novo `delegation-core embed-llama [setup|status]` (acha ou baixa o llama-server, baixa o GGUF, sobe o servidor, confere a dimensao e so entao grava `embed_backend: llamacpp`); o wizard faz o mesmo no Apple Silicon; o `doctor` avisa Mac ainda no torch e erra quando o llama.cpp foi pedido e nao esta pronto. O servidor sobe sozinho, e um segundo processo reaproveita o que ja esta no ar. `tests/test_embed_llama.py`, com llama-server falso, ChromaDB real e um teste opcional contra o llama-server e o GGUF reais (`DC_TEST_BGE_GGUF`).
- **`delegation-core eval-search ARQUIVO`**: mede a busca com perguntas de resposta conhecida, por escopo (acertos em k e MRR), sempre pelo daemon. As perguntas ficam fora do repositorio. E a base para uma avaliacao de recuperacao rodando no CI.

---

## v0.15.0 (2026-10-03) - CI nas tres plataformas, Windows correto, modelos por dispositivo e hooks no pacote

### Fixed
- **Caminho de nota com barra invertida no Windows** (PR 17). `str(p.relative_to(vault))` usa o separador do sistema: o vault gravava o carimbo como `Notes\a.md` e procurava `Notes/a.md`, reindexando a toa, e `create_note` devolvia caminho com barra invertida. Os 30 pontos que viram id, carimbo ou resposta de ferramenta usam `.as_posix()`. Linha antiga com barra invertida no id e varrida como orfa no reindex, para nao duplicar a busca; o primeiro reindex depois da atualizacao reembute o vault uma vez no Windows.
- **Trava do rebuild de grafo nunca ficava obsoleta no Windows** (PR 17). A vivacidade do PID vem do `psutil` nas tres plataformas; `os.kill(pid, 0)` no Windows encerra o processo em vez de consultar.
- **BGE na CPU derrubava o modelo local** (PR 19). O vault pedia a placa (`gpu.take("embeddings")`) a cada abertura ou reabertura do indice, mesmo com `embed_device: cpu`, e o pedido parava o llama-server. A reabertura acontece sempre que outro processo escreve no indice. Agora so pede a placa quem vai carregar o BGE na CUDA.

### Added
- **CI** (PR 17): a suite e a analise estatica rodam em todo push e PR para o `master`, em Linux, Windows e macOS.
- **`llama_device`** (`auto`, `gpu`, `cpu`), ao lado do `embed_device` (PR 19). `cpu` usa zero camadas na GPU e esconde a placa so do processo do modelo; `gpu` e `auto` nunca herdam um `CUDA_VISIBLE_DEVICES` vazio do daemon. O `heartbeat` mostra `dispositivos`, o `doctor` ganha o check `devices`, e a rota de config do dashboard aceita os dois campos.
- **`delegation-core-hook`**: os hooks de sessao rodam de dentro do pacote, um processo por evento (`session-start`, `session-end`). O fim de sessao le a entrada uma vez e faz o export e a parada do modelo em sequencia; um passo que falha nao impede o outro. O instalador registra os comandos no `~/.claude/settings.json` (troca os registros antigos, preserva os de terceiros, faz backup) e o uninstall os tira.

### Changed
- **Hooks nao sao mais copiados** para `~/.delegation_core/hooks/`; as copias antigas sao apagadas depois que o registro novo e gravado. O `doctor` troca `hook_drift` por `hooks`, que confere o registro.
- **Repositorio sem nomes da equipe** (PR 18): implantacoes viram "field deployment A, B, C, D" em comentarios, docstrings, testes e no DEPLOYMENT_LOG. Incorpora o conteudo do PR 5.

## v0.14.0 (2026-10-03) - Compress local de volta, Windows legivel, imagens no vault e um nucleo sem ciclos

### Fixed
- **`compress` pelo modelo local falhava em toda chamada desde 03/09** (PR 13). O prompt ainda referenciava `{_lang}`, variavel apagada quando a lingua foi para o system via `with_lang`; a chamada devolvia `Compression failed: name '_lang' is not defined`. Teste reproduz a falha e outro garante a lingua no system.
- **Windows com DLL bloqueada pelo Smart App Control** (PR 14). A causa real sobe encadeada em vez do "sentence_transformers is not installed" do chromadb; o `heartbeat` sai `degraded` com `embeddings.status = unavailable` e o erro, em vez de `healthy` com a busca fora; sem elevacao (atalho na pasta Inicializar), `stop` encerra o daemon e `start` executa o `.cmd` do venv.
- **Titulo das transcricoes brutas** vem da primeira fala real, e nao da marcacao `<local-command-caveat>` do Claude Code (40 de 75 tinham esse titulo).
- **`_bg_maintenance_wrapper` deixou de ser ferramenta MCP.** Era a funcao interna da manutencao em segundo plano; aparecia na lista servida e podia ser chamada fora do job. O servidor publica 55 ferramentas.
- **O servico gerado apontava `Documentation=` para um repositorio inexistente** (`Grimstone-Solutions/delegation-core`); aponta para `AnonJoey/Delegation-Core-Office`.
- **Inicializacao no Windows** (PR 3, 29/09): o atalho da pasta Inicializar foi recriado para chamar o Python do venv em vez do executavel bloqueado; os testes de definicao de servico escolhem o comportamento da plataforma; as metricas de inicio distinguem arquivos Markdown, documentos indexados e trechos do ChromaDB; a permissao do `config.json` e gravada por caminho compativel com o Windows.
- **`engine` encadeia a causa** no `RuntimeError` depois das tentativas (`raise ... from e`).

### Added
- **Ingestao declarativa** (PR 2, 29/09): `ingest_sources` e padroes de exclusao configuram as fontes externas recorrentes, com ajustes por fonte e exclusoes seguras antes de ingerir; guia em `docs/INGEST_CONFIGURATION.md`.
- **Imagem vira nota buscavel** (PR 15): data por EXIF, pelo nome da captura ou mtime; dimensoes, camera e GPS; OCR com tesseract. O extrator aceita png, jpg, webp, gif, bmp e tiff. `delegation-core ocr-setup` baixa `por` e `eng` para `~/.delegation_core/tessdata`. Icone pequeno nao passa pelo OCR e imagem sem texto nao e indexada pelo `ingest_folder`.
- **Analise estatica na suite** (`test_analise_estatica.py`): ruff com pyflakes e erro de sintaxe no nucleo e nos hooks. `ruff` entra no extra `[dev]`.
- **Testes de estrutura:** nenhum ciclo de import no nucleo, nenhuma funcao interna publicada como ferramenta, so o `engine` chama `/v1/chat/completions`, e a deriva de contagem de ferramentas agora tambem e conferida em `docs/`.

### Changed
- **Nenhum ciclo de import no nucleo.** Eram cinco, contando import dentro de funcao. `frontmatter_aliases` foi para o `notes` (o `linker` reexporta); `em_pasta_sincronizada` e `caminho_local_do_indice` foram para o `config` (o `recuperacao` reexporta); `ingest` importa `client_from_path` do `notes`; `doctor` acha o `cli.py` sem importa-lo; `ingested_link_stems` recebe o registro, lido pelo `vault`.
- **`vault.py` encolheu** para caber na guarda de tamanho: `_frontmatter_parses` foi para o `notes`.
- **Porta padrao do MCP e 8797** (PR 12), por conflito com a porta que o proxy do Headroom costuma usar. Um `server_port` explicito em config existente e preservado, e os exemplos de config de cliente usam o padrao novo.
- **Documentacao:** `docs/MAPA.md` reescrito sem numeros, `docs/INSTALL_MAC_MLX.md` entra no repositorio, e o `HANDOFF.md` volta a descrever a arquitetura do daemon HTTP.

### Incluido de 2026-09-29 (PRs 7 a 11): daemon travado no Mac, reabertura do indice, loop bloqueado e watchdog

#### Fixed
- **Reabertura do indice vazava o motor do chromadb.** `clear_system_cache()` so esquecia o System antigo, sem parar; medido no chromadb 1.5.9, cada reabertura deixava 27 threads rodando (234 de 285 no daemon do Mac em 26/09). A reabertura agora chama `Client.close()` (`index_lock.close_chroma_client`).
- **Reabertura sob consulta em andamento.** Toda chamada que usa `collection` segura uma trava compartilhada; a reabertura espera com a trava exclusiva. Pedida de dentro de uma consulta, ela e adiada para a chamada seguinte, em vez de travar em si mesma.
- **Ferramentas bloqueantes no event loop.** 17 ferramentas sem `await` viraram `def`, que o fastmcp roda no threadpool; `search_vault` e `heartbeat` levam o trabalho do indice para `asyncio.to_thread`. As que escrevem continuam serializadas entre si.
- **`status` e `embed-model` abriam o indice ao lado do daemon.** Abrir um PersistentClient, mesmo so para contar, muda o mtime do `chroma.sqlite3`, e o daemon le isso como escrita de outro processo e reabre. Com o daemon no ar eles perguntam a ele; um daemon que aceita conexao e nao responde e reportado em vez de contornado.

#### Added
- **Watchdog do event loop** (`loop_watchdog_sec`, padrao 300, 0 desliga). Um timer do faulthandler, que roda sem o GIL, e rearmado pelo loop; se o loop parar, grava a pilha de todas as threads em `~/.delegation_core/watchdog_tracebacks.log` e sai com codigo 1, que launchd e systemd reiniciam.

#### Not in this change
- O indice ja danificado no Mac (SIGSEGV em `chromadb_rust_bindings` desde 29/09 07:43) precisa de recuperacao propria; esta mudanca previne, nao repara.
- Troca do modelo padrao para bge-m3 e a lista de pastas do AGENT_GUIDE no Mac: ajustes de configuracao por maquina.

---

## v0.13.0 / v13 (2026-09-04) - Delegation-Core Office: Consolidacao de 49 Defeitos de Campo, Ponte Claude Desktop, Instaladores Python e Blindagem de AST

### Added & Rebranded
- **Project Rebranding to Delegation-Core Office**: Official renaming of the repository and project identity to Delegation-Core Office.
- **Native Claude Desktop stdio bridge (`src/delegation_core/stdio_bridge.py`)**:
  - Implemented an in-process FastMCP stdio proxy (`mcp-stdio`) that forwards JSON-RPC communication directly to the local HTTP daemon.
  - Solves the fundamental Claude Desktop limitation where remote `type: http` entries with `url` caused Claude Desktop to overwrite `claude_desktop_config.json` and delete the entire `mcpServers` block.
  - Eliminates external dependencies on Node.js and `mcp-remote`, avoiding multi-daemon port and VRAM collisions.
- **Unified Python-based installation and update engine (`src/delegation_core/installer.py`)**:
  - Migrated 810 lines of disparate shell (`install.sh`, `uninstall.sh`) and batch (`install.bat`, `uninstall.bat`) scripts into modular, fully testable Python.
  - Shell and Batch files shrunk to thin runtime-detection stubs.
  - New CLI subcommand `delegation-core update`: performs automated package upgrades, service restarts, client config repairs, and vault health checks in a single atomic command.
  - Added robust service control commands (`stop`, `start`, `restart`, `is_up`) across systemd (Linux), launchd (macOS), and Task Scheduler (Windows).
- **GPU Arbiter for VRAM Mutual Exclusion (`src/delegation_core/gpu.py`)**:
  - Implemented `GpuArbiter` with `threading.RLock()` to manage single-GPU contention between the 12B local LLM (`llama-server`) and `BAAI/bge-m3` embedding model.
  - Coordinated three-tier memory eviction (SentenceTransformer class cache, ChromaDB collection pointers, and PyTorch CUDA cache reclamation) to eliminate `cudaMalloc` out-of-memory errors on 16 GB GPUs.
- **Stamped Incremental Indexing (`stamp_indexed()` in `src/delegation_core/vault.py`)**:
  - Stamped timestamps on successfully indexed notes to eliminate redundant vector re-embeddings.
  - Reduced incremental reindex duration on 4,800+ note vaults from 11 minutes to under 2 seconds.
- **Modular Note Management (`src/delegation_core/notes.py`)**:
  - Extracted note authoring, frontmatter sanitization, and title alias management out of `vault.py` into a dedicated domain module.
- **Systemic Test Guarding (`tests/conftest.py`)**:
  - Added global isolation fixtures to guarantee that automated test runs never mutate or overwrite the user's real Obsidian vault or configuration.
  - Test suite expanded to 1,747 automated tests (100% green).

### Fixed & Hardened (49 Defeitos de Campo Corrigidos)

#### Grupo 1: CLI, Daemon e Concorrencia de GPU
- **1. `note write` e `note update` escreviam no indice por fora do daemon (`cli.py`)**:
  - *Defeito:* A CLI criava um VaultManager local para indexar a nota em vez de delegar ao daemon ativo, instanciando uma segunda copia de 2.3 GB do BGE-m3 na GPU.
  - *Correcao:* Chamadas de escrita e atualizacao foram roteadas para a API do daemon HTTP via loopback.
- **2. `wikilinks()` sugeria links para notas ja apagadas (`linker.py`)**:
  - *Defeito:* O resolvedor consultava apenas o indice em memoria sem checar se o arquivo correspondente ainda existia no disco.
  - *Correcao:* Adicionada validacao de existencia fisica antes de injetar wikilinks de retorno.
- **3. `typical_seconds` calculava mediana sobre distribuicao bimodal (`jobs.py`)**:
  - *Defeito:* O calculo de tempo tipico misturava jobs curtos (reindex incremental de 70ms) com jobs longos (reindex forcado de 3 minutos), gerando estimativas erradas de pacing.
  - *Correcao:* As metricas foram segregadas por tipo de carga e parametros de execucao.
- **4. `note write` destruia nota anterior do mesmo dia (`notes.py`)**:
  - *Defeito:* Criar uma segunda nota no mesmo dia com titulo semelhante sobrescrevia o arquivo anterior em vez de gerar um sufixo desambiguador.
  - *Correcao:* Implementada geracao de sufixo numerico atomico na colisao de nomes.
- **21. `relink` e `graph build` escreviam no indice por fora do daemon (`cli.py`)**:
  - *Defeito:* Comandos de manutencao pesada criavam instancias paralelas do BGE na VRAM.
  - *Correcao:* Delegado todo o processo de reindexacao e escrita para a fila do daemon.
- **22. Leituras da CLI (`search`) carregavam segundo modelo BGE na GPU (`cli.py`)**:
  - *Defeito:* Buscas pontuais disparavam o carregamento de embeddings localmente enquanto o daemon ja mantinha o modelo residente na memoria de video.
  - *Correcao:* Roteamento da busca CLI para o endpoint `/mcp` do daemon.
- **23. Falso positivo no diagnostico `doctor.py` (`doctor.py`)**:
  - *Defeito:* O check `local_fallback` reportava "the daemon is the only writer" sem inspecionar os processos reais no sistema operacional.
  - *Correcao:* Verificacao ativa de descritores de arquivo e locks abertos antes de atestar exclusividade.
- **25. `stdio_bridge` nao validava preenchimento de credenciais (`stdio_bridge.py`)**:
  - *Defeito:* A ponte verificava se o daemon estava escutando na porta, mas nao validava se o token Bearer estava configurado, enviando `Authorization: Bearer ` vazio e gerando erro 401 silencioso.
  - *Correcao:* Validacao previa da existencia e formato do token na subida da ponte.
- **28. Endpoints do Dashboard desprotegidos (`dashboard_api.py`)**:
  - *Defeito:* A porta 8788 servia acoes de escrita e leitura de tarefas sem verificacao de token ou isolamento rigoroso.
  - *Correcao:* Blindagem dos endpoints e amarracao estrita ao loopback.

#### Grupo 2: Setup, Instaladores e Servicos Multiplataforma
- **5. Caractere `%` no caminho quebrava o systemd (`wizard.py`)**:
  - *Defeito:* O systemd interpreta `%h` e `%n` como especificadores de formatacao. Um diretorio com `%` (ex: `100%hits`) impedia a inicializacao do servico no boot.
  - *Correcao:* Escapamento de `%` para `%%` na geracao da unit do systemd.
- **6. Caractere `&` no caminho quebrava o launchd no macOS (`wizard.py`)**:
  - *Defeito:* Arquivos `.plist` em XML geravam erro de sintaxe ("invalid token") com `&` nao escapado.
  - *Correcao:* Escapamento para `&amp;` em todas as tags de caminhos do plist.
- **7. Falso negativo em `_conflicts_with_config_dir` (`wizard.py`)**:
  - *Defeito:* Em caso de `OSError` de permissao, a funcao retornava `False` (sem conflito), permitindo sobreposicoes destrutivas de diretorios.
  - *Correcao:* Tratamento estrito de excecoes de I/O com bloqueio defensivo.
- **8. `vault_is_inside_config_dir` retornava `False` no escuro (`installer.py`)**:
  - *Defeito:* Falhas na resolucao de caminhos faziam o desinstalador achar que o vault nao estava na pasta de configuracao, abrindo risco de apagar notas de usuarios no uninstall.
  - *Correcao:* Resolucao segura e estrita com fallback conservador.
- **9. `is_up(wait_seconds=15)` checava desligamento com logica invertida (`service.py`)**:
  - *Defeito:* O metodo esperava o servico subir quando o objetivo do chamador era esperar o daemon descer apos um stop.
  - *Correcao:* Criacao do metodo explicito `wait_down(wait_seconds)`.
- **10. Contradicao em `venv_pending["detail"]` (`installer.py`)**:
  - *Defeito:* O relatorio de integridade marcava o ambiente como pronto enquanto a mensagem de detalhe afirmava pendencia de compilacao.
  - *Correcao:* Sincronizacao dos estados booleanos e textuais.
- **14. Falha de codificacao na escrita da unit no wizard (`wizard.py`)**:
  - *Defeito:* `wizard.py` gravava a unit sem `encoding="utf-8"`, levantando `UnicodeEncodeError` sob locales restritos (`LC_ALL=C`).
  - *Correcao:* Inclusao explicita de `encoding="utf-8"` na escrita de arquivos de servico.

#### Grupo 3: Integridade do Vault, YAML e Atomicidade de I/O
- **11. `_merge_alias` inseria aliases crus no frontmatter (`notes.py`)**:
  - *Defeito:* Aliases com virgula dividiam um alias em dois; aliases com colchetes ou dois-pontos corrompiam o bloco YAML.
  - *Correcao:* Sanitizacao de cada alias individualmente atraves de `yaml_quote_scalar`.
- **12. Notas com frontmatter corrompido reportavam `needs_repair: 0` (`vault.py`)**:
  - *Defeito:* Falhas no parser YAML eram suprimidas silenciosamente e a nota nao entrava na lista de reparo.
  - *Correcao:* Identificacao de erros de sintaxe YAML e sinalizacao explicita de necessidade de reparo.
- **13. Concorrencia no hook de rebuild do grafo (`graph_hook_rebuild.py`)**:
  - *Defeito:* Multiplos commits simultaneos disparavam rebuilds concorrentes que colidiam no mesmo lock.
  - *Correcao:* Implementacao de lock nao bloqueante com descarte de execucoes redundantes.
- **16. `config.json` gravado sem atomicidade (`config.py`)**:
  - *Defeito:* A configuracao era sobrescrita diretamente; se o processo caisse no meio, o arquivo ficava truncado/zerado.
  - *Correcao:* Gravacao atomica via arquivo temporario (`.tmp`) seguido de `fsync` e `os.replace`.
- **17. `.chroma_index.json` sem gravacao atomica (`vault.py`)**:
  - *Defeito:* Arquivo com milhares de carimbos mtime corria risco de corrupcao e ignorava falhas com `except Exception: pass`.
  - *Correcao:* Gravacao atomica com propagacao e tratamento correto de erros de I/O.
- **18. `_clear_previous_filing` nao validava contencao no vault (`graphbridge.py`)**:
  - *Defeito:* A funcao de remocao de notas antigas usava apenas `is_file()`, permitindo caminhos relativos malformados fora da raiz do vault.
  - *Correcao:* Validacao estrita com `resolve_in_vault()` antes de qualquer `unlink`.
- **19. Diretorio `sessions` em minusculo no hook (`session_export.py`)**:
  - *Defeito:* O hook procurava `sessions` em vez da pasta canonica `Sessions`, jogando resumos semanais na raiz do vault.
  - *Correcao:* Normalizacao do caminho para a pasta correta.
- **20. Arquivos na raiz invisiveis as metricas de saude (`vault.py`)**:
  - *Defeito:* Notas geradas na raiz do vault nao eram computadas no total de notas pelo `vault_health`.
  - *Correcao:* Inclusao de notas na raiz do vault na contagem e validacao de saude.
- **24. `session_start_brief` atribuia notas de ferramentas a humanos (`session.py`)**:
  - *Defeito:* Um passe de `relink` alterava o mtime de centenas de notas, e o brief inicial as listava como "trabalho feito por outros clientes em sessoes recentes".
  - *Correcao:* Filtragem de notas modificadas por processos automaticos do sistema.
- **29. Dessincronizacao entre cache de saude e calculo em tempo real (`vault.py`)**:
  - *Defeito:* `vault_health.json` retornava metricas desatualizadas em relacao ao `vault_health_detail()`.
  - *Correcao:* Invalidacao atomica e recalculo do cache sob demanda.
- **30. Vault desmontado respondia como vazio saudavel (`vault.py`)**:
  - *Defeito:* Se a pasta do vault estivesse inacessivel ou desmontada, o status reportava 0 notas e 0 erros sem alertar falha.
  - *Correcao:* Verificacao explicita de existencia e acessibilidade do diretorio raiz.
- **32. `yaml_quote_scalar` quebrava com caracteres de controle (`notes.py`)**:
  - *Defeito:* Bytes de controle invisiveis (0 a 31, como ``) nao eram escapados e quebravam o `yaml.safe_load`.
  - *Correcao:* Escapamento completo de caracteres de controle Unicode e ASCII.
- **33. `resolve_in_vault` levantava erro 500 com byte nulo (`notes.py`)**:
  - *Defeito:* Passar `%00` na URL causava `ValueError: embedded null byte` no sistema de arquivos em vez de retornar `None`.
  - *Correcao:* Sanitizacao de strings contra bytes nulos antes de chamar o `Path`.
- **37. `repair._ja_tratada` sobrescrevia notas ilegiveis (`organizer.py`)**:
  - *Defeito:* Quando a funcao nao conseguia ler a nota por erro de I/O, retornava `False` e o reparo tentava sobrescrever o arquivo cego.
  - *Correcao:* Retorno seguro de `True` (nao mexer) quando a leitura falhar.

#### Grupo 4: Ingestao, Extracao e Processos
- **15. Extracao de `.groovy` corrompia caracteres acentuados (`extract.py`)**:
  - *Defeito:* Arquivos eram lidos com `errors="replace"` sem encoding explicito, convertendo cedilhas e acentos em caracteres de substituicao `�`.
  - *Correcao:* Abertura com deteccao e fallback explicito de UTF-8.
- **26. Piso de substancia ausente para arquivos nao binarios (`extractor.py`)**:
  - *Defeito:* O limite minimo de texto cobria PDFs e DOCX, mas ignorava `.html`, `.json` e `.txt`. Um HTML sem texto gerava uma nota vazia com alucinacoes de pessoas/decisoes inventadas pelo modelo.
  - *Correcao:* Aplicacao do piso de substancia para todos os tipos MIME suportados.
- **27. Afirmacoes manuais desatualizadas em `capabilities()` (`capabilities.py`)**:
  - *Defeito:* O dicionario `known_unwired` continha ferramentas que ja haviam sido integradas ou removidas.
  - *Correcao:* Sincronizacao do registro de capacidades com a inspecao estatica do AST.
- **31. `ProcessTracker` quebrava com tipo raiz incorreto (`tracker.py`)**:
  - *Defeito:* Receber um JSON valido com formato `{}` em vez de `[]` levantava `AttributeError` no append.
  - *Correcao:* Validacao de `isinstance(data, list)` com recuperacao graciosa.
- **34. Divergencia sobre o escopo padrao de busca (`server.py`)**:
  - *Defeito:* Docstrings e relatorios afirmavam escopos fixos conflitantes enquanto a implementacao e adaptativa.
  - *Correcao:* Unificacao da documentacao e retorno explicito do escopo resolvido na resposta da busca.
- **35. Arquivos ignorados tratados incorretamente no inbox (`organizer.py`)**:
  - *Defeito:* Arquivos `LICENSE` iam para `skipped` e permaneciam no inbox, disparando loops de manutencao a cada nova sessao.
  - *Correcao:* Mapeamento correto de arquivos boilerplate para descarte seguro em `junk`.
- **36. `ingest._load_registry` sem validacao de tipo raiz (`ingest.py`)**:
  - *Defeito:* Se o arquivo de fontes indexadas contivesse uma lista em vez de dicionario, o carregador quebrava com `TypeError`.
  - *Correcao:* Validacao com `isinstance(data, dict)` antes de indexar caminhos.
- **40. `count_words` cacheava falhas transitorias como 0 palavras (`extractor.py`)**:
  - *Defeito:* Uma excecao transitoria de I/O gravava `0` palavras no cache `(size, mtime_ns)`, impedindo reindexacoes futuras do arquivo.
  - *Correcao:* Erros de leitura nao sao gravados no cache persistente.

#### Grupo 5: Grafos de Codigo e Resolucao de Imports (`graph/`)
- **38. Nao determinismo no desempate de nos (`_pick_winner`) (`dedup.py`)**:
  - *Defeito:* Quando IDs tinham o mesmo sufixo e comprimento, o desempate caia na posicao da lista no chunk, gerando grafos diferentes a cada execucao.
  - *Correcao:* Desempate deterministico pelo identificador completo do no.
- **39. Rotulos repetidos no fallback de nomes curtos (`build.py`)**:
  - *Defeito:* `_shortest_unique_suffix` devolvia basenames duplicados para arquivos de mesmo nome em pastas distintas.
  - *Correcao:* Extensao progressiva de diretorios pais ate a garantia de unicidade visual.
- **41. Agregacao de dependencias ausentes por texto fragil (`extract.py`)**:
  - *Defeito:* Casamento de string crua ("not installed" in erro) falhava em mensagens dinamicas de erro de import de parsers.
  - *Correcao:* Captura tipada de `ImportError` e `ModuleNotFoundError`.
- **42. `_strip_jsonc` corrompia strings contendo virgulas (`resolution.py`)**:
  - *Defeito:* A remocao de virgulas finais (trailing commas) via regex cru sobre o arquivo alterava valores literais em strings JSON.
  - *Correcao:* Parser ciente de strings literais antes da aplicacao do filtro de comentarios e virgulas.
- **43. Resolucao de curingas retornava asterisco cru (`resolution.py`)**:
  - *Defeito:* Em aliases como `@lib/*.css`, se a captura do curinga fosse vazia (`@lib/.css`), a string voltava com o asterisco intacto (`estilos/*.css`).
  - *Correcao:* Tratamento explicito de capturas de tamanho zero.
- **44. `_resolve_js_import_path` confundia diretorios com arquivos (`resolution.py`)**:
  - *Defeito:* Ao importar `./comp`, se `src/comp/` existisse como pasta, o resolvedor entregava a pasta como se fosse o modulo final em vez de procurar `src/comp/index.ts`.
  - *Correcao:* Verificacao explicita de `is_dir()` e busca em cascata de arquivos index.
- **45. Listas inline no `pnpm-workspace.yaml` eram ignoradas (`resolution.py`)**:
  - *Defeito:* O parser manual de YAML aceitava apenas listas em bloco com hifens; a sintaxe inline `packages: ['apps/*', 'libs/*']` retornava lista vazia.
  - *Correcao:* Suporte a listas inline entre colchetes e aspas.
- **46. Tipos invalidos em `tsconfig.json` descartavam arquivos inteiros (`resolution.py`)**:
  - *Defeito:* 9 variacoes de valores nulos ou tipos errados em `compilerOptions`, `paths` e `baseUrl` causavam `AttributeError`/`TypeError` e abortavam a extracao do arquivo todo.
  - *Correcao:* Validacao defensiva tipo a tipo com degradacao graciosa por alias individual.
- **47. Inclusoes `#include` em C permitiam fuga do repositorio (`resolution.py`)**:
  - *Defeito:* `#include "/etc/passwd"` descartava o diretorio base e resolvia o arquivo absoluto no sistema operacional.
  - *Correcao:* Bloqueio de caminhos absolutos e contencao no diretorio do projeto.
- **48. `require()` em Lua com ponto inicial sondava a raiz do disco (`resolution.py`)**:
  - *Defeito:* A substituicao de `.` por `/` transformava `require(".tmp.segredo")` em `/tmp/segredo.lua`, descartando o diretorio base.
  - *Correcao:* Tratamento de pontos iniciais e sanitizacao antes da conversao de separadores.
- **49. Travessia ascendente em imports relativos com escopo de raiz (`extract.py` e `resolution.py`)**:
  - *Defeito:* Imports relativos como `import "../../fora"` resolviam para nos fora do repositorio varrido porque os analisadores de AST usam assinaturas fixas sem receber a raiz do scan.
  - *Correcao:* Criacao do context manager `escopo_de_root(root)` e aplicacao de `_dentro_do_root` em `extract.py` e nos resolvedores de JS/TS/C/Lua, contendo alvos relativos na raiz do projeto.

---

## v0.13.0-rc1 (2026-08-23) - Client Scoping and Code Graph Consolidation

### Added
- **Client Metadata Scoping (`search_vault(client=...)`)**:
  - Promoted `client:` frontmatter field to indexed ChromaDB metadata.
  - Added client-filtered search composed via `$and` logic with scope filters, supporting path-based client derivation for ingested files.
- **Code Graph Ingestion Engine (Graphify Integration)**:
  - Vendored and adapted Graphify AST pipeline supporting Python, JavaScript, TypeScript, Rust, Go, and C/C++.
  - Added sourcemaps extraction (`extract_source_maps`), code blast-radius analysis (`graph_affected`), and automated git commit hooks (`graph_hook_install`).

---

## v0.12.3 (2026-08-23) - Service Stop Timeouts and ChromaDB Hardening

### Fixed
- **Service Manager Daemon Stop Timeout**:
  - Set `TimeoutStopSec=600` on generated systemd user units and `ExitTimeOut` on launchd plists.
  - Prevented OS service managers from sending SIGKILL mid-write to ChromaDB and SQLite during lengthy reindexes or relinking passes, resolving HNSW segment corruption.

---

## v0.12.2 (2026-08-23) - Note Linking Resolvers and Background Relinking

### Added
- **`relink_folder_bg` Background Relinking**:
  - Asynchronous background execution for heavy folder cross-linking, preventing client timeout drops on large folders.

### Fixed
- **Date-Stripped Wikilink Resolution**:
  - Allowed `[[Title]]` to resolve against `{date}-{title}.md` without forcing users or agents to type date prefixes in links.
- **Safe Filename Truncation Aliasing**:
  - Emitted untruncated title aliases in note frontmatter when filename truncation occurred.

---

## v0.12.1 (2026-08-23) - Field Defect Resolutions and Data Safety

### Fixed
- **Legacy Collection Adoption**:
  - Gated adoption of legacy vector collections on measured embedding dimensions, preventing dimensional mismatches between bge-base (768-dim) and bge-m3 (1024-dim).
- **Incremental mtime Re-Ingestion**:
  - Fixed incremental reindex to only force re-embeds for files whose index rows are actually missing.
- **Stale Vector Tail Cleanup**:
  - Fixed `upsert` so shortened notes remove excess chunks rather than leaving stale text fragments in the vector index.
- **Dataless File Detection**:
  - Prevented cloud-evicted or zero-block ext4/btrfs files from indexing corrupt empty content.
- **Scope Defaulting**:
  - Handled default search scope dynamically based on vault composition.

---

## v0.12.0 (2026-08-20) - Note Chunking and Execution Limits

### Added
- **Vault Note Chunking**:
  - Chunked long vault notes during embedding to match the token context limits of embedding models.
- **Orphan Sweep Hardening**:
  - Verified and hardened orphan note classification.

---

## v0.11.0 to v0.11.4 (2026-08-12 to 2026-08-14) - Single HTTP Daemon Architecture & Web Dashboard

### Added
- **Single HTTP Daemon Architecture (`127.0.0.1:8787/mcp`)**:
  - Major architectural pivot from multi-process stdio to a single long-lived FastMCP HTTP daemon.
  - Eliminated VRAM duplication of `bge-m3` across multiple connected MCP clients.
  - Added Bearer token authentication on loopback.
- **Integrated Web Dashboard API (`dashboard_api.py`)**:
  - Served dashboard endpoints (`/api/status`, `/api/vault/tree`, `/api/vault/graph`, `/api/processes`, `/api/llama`) directly from the daemon on port 8788.
- **Multi-Agent Local Queue (`local_task_submit`, `local_task_status`)**:
  - Shared asynchronous task queue allowing multiple AI agents to submit background jobs to the local LLM.

---

## v0.10.0 (2026-08-03) - Note Renaming, Graph Hubs, and Literal Search

### Added
- **Atomic Note Renaming (`vault_rename_note` / `POST /api/vault/note/rename`)**:
  - Staged, atomic renaming of notes with automated repointing of all inbound `[[wikilinks]]`.
- **Community Hub Labeling (`graph/cluster.py`)**:
  - Named graph communities using dominant locally-defined code symbols rather than generic identifiers.
- **Paced Task Status Reporting (`task_status`)**:
  - Added execution metrics and typical run durations based on persisted job history (`job_durations.json`).
- **Literal Note Search (`vault_find_notes`)**:
  - Exact stem, prefix, and substring title matching bypassing embedding cutoffs.
- **Backlinks Panel (`vault_note_links`)**:
  - Detailed inbound and outbound link graph reporting with broken link flags.

---

## v0.7.0 to v0.9.0 (2026-07-20 to 2026-07-28) - Engine Modes, Llama Controls, and Task Tracker

### Added
- **Tri-Mode Engine Architecture (`engine_mode`)**:
  - `local`: synthesis and summarization run offline on local llama.cpp.
  - `agent`: zero local LLM overhead; synthesis delegated to calling agent.
  - `hybrid`: interactive work handled by agent; maintenance and bulk synthesis handled locally.
- **Dashboard Task Tracker Panel**:
  - Added process tracking UI in dashboard and start/stop button for llama-server.
- **Opt-in Web Search**:
  - Privacy-preserving DuckDuckGo search integration via `ddgs`.
- **Graph Exporters (`graph_export`)**:
  - Export code knowledge graphs to GraphML (Gephi/Cytoscape), SVG, and Cypher (Neo4j).

---

## v0.5.0 to v0.6.4 (2026-06-29 to 2026-07-10) - Ingestion, Semantic Relinking, and Multiplatform Downloader

### Added
- **Recursive Folder Ingest (`ingest_folder` / `ingest_folder_bg`)**:
  - Extraction and vector indexing of PDF, DOCX, XLSX, PPTX, HTML, and MDX files.
- **Semantic Note Relinking (`relink_folder`)**:
  - Automated cross-linking of unlinked notes based on embedding similarity thresholds.
- **Multiplatform Llama.cpp Downloader (`src/delegation_core/downloader.py`)**:
  - Automated release asset discovery and extraction for Linux (`.tar.gz`), macOS (`.tar.gz`), and Windows (`.zip`), preserving dynamic library symlinks.
- **Bundled Agent Skills (`skills/`)**:
  - Integrated 17 universal Claude Code agent skills deployed into `~/.claude/skills/`.

### Fixed
- **YAML Frontmatter Colon Quoting**:
  - Sanitized and quoted frontmatter scalars containing colons and special characters.
- **Reasoning Tag Stripping**:
  - Added `_strip_think_tags()` to purge chain-of-thought `<think>` blocks from frontmatter.

---

## v0.1.0 to v0.4.0 (2026-06-10 to 2026-06-27) - Inception: Local Memory Bridge & Vault Vector Store

### Added
- **Initial MCP Stdio Memory Server**:
  - Inception of `delegation-core` as an offline memory bridge connecting AI agents to Obsidian vaults.
  - Semantic vector search using `BAAI/bge-m3` embeddings stored in ChromaDB.
- **Core MCP Tools**:
  - `search_vault`: semantic vector query against notes.
  - `read_note` / `write_note`: curated markdown reading and atomic creation with frontmatter.
  - `compress`: automatic summarization of lengthy session notes.
  - `vault_health_detail` & `vault_stats`: orphan detection, unindexed tracking, and broken wikilink accounting.
  - `run_maintenance`: automated healing of broken links and metadata.
