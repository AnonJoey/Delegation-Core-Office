# Lean profile: search, ingestion and notes only

A configuration for an install that wants the vault, semantic search, document ingestion, note writing and the
session export, and nothing that runs on its own or needs the local model. Everything here is a key in
`~/.delegation_core/config.json`: `delegation-core update` keeps that file as it is, so an update does not undo the
profile. Every key can be set back to bring a feature back.

`tests/test_perfil_enxuto.py` reads the JSON block below and fails if a key in it does not exist in the code, so
the block cannot drift from what the daemon reads.

## What stays and what goes

| Feature | In the lean profile | Key |
|---|---|---|
| Vault, search (`search_vault`, `vault_find_notes`, `read_note`) | on | (always on) |
| Document ingestion (`ingest_folder`, `ingest_configured`) | on | (always on) |
| Note writing (`write_note`, `vault_update_note`) and `export_session` | on | (always on) |
| Answers written by the local model (search summaries, `compress`) | off | `engine_mode: "agent"`, `synthesis_enabled: false` |
| `ask_vault` | off, not in the tool list | `tool_policies: {"*": {"ask_vault": "block"}}`. In `agent` mode it answers with an error instead of starting the local model (unless `local_em_modo_agent` is `true`); `search_vault` covers the same questions |
| Process registry (`process_create`, `process_update`...) | off, history still readable | `processos_enabled: false` |
| Stale processes in the session brief | not listed | `brief_processos_max_dias: 30` (the default since 28/12/2026) |
| Dream pass (`dream_*`, nightly `sonho-noturno`) | off | `sonho_enabled: false` |
| Transcript digestion (`digest_transcripts`, `digestao-*` tasks) | off | `digestao_enabled: false` |
| Fact extraction (`vault_facts`, `fatos-noturno`, extraction on every note write) | off | `fatos_enabled: false` |
| Search reranker | on (not in the block) | `busca_reordenar: false` turns it off. It is a separate search model, not the local LLM. `auto` uses CUDA with 1.5 GB free, and the CPU with a reduced load on Apple silicon |
| Daily bulletin note (`boletim-diario`) | off | left out of `agenda_tarefas` |
| Update target | the newest release tag only | `update_channel: "stable"` |

The scheduler itself stays on, because it also runs the hourly note history, the alert check and the nightly
reindex. `agenda_tarefas` replaces the whole default list, so it repeats the tasks that stay.

## The block

Merge these keys into your `config.json` (keep your own `vault_path`, tokens and the rest), then restart the daemon.

```json
{
  "engine_mode": "agent",
  "synthesis_enabled": false,
  "processos_enabled": false,
  "brief_processos_max_dias": 30,
  "sonho_enabled": false,
  "digestao_enabled": false,
  "fatos_enabled": false,
  "update_channel": "stable",
  "tool_policies": {"*": {"ask_vault": "block"}},
  "agenda_tarefas": [
    {"nome": "historico-horario", "cron": "17 * * * *", "acao": "historico"},
    {"nome": "alertas", "cron": "*/10 * * * *", "acao": "alertas"},
    {"nome": "reindex-noturno", "cron": "7 4 * * *", "acao": "reindex"},
    {"nome": "podar-historico", "cron": "43 3 * * 0", "acao": "podar_historico", "argumentos": {"manter_por_nota": 50}},
    {"nome": "baixar-notas-da-nuvem", "cron": "*/30 * * * *", "acao": "baixar_nuvem", "argumentos": {"maximo": 200}}
  ]
}
```

With `engine_mode: "agent"` and the features above off, the daemon itself only calls the local model when a tool
asks for it explicitly (`local_task_submit`, whose worker also resumes queued tasks when the daemon starts).
`ask_vault` and `compress` do not start it in this mode. The policy line above takes `ask_vault`, which would only
answer with an error, out of the tool list when the daemon starts. If you already have a `tool_policies` object, add the `ask_vault` rule to its
`"*"` entry instead of replacing the object. A local model server installed by another project
is not uninstalled or stopped by this profile.

## Checking it

- The `heartbeat` tool shows `engine_mode` and the `synthesis_enabled` value.
- `capabilities` lists every hidden tool with the key or the policy rule that hides it.
- `schedule_list` shows the five tasks above and nothing else.
- After each `delegation-core update`, the update lists any `*_enabled` key that arrived on by default and that
  your config does not set (see the changelog entry for `update-finish`). Write it as `false` to keep it off.
  It also lists any scheduled routine added to the default list when your config does not set `agenda_tarefas`;
  with the block above, which sets it, no new routine runs and none is listed.

## Pinning the version

With `update_channel: "stable"`, `delegation-core update` moves the checkout only to the newest `v*` tag, in a
detached HEAD, and records where it was. `delegation-core update --rollback` goes back to the recorded commit.
A new tag is the only thing that moves a stable install. `update --check` does not know about channels: on a stable
install, which sits on a detached HEAD, it reports that there is no upstream branch; compare the tag you are on
(`git describe --tags` in the source checkout) with the newest one on the remote (`git ls-remote --tags origin`).

## Undoing it

Remove the keys above from `config.json` (each falls back to its default) or set them back, and restart the daemon.
The process records, dream findings and facts written before are not deleted by any of these keys.
