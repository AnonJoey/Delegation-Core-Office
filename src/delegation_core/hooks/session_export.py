#!/usr/bin/env python3
"""
session_export.py: Claude Code SessionEnd hook.

Fires automatically when a Claude Code session closes.
Reads the session transcript JSONL, formats it as markdown,
and writes it to the vault's configured Sessions folder.

This is a raw-transcript backup. It is NOT a replacement for
export_session() (the MCP tool Claude calls to write a curated summary).
Both files are useful: this one is the full record, the MCP tool is the digest.

Only stdlib, so the hook never pays for the rest of the package's imports.
Runs as part of `delegation-core-hook session-end` (see entrada.py), which the
installer registers in ~/.claude/settings.json.
"""

import json
import platform
import re
import subprocess
import sys
import os
import uuid
from datetime import datetime
from pathlib import Path

CONFIG_PATH = Path.home() / ".delegation_core" / "config.json"
MANUAL_CAPTURE_FILE = Path.home() / ".delegation_core" / "capture_next_session"
MAX_TEXT_LENGTH = 8000  # truncate very long individual messages
# Codex can inject its own AGENTS.md instructions and environment block into a
# ``response_item`` that it labels as a user turn. Depending on the client
# version, the block is either the whole message or follows a prose wrapper
# such as "The following ...". Only line-start markers are considered so a
# person asking about either term in normal prose remains part of the record.
CODEX_AUTOMATIC_CONTEXT = re.compile(
    r"(?m)^(?:# AGENTS\.md instructions\b|<environment_context>)"
)


def _yaml_quote_scalar(value: str) -> str:
    """Double-quote a string for safe use as a YAML frontmatter scalar value.

    An unquoted scalar containing ": " (colon-space) is ambiguous/invalid YAML
    (Obsidian and any strict frontmatter parser will choke on it), so quote
    unconditionally so titles are safe regardless of content. Duplicated from
    delegation_core.notes.yaml_quote_scalar rather than imported: the hooks
    stay stdlib-only, so a session end never pays for the package's imports.
    """
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'

_VENV_DIR = Path.home() / ".delegation_core" / "venv"
VENV_BIN = (
    _VENV_DIR / "Scripts" / "delegation-core.exe"
    if platform.system() == "Windows"
    else _VENV_DIR / "bin" / "delegation-core"
)
REINDEX_LOG = Path.home() / ".delegation_core" / "reindex.log"

# subprocess exposes these constants only on Windows. Keeping their documented
# numeric values makes this stdlib-only hook importable and testable on every
# platform while preserving Windows process behavior.
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _detached_popen_kwargs() -> dict:
    """Platform-appropriate kwargs to fully detach a background process.

    POSIX: ``start_new_session`` (setsid). Windows: own process group and a
    hidden console.
    """
    if platform.system() == "Windows":
        # CREATE_NO_WINDOW sem DETACHED_PROCESS. Juntos, o Windows ignora o
        # CREATE_NO_WINDOW (documentacao do CreateProcess) e o filho fica SEM
        # console; como o filho e um lancador (o python.exe do venv ou o .exe do
        # console-script) que cria o interpretador de verdade, esse neto e um
        # programa de console sem console para herdar e ganha um novo, visivel.
        # Um console oculto e herdado pelo neto. O filho sobrevive ao pai do
        # mesmo jeito: no Windows isso nao depende de DETACHED_PROCESS.
        return {"creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _load_config() -> dict:
    try:
        dados = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return dados if isinstance(dados, dict) else {}


def transcript_mode(config: dict) -> str:
    """Read a safe mode from hand-edited JSON, preserving the old default."""
    section = config.get("session_transcripts", {}) if isinstance(config, dict) else {}
    if section is False or (isinstance(section, dict) and section.get("enabled") is False):
        return "off"
    # "off" direto na chave, ou "Off" com maiuscula: quem escreveu isso quis desligar a captura.
    mode = section.get("mode", "automatic") if isinstance(section, dict) else section
    if mode is False:
        return "off"
    mode = mode.strip().lower() if isinstance(mode, str) else mode
    return mode if isinstance(mode, str) and mode in {"automatic", "manual", "off"} else "automatic"


def _manual_capture_requested(client: str = "claude") -> bool:
    """Consume a single-use request for this client, or the explicit ``any`` one.

    The legacy unqualified marker is treated as ``any`` so an in-flight manual
    request survives an upgrade. Client-specific markers prevent a Codex session
    from consuming an authorization made for Claude Code (and vice versa).
    """
    for marker in _capture_markers(client):
        try:
            marker.unlink()
            return True
        except FileNotFoundError:
            continue
        except OSError:
            return False
    return False


def _capture_markers(client: str) -> list[Path]:
    client = client if client in {"claude", "codex"} else "any"
    markers = [MANUAL_CAPTURE_FILE.with_name(f"{MANUAL_CAPTURE_FILE.name}.{client}")]
    if client != "any":
        markers.append(MANUAL_CAPTURE_FILE.with_name(f"{MANUAL_CAPTURE_FILE.name}.any"))
    markers.append(MANUAL_CAPTURE_FILE)
    return markers


def capture_permitted(client: str = "claude") -> bool:
    """Would the current policy let this client's transcript be written?

    Looks without consuming the manual marker, so a caller that must decide
    before touching the transcript (the Codex dispatcher copies it) can ask
    first. ``main`` still enforces the policy itself.
    """
    mode = transcript_mode(_load_config())
    if mode == "off":
        return False
    if mode == "manual":
        return any(marker.exists() for marker in _capture_markers(client))
    return True


def _resolve_sessions_dir(vault: Path, config: dict) -> Path:
    """Pick the vault's session folder using its configured casing.

    Hardcoding ``vault / "sessions"`` created a second, lowercase folder beside
    the configured ``Sessions/`` on every vault set up with Capitalized names,
    and because indexing, health accounting and search all iterate
    ``vault_folders``, every transcript written there was invisible: not in
    ChromaDB, not searchable, not counted. Resolved case-insensitively against
    the configured list, mirroring delegation_core.config.resolve_folder, which
    this stdlib-only hook cannot import.
    """
    for folder in config.get("vault_folders") or []:
        if isinstance(folder, str) and folder.strip().lower() == "sessions":
            return vault / folder.strip()
    return vault / "Sessions"


def _trigger_reindex() -> bool:
    """Fire `delegation-core reindex` as a detached background process so the
    transcript just written becomes searchable without a manual reindex.

    Since v0.11 that command hands the work to the running HTTP daemon rather
    than opening its own ChromaDB, so this no longer starts a second writer
    against an index the daemon holds open, nor a second copy of BGE on the GPU
    (see daemon.py). It still does the work in-process when no daemon answers,
    which is what keeps this hook working on a machine without the service.

    Guarded: skips immediately if the `no_auto_reindex` sentry file exists.
    Best-effort: returns False if the venv binary isn't installed yet.
    """
    if not VENV_BIN.exists():
        return False
    if (Path.home() / ".delegation_core" / "no_auto_reindex").exists():
        return False
    try:
        with open(REINDEX_LOG, "a", encoding="utf-8") as log_fh:
            subprocess.Popen(
                [str(VENV_BIN), "reindex"],
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                **_detached_popen_kwargs(),
            )
        return True
    except Exception:
        return False


def _text_content(content: object) -> str:
    """Extract text from Claude- and Codex-style message content blocks."""
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        # Claude commonly uses ``text``. Codex response items use input_text
        # and output_text blocks, which expose the same text field.
        if block.get("type") in {"text", "input_text", "output_text"}:
            text = block.get("text", "")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts)


def _response_item_message(item: object) -> dict | None:
    """Find the user/assistant message nested in a Codex ``response_item``.

    Codex rollouts wrap response items in a payload (and some versions add an
    ``item`` wrapper). Restrict the walk to those structural wrappers so tool
    inputs and unrelated event metadata never become transcript messages.
    """
    current = item
    for _ in range(3):
        if not isinstance(current, dict):
            return None
        role = current.get("role")
        if role in {"user", "assistant"} and "content" in current:
            return current
        next_item = current.get("payload", current.get("item"))
        if next_item is None or next_item is current:
            return None
        current = next_item
    return None


def _parse_transcript(transcript_path: str) -> list[dict]:
    """Extract user and assistant text turns from the JSONL transcript."""
    messages = []
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    obj = json.loads(raw_line)
                except ValueError:
                    continue
                # Uma linha torta so perde a si mesma: a excecao que ela levantava encerrava a leitura, e o pedaco
                # lido ate ali substituia a nota completa (30/12/2026: 40 mensagens viraram 18).
                if not isinstance(obj, dict):
                    continue

                msg_type = obj.get("type")
                if msg_type in ("user", "assistant"):
                    message = obj.get("message", {})
                    if not isinstance(message, dict):
                        continue
                    role = message.get("role", msg_type)
                elif msg_type == "response_item":
                    message = _response_item_message(obj)
                    if message is None:
                        continue
                    role = message["role"]
                else:
                    continue
                content = message.get("content", "")
                ts = obj.get("timestamp", "")

                text = _text_content(content)

                if not text:
                    continue

                # Codex records its own AGENTS/environment preamble as a user
                # turn. It can be a standalone block or sit after a prose
                # wrapper, and would otherwise become the note topic. This is
                # specific to Codex response items, never ordinary Claude/user
                # transcript records.
                if (msg_type == "response_item" and role == "user"
                        and CODEX_AUTOMATIC_CONTEXT.search(text)):
                    continue

                # Emoji cortado ao meio no JSONL: o UTF-8 nao o escreve, e a sessao inteira ficava sem nota.
                text = text.encode("utf-8", "replace").decode("utf-8")
                removidos = 0
                if len(text) > MAX_TEXT_LENGTH:
                    # Antes do corte: cortada, a credencial perde o fim que a faz ser reconhecida.
                    text, removidos = _redigir(text)
                if len(text) > MAX_TEXT_LENGTH:
                    text = text[:MAX_TEXT_LENGTH] + "\n\n*[truncated: full text in source transcript]*"

                messages.append({"role": role, "text": text, "ts": ts,
                                 **({"removidos": removidos} if removidos else {})})

    except Exception as e:
        # Leitura interrompida nao vira nota: ela substituiria a que ja esta salva por um pedaco.
        sys.stderr.write(f"session_export: failed to read transcript: {e}\n")
        return []

    return messages


def _destino(sessions_dir: Path, session_id: str) -> Path:
    """A nota desta sessao: `transcript-<8 do id>.md`, ou com o id inteiro se esse nome e de outra sessao.

    O Codex usa UUIDv7, em que os 8 primeiros digitos sao a hora e mudam a cada 65 s: duas sessoes abertas no
    mesmo minuto dividiam o nome, e a segunda apagava a primeira.
    """
    short_id = session_id[:8]
    curto = sessions_dir / f"transcript-{short_id}.md"
    try:
        with open(curto, encoding="utf-8", errors="replace") as f:
            cabeca = f.read(4000)
    except OSError:
        return curto
    dono = re.search(r"^session_id:[ \t]*[\"']?(.*?)[\"']?[ \t]*$", cabeca, re.M)
    if not dono or dono.group(1) in ("", session_id):
        return curto
    return sessions_dir / f"transcript-{re.sub(r'[^A-Za-z0-9_-]', '_', session_id)}.md"


#: Uma linha JSON por nota de sessao ja vista ou gravada: {"pasta", "vault", "id"}. Fica ao lado do config.json.
#: So se acrescenta: uma linha estragada perde a si mesma, e quem grava nao espera trava.
VISTAS = "sessoes-vistas.jsonl"

#: O nome do vault para o registro acima, dentro dele: vai junto quando a pasta e renomeada ou movida.
ID_DO_VAULT = Path(".digestao") / "id-do-vault"


def _pasta_vista(sessions_dir: Path) -> str:
    return os.path.normcase(os.path.realpath(sessions_dir))


def _id_do_vault(sessions_dir: Path, criar: bool = False) -> str | None:
    """O id gravado no vault desta pasta de sessoes; None se ainda nao ha. Ilegivel, ou sem poder criar, OSError."""
    arq = Path(sessions_dir).parent / ID_DO_VAULT
    try:
        ident = arq.read_text(encoding="utf-8", errors="replace").strip()
    except FileNotFoundError:
        ident = ""
    if ident or not criar:
        return ident or None
    arq.parent.mkdir(exist_ok=True)
    tmp = arq.with_name(f"{arq.name}.{os.getpid()}.tmp")
    tmp.write_text(uuid.uuid4().hex + "\n", encoding="utf-8")
    os.replace(tmp, arq)
    return arq.read_text(encoding="utf-8").strip()  # o que ficou, se outro processo criou o dele junto


def _vistas(sessions_dir: Path, vault: str | None) -> tuple[set[str], set[str]]:
    """(ids anotados nesta pasta, ids anotados neste vault). Sem o arquivo, nenhum; ilegivel, OSError."""
    pasta, da_pasta, do_vault = _pasta_vista(sessions_dir), set(), set()
    try:
        with open(CONFIG_PATH.with_name(VISTAS), encoding="utf-8", errors="replace") as f:
            for linha in f:
                try:
                    d = json.loads(linha)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(d, dict) or not isinstance(d.get("id"), str):
                    continue
                if d.get("pasta") == pasta:
                    da_pasta.add(d["id"])
                if vault and d.get("vault") == vault:
                    do_vault.add(d["id"])
    except FileNotFoundError:
        pass
    return da_pasta, do_vault


def notas_vistas(sessions_dir: Path) -> set[str]:
    """Os ids das sessoes cuja nota ja esteve nesta pasta de sessoes, ou neste vault quando estava noutro caminho.

    O caminho sozinho perdia tudo quando o vault mudava de nome ou de lugar, e a nota apagada voltava. Dois vaults
    diferentes tem ids diferentes: o que se apagou num nao vale no outro.
    """
    da_pasta, do_vault = _vistas(sessions_dir, _id_do_vault(sessions_dir))
    return da_pasta | do_vault


def lembrar_notas(sessions_dir: Path, ids) -> OSError | None:
    """Anota que estas sessoes ja tiveram nota aqui. Se depois a nota some, foi alguem que a tirou, e a
    conferencia das sessoes paradas (sessoes_sem_transcricao) nao a grava de novo.

    Devolve o erro quando o registro nao pode ser gravado, tambem quando nao ha id novo a anotar."""
    try:
        ids = set(ids)
        vault = _id_do_vault(sessions_dir, criar=bool(ids))
        novos = sorted(ids - _vistas(sessions_dir, vault)[1])
        pasta = _pasta_vista(sessions_dir)
        with open(CONFIG_PATH.with_name(VISTAS), "a", encoding="utf-8") as f:
            if novos:
                # A quebra na frente separa a primeira linha de uma que tenha ficado pela metade.
                f.write("\n" + "".join(json.dumps({"pasta": pasta, "vault": vault, "id": i}) + "\n" for i in novos))
    except OSError as e:
        sys.stderr.write(f"session_export: could not record the exported session: {e}\n")
        return e
    return None


def erro_do_registro() -> OSError | None:
    """O erro de quem tentasse gravar o registro agora, sem mudar o arquivo; None se da para gravar."""
    arq = CONFIG_PATH.with_name(VISTAS)
    if not arq.exists():
        return None  # nasce na primeira nota gravada ou vista
    try:
        with open(arq, "a", encoding="utf-8"):
            return None
    except OSError as e:
        return e


def _session_date(messages: list[dict]) -> str:
    """The date the session STARTED, from its first timestamped message.

    Not "today": a session resumed across midnight, or exported the morning
    after, would otherwise be dated by when the export ran rather than by when
    the conversation happened; and, while the filename carried that date, it
    also produced a second note for a session already in the vault.
    """
    for m in messages:
        ts = (m.get("ts") or "")[:10]
        if len(ts) == 10 and ts[4] == "-":
            return ts
    return datetime.now().strftime("%Y-%m-%d")


# Credential shapes that must never reach the vault. The transcript is written
# to disk in plain text and then indexed for semantic search, so a token pasted
# into a conversation would otherwise sit there readable, searchable and
# retrievable by every future session, forever.
#
# Not hypothetical: a ClickUp personal token was pasted into a session on
# 02/09/2026 and this very hook would have persisted it. The redaction was
# written into the installed copy that same day and never made it back into the
# repository, so every fresh install kept shipping the version without it.
#
# Deliberately dumb pattern matching. It is a floor, not a guarantee: it cannot
# recognise a secret that has no distinctive shape, so a credential that reaches
# a transcript should still be rotated. Redacting the formatted text (rather
# than each message) means anything the formatter copies into frontmatter or a
# title is covered too.
_SEGREDOS = [
    (re.compile(r"\bpk_\d+_[A-Z0-9]{20,}\b"), "[TOKEN CLICKUP REMOVIDO]"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b"), "[CHAVE ANTHROPIC REMOVIDA]"),
    (re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"), "[CHAVE OPENAI REMOVIDA]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"), "[TOKEN GITHUB REMOVIDO]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), "[TOKEN SLACK REMOVIDO]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[CHAVE AWS REMOVIDA]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
     "[JWT REMOVIDO]"),
    # A mesma expressao de `segredos/padroes.py` (`_PEM`), que diz o porque.
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
                r"(?:(?=(?:(?!-----(?:BEGIN|END) )[\s\S])*?(?:\n|\\[nr])[ \t>|]*[A-Za-z0-9+/=]{40,}[ \t\r]*(?:\n|\\[nr]))"
                r"(?:(?!-----BEGIN )[\s\S])*?-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
                r"|(?:Comment: [^\n]*\n|(?!-----BEGIN |Comment: |[ \t][^\W\d_]+[ \t]+[^\W\d_]+[ \t]+[^\W\d_]+)[\s\S])*?"
                r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"
                r"|(?:\s|\\[nr])*[A-Za-z0-9+/=]{40,}(?:(?:\s|\\[nr])+[A-Za-z0-9+/=]{40,})*)"), "[CHAVE PRIVADA REMOVIDA]"),
]


_PADROES_DO_PACOTE: list = []


def _padroes_do_pacote():
    """`segredos/padroes.py`, carregado pelo caminho do arquivo.

    A lista acima e o piso deste hook, mas o pacote tem a sua (`segredos`), que
    o vigia usa para dar o alerta de segredo no vault. As duas andavam
    separadas: em 03/12/2026 uma chave do Google entrou numa transcricao, o
    vigia acusou, e este hook nao a tinha coberto porque a lista dele nao
    conhecia o prefixo `AIza`. O arquivo do pacote so usa `re`, entao carregar
    ele direto nao paga o import do resto do pacote. Se nao estiver ao lado
    (hook copiado sozinho), fica o piso.
    """
    if not _PADROES_DO_PACOTE:
        caminho = Path(__file__).resolve().parents[1] / "segredos" / "padroes.py"
        mod = None
        try:
            import importlib.util

            spec = importlib.util.spec_from_file_location("_padroes_de_segredo_do_hook", caminho)
            if spec is not None and spec.loader is not None and caminho.is_file():
                mod = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = mod
                spec.loader.exec_module(mod)
        except Exception as e:  # noqa: BLE001 - o export nunca pode falhar por isto
            sys.stderr.write(f"session_export: secret patterns of the package unavailable: {e}\n")
            mod = None
        _PADROES_DO_PACOTE.append(mod)
    return _PADROES_DO_PACOTE[0]


def _redigir(texto):
    """Strip credential-shaped strings. Returns the text and how many it removed.

    The count is returned rather than discarded because silent redaction teaches
    nobody anything: a transcript that had a token in it is a transcript whose
    token needs rotating, and the person can only act on that if the note says
    so.

    First this hook's own list, then the package's (`segredos.PADROES`) for
    whatever shape only the package knows.
    """
    total = 0
    for rx, marca in _SEGREDOS:
        texto, n = rx.subn(marca, texto)
        total += n
    pacote = _padroes_do_pacote()
    if pacote is not None:
        texto, contagem = pacote.redigir(texto)
        total += sum(contagem.values())
    return texto, total


_TAG = re.compile(r"<[^>]{1,80}>")


def _topic(messages: list[dict]) -> str:
    """The first real line a person typed, without Claude Code's markup.

    Measured 27/09/2026: 40 of 75 raw transcripts were titled
    "<local-command-caveat>Caveat: The messages below...", the tag Claude Code
    puts before a local command, because that was the first "user" message.
    """
    for m in messages:
        if m.get("role") != "user":
            continue
        texto = (m.get("text") or "").strip()
        if not texto or texto.startswith("<"):
            continue
        linha = next((l.strip() for l in texto.splitlines() if l.strip()), "")
        linha = re.sub(r"\s+", " ", _TAG.sub(" ", linha)).strip()
        if linha:
            return linha[:60]
    return "Session"


def _format_markdown(
    messages: list[dict], session_id: str, cwd: str, segredos_removidos: int = 0,
    client: str = "claude", exportado: datetime | None = None,
) -> str:
    date_str = _session_date(messages)
    # Com o fuso: a hora local sozinha muda de sentido quando a maquina, ou quem le a nota, esta noutro fuso.
    exportado = exportado or datetime.now().astimezone()
    short_id = session_id[:8]

    topic = _topic(messages)

    client_label = "Codex" if client == "codex" else "Claude Code"
    lines = [
        "---",
        # Hyphen and not an em dash: the vault's writing rule forbids it, and
        # every transcript this hook writes lands in the vault.
        f"title: {_yaml_quote_scalar(f'Raw transcript - {topic}')}",
        f"date: {date_str}",
        f"exported_at: {exportado.isoformat(timespec='seconds')}",
        f"session_id: {session_id}",
        f"cwd: {_yaml_quote_scalar(cwd)}",
        f"messages: {len(messages)}",
        "type: session-transcript",
    ]
    if segredos_removidos:
        lines.append(f"segredos_removidos: {segredos_removidos}")
    lines.extend([
        "---",
        "",
        f"# Session transcript: {short_id}",
        # The export moment, whole. It used to join the date the session STARTED
        # with the time of the export, which dated a 02/12 export "2026-12-01 14:00".
        f"*Exported automatically at {exportado:%Y-%m-%d %H:%M} (session started {date_str})*  ",
        f"*Working directory: `{cwd}`*",
        "",
        "> This is a verbatim raw transcript. For the curated summary, see the",
        f"> `export_session` note written by {client_label} before ending the session.",
        "",
        "---",
        "",
    ])

    for msg in messages:
        role_label = "### You" if msg["role"] == "user" else f"### {client_label}"
        ts_label = f" *({msg['ts'][:16].replace('T', ' ')})*" if msg["ts"] else ""
        lines.append(f"{role_label}{ts_label}")
        lines.append("")
        lines.append(msg["text"])
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)


class NaoExportada(Exception):
    """A sessao nao virou nota: o motivo, e em `__cause__` o erro do sistema quando houve um."""


def main(raw: str | None = None, client: str = "claude", reindexar: bool = True) -> int:
    """Exporta a transcricao da sessao que terminou. `raw` e o JSON do hook;
    sem ele, le da entrada padrao. Devolve 0 sempre: o fim da sessao nunca
    pode falhar por causa do export."""
    if raw is None:
        raw = sys.stdin.read()
    raw = raw.strip()
    if not raw:
        return 0
    try:
        exportar(raw, client, reindexar)
    except NaoExportada as e:
        sys.stderr.write(f"session_export: {e}\n")
    return 0


def exportar(raw: str, client: str = "claude", reindexar: bool = True) -> Path:
    """O que `main` faz, para quem precisa saber se a nota foi gravada: devolve a nota, ou levanta NaoExportada."""
    try:
        hook_data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise NaoExportada(f"bad hook JSON: {e}") from e

    transcript_path = hook_data.get("transcript_path", "")
    session_id = hook_data.get("session_id", "unknown")
    cwd = hook_data.get("cwd", "")

    if not transcript_path or not Path(transcript_path).exists():
        raise NaoExportada(f"no transcript at '{transcript_path}'")

    config = _load_config()
    mode = transcript_mode(config)
    if mode == "off":
        raise NaoExportada("transcript capture is off")
    if mode == "manual" and not _manual_capture_requested(client):
        raise NaoExportada("manual capture was not requested")
    vault_path = config.get("vault_path", "")
    if not vault_path:
        raise NaoExportada("delegation-core not configured, skipping export")

    vault = Path(vault_path).expanduser()
    # A raiz do vault nao nasce aqui (a regra mora em raiz_vault.py, que este
    # gancho so de biblioteca padrao nao importa). Depois de uma troca de nome
    # da pasta, o mkdir com parents logo abaixo recriava a cada fim de sessao um
    # vault novo e vazio com o nome antigo (medido em 10/12/2026). O transcrito
    # continua onde o cliente o guarda.
    if not vault.is_dir():
        raise NaoExportada(
            f"the vault folder {vault} does not exist (renamed, moved or not "
            "mounted); not recreating it, so this transcript was not exported. Point vault_path "
            f"in {CONFIG_PATH} at the vault")
    sessions_dir = _resolve_sessions_dir(vault, config)

    try:
        sessions_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        raise NaoExportada(f"could not create {sessions_dir.name}/ dir: {e}") from e

    exportado = datetime.now().astimezone()  # antes de ler: a fala escrita durante a leitura fica depois desta hora
    messages = _parse_transcript(transcript_path)
    if not messages:
        raise NaoExportada("no messages found in transcript, skipping")

    # The session id alone, no date prefix. The name has to be STABLE across
    # exports of the same session, and a date makes it change the moment a
    # session is resumed on another day. Combined with the old "skip if it
    # exists" guard, that produced a fresh partial copy per day instead of one
    # note per session: a field install had 111 transcripts for 47 real
    # sessions, 891 duplicate chunks competing in every search. The date lives
    # in frontmatter, where it can be the session's own start date.
    dest = _destino(sessions_dir, session_id)

    # No existence guard: re-exporting the same session must REPLACE its note,
    # since the later export is the more complete one. The write below is atomic
    # (.tmp + os.replace), so a crash mid-write cannot truncate the existing
    # note either.
    # Redact each message before building the markdown so that truncating the
    # title at 60 chars never slices a secret across its pattern boundary.
    total_removidos = 0
    redacted_messages = []
    for msg in messages:
        txt, n = _redigir(msg.get("text", ""))
        total_removidos += n + msg.get("removidos", 0)
        m_copy = dict(msg)
        m_copy["text"] = txt
        redacted_messages.append(m_copy)

    content = _format_markdown(
        redacted_messages, session_id, cwd, segredos_removidos=total_removidos, client=client,
        exportado=exportado,
    )
    tmp = dest.with_suffix(".tmp")
    try:
        # Redact BEFORE the first write: the .tmp file is on the same disk and
        # would hold the secret in cleartext for the moment it existed.
        content, extra = _redigir(content)
        if extra and "segredos_removidos:" not in content:
            content = content.replace(
                "type: session-transcript",
                f"type: session-transcript\nsegredos_removidos: {total_removidos + extra}", 1)
        tmp.write_text(content, encoding="utf-8", errors="replace")
        os.replace(tmp, dest)
        sys.stderr.write(
            f"session_export: saved {len(messages)} messages ({len(content)} chars) → {dest}\n"
        )
    except Exception as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise NaoExportada(f"write failed: {e}") from e

    lembrar_notas(sessions_dir, [session_id])
    # Quem exporta varias sessoes de uma vez (sessoes_sem_transcricao) pede a reindexacao uma vez so, no fim.
    if reindexar and _trigger_reindex():
        sys.stderr.write("session_export: triggered background reindex\n")
    return dest
