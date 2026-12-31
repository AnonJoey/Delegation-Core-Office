#!/usr/bin/env python3
"""
session_start_brief.py — Claude Code SessionStart hook.

Cross-surface memory bridge (Code-side half).

Claude Desktop / Cowork sessions write curated notes to the shared vault via
the export_session() / write_note() MCP tools (see CLAUDE_SYSTEM_PROMPT.md and
AGENT_GUIDE.md standing orders). Claude Code has no direct access to those
Desktop/Cowork conversations — but it shares the same vault.

This hook prints a short "what changed since you were last here" brief at the
start of every supported-client session (Claude Code or Codex): notes
added/updated in the vault since the last supported-client session, plus a flag
if _inbox/ has files waiting. Plain stdout from a SessionStart hook is injected
directly into the model's context.

If _inbox/ has files and maintenance hasn't been triggered recently (see
MAINTENANCE_COOLDOWN), this hook also fires `delegation-core maintain` as a
detached background process — so dropped files get classified, deduped, and
filed without anyone having to remember to run run_maintenance().

If new or updated notes are found (e.g. session transcripts written by the
SessionEnd hook, or notes from Claude Desktop/Cowork) and a reindex hasn't
fired recently (see REINDEX_COOLDOWN), this hook also fires
`delegation-core reindex` as a detached background process. This is a
backstop: session_export.py already triggers a reindex after writing a
transcript, but this covers cases where that trigger didn't fire (e.g. the
venv wasn't installed yet at SessionEnd, or notes arrived from another
surface that doesn't reindex itself).

Both triggers are detached processes, which used to mean two more ChromaDB
writers against the index the daemon holds open. Since v0.11 `maintain` and
`reindex` hand their work to the running daemon and only fall back to doing it
in-process when none is listening — see src/delegation_core/daemon.py. Nothing
about this hook changes; what changed is what those commands do when they land.

Only stdlib. The maintenance trigger shells out to the venv's delegation-core
binary but imports nothing from the package. Runs as
`delegation-core-hook session-start` (see entrada.py), which the installer
registers in ~/.claude/settings.json.
"""

import hashlib
import json
import math
import os
import platform
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

# subprocess so expoe estas constantes no Windows; os valores sao os da API do Win32.
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

CONFIG_PATH = Path.home() / ".delegation_core" / "config.json"
STATE_PATH = Path.home() / ".delegation_core" / "last_brief.json"
_VENV_DIR = Path.home() / ".delegation_core" / "venv"
VENV_BIN = (
    _VENV_DIR / "Scripts" / "delegation-core.exe"
    if platform.system() == "Windows"
    else _VENV_DIR / "bin" / "delegation-core"
)
MAINTENANCE_LOG = Path.home() / ".delegation_core" / "maintenance.log"
MAINTENANCE_COOLDOWN = 30 * 60  # seconds — don't re-trigger if fired recently
REINDEX_LOG = Path.home() / ".delegation_core" / "reindex.log"
REINDEX_COOLDOWN = 30 * 60  # seconds — don't re-trigger if fired recently
MAX_NOTES = 8
ATENCAO_PATH = Path.home() / ".delegation_core" / "atencao.json"
ATENCAO_MAX_IDADE = 24 * 3600  # daemon parado ha um dia: o arquivo e velho demais para valer
ATENCAO_MAX_ITENS = 8
ATENCAO_MAX_VISTAS = 500
# O que a conferencia em segundo plano das sessoes gravou (sessoes_sem_transcricao.em_segundo_plano).
SESSOES_PATH = Path.home() / ".delegation_core" / "sessoes-sem-transcricao.json"
SESSOES_REPETE = 24 * 3600  # o mesmo conjunto de pendencias volta a aparecer uma vez por dia
_SESSOES_ROTULOS = (("claude", "Claude Code"), ("codex", "Codex"))

#: O registro de processos do daemon (o mesmo arquivo do ProcessTracker) e a config do Claude Code, onde o
#: instalador grava o endereco do MCP. Os dois so sao lidos; o hook continua so com a stdlib.
PROCESSOS_PATH = Path.home() / ".delegation_core" / "processes.json"
CLAUDE_JSON_PATH = Path.home() / ".claude.json"
PROCESSOS_MAX = 8
PROCESSO_TEXTO_MAX = 100
_HOSTS_LOCAIS = {"", "127.0.0.1", "localhost", "::1"}
#: Prazo de cada pedido ao daemon remoto. Pela tailnet, /api/processes respondeu em 108 ms (12/12/2026);
#: com o servidor fora do ar, o brief atrasa no maximo isto e cai no aviso antigo.
REMOTO_PRAZO = 1.5


def _detached_popen_kwargs() -> dict:
    """Platform-appropriate kwargs to fully detach a background process.

    POSIX: ``start_new_session`` (setsid) so the child survives the parent's
    exit. Windows: ``start_new_session`` is silently ignored by subprocess
    on that platform, so use CREATE_NO_WINDOW + CREATE_NEW_PROCESS_GROUP
    instead (hidden console, own process group).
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


def _load_json(path: Path) -> dict:
    try:
        dados = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return dados if isinstance(dados, dict) else {}


def _ligado(valor) -> bool:
    """Um liga/desliga do config.json, lido como o Config le: "false" escrito como texto desliga."""
    if isinstance(valor, str):
        return valor.strip().lower() not in ("false", "no", "off", "0", "")
    return bool(valor)


def _trigger_maintenance() -> bool:
    """Fire `delegation-core maintain` as a detached background process.

    Returns True if the process was launched (not whether it succeeded —
    output goes to MAINTENANCE_LOG for later inspection).
    """
    if not VENV_BIN.exists():
        return False
    if (Path.home() / ".delegation_core" / "no_auto_reindex").exists():
        return False
    try:
        with open(MAINTENANCE_LOG, "a", encoding="utf-8") as log_fh:
            subprocess.Popen(
                [str(VENV_BIN), "maintain"],
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                **_detached_popen_kwargs(),
            )
        return True
    except Exception:
        return False


def _trigger_reindex() -> bool:
    """Fire `delegation-core reindex` as a detached background process.

    Backstop for new/updated notes that may not be in ChromaDB yet — e.g. a
    session transcript written by session_export.py before its own reindex
    trigger could run, or notes written by a surface that doesn't reindex
    itself. Returns True if the process was launched.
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



#: Acima de quantas notas numa mesma CORRIDA o brief para de listar e resume.
#: Escolhido por medicao: no vault desta maquina os minutos com ate 20 notas
#: somam 285 de 8.596 e sao escrita plausivel de uma pessoa ou de um agente,
#: enquanto quinze minutos com 201+ notas cada somam 7.557, ou 88% do vault.
LOTE_MINIMO = 20

#: Quanto silencio separa duas corridas. Um passe de relink escreve nota atras
#: de nota; uma pessoa nao. Medido sobre as 256 notas tocadas neste vault depois
#: das 14:00 de 03/09, variando o intervalo:
#:     <= 2s : 1 lote,  229 soltas   (o passe se fragmenta todo)
#:     <=10s : 3 lotes, 102 soltas
#:     <=20s : 4 lotes,  25 soltas
#:     <=30s : 5 lotes,   2 soltas   <-- e as duas sao as escritas de verdade
#:     <=60s : 3 lotes,   2 soltas   (mas engole uma nota escrita 50s depois)
LOTE_INTERVALO_SEG = 30



def _marca_do_inbox(inbox) -> str:
    """Uma impressao do inbox: nome e mtime de cada arquivo, ordenados.

    Serve para responder "mudou?" sem saber nada sobre formatos. Inclui o mtime
    porque substituir um arquivo pelo mesmo nome e material novo.
    """
    if not inbox.exists():
        return ""
    try:
        itens = sorted(
            f"{f.name}:{int(f.stat().st_mtime)}"
            for f in inbox.iterdir() if f.is_file()
        )
    except OSError:
        return ""
    return "|".join(itens)


def _separar_lotes(new_notes):
    """Divide as notas entre CORRIDAS contiguas e escrita avulsa.

    Devolve ([(inicio, fim, quantas), ...], [(mtime, arquivo), ...]).

    Agrupa por continuidade e nao por minuto de calendario, e a diferenca foi
    medida e nao argumentada. Das 256 notas tocadas neste vault depois das 14:00
    de 03/09:

        por minuto de calendario  -> 132 notas sobravam "soltas"
        por corrida de 60s        -> 3 corridas (54, 145 e 55 notas) e
                                     DUAS soltas

    E as duas soltas sao exatamente as duas notas escritas de verdade naquele
    dia. Um relink que atravessa 15:03 a 15:28 e UM evento, nao vinte e cinco.
    """
    ordenadas = sorted(new_notes)
    corridas, atual = [], []
    for item in ordenadas:
        if atual and item[0] - atual[-1][0] > LOTE_INTERVALO_SEG:
            corridas.append(atual)
            atual = []
        atual.append(item)
    if atual:
        corridas.append(atual)

    lotes, soltas = [], []
    for corrida in corridas:
        if len(corrida) > LOTE_MINIMO:
            inicio = datetime.fromtimestamp(corrida[0][0]).strftime("%Y-%m-%d %H:%M")
            fim = datetime.fromtimestamp(corrida[-1][0]).strftime("%H:%M")
            lotes.append((inicio, fim, len(corrida)))
        else:
            soltas.extend(corrida)
    lotes.sort(reverse=True)
    soltas.sort(reverse=True)
    return lotes, soltas


def _atencao(state: dict, now: float) -> list[str]:
    """Itens de `atencao.json` (gravado pelo daemon) ainda nao mostrados em sessao anterior.

    Cada item tem `chave` estavel; a chave mostrada vai para `state`, entao o
    mesmo aviso nao se repete a cada sessao. Chave nova e aviso novo: alerta
    que fechou e reabriu (a chave leva o inicio), divergencia com valor novo,
    achado novo, contagem de caminhos mortos que mudou.
    """
    d = _load_json(ATENCAO_PATH)
    itens = d.get("itens") or []
    if not itens or now - float(d.get("gerado_em") or 0) > ATENCAO_MAX_IDADE:
        return []
    vistas = list(state.get("atencao_vistas") or [])
    novos = [i for i in itens if isinstance(i, dict) and i.get("chave") and i["chave"] not in vistas]
    if not novos:
        return []
    linhas = ["## Needs attention (delegation-core)", ""]
    for i in novos[:ATENCAO_MAX_ITENS]:
        linhas.append(f"- {i.get('texto', '')} (`{i.get('dica', '')}`)")
    if len(novos) > ATENCAO_MAX_ITENS:
        linhas.append(f"- ...and {len(novos) - ATENCAO_MAX_ITENS} more")
    state["atencao_vistas"] = (vistas + [i["chave"] for i in novos[:ATENCAO_MAX_ITENS]])[-ATENCAO_MAX_VISTAS:]
    return linhas


def _sessoes_sem_transcricao(state: dict, now: float, config: dict) -> list[str]:
    """Uma linha com os numeros quando a ultima conferencia das sessoes deixou pendencia; nada com tudo em dia.

    A conferencia roda noutro processo, disparada por este mesmo gancho, e exporta sozinha o que parou. O que
    sobra e a sessao que o gancho nao conseguiu exportar e o que nao coube no prazo. A linha aparece quando
    o conjunto muda e, sem mudar, uma vez por dia. Com a captura fora de `automatic` nao aparece: quem
    desligou a captura nao e avisado de transcricao que falta.
    """
    # So biblioteca padrao, como este arquivo: a leitura do modo e uma so.
    from delegation_core.hooks.session_export import transcript_mode

    if transcript_mode(config) != "automatic":
        return []
    d = _load_json(SESSOES_PATH)
    faltam = d.get("faltam") if isinstance(d.get("faltam"), dict) else {}
    partes, nomes = [], []
    for cliente, rotulo in _SESSOES_ROTULOS:
        do_cliente = faltam.get(cliente)
        itens = [i["nota"] for i in (do_cliente if isinstance(do_cliente, list) else [])
                 if isinstance(i, dict) and isinstance(i.get("nota"), str) and i["nota"]]
        if itens:
            partes.append(f"{rotulo} {len(itens)}")
            nomes += sorted(itens)
    if not partes:
        state.pop("sessoes_chave", None)
        state.pop("sessoes_mostrada_em", None)
        return []
    chave = hashlib.sha256("|".join(nomes).encode("utf-8", "replace")).hexdigest()[:16]
    try:
        mostrada_ha = now - float(state.get("sessoes_mostrada_em") or 0)
    except (TypeError, ValueError):
        mostrada_ha = SESSOES_REPETE
    if chave == state.get("sessoes_chave") and 0 <= mostrada_ha < SESSOES_REPETE:
        return []
    state["sessoes_chave"], state["sessoes_mostrada_em"] = chave, now
    try:
        quando = datetime.fromtimestamp(float(d.get("conferido_em") or 0)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):
        quando = "?"
    return [f"Stopped sessions without a current transcript in the vault (checked {quando}): " + "; ".join(partes)
            + ". `delegation-core doctor` lists them.", ""]


def _daemon_remoto() -> str:
    """O host do daemon quando o MCP do Claude Code aponta para outra maquina; "" quando e local ou nao se sabe.

    O registro de processos e um arquivo do daemon. Com o daemon em outra maquina, o processes.json desta
    para de mudar no dia da troca, e lista-lo mostraria como abertos processos que ja andaram ou fecharam.
    """
    dados = _load_json(CLAUDE_JSON_PATH)
    servidores = dados.get("mcpServers") if isinstance(dados, dict) else None
    entrada = servidores.get("delegation-core") if isinstance(servidores, dict) else None
    url = str(entrada.get("url") or "") if isinstance(entrada, dict) else ""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return "" if host in _HOSTS_LOCAIS else host


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    """Recusa todo redirecionamento: o pedido leva o `Authorization` do MCP, e o urllib o repassa ao host
    para onde a resposta mandar (medido em 12/12/2026 no Python 3.14.8: um 302 para outro host recebeu
    o cabecalho). O daemon nao redireciona; um 3xx vira erro, e o brief volta ao aviso antigo."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_ABRIR = urllib.request.build_opener(_SemRedirecionar).open


def _processos_do_daemon(status: str):
    """Os processos de um status no daemon remoto, por `/api/processes` na porta do MCP; None se nao der.

    Usa o `Authorization` da entrada do MCP no ~/.claude.json, o mesmo segredo que guarda o MCP. Qualquer
    falha (fora do ar, token recusado, resposta estranha) devolve None, e o brief volta ao aviso antigo.
    `DELEGATION_CORE_BRIEF_REMOTO=0` desliga o pedido: a suite liga isso para nenhum teste chamar o daemon
    de verdade pelo ~/.claude.json da maquina.
    """
    if os.environ.get("DELEGATION_CORE_BRIEF_REMOTO", "1") == "0":
        return None
    cj = _load_json(CLAUDE_JSON_PATH)
    servidores = cj.get("mcpServers") if isinstance(cj, dict) else None
    entrada = servidores.get("delegation-core") if isinstance(servidores, dict) else None
    if not isinstance(entrada, dict):
        return None
    cabecalhos = {str(k): str(v) for k, v in (entrada.get("headers") or {}).items()
                  if str(k).lower() == "authorization"}
    try:
        u = urlsplit(str(entrada.get("url") or ""))
        if u.scheme not in ("http", "https") or not u.netloc:
            return None
        pedido = urllib.request.Request(f"{u.scheme}://{u.netloc}/api/processes?status={status}", headers=cabecalhos)
        with _ABRIR(pedido, timeout=REMOTO_PRAZO) as r:
            dados = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    if isinstance(dados, dict) and dados.get("registry_enabled") is False:
        return []  # o registro esta desligado la: a secao mandaria chamar process_update, que nao existe
    lista = dados.get("processes") if isinstance(dados, dict) else None
    return [p for p in lista if isinstance(p, dict)] if isinstance(lista, list) else None


def _curto(texto, limite: int = PROCESSO_TEXTO_MAX) -> str:
    texto = " ".join(str(texto or "").split())
    return texto if len(texto) <= limite else texto[: limite - 3].rstrip() + "..."


def _processos_abertos(config: dict | None = None, agora: datetime | None = None) -> list[str]:
    """Os processos ativos do registro, para a sessao retomar o trabalho de onde ele parou.

    Este hook tambem roda quando o Claude Code resume o contexto (SessionStart com source=compact). Sem esta
    secao, o que o modelo recebia nesse momento era so a lista de notas mexidas: os processos abertos em
    sessoes anteriores, ou no comeco da mesma sessao, so voltavam se alguem pedisse process_list. O guia curto
    tambem nao mandava ler os processos no inicio. Foi assim que "o Delegation Core esquece o que estava
    fazendo" (reuniao de 05/12/2026); medido na propria sessao em que a queixa chegou: depois do resumo, o
    brief trouxe uma nota e nenhum dos quatro processos ativos.

    Duas chaves do config mudam a secao. `processos_enabled=false` tira a secao inteira: a instalacao
    desligou o registro. `brief_processos_max_dias` > 0 deixa de fora o processo ativo sem atualizacao ha
    mais dias que isso e poe no lugar uma linha de contagem: numa instalacao medida em 23/12/2026, 12 de 18
    processos estavam parados havia mais de 50 dias e o brief abria toda sessao com eles, como se fossem
    o estado atual.
    """
    config = config or {}
    # Mesma leitura do Config, do disponibilidade e da CLI: valor falso (false, 0, null) desliga.
    if not _ligado(config.get("processos_enabled", True)):
        return []
    remoto = _daemon_remoto()
    if remoto:
        # O registro fica no daemon: pede a lista a ele, pela rota do painel na porta do MCP. Antes so havia
        # o aviso para chamar process_list, uma chamada a mais em toda sessao e depois de todo resumo.
        processos = _processos_do_daemon("active")
        if processos is None:
            return [
                "## Open processes (delegation-core)",
                "",
                f"The daemon runs on {remoto}, so its process registry is not on this machine. "
                'Call `process_list(status="active")` before resuming earlier work.',
            ]
        if processos:
            processos += _processos_do_daemon("paused") or []
    else:
        try:
            dados = json.loads(PROCESSOS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(dados, list):
            return []
        processos = [p for p in dados if isinstance(p, dict)]
    ativos = [p for p in processos if p.get("status") == "active"]
    if not ativos:
        return []
    pausados = sum(1 for p in processos if p.get("status") == "paused")
    ativos, parados, max_dias = _separar_parados(ativos, config, agora)
    if not ativos:
        if not parados:
            return []
        # Todos parados: sem a frase de retomar, que nao teria o que listar.
        return ["## Open processes (delegation-core)", "",
                f"- {parados} active but not updated in more than {max_dias:g} days, left out as likely stale: "
                '`process_list(status="active")`']
    ativos.sort(key=lambda p: str(p.get("updated") or ""), reverse=True)
    linhas = [
        "## Open processes (delegation-core)",
        "",
        "Work started earlier and not finished. Resume from `process_get(id)` (steps and notes), "
        "not from memory, and `process_update` as each step finishes:",
    ]
    for p in ativos[:PROCESSOS_MAX]:
        passos = [s for s in (p.get("steps") or []) if isinstance(s, dict)]
        feitos = sum(1 for s in passos if s.get("done"))
        proximo = next((s.get("description") for s in passos if not s.get("done")), "")
        linha = (f"- `{p.get('id', '')}` {_curto(p.get('name'))} "
                 f"({feitos}/{len(passos)} steps, updated {str(p.get('updated') or '')[:10]})")
        if proximo:
            linha += f"; next: {_curto(proximo)}"
        linhas.append(linha)
    if len(ativos) > PROCESSOS_MAX:
        linhas.append(f'- ...and {len(ativos) - PROCESSOS_MAX} more: `process_list(status="active")`')
    if parados:
        linhas.append(f"- {parados} active but not updated in more than {max_dias:g} days, left out as likely stale: "
                      '`process_list(status="active")`')
    if pausados:
        linhas.append(f'- {pausados} paused: `process_list(status="paused")`')
    return linhas


#: Padrao de `brief_processos_max_dias` quando o config.json nao escreve a chave. Igual ao do Config
#: (um teste confere); copiado aqui porque o hook nao importa o pacote no caminho de toda sessao.
BRIEF_PROCESSOS_MAX_DIAS_PADRAO = 30.0


def _separar_parados(ativos: list[dict], config: dict, agora: datetime | None) -> tuple[list[dict], int, float]:
    """(os ativos recentes, quantos ficaram de fora por parados, o limite em dias). Sem limite, nenhum sai.

    Processo sem data legivel fica na lista: na duvida, mostrar. Chave ausente usa o padrao; 0 escrito
    no config e sem limite.
    """
    valor = config.get("brief_processos_max_dias", BRIEF_PROCESSOS_MAX_DIAS_PADRAO) or 0
    try:
        max_dias = 0.0 if isinstance(valor, bool) else float(valor)
    except (TypeError, ValueError):
        max_dias = 0.0
    if not math.isfinite(max_dias) or max_dias <= 0:
        return ativos, 0, 0.0
    agora = agora or datetime.now()
    recentes: list[dict] = []
    parados = 0
    for p in ativos:
        try:
            quando = datetime.fromisoformat(str(p.get("updated") or "")[:19])
        except ValueError:
            recentes.append(p)
            continue
        if (agora - quando).total_seconds() > max_dias * 86400:
            parados += 1
        else:
            recentes.append(p)
    return recentes, parados, max_dias


def _resumo_em_niveis(config: dict, vault, soltas) -> str:
    """O trecho de cada nota recente, em vez do caminho so, quando `resumo_niveis_enabled`. "" se desligado ou se falhar."""
    if not _ligado(config.get("resumo_niveis_enabled")) or not soltas:
        return ""
    try:
        from delegation_core.resumo_vault import ORCAMENTO_PADRAO, renderizar

        return renderizar(vault, soltas, int(config.get("resumo_niveis_orcamento") or ORCAMENTO_PADRAO))
    except Exception:
        return ""  # o resumo antigo (so caminhos) cobre qualquer falha


def main():
    config = _load_json(CONFIG_PATH)
    vault_path = config.get("vault_path", "")
    if not vault_path:
        return  # not configured — say nothing

    vault = Path(vault_path).expanduser()
    if not vault.exists():
        return

    state = _load_json(STATE_PATH)
    last_check = state.get("last_check", 0)
    last_maintenance = state.get("last_maintenance_trigger", 0)
    last_reindex = state.get("last_reindex_trigger", 0)
    now = datetime.now().timestamp()

    # First run: establish a baseline, don't dump the whole vault into context.
    first_run = "last_check" not in state

    # _inbox status (cheap, stdlib only)
    inbox = vault / "_inbox"
    inbox_count = sum(1 for f in inbox.iterdir() if f.is_file()) if inbox.exists() else 0
    inbox_marca = _marca_do_inbox(inbox)

    # Auto-trigger maintenance for a non-empty inbox, rate-limited so a burst
    # of session starts doesn't spawn a pile of overlapping jobs.
    maintenance_triggered = False
    # `inbox_marca != state.get(...)` e a condicao nova, e ela existe por um
    # laco medido: um arquivo cuja EXTENSAO nao e suportada fica no _inbox para
    # sempre -- o organizer o lista em `skipped` e nao o move, ao contrario do
    # `junk`, que vai para _processed/. Deixa-lo no lugar e o desenho e esta no
    # AGENT_GUIDE ("tell the user which files cannot be processed"). O que nao
    # pode e o gatilho aqui reagir a "o inbox tem QUALQUER arquivo": um .png
    # esquecido fazia `delegation-core maintain` rodar a cada 30 minutos, para
    # sempre, sem nunca poder mudar nada.
    #
    # A pergunta certa e "o inbox MUDOU?", e ela nao exige saber quais formatos
    # existem. Este hook e stdlib-only e nao pode importar SUPPORTED; copiar a
    # lista para ca seria criar a copia que deriva.
    if (inbox_count and inbox_marca != state.get("inbox_marca")
            and (now - last_maintenance) > MAINTENANCE_COOLDOWN):
        maintenance_triggered = _trigger_maintenance()
        if maintenance_triggered:
            state["last_maintenance_trigger"] = now

    # Notes added/updated since the last Code session
    folders = config.get("vault_folders") or []
    new_notes = []
    if not first_run:
        for folder in folders:
            folder_path = vault / folder
            if not folder_path.exists():
                continue
            for f in folder_path.rglob("*.md"):
                try:
                    mtime = f.stat().st_mtime
                except OSError:
                    continue
                if mtime > last_check:
                    new_notes.append((mtime, f))

    # Backstop reindex: new/updated notes (e.g. session transcripts) may not be
    # in ChromaDB yet if the writing surface's own reindex trigger didn't fire.
    reindex_triggered = False
    reindex_em_espera = False
    if new_notes:
        if (now - last_reindex) > REINDEX_COOLDOWN:
            reindex_triggered = _trigger_reindex()
            if reindex_triggered:
                state["last_reindex_trigger"] = now
        else:
            reindex_em_espera = True

    atencao = _atencao(state, now)
    sessoes = _sessoes_sem_transcricao(state, now, config)
    # A marca e o `last_check` dizem "isto ja foi visto", e ate 22/12/2026 eram gravados em toda
    # sessao, inclusive quando o disparo tinha sido pulado pela espera. O arquivo que chegou ao
    # inbox e foi visto dentro da espera ficava com a marca gravada e a manutencao nao disparava
    # mais para ele; a nota nova vista dentro da espera do reindex deixava de ser nova. A marca
    # so e gravada quando a manutencao saiu de verdade (ou nao ha o que processar: inbox vazio);
    # o `last_check` fica onde estava enquanto ha nota nova esperando a vez do reindex.
    if maintenance_triggered or not inbox_count:
        state["inbox_marca"] = inbox_marca
    if not reindex_em_espera:
        state["last_check"] = now
    try:
        STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass

    if atencao:
        print("\n".join(atencao))
    if sessoes:
        print("\n".join(sessoes))

    # Antes dos retornos abaixo: depois de um resumo de contexto o vault costuma estar parado, e e justamente
    # quando a sessao mais precisa saber o que ficou aberto.
    processos = _processos_abertos(config)
    if processos:
        print("\n".join(processos) + "\n")

    if first_run:
        if inbox_count:
            if maintenance_triggered:
                print(
                    f"`_inbox/` has {inbox_count} file(s) — "
                    f"maintenance started automatically in the background."
                )
            else:
                print(
                    f"`_inbox/` has {inbox_count} file(s) waiting — "
                    f"consider `vault_inbox_status()` then `run_maintenance()`."
                )
        return

    if not new_notes and not inbox_count:
        return

    new_notes.sort(reverse=True)
    lines = ["## Vault activity since your last supported-client session"]

    if new_notes:
        lotes, soltas = _separar_lotes(new_notes)
        lines.append("")
        # NAO diz mais "may be from Claude Desktop/Cowork or other sessions via
        # export_session/write_note". O criterio aqui e `mtime > last_check` e
        # mais nada: quem mexeu no arquivo, este hook nao sabe. Dizia que sabia,
        # e o que ele estava atribuindo a outras sessoes era, na maioria, o
        # relink do proprio delegation-core reescrevendo `## Related`.
        lines.append(
            "Files whose mtime changed since then. This includes notes rewritten "
            "by delegation-core's own relink/maintenance passes, which is most of "
            "any large batch below:"
        )
        em_niveis = _resumo_em_niveis(config, vault, soltas)
        if em_niveis:
            lines.append(em_niveis.rstrip("\n"))
        else:
            for mtime, f in soltas[:MAX_NOTES]:
                rel = f.relative_to(vault).as_posix()
                when = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
                lines.append(f"- `{rel}` ({when})")
            if len(soltas) > MAX_NOTES:
                lines.append(f"- ...and {len(soltas) - MAX_NOTES} more")
        for inicio, fim, quantas in lotes:
            lines.append(f"- **lote de {quantas} notas** entre {inicio} e {fim} "
                         f"— assinatura de um passe da propria ferramenta")
        if reindex_triggered:
            lines.append("")
            lines.append("*(search index updating in background)*")

    if inbox_count:
        lines.append("")
        if maintenance_triggered:
            lines.append(
                f"`_inbox/` has {inbox_count} file(s) — maintenance started "
                f"automatically in the background (see `~/.delegation_core/maintenance.log` "
                f"or the weekly summary in `Sessions/`)."
            )
        else:
            lines.append(
                f"`_inbox/` has {inbox_count} file(s) waiting — maintenance ran "
                f"recently and is on cooldown, or `delegation-core maintain` is "
                f"unavailable. Use `vault_inbox_status()` then `run_maintenance()` "
                f"if it still needs attention."
            )

    print("\n".join(lines))

