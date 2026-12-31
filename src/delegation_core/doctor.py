"""
doctor.py: Installation drift and vault hygiene checks.

Every check here exists because the condition it looks for went unnoticed on a
live machine, sometimes for weeks:

* The SessionEnd hook installed in ~/.delegation_core/hooks/ had fallen behind
  the repo copy, so a fix shipped in the repo was simply not running.
* That stale hook wrote transcripts to a hardcoded lowercase ``sessions/`` beside
  the vault's configured ``Sessions/``. Indexing, search and health accounting
  all iterate ``vault_folders``, so 29 transcripts spanning seven weeks were
  invisible: no error anywhere, just absence.
* The [graph] extra was never installed in the live venv, so graph_build failed
  on a missing import rather than on anything to do with graphs.
* ``ingest_folder`` registry entries outlive the folders they point at, leaving
  rows that answer searches with paths that no longer resolve.
* Every ``scope``-filtered search died on "Error finding id" while unfiltered
  search kept answering, so the whole hand-written slice of the vault was
  unreachable and nothing said so. doctor passed 6/6 green throughout, because
  nothing here had ever asked the index a question.

None of these surface through normal use. Each returns a status of ok | warn |
error plus a one-line fix.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from .procs import sem_janela

from . import dispositivos

CONFIG_DIR = Path.home() / ".delegation_core"

#: Folders delegation-core creates itself; a case-variant sibling of a
#: configured folder is a bug, but these are not.
_VAULT_INTERNAL = {"_inbox", "_processed", "_failed", "_archive"}


def check_hooks(settings_path: Path | None = None) -> dict:
    """Os hooks de sessao estao registrados no Claude Code, e apontam para algo
    que existe?

    Ate a v0.14.0 este check comparava as copias de ~/.delegation_core/hooks/
    com a arvore, porque a copia envelhecia sem aviso. Desde a v0.15.0 nao ha
    copia: o registro aponta para o `delegation-core-hook` do venv. O que pode
    dar errado agora e o registro faltar, apontar para um executavel que sumiu,
    ou ainda chamar um dos scripts copiados de antes.
    """
    import json as _json

    from .clients import CLAUDE_SETTINGS, HOOK_EVENTS, LEGACY_HOOK_SCRIPTS

    path = settings_path or CLAUDE_SETTINGS
    fix = "delegation-core update  (registers the session hooks)"
    try:
        dados = _json.loads(path.read_text(encoding="utf-8-sig") or "{}") if path.exists() else {}
    except (OSError, ValueError) as e:
        return {"check": "hooks", "status": "warn",
                "detail": f"{path} unreadable ({type(e).__name__}): hooks not checked"}
    eventos = dados.get("hooks") if isinstance(dados, dict) else None
    eventos = eventos if isinstance(eventos, dict) else {}

    comandos = {ev: [h.get("command", "") for g in (eventos.get(ev) or []) if isinstance(g, dict)
                     for h in (g.get("hooks") or []) if isinstance(h, dict)]
                for ev in HOOK_EVENTS}
    antigos = sorted({s for cmds in comandos.values() for c in cmds for s in LEGACY_HOOK_SCRIPTS
                      if s in str(c).replace("\\", "/")})
    faltando, quebrados = [], []
    for ev, arg in HOOK_EVENTS.items():
        nossos = [c for c in comandos[ev] if "delegation-core-hook" in c and arg in c]
        if not nossos:
            faltando.append(ev)
            continue
        exe = nossos[0].split('"')[1] if nossos[0].startswith('"') else nossos[0].split()[0]
        if not Path(exe).exists():
            quebrados.append(f"{ev} -> {exe}")

    if antigos:
        return {"check": "hooks", "status": "warn",
                "detail": f"still registered as copied scripts: {antigos}", "fix": fix}
    if faltando or quebrados:
        partes = ([f"not registered: {faltando}"] if faltando else []) + \
                 ([f"executable missing: {quebrados}"] if quebrados else [])
        return {"check": "hooks", "status": "warn", "detail": "; ".join(partes), "fix": fix}
    return {"check": "hooks", "status": "ok",
            "detail": "SessionStart and SessionEnd run delegation-core-hook"}


def _mesma_pasta(a: Path, b: Path) -> bool:
    """Os dois nomes levam ao mesmo diretorio (outra caixa em disco sem distincao, ou link)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def check_vault_folders(cfg) -> dict:
    """Configured folders must exist, and no case-variant sibling may shadow one."""
    # Vazio, `Path("")` e a pasta atual, que existe: a conferencia rodava nela. Um config.json
    # ilegivel cai nos padroes, e o padrao de vault_path e vazio (medido em 13/12/2026: o
    # doctor dizia "configured but absent" das pastas do padrao, procuradas no cwd).
    # "." (ou "./") tambem: e a pasta atual do processo, e a escrita no vault ja o recusa
    # (raiz_vault._vazio); o doctor dizia ok e cada escrita respondia erro.
    if str(Path(str(cfg.vault_path or "").strip())) == ".":
        return {"check": "vault_folders", "status": "error",
                "detail": "vault_path is empty or '.' in config.json",
                "fix": "delegation-core setup"}
    vault = cfg.vault
    if not vault.is_dir():
        return {"check": "vault_folders", "status": "error",
                "detail": f"vault path does not exist: {vault}",
                "fix": "delegation-core setup"}

    configured = {f: (vault / f) for f in cfg.vault_folders}
    missing = [f for f, p in configured.items() if not p.is_dir()]

    lowered = {f.lower(): f for f in cfg.vault_folders}
    shadows = []
    for child in sorted(p for p in vault.iterdir() if p.is_dir()):
        if child.name.startswith(".") or child.name in _VAULT_INTERNAL:
            continue
        canonical = lowered.get(child.name.lower())
        if canonical and child.name != canonical:
            # Disco sem distincao de caixa (o padrao do APFS e do NTFS): `Reference/` no disco e a
            # propria `reference/` do config. O reindex e a listagem entram por `vault / "reference"`
            # e leem as notas; nao ha sombra. Medido em 29/12/2026 num diretorio casefold: o doctor
            # dizia "1 note(s) invisible to search" de uma nota que a listagem devolvia, e mandava
            # remover "the stray directory", que ali e a pasta configurada.
            if _mesma_pasta(child, vault / canonical):
                continue
            n = len(list(child.rglob("*.md")))
            shadows.append(f"{child.name}/ shadows {canonical}/ ({n} note(s) invisible to search)")

    if shadows:
        return {"check": "vault_folders", "status": "error",
                "detail": "; ".join(shadows),
                "fix": "move the notes into the configured folder and remove the stray directory"}
    if missing:
        return {"check": "vault_folders", "status": "warn",
                "detail": f"configured but absent: {missing}",
                "fix": "they are created on first write; remove them from vault_folders if unwanted"}
    return {"check": "vault_folders", "status": "ok",
            "detail": f"{len(configured)} folder(s) present, no case-variant shadows"}


def check_config_keys(config_file: Path | None = None) -> dict:
    """Chave do config.json que nao e campo do Config.

    `Config.load` descarta essas chaves em silencio. Medido em 04/11/2026 no
    servidor gss: `llama_parallel` estava no config.json e nao existia como
    campo, entao a opcao nao valia e ninguem era avisado. Um erro de digitacao
    (`llama_ctxx`) tem o mesmo efeito.
    """
    import difflib
    import json

    from .config import CONFIG_FILE, Config, conferir_tipos

    caminho = Path(config_file) if config_file is not None else CONFIG_FILE
    if not caminho.exists():
        return {"check": "config_keys", "status": "ok", "detail": "sem config.json (valores padrao)"}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8-sig"))
        if not isinstance(dados, dict):
            raise ValueError("a raiz nao e um objeto")
    except (OSError, ValueError) as e:
        return {"check": "config_keys", "status": "warn",
                "detail": f"{caminho.name} ilegivel ({e}); o daemon sobe com os valores padrao",
                "fix": f"corrigir o JSON de {caminho}"}
    campos = list(Config.__dataclass_fields__)
    soltas = sorted(k for k in dados if k not in Config.__dataclass_fields__)
    _, trocas = conferir_tipos(dados)
    if not soltas and trocas:
        return {"check": "config_keys", "status": "warn", "detail": "valor de tipo errado: " + "; ".join(trocas),
                "fix": f"corrigir o valor em {caminho} (true/false e numeros sem aspas)"}
    if not soltas:
        return {"check": "config_keys", "status": "ok", "detail": f"{len(dados)} chaves, todas conhecidas"}
    partes = []
    for k in soltas:
        perto = difflib.get_close_matches(k, campos, n=1, cutoff=0.8)
        partes.append(f"{k} (quis dizer {perto[0]}?)" if perto else k)
    return {"check": "config_keys", "status": "warn",
            "detail": "chaves ignoradas pelo Config: " + ", ".join(partes)
            + ("; valor de tipo errado: " + "; ".join(trocas) if trocas else ""),
            "fix": f"remover ou corrigir em {caminho}; chave desconhecida nao vale e nao da erro"}


#: Enderecos em que so esta maquina alcanca o daemon.
_SO_ESTA_MAQUINA = ("localhost", "::1")


def _host_de_laco(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    return h in _SO_ESTA_MAQUINA or h.startswith("127.")


def check_network_exposure(cfg) -> dict:
    """Daemon escutando fora do laco.

    O `config.py` diz que `server_host` fica no laco e que o token e uma guarda contra outros
    processos LOCAIS, nao isolamento de rede. Mas a chave aceita `0.0.0.0`, e ate aqui ninguem
    avisava do que isso abre. Medido em 27/11/2026 num servidor com `server_host: 0.0.0.0`,
    `tool_policies` vazio e um token so: as portas respondiam pela rede Wi-Fi, e uma chamada a
    `dag_run` executou um comando de shell com a conta do daemon, sem aprovacao. Quem tem o
    token nessa rede tem um terminal na maquina.
    """
    from .governanca import politica_efetiva

    host = str(getattr(cfg, "server_host", "") or "")
    if _host_de_laco(host):
        return {"check": "network_exposure", "status": "ok",
                "detail": f"server_host {host}: only this machine reaches the daemon"}
    acao, _origem = politica_efetiva(getattr(cfg, "tool_policies", None) or {}, "", "dag_run")
    partes = [f"server_host {host}: other machines can reach the daemon over plain HTTP"]
    if acao == "allow":
        partes.append("dag_run (runs shell commands as the daemon's user) is allowed for every client")
    else:
        partes.append(f"dag_run is {acao}")
    if not (getattr(cfg, "client_tokens", None) or {}):
        partes.append("one shared token for every client")
    return {"check": "network_exposure", "status": "warn", "detail": "; ".join(partes),
            "fix": "set server_host back to 127.0.0.1 and reach the daemon through an SSH tunnel or a "
                   "private network; if it must stay exposed, close the port in the firewall for the "
                   "networks that do not need it and run: delegation-core policy set '*' dag_run block"}


def check_graph_extra() -> dict:
    try:
        import tree_sitter  # noqa: F401
        import tree_sitter_python  # noqa: F401
    except Exception as e:
        return {"check": "graph_extra", "status": "warn",
                "detail": f"code-graph pipeline unavailable ({type(e).__name__}: {e})",
                "fix": 'pip install "delegation-core[graph]"'}
    return {"check": "graph_extra", "status": "ok", "detail": "tree-sitter parsers importable"}


def check_engine_mode(cfg) -> dict:
    if cfg.is_agent_mode:
        return {"check": "engine_mode", "status": "ok",
                "detail": "agent: no local model is loaded; generation is delegated"}
    missing = []
    # Campo vazio conta como ausente: `Path("")` e a pasta atual e existe. Um config.json
    # ilegivel cai nos padroes (engine_mode "local", binario e modelo vazios), e o doctor
    # dizia "binary and model present" (medido em 13/12/2026).
    binario = str(cfg.llama_binary or "").strip()
    if not binario or not Path(binario).expanduser().exists():
        missing.append(f"llama_binary {binario or '(empty)'}")
    modelo = str(cfg.llama_model or "").strip()
    modelo_ok = bool(modelo) and (Path(modelo).expanduser().exists() or (
        # mlx_lm aceita um id do Hugging Face e baixa na primeira subida.
        cfg.motor_e_mlx and modelo.count("/") == 1))
    if not modelo_ok:
        missing.append(f"llama_model {modelo or '(empty)'}")
    if missing:
        return {"check": "engine_mode", "status": "error",
                "detail": f"engine_mode={cfg.engine_mode} but missing: {', '.join(missing)}",
                "fix": 'set engine_mode to "agent", or fix the paths in config.json'}
    detalhe = f"{cfg.engine_mode} ({'mlx' if cfg.motor_e_mlx else 'llama.cpp'}): binary and model present"
    if cfg.engine_mode == "local":
        # Nao e defeito, e escolha de quem quer tudo offline. Mas o efeito nao e
        # obvio: toda busca passa por um resumo de modelo menor que o agente.
        detalhe += ("; every search_vault summary is written by the local model "
                    "(hybrid returns the sources for the agent to read)")
    return {"check": "engine_mode", "status": "ok", "detail": detalhe}


#: Dias sem nova carga a partir dos quais uma fonte ingerida e dada como parada.
DIAS_FONTE_PARADA = 14
#: Parcela de erros na ultima carga a partir da qual ela e dada como falha.
TAXA_ERRO_FONTE = 0.25


def check_ingest_registry(agora=None, dias_parada: int = DIAS_FONTE_PARADA) -> dict:
    """Cada fonte ingerida ainda existe, foi carregada faz pouco e carregou bem?

    O check antigo so via se o caminho existia. Uma pasta parada ha 36 dias, com
    791 erros na ultima carga, passava como `ok` e o material novo nunca entrava
    no indice. Fonte parada nao e erro de ninguem, e silencio: so aparece aqui.
    """
    from datetime import datetime

    agora = agora or datetime.now()
    reg_path = CONFIG_DIR / "ingested_sources.json"
    if not reg_path.exists():
        return {"check": "ingest_registry", "status": "ok", "detail": "no external folders ingested"}
    try:
        registry = json.loads(reg_path.read_text(encoding="utf-8"))
    except Exception as e:
        return {"check": "ingest_registry", "status": "warn",
                "detail": f"registry unreadable: {e}", "fix": f"delete {reg_path}"}
    gone = [p for p in registry if not Path(p).exists()]
    if gone:
        return {"check": "ingest_registry", "status": "warn",
                "detail": f"{len(gone)} ingested path(s) no longer exist: {gone[:3]}",
                "fix": "ingest_forget(<path>) to drop their rows from the index"}

    paradas, com_erro, sem_data = [], [], 0
    for caminho, info in registry.items():
        if not isinstance(info, dict) or not info.get("last_indexed"):
            sem_data += 1
            continue
        try:
            dias = (agora - datetime.fromisoformat(str(info["last_indexed"]))).days
        except ValueError:
            sem_data += 1
            continue
        if dias > dias_parada:
            paradas.append((dias, caminho))
        erros = int(info.get("error_count") or 0)
        total = erros + int(info.get("indexed_count") or 0) + int(info.get("skipped_unchanged_count") or 0)
        if erros and total and erros / total >= TAXA_ERRO_FONTE:
            com_erro.append((erros, total, caminho))

    if paradas or com_erro:
        partes = []
        if paradas:
            dias, caminho = max(paradas)
            partes.append(f"{len(paradas)} source(s) not re-ingested for more than {dias_parada} days "
                          f"(oldest: {caminho}, {dias} days)")
        if com_erro:
            erros, total, caminho = max(com_erro)
            partes.append(f"{len(com_erro)} source(s) failing on the last load "
                          f"(worst: {caminho}, {erros} errors of {total} files)")
        return {"check": "ingest_registry", "status": "warn", "detail": "; ".join(partes),
                "fix": "delegation-core ingest --configured  (or add the folder to ingest_sources "
                       "and schedule it); read the errors with ingest_status()"}

    detalhe = f"{len(registry)} ingested path(s), all still present and recently loaded"
    if sem_data:
        detalhe += f"; {sem_data} sem data de carga (rebuilt from the index)"
    return {"check": "ingest_registry", "status": "ok", "detail": detalhe}


#: Bytes que o CLAUDE.md global (com seus imports) pode somar antes do aviso.
#: 16 KB sao uns 4 mil tokens, carregados antes de a pessoa escrever qualquer coisa.
LIMITE_CONTEXTO_BYTES = 16_000


def _imports_do_claude_md(texto: str, base: Path) -> list[Path]:
    """Os `@caminho` que ficam sozinhos no inicio de uma linha, como o Claude Code os le."""
    achados = []
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha.startswith("@") or len(linha) < 2 or " " in linha:
            continue
        alvo = Path(linha[1:]).expanduser()
        achados.append(alvo if alvo.is_absolute() else base / alvo)
    return achados


def check_context_weight(claude_md: Path | None = None,
                         limite_bytes: int = LIMITE_CONTEXTO_BYTES) -> dict:
    """Quanto o ~/.claude/CLAUDE.md carrega em toda sessao, contando os `@imports`.

    O guia do produto importado inteiro tinha 40 KB num Mac e 47 KB em outra
    maquina: uns 10 mil tokens disputando atencao antes da primeira pergunta.
    Medir e a unica forma de a pessoa saber, porque o arquivo parece pequeno:
    o peso esta no que ele aponta.
    """
    raiz = claude_md or (Path.home() / ".claude" / "CLAUDE.md")
    if not raiz.is_file():
        return {"check": "context_weight", "status": "ok",
                "detail": f"{raiz} not found, nothing is loaded from it"}
    vistos: dict[Path, int] = {}

    def percorre(arquivo: Path, fundo: int):
        try:
            arquivo = arquivo.resolve()
            if arquivo in vistos or fundo > 5 or not arquivo.is_file():
                return
            texto = arquivo.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        vistos[arquivo] = len(texto.encode("utf-8"))
        for alvo in _imports_do_claude_md(texto, arquivo.parent):
            percorre(alvo, fundo + 1)

    percorre(raiz, 0)
    total = sum(vistos.values())
    maiores = sorted(vistos.items(), key=lambda kv: kv[1], reverse=True)[:3]
    resumo = ", ".join(f"{a.name} {b / 1000:.0f} KB" for a, b in maiores)
    detalhe = f"{total / 1000:.0f} KB loaded every session through {raiz.name} ({resumo})"
    if total <= limite_bytes:
        return {"check": "context_weight", "status": "ok", "detail": detalhe}
    do_guia = any(a.name == "AGENT_GUIDE.md" and a.parent == CONFIG_DIR.resolve() for a in vistos)
    fix = (f"import {CONFIG_DIR / 'AGENT_GUIDE_CURTO.md'} instead of AGENT_GUIDE.md in {raiz}; "
           "the full guide stays on disk for consultation"
           if do_guia else f"shorten what {raiz} imports; keep the long reference outside it")
    return {"check": "context_weight", "status": "warn", "detail": detalhe, "fix": fix}


def check_graph_registry(cfg) -> dict:
    reg = cfg.graphs_registry_path
    if not reg.exists():
        return {"check": "graph_registry", "status": "ok", "detail": "no graphs built"}
    try:
        registry = json.loads(reg.read_text(encoding="utf-8"))
    except Exception as e:
        return {"check": "graph_registry", "status": "warn",
                "detail": f"registry unreadable: {e}", "fix": f"delete {reg}"}
    gone = [n for n, e in registry.items() if not Path(e.get("source_path", "")).exists()]
    untracked = [n for n, e in registry.items() if e.get("node_count") and "vault_paths" not in e]
    if gone or untracked:
        bits = []
        if gone:
            bits.append(f"source gone: {gone}")
        if untracked:
            bits.append(f"built before vault_paths tracking (a rebuild cannot clean them): {untracked}")
        return {"check": "graph_registry", "status": "warn", "detail": "; ".join(bits),
                "fix": "graph_build(..., force=true) to refile, or delete the stale entry"}
    return {"check": "graph_registry", "status": "ok",
            "detail": f"{len(registry)} graph(s), all sources present and tracked"}


#: The metadata filters search_vault puts on a query, copied from search()'s own
#: branches. A scope that cannot be queried is a scope that answers nothing,
#: however healthy the counts look. is_external is the *string* "true": that is
#: what ingest writes and what search queries; the boolean matches no row and
#: would make this probe pass without testing anything.
_SCOPE_FILTERS = ({"kind": "note"}, {"kind": "generated"}, {"is_external": "true"})


#: Probe body, run in a child process. See check_index_integrity for why.
_PROBE_SOURCE = """
import json, sys, warnings
warnings.filterwarnings("ignore")
import chromadb

path, name, filters = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
client = chromadb.PersistentClient(
    path=path, settings=chromadb.Settings(anonymized_telemetry=False))
# No embedding_function: this must not pull BGE into memory just to probe.
collection = client.get_collection(name=name)
dimension = collection._model.dimension or 0
if not dimension:
    print(json.dumps({"empty": True}))
    raise SystemExit(0)

probe = [1.0] + [0.0] * (dimension - 1)
broken = []
for where in filters:
    try:
        collection.query(query_embeddings=[probe], n_results=1, where=where)
    except Exception as e:
        broken.append(f"{where}: {type(e).__name__}: {e}")
print(json.dumps({"broken": broken, "count": collection.count()}))
"""


def sondar_indice(cfg, timeout: int = 120) -> dict:
    """Roda a sonda num processo filho. {completed, sinal} ou {timeout: True}.

    `sinal` e o numero do sinal que matou o filho, ou None. E a unica leitura
    que `recuperacao` faz daqui: morte por sinal ao abrir e a condicao que ela
    conserta, e nenhuma outra resposta desta sonda justifica uma quarentena.
    """
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _PROBE_SOURCE, str(cfg.chroma_path),
             cfg.collection_name, json.dumps(list(_SCOPE_FILTERS))],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=timeout, **sem_janela(),
        )
    except subprocess.TimeoutExpired:
        return {"timeout": True, "sinal": None}
    sinal = -completed.returncode if completed.returncode < 0 else None
    # No Windows nao ha sinal: a violacao de acesso sai como o codigo NTSTATUS
    # 0xC0000005. Sem isto a recuperacao automatica nunca dispararia la.
    if sinal is None and completed.returncode in _NTSTATUS_DE_CRASH:
        sinal = 11
    return {"completed": completed, "sinal": sinal}


#: Codigos de saida do Windows para processo morto por violacao de acesso ou
#: estouro de pilha, sem e com sinal (a mesma palavra lida como int32).
_NTSTATUS_DE_CRASH = frozenset({0xC0000005, 0xC00000FD, -1073741819, -1073741571})


#: A busca exata guarda a matriz inteira de vetores em memoria, no daemon e em todo processo
#: que abre o indice. Medido em 09/10/2026 (vetores de 1024 dimensoes, esta maquina, v0.16.0+):
#: com 400 mil trechos a abertura a frio leva 4,4 s, o processo ocupa 1,9 GB e a busca leva
#: 27 ms; a memoria cresce em linha reta com o numero de trechos. Acima deste numero o
#: custo deixa de ser desprezivel, e o aviso diz isso antes de virar surpresa.
LIMITE_DE_LINHAS_PARA_AVISO = 500_000


def aviso_de_escala_do_indice(linhas: int, dim: int = 1024) -> str:
    """Texto do aviso quando o indice e grande o bastante para a busca exata pesar, ou ''."""
    if linhas < LIMITE_DE_LINHAS_PARA_AVISO:
        return ""
    gb = linhas * dim * 4 / 1e9
    return (f"A busca exata guarda a matriz de vetores inteira em memoria (cerca de {gb:.1f} GB aqui, "
            f"por processo que abre o indice). Medido: com 400 mil trechos, abertura a frio de 4 s, "
            f"1,9 GB e 27 ms por busca; cresce em linha reta.")


def _check_indice_sqlite(cfg, nome: str) -> dict:
    """Com o indice SQLite, o dano que o Chroma tem (segmentos HNSW sem linha,
    FTS divergente) nao existe; o que se verifica e a integridade do SQLite."""
    arquivo = cfg.sqlite_path / "indice.db"
    if not arquivo.exists():
        return {"check": nome, "status": "ok", "detail": "no sqlite index built yet"}
    if nome != "index_integrity":
        return {"check": nome, "status": "skip",
                "detail": "does not apply to the sqlite index (single transactional store)"}
    try:
        from .indice_sqlite import ClienteSqlite
        cliente = ClienteSqlite(cfg.sqlite_path)
        try:
            veredito = cliente.verificar()
            linhas = sum(c.count() for c in cliente.list_collections())
            dims = [int(d) for (d,) in cliente._conexao().execute("SELECT dim FROM colecoes") if d]
            dim_media = max(dims) if dims else 1024
        finally:
            cliente.close()
    except Exception as e:
        return {"check": nome, "status": "warn", "detail": f"sqlite index unreadable ({e})",
                "fix": "delegation-core reindex --force"}
    if veredito != "ok":
        return {"check": nome, "status": "warn",
                "detail": f"PRAGMA integrity_check: {veredito[:200]}",
                "fix": "delegation-core reindex --force"}
    aviso = aviso_de_escala_do_indice(linhas, dim_media)
    if aviso:
        return {"check": nome, "status": "warn", "detail": f"sqlite index ok, {linhas} chunks. {aviso}",
                "fix": "docs/indice-sqlite.md, secao Limites: quantizar os vetores ou usar sqlite-vec"}
    return {"check": nome, "status": "ok", "detail": f"sqlite index ok, {linhas} chunks"}


def check_index_location(cfg) -> dict:
    """O indice mora numa pasta que um cliente de nuvem sincroniza?

    Um dos dois Macs com indice danificado em 29/09/2026 tinha o vault, e com ele
    o `.chroma_bge`, dentro do OneDrive. Sincronizacao que copia, trava ou
    substitui arquivos do SQLite e do HNSW por baixo de um processo que os tem
    abertos e causa conhecida de dano, e nada avisava.
    """
    from .config import caminho_local_do_indice, em_pasta_sincronizada
    if not em_pasta_sincronizada(cfg.index_dir):
        return {"check": "index_location", "status": "ok",
                "detail": f"index at {cfg.index_dir}, outside any synced folder"}
    return {"check": "index_location", "status": "warn",
            "detail": f"index at {cfg.index_dir} is inside a cloud-synced folder; "
                      "sync touching the database under an open process damages it",
            "fix": "with the daemon stopped: delegation-core recover-index "
                   f"--index-path {caminho_local_do_indice()} (the index is rebuilt "
                   "there from the vault and the ingest sources)"}


def check_index_integrity(cfg) -> dict:
    """Ask the index the question that breaks, rather than inspecting its files.

    A filtered query is the only authoritative test. Comparing ids between
    chroma.sqlite3 and the vector segment looks rigorous and is not: records live
    in memory until Chroma flushes them, so a healthy server with pending writes
    is indistinguishable from a corrupt index, and ``index_metadata.pickle`` (the
    obvious place to read ids from) is a legacy artifact that current Chroma does
    not create for new collections at all.

    **The probe runs in a child process because it can take the interpreter with
    it.** Opening a PersistentClient and querying it segfaulted the whole CLI
    (SIGSEGV, exit 139) on a live index after a bulk ingest; the coredump showed
    unbounded recursion inside chromadb_rust_bindings. It reproduced on a copy
    with no other process running, so it was the index state rather than
    contention, but the state was never narrowed further. The obvious suspect,
    a deep pending write log, was ruled out: a rebuild passed the same depth and
    opened normally.

    That is unresolved, and it is the point. A diagnostic that dies on a condition
    it cannot explain is worse than no diagnostic, and this one runs right after
    loading data, which is when the condition appeared. In a child process the
    same crash becomes an answer.
    """
    if cfg.usa_sqlite:
        return _check_indice_sqlite(cfg, 'index_integrity')
    if not (cfg.chroma_path / "chroma.sqlite3").exists():
        return {"check": "index_integrity", "status": "ok", "detail": "no index built yet"}

    sonda = sondar_indice(cfg)
    if sonda.get("timeout"):
        return {"check": "index_integrity", "status": "warn",
                "detail": "index did not answer within 120s",
                "fix": "delegation-core reindex --force"}
    completed = sonda["completed"]

    if sonda["sinal"] is not None:
        # What was measured on the one occurrence, and nothing beyond it: every
        # newly opened client died on this index while the running server kept
        # answering from memory, `reindex --force` died the same way without
        # touching a row, and a fresh path worked normally. The cause was never
        # established: a deep pending write log looked responsible and was not:
        # a rebuild reproduced that depth and opened fine. So describe the
        # symptom and the exit, and claim no more than that.
        return {"check": "index_integrity", "status": "error",
                "detail": f"opening the index crashed the probe (signal "
                          f"{sonda['sinal']}): every new process that opens it "
                          "will crash the same way; a running server keeps working from "
                          "memory",
                "fix": "a server already running keeps answering from memory, so do "
                       "not restart it in a hurry; when ready, stop it and run "
                       "delegation-core recover-index, which moves this index aside so "
                       "the daemon rebuilds it on its next start (a daemon that crashes "
                       "opening it does this by itself). reindex --force crashes on "
                       "this state"}
    if completed.returncode != 0:
        tail = (completed.stderr or "").strip().splitlines()
        return {"check": "index_integrity", "status": "warn",
                "detail": f"index unreadable ({tail[-1] if tail else 'no output'})",
                "fix": "delegation-core reindex --force"}

    try:
        result = json.loads(completed.stdout.strip().splitlines()[-1])
    except Exception:
        return {"check": "index_integrity", "status": "skip",
                "detail": "probe returned nothing parseable"}

    if result.get("empty"):
        return {"check": "index_integrity", "status": "skip",
                "detail": "collection has no vectors yet"}

    if result["broken"]:
        return {"check": "index_integrity", "status": "error",
                "detail": "scope-filtered search fails: " + "; ".join(result["broken"]),
                "fix": "delegation-core reindex --force, then restart the MCP server "
                       "(it holds the old index in memory and will not re-read disk)"}

    return {"check": "index_integrity", "status": "ok",
            "detail": f"{result['count']} row(s), every search scope answers"}


def _e_backup_de_indice(pasta: Path) -> bool:
    """`update` e `index-migrate` guardam o indice anterior como `.chroma_bge-backup-<data>`."""
    return "-backup-" in pasta.name


def _pastas_de_indice_abandonadas(cfg) -> list[Path]:
    """Todo `.chroma*` do vault que nao e o indice do Chroma em uso."""
    if not (cfg.vault and cfg.vault.is_dir()):
        return []
    em_uso = cfg.chroma_path.resolve()
    return [p for p in cfg.vault.glob(".chroma*") if p.is_dir() and p.resolve() != em_uso]


def _descreve_abandonadas(abandonadas: list[Path]) -> tuple[list[str], str | None]:
    """Texto do aviso e remedio. Backup e rede de seguranca, nao lixo: o aviso diz qual
    pasta e qual, e o remedio padrao nao a apaga (um colega, em 15/10/2026, recebeu
    "1 diretorio de indice legado" sem saber que era o backup que ele mesmo fizera, e o
    `--clean-orphans` o teria apagado junto com a possibilidade de voltar atras)."""
    backups = [d for d in abandonadas if _e_backup_de_indice(d)]
    legados = [d for d in abandonadas if not _e_backup_de_indice(d)]
    detalhes, remedios = [], []
    if legados:
        detalhes.append(f"{len(legados)} abandoned legacy index directory(ies): "
                        + ", ".join(d.name for d in legados))
        remedios.append("run: delegation-core doctor --clean-orphans")
    if backups:
        detalhes.append(f"{len(backups)} index backup(s) kept from update/index-migrate "
                        "(not removed by --clean-orphans): " + ", ".join(d.name for d in backups))
        remedios.append("once you no longer need to roll back: "
                        "delegation-core doctor --clean-orphans --include-backups")
    return detalhes, "; ".join(remedios) or None


def _tamanho_mb(pastas: list[Path]) -> float:
    total = 0
    for d in pastas:
        try:
            total += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        except Exception:
            pass
    return total / (1024 * 1024)


def check_orphan_segments(cfg) -> dict:
    """Detect segment directories left behind on disk when collections were recreated."""
    if cfg.usa_sqlite:
        return _check_indice_sqlite(cfg, 'orphan_segments')
    chroma_dir = cfg.chroma_path
    db_path = chroma_dir / "chroma.sqlite3"

    abandoned_dirs = _pastas_de_indice_abandonadas(cfg)

    if not db_path.exists():
        if abandoned_dirs:
            detalhes, remedio = _descreve_abandonadas(abandoned_dirs)
            return {
                "check": "orphan_segments",
                "status": "warn",
                "detail": f"{'; '.join(detalhes)} ({_tamanho_mb(abandoned_dirs):.1f} MB)",
                "fix": remedio,
            }
        return {"check": "orphan_segments", "status": "ok", "detail": "no chroma database found"}

    try:
        import sqlite3
        with sqlite3.connect(db_path) as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM segments")
            valid_ids = {row[0] for row in cur.fetchall()}
    except Exception as e:
        return {"check": "orphan_segments", "status": "warn",
                "detail": f"could not query segments table: {e}"}

    dirs = [d for d in chroma_dir.iterdir() if d.is_dir() and not d.name.startswith(".")]
    orphans = [d for d in dirs if d.name not in valid_ids]

    if not orphans and not abandoned_dirs:
        return {"check": "orphan_segments", "status": "ok",
                "detail": "no orphan segment directories on disk"}

    size_mb = _tamanho_mb(orphans + abandoned_dirs)
    details = []
    remedios = []
    if orphans:
        details.append(f"{len(orphans)} orphan segment directory(ies)")
        remedios.append("run: delegation-core doctor --clean-orphans")
    detalhes_abandonadas, remedio_abandonadas = _descreve_abandonadas(abandoned_dirs)
    details += detalhes_abandonadas
    if remedio_abandonadas:
        remedios.append(remedio_abandonadas)
    return {
        "check": "orphan_segments",
        "status": "warn",
        "detail": f"{'; '.join(details)} ({size_mb:.1f} MB)",
        "fix": "; ".join(dict.fromkeys(remedios)),
    }


def clean_orphan_segments(cfg, include_backups: bool = False) -> int:
    """Remove orphan segment directories on disk that are not referenced in SQLite.

    Backups do indice (`.chroma_bge-backup-<data>`, feitos por `update` e `index-migrate`)
    ficam de fora: sao o caminho de volta, e quem os apaga so percebe quando precisa
    deles. Passe `include_backups=True` para remove-los de proposito.
    """
    import shutil
    import sqlite3
    removed = 0

    chroma_dir = cfg.chroma_path
    for d in _pastas_de_indice_abandonadas(cfg):
        if _e_backup_de_indice(d) and not include_backups:
            continue
        try:
            shutil.rmtree(d)
            removed += 1
        except Exception:
            pass

    db_path = chroma_dir / "chroma.sqlite3"
    if db_path.exists():
        try:
            with sqlite3.connect(db_path) as conn:
                cur = conn.cursor()
                cur.execute("SELECT id FROM segments")
                valid_ids = {row[0] for row in cur.fetchall()}
            dirs = [d for d in chroma_dir.iterdir() if d.is_dir() and not d.name.startswith(".")]
            orphans = [d for d in dirs if d.name not in valid_ids]
            for o in orphans:
                try:
                    shutil.rmtree(o)
                    removed += 1
                except Exception:
                    pass
        except Exception:
            pass
    return removed


def documentos_com_nul(db_path) -> int | None:
    """Quantos documentos guardados no ChromaDB tem um NUL no texto (so leitura).

    E o que corrompe o FTS5 do Chroma na hora de gravar (ver `texto_indexavel`).
    `None` quando o banco nao deixa contar: o check segue sem a informacao."""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            return con.execute(
                "SELECT COUNT(*) FROM embedding_metadata WHERE key='chroma:document' "
                "AND instr(CAST(string_value AS BLOB), x'00') > 0").fetchone()[0]
        finally:
            con.close()
    except Exception:
        return None


def check_fts_integrity(cfg) -> dict:
    """Check whether Chroma SQLite FTS5 fulltext search table is healthy or malformed."""
    if cfg.usa_sqlite:
        return _check_indice_sqlite(cfg, 'fts_integrity')
    db_path = cfg.chroma_path / "chroma.sqlite3"
    if not db_path.exists():
        return {"check": "fts_integrity", "status": "ok", "detail": "no chroma database found"}
    try:
        import sqlite3
        with sqlite3.connect(db_path) as conn:
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='embedding_fulltext_search'")
            if not cur.fetchall():
                return {"check": "fts_integrity", "status": "ok", "detail": "no full-text search table"}
            cur.execute("INSERT INTO embedding_fulltext_search(embedding_fulltext_search) VALUES('integrity-check')")
    except Exception as e:
        com_nul = documentos_com_nul(db_path)
        causa = ""
        if com_nul:
            causa = (f" {com_nul} stored document(s) contain a NUL character, which is what "
                     "corrupts this index when it is written (measured 26/10/2026, chromadb "
                     "1.5.9): after the rebuild, re-ingest their sources with --force on a "
                     "version that strips it, or the index corrupts again on the next ingest.")
        return {
            "check": "fts_integrity",
            "status": "error",
            "detail": f"full-text search index is corrupt: {e}.{causa}",
            "fix": "stop the daemon first (delegation-core service stop), run: delegation-core doctor --rebuild-fts, then delegation-core service start",
        }
    com_nul = documentos_com_nul(db_path)
    if com_nul:
        return {
            "check": "fts_integrity",
            "status": "warn",
            "detail": f"full-text search index is healthy, but {com_nul} stored document(s) contain a "
                      "NUL character; writing one corrupts it",
            "fix": "update delegation-core (the fix strips the NUL before indexing), then re-ingest "
                   "the sources of those documents with --force",
        }
    return {"check": "fts_integrity", "status": "ok", "detail": "full-text search index is healthy"}


def rebuild_fts(cfg) -> bool:
    """Rebuild the Chroma SQLite FTS5 index from the documents table."""
    db_path = cfg.chroma_path / "chroma.sqlite3"
    if not db_path.exists():
        return False
    try:
        import sqlite3
        with sqlite3.connect(db_path) as conn:
            cur = conn.cursor()
            cur.execute("INSERT INTO embedding_fulltext_search(embedding_fulltext_search) VALUES('rebuild')")
            conn.commit()
        return True
    except Exception:
        return False


def check_local_fallback(cfg) -> dict:
    """A sentinela `no_auto_reindex` e o fallback em processo, juntos.

    `allow_local_index_fallback` tem default `True` e trabalha em par com essa
    sentinela: quem cria o arquivo esta dizendo "nao reindexe sozinho", em geral
    porque quer que o daemon seja o unico escritor do indice. Mas o default `True`
    faz o fallback em processo voltar sozinho pelo outro caminho: uma CLI que nao
    encontra o daemon abre o proprio ChromaDB e carrega o proprio BGE.

    Numa maquina com placa unica isso e a contencao que a v0.11 eliminou, e numa
    com o daemon no ar e o segundo escritor e a corrupcao latente do indice. As
    duas configuracoes sao legitimas isoladas; juntas quase sempre nao sao o que
    a pessoa quis dizer, e nada avisava.
    """
    sentinela = CONFIG_DIR / "no_auto_reindex"
    if not sentinela.exists():
        return {"check": "local_fallback", "status": "ok",
                "detail": "no sentry file; automatic reindex is allowed"}
    if not getattr(cfg, "allow_local_index_fallback", True):
        return {"check": "local_fallback", "status": "ok",
                # Dizia "the daemon is the only writer, consistently". Essas
                # duas configuracoes governam o caminho de FALLBACK -- uma CLI
                # que NAO ALCANCA o daemon -- e nao dizem nada sobre um comando
                # que nunca tenta o daemon. Em 04/09/2026 quatro comandos
                # escreviam por fora e este check estava verde. Quem confere a
                # propriedade que a frase antiga prometia e check_index_writers.
                "detail": "sentry present and local fallback off: a CLI that "
                          "cannot reach the daemon will not open the index "
                          "itself"}
    return {
        "check": "local_fallback", "status": "warn",
        "detail": (f"{sentinela.name} says do not reindex automatically, but "
                   "allow_local_index_fallback is on, so a CLI that cannot reach "
                   "the daemon still opens its own index and loads its own BGE"),
        "fix": 'set "allow_local_index_fallback": false in config.json, or remove '
               f"{sentinela}",
    }



def _caminho_do_cli():
    """Onde mora o cli.py DESTA instalacao. Separado para o teste apontar noutro.

    Derivado do proprio arquivo e nao de `from . import cli`, que era a metade
    artificial de um ciclo: `cli` importa `doctor` para RODAR o doctor, que e a
    direcao natural, e `doctor` importava `cli` so para saber ONDE o arquivo
    esta. Dependencia de localizacao, nao de comportamento, e os dois moram no
    mesmo pacote.

    O ciclo nao derrubava nada porque os dois imports eram tardios, dentro de
    funcao, que e o contorno classico. Contorno funcionando nao e ausencia de
    problema: nenhum dos dois modulos podia ser entendido nem testado sem o
    outro existir.

    Importar `cli` aqui tambem custava caro sem precisar: ele puxa a arvore de
    subcomandos inteira so para que alguem leia um `__file__`.
    """
    return Path(__file__).with_name("cli.py")


def check_index_writers() -> dict:
    """Todo comando de CLI que abre o indice passa pelo daemon?

    Existe porque `check_local_fallback` respondia essa pergunta sem te-la
    verificado. A frase dele era "the daemon is the only writer, consistently",
    e o que ele conferia eram duas chaves de configuracao que governam o caminho
    de fallback. Rodado nesta maquina em 04/09/2026 o doctor devolveu 10 ok e 0
    avisos enquanto `note write`, `note update`, `relink` e `graph build`
    abriam o ChromaDB no proprio processo, com o daemon segurando o mesmo
    arquivo -- medido com lsof.

    Le o `cli.py` da INSTALACAO, e nao do repositorio, que e o que torna o check
    util: pega uma instalacao desatualizada, ou remendada a mao, onde um comando
    ainda escreve por fora. `tests/test_cli_delega_escrita.py` guarda a mesma
    propriedade no repo, na hora de escrever o codigo; este guarda na maquina
    de quem instalou.

    Um `cli.py` que nao pode ser lido responde "nao da para saber" e nao "ok":
    e a regra que este proprio check nasceu para consertar.
    """
    import ast

    #: Isentos, com o motivo medido. Espelha _ISENTOS do teste do repo.
    isentos = {"cmd_note_read", "cmd_note_list", "cmd_doctor"}
    caminho = _caminho_do_cli()
    try:
        fonte = caminho.read_text(encoding="utf-8")
        arvore = ast.parse(fonte)
    except Exception as e:
        return {"check": "index_writers", "status": "warn",
                "detail": f"could not read the installed CLI at {caminho} ({e}), "
                          "so whether every command routes through the daemon is "
                          "unknown"}

    linhas = fonte.splitlines()
    faltando = []
    for no in ast.walk(arvore):
        if not (isinstance(no, ast.FunctionDef) and no.name.startswith("cmd_")):
            continue
        corpo = "\n".join(linhas[no.lineno - 1: no.end_lineno])
        if "VaultManager(" not in corpo or no.name in isentos:
            continue
        if "_delegate(" not in corpo:
            faltando.append(no.name)

    if faltando:
        return {
            "check": "index_writers", "status": "warn",
            "detail": (f"{len(faltando)} CLI command(s) open the index in their own "
                       f"process without asking the daemon: {', '.join(sorted(faltando))}. "
                       "With the daemon up that is a second writer on the same "
                       "SQLite file, and a second copy of the embedding model."),
            "fix": "upgrade this installation: delegation-core update",
        }
    return {"check": "index_writers", "status": "ok",
            "detail": "every CLI command that opens the index routes through the daemon"}


def check_gpu_visivel(cfg) -> dict:
    """A placa existe na maquina e esta escondida deste processo?

    Nascida de um caso real, medido em 26/09/2026. O drop-in de systemd
    `cpu-embeddings.conf` poe `CUDA_VISIBLE_DEVICES=` vazio no daemon para tirar
    o BGE-m3 da placa, e o `llama-server` e processo FILHO do daemon, entao foi
    junto. Confirmado em `/proc/<pid>/environ`.

    | | |
    |---|---|
    | geracao do modelo local | 5,5 tokens/s |
    | CPU do llama-server | 986% |
    | GPU em uso | 656 MiB de 16311 |

    E o comentario do proprio drop-in diz que a intencao era o contrario: llama
    com offload total na placa, BGE fora.

    **Nada falhava**, e por isso e checagem de doctor e nao erro: o modelo
    respondia, so devagar. E a mesma classe das outras seis checagens daqui,
    cada uma nascida de algo que passou despercebido.

    Aviso e nao erro, de proposito: esconder a placa pode ser decisao
    deliberada de quem so tem CPU disponivel, e um `doctor` que sai com codigo
    1 por causa disso derrubaria cron alheio.
    """
    if not dispositivos.placa_existe_na_maquina():
        return {"check": "gpu_visivel", "status": "ok",
                "detail": "nenhuma placa NVIDIA nesta maquina; nada a esconder"}

    # O que importa e o ambiente do DAEMON, e nao o deste processo. Rodando
    # pela CLI, a primeira versao desta checagem dizia "visivel" enquanto o
    # daemon estava cego, porque olhava a si mesma. Medido em 26/09/2026: o
    # daemon tinha CUDA_VISIBLE_DEVICES vazia e o `doctor` da CLI reportava ok.
    onde = "neste processo"
    escondida = dispositivos.placa_escondida_por_ambiente()
    for pid in dispositivos.pids_do_daemon():
        no_daemon = dispositivos.placa_escondida_no_pid(pid)
        if no_daemon is not None:
            escondida, onde = no_daemon, f"no daemon (pid {pid})"
            break

    if not escondida:
        return {"check": "gpu_visivel", "status": "ok",
                "detail": f"a placa esta visivel {onde}"}

    quem = "o encoder" if cfg.is_agent_mode else "o encoder e o llama-server"
    return {
        "check": "gpu_visivel", "status": "warn",
        "detail": (f"ha placa nesta maquina, mas CUDA_VISIBLE_DEVICES esta vazia "
                   f"{onde}: {quem} rodam em CPU, e todo processo filho herda isso"),
        "fix": ('para por SO o encoder na CPU, use embed_device="cpu" no '
                "config.json e remova o drop-in de systemd que esvazia "
                "CUDA_VISIBLE_DEVICES"),
    }


def check_grafo_desatualizado(cfg) -> dict:
    """Grafo construido antes de commits que a fonte recebeu depois.

    Nascida de um caso medido em 26/09/2026. O grafo do `delegation-core`
    tinha sido construido em 06/08 e a fonte recebera commits ate 24/09:

    | | nos | arestas |
    |---|---|---|
    | grafo no vault, de 06/08 | 2.121 | 4.574 |
    | codigo de hoje | 6.140 | 11.143 |

    A base quase **triplicou**, e 122 artigos indexados no vault descreviam a
    versao de agosto, respondendo buscas com estrutura que nao existe mais.

    Nada falha nesse estado, que e por isso que e checagem de doctor: os
    artigos estao la, legiveis, indexados e errados.

    So repositorio git e checado. Pasta sem `.git` nao tem como dizer quando
    mudou de forma confiavel, e mtime de arquivo muda por copia, por backup e
    por editor sem nada ter mudado de verdade: acusar com base nisso daria
    aviso falso, que e pior que nao avisar.

    Aviso e nunca erro: grafo velho e comum e as vezes deliberado, como uma
    base de referencia congelada de proposito.
    """
    reg = cfg.graphs_registry_path
    if not reg.exists():
        return {"check": "grafo_desatualizado", "status": "ok", "detail": "no graphs built"}
    try:
        registry = json.loads(reg.read_text(encoding="utf-8"))
    except Exception as e:
        return {"check": "grafo_desatualizado", "status": "warn",
                "detail": f"graph registry unreadable: {e}"}

    velhos = []
    if not isinstance(registry, dict):
        return {"check": "grafo_desatualizado", "status": "warn", "detail": "graph registry is not a JSON object"}
    for nome, info in registry.items():
        info = info if isinstance(info, dict) else {}
        fonte = Path(str(info.get("source_path") or ""))
        construido = str((info or {}).get("built_at") or "")[:10]
        # Subpasta de repositorio e worktree (em que `.git` e arquivo) tambem tem historico: quem diz e o git.
        if not construido or not info.get("source_path") or not fonte.is_dir():
            continue
        # Na subpasta, so o que mexe nela; `--first-parent` conta o merge pela data em que chegou ao ramo.
        so_a_pasta = [] if (fonte / ".git").exists() else ["--first-parent", "--", "."]
        try:
            r = subprocess.run(
                ["git", "-C", str(fonte), "log", "-1", "--format=%cd", "--date=short", *so_a_pasta],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, **sem_janela())
            ultimo = r.stdout.strip()
        except Exception:
            continue
        if ultimo and ultimo > construido:
            notas = len((info or {}).get("vault_paths") or [])
            velhos.append(f"{nome} (built {construido}, commits ate {ultimo}, {notas} notas)")

    if not velhos:
        return {"check": "grafo_desatualizado", "status": "ok",
                "detail": f"{len(registry)} graph(s), nenhum atras da sua fonte"}
    return {
        "check": "grafo_desatualizado", "status": "warn",
        "detail": f"{len(velhos)} grafo(s) atras da fonte: {velhos[:3]}",
        "fix": "graph_build(force=true) para refazer; as notas do vault descrevem a versao antiga",
    }


def check_devices(cfg, tem_cuda=None) -> dict:
    """Onde roda cada modelo, e se os dois vao disputar a mesma placa.

    Os dois na GPU funcionam, mas o arbitro (gpu.py) alterna: cada busca depois
    de uma geracao recarrega o BGE, e cada geracao depois de uma busca recarrega
    o modelo. Numa placa de 16 GB os dois nao cabem juntos.
    """
    from .embeddings import detect_device
    from .engine import llama_device

    embed = (getattr(cfg, "embed_device", "auto") or "auto").strip().lower()
    if embed == "auto":
        embed = detect_device() if tem_cuda is None else ("cuda" if tem_cuda() else "cpu")
    modelo = llama_device(cfg)
    if cfg.is_agent_mode:
        modelo_desc = "nenhum (modo agente)"
    else:
        modelo_desc = modelo
    detail = f"embeddings: {embed} · modelo local: {modelo_desc}"
    disputa = (embed == "cuda" and not cfg.is_agent_mode and modelo != "cpu")
    if disputa:
        return {"check": "devices", "status": "warn",
                "detail": detail + "; os dois disputam a GPU e se alternam nela",
                "fix": 'ponha um na CPU: "embed_device": "cpu" (o BGE perde pouco) '
                       'ou "llama_device": "cpu"'}
    return {"check": "devices", "status": "ok", "detail": detail}


def check_embed_backend(cfg) -> dict:
    """Em que o BGE roda, e se o Mac Apple Silicon esta no caminho certo.

    No Apple Silicon o BGE deve rodar pelo llama.cpp, ao lado do MLX: o torch em
    MPS e o caminho que ja derrubou o daemon (DC-47). "auto" so escolhe o
    llama.cpp quando ele esta pronto, entao um Mac atualizado sem o preparo
    continua no torch; este check diz isso em vez de deixar passar.
    """
    import platform

    from . import embed_llama
    from .embeddings import resolver_backend

    pedido = (getattr(cfg, "embed_backend", "auto") or "auto").strip().lower()
    efetivo = resolver_backend(cfg)
    detail = f"embeddings: {efetivo} (embed_backend={pedido})"
    if efetivo == "llamacpp" and not embed_llama.configurado(cfg):
        return {"check": "embed_backend", "status": "error",
                "detail": detail + "; llama-server ou GGUF nao encontrado",
                "fix": "delegation-core embed-llama setup"}
    if efetivo == "torch" and platform.system() == "Darwin" and platform.machine() == "arm64":
        return {"check": "embed_backend", "status": "warn",
                "detail": detail + "; o BGE esta no torch/MPS, ao lado do modelo local",
                "fix": "delegation-core embed-llama setup (o indice e o mesmo, sem reindexar)"}
    return {"check": "embed_backend", "status": "ok", "detail": detail}


def check_session_transcripts(cfg, home: Path | None = None, agora: float | None = None) -> dict:
    """Conversas dos clientes desta maquina sem transcricao no vault, ou mais novas que a transcricao.

    O gancho de fim de sessao so roda quando a sessao fecha por bem, e o de inicio exporta o que ficou parado.
    Aqui aparece o que sobrou dos dois. A conferencia e de `sessoes_sem_transcricao` e vale para a maquina em
    que o doctor roda.
    """
    from . import sessoes_sem_transcricao as sst
    from .hooks.session_export import CONFIG_PATH, ID_DO_VAULT, VISTAS, erro_do_registro, transcript_mode

    nome = "session_transcripts"
    modo = transcript_mode({nome: getattr(cfg, nome, None) or {}})
    if modo != "automatic":
        return {"check": nome, "status": "skip",
                "detail": f"transcript capture is {modo}: sessions are not exported on their own"}
    sessoes = sst.pasta_de_sessoes(Path(cfg.vault), getattr(cfg, "vault_folders", None))
    try:
        r = sst.conferir(sessoes, home, agora)
    except sst.SemAcesso as e:
        return {"check": nome, "status": "warn",
                "detail": f"could not read {sessoes}, so no session was checked and none is exported at session "
                          f"start: {e}",
                "fix": "give access back to the path named above; if the sessions folder was never created, create it"}
    # O teste e feito agora; o estado da ultima conferencia vale quando a gravacao falhou so nela.
    erro = erro_do_registro()
    erro = type(erro).__name__ if erro is not None else sst.ler_estado(home).get("sem_registro")
    if erro:
        registro = CONFIG_PATH.with_name(VISTAS)
        return {"check": nome, "status": "warn",
                "detail": f"could not write the record of the transcripts already seen ({registro} or "
                          f"{sessoes.parent / ID_DO_VAULT}): {erro}. No stopped session is exported at session start "
                          "until it can be written, because a transcript deleted meanwhile would come back",
                "fix": "make both files and their folders writable; the next session start tries again"}
    partes, faltam = [], []
    for cliente, rotulo in sst.CLIENTES.items():
        c = r[cliente]
        if c is None:
            continue
        partes.append(f"{rotulo}: {c['conversas']} conversations, {len(c['sem_nota'])} without a transcript, "
                      f"{len(c['nota_velha'])} newer than their transcript, {c['em_uso']} in use"
                      + (f", {len(c['removidas'])} deleted, moved or renamed (not exported again)" if c["removidas"] else "")
                      + (f", {c['sem_leitura']} with a transcript that could not be read" if c["sem_leitura"] else ""))
        faltam += [f"{i['nota']} (idle {i['parada_ha_s'] // 3600} h)" for i in c["sem_nota"] + c["nota_velha"]]
    if not partes:
        return {"check": nome, "status": "ok",
                "detail": "no Claude Code or Codex conversations under this user's home (this check only sees "
                          "the clients of the machine it runs on)"}
    if not faltam:
        return {"check": nome, "status": "ok", "detail": "; ".join(partes)}
    return {"check": nome, "status": "warn",
            "detail": "; ".join(partes) + ". " + ", ".join(faltam[:5]) + (" ..." if len(faltam) > 5 else ""),
            "fix": "the session-start hook exports stopped sessions on its own; to do it now, "
                   f"`{sys.executable} -m delegation_core.sessoes_sem_transcricao --exportar` (without the flag "
                   "it only lists)"}


def run_all(cfg) -> dict:
    """Run every check. Returns {status, counts, checks[]} with the worst status on top."""
    checks = []
    for nome, checar in (
        ("engine_mode", lambda: check_engine_mode(cfg)),
        ("devices", lambda: check_devices(cfg)),
        ("embed_backend", lambda: check_embed_backend(cfg)),
        ("vault_folders", lambda: check_vault_folders(cfg)),
        ("hooks", lambda: check_hooks()),
        ("graph_extra", lambda: check_graph_extra()),
        ("config_keys", lambda: check_config_keys()),
        ("network_exposure", lambda: check_network_exposure(cfg)),
        ("ingest_registry", lambda: check_ingest_registry()),
        ("context_weight", lambda: check_context_weight()),
        ("graph_registry", lambda: check_graph_registry(cfg)),
        ("orphan_segments", lambda: check_orphan_segments(cfg)),
        ("fts_integrity", lambda: check_fts_integrity(cfg)),
        ("index_integrity", lambda: check_index_integrity(cfg)),
        ("index_location", lambda: check_index_location(cfg)),
        ("local_fallback", lambda: check_local_fallback(cfg)),
        ("index_writers", lambda: check_index_writers()),
        ("gpu_visivel", lambda: check_gpu_visivel(cfg)),
        ("grafo_desatualizado", lambda: check_grafo_desatualizado(cfg)),
        ("session_transcripts", lambda: check_session_transcripts(cfg)),
    ):
        try:
            checks.append(checar())
        except Exception as e:  # noqa: BLE001 - uma checagem quebrada nao pode derrubar o doctor
            checks.append({"check": nome, "status": "warn",
                           "detail": f"could not run: {type(e).__name__}: {e}"})
    # Os sistemas do enriquecimento (busca hibrida, OCR, agenda, alertas,
    # historico) degradam em silencio por desenho; o doctor e onde aparecem.
    # Modulo proprio: some sem tocar nas checagens acima.
    try:
        from .doctor_enriquecimento import todas
        checks.extend(todas(cfg))
    except Exception as e:  # noqa: BLE001 - uma checagem quebrada nao pode derrubar o doctor
        checks.append({"check": "enrichment_checks", "status": "warn", "detail": f"could not run: {e}"})
    try:
        from .doctor_paperclip import todas as _paperclip
        checks.extend(_paperclip(cfg))
    except Exception as e:  # noqa: BLE001
        checks.append({"check": "paperclip_checks", "status": "warn", "detail": f"could not run: {e}"})
    counts = {s: sum(1 for c in checks if c["status"] == s)
              for s in ("ok", "warn", "error", "skip")}
    overall = "error" if counts["error"] else "warn" if counts["warn"] else "ok"
    return {"status": overall, "counts": counts, "checks": checks}
