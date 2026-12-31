"""Conversas do Claude Code e do Codex desta maquina sem transcricao no vault, ou com uma mais velha que elas.

O gancho de fim de sessao (hooks/session_export.py) so roda quando o cliente fecha a sessao por bem. Queda
de energia, aplicativo reiniciado ou sessao que segue aberta deixam a conversa sem nota, ou com a nota de
uma exportacao anterior, e nada avisa: numa instalacao medida em 22/12/2026 eram 15 transcricoes.

A conferencia vale para a maquina em que roda: ela le as conversas do usuario desta maquina
(`~/.claude/projects/*/<id>.jsonl` e `~/.codex/sessions/**/rollout-*-<id>.jsonl`) e a copia do vault que
esta maquina enxerga. Num servidor que so hospeda o daemon nao ha conversa nenhuma para conferir.

    python -m delegation_core.sessoes_sem_transcricao             lista o que falta, sem gravar nada
    python -m delegation_core.sessoes_sem_transcricao --exportar  passa as sessoes paradas pela funcao do
                                                                  gancho de fim de sessao
    python -m delegation_core.sessoes_sem_transcricao --exportar <id> [<id> ...]
                                                                  so estas, tambem as que alguem tirou
    python -m delegation_core.sessoes_sem_transcricao --em-segundo-plano
                                                                  o que o gancho de inicio de sessao dispara

Ninguem precisa rodar isso: o gancho de inicio de sessao abre a conferencia noutro processo (`disparar`) e
volta na hora. Ela exporta o que parou, anota o que sobrou em `~/.delegation_core/sessoes-sem-transcricao.json`,
e o resumo de inicio de sessao mostra uma linha quando sobrou algo. A regra que isso garante: sessao parada ha
mais de EM_USO_S tem a transcricao em dia a partir do inicio de sessao seguinte nesta maquina. Com a captura
em `off` ou `manual` nada e exportado nem avisado.

Transcricao que alguem apagou ou moveu nao volta sozinha: `~/.delegation_core/sessoes-vistas.jsonl` guarda os
ids das notas ja vistas ou gravadas em cada pasta de sessoes, e a que sumiu dela fica de fora.

So biblioteca padrao e modulos deste pacote que tambem so usam ela, como os ganchos.
"""
from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

#: Quanto o arquivo da conversa pode ser mais novo que a exportacao sem que valha a pena abri-lo: o
#: cliente ainda escreve nele depois que o gancho roda. Medido em 22/12/2026 em 65 sessoes do Claude Code
#: com nota: 39 sem diferenca, 22 ate 5 s, 3 ate 60 s e 1 com 216 min. Essa ultima nao tinha fala nova
#: (31 na nota, 31 na conversa): o cliente acrescenta registros que nao sao fala (titulo, custo, ponte)
#: horas depois. Por isso, passada a tolerancia, o que decide e o numero de falas.
TOLERANCIA_S = 120.0

#: Conversa escrita ha menos que isto esta em uso: a transcricao dela ainda vai ser gravada no fim.
EM_USO_S = 3600.0

#: Entre uma conferencia em segundo plano e a seguinte. O gancho dispara uma a cada inicio de sessao, e
#: varias sessoes abertas em seguida nao repetem o trabalho.
INTERVALO_S = 600.0

#: Quanto uma conferencia em segundo plano pode gastar exportando. O que nao coube fica para a seguinte,
#: que nesse caso nao espera o intervalo.
PRAZO_S = 120.0

#: O que a ultima conferencia em segundo plano achou, em ~/.delegation_core. Lido pelo resumo de inicio de sessao.
ESTADO = "sessoes-sem-transcricao.json"

#: Os clientes cujas sessoes o gancho de fim de sessao exporta, com o nome que o usuario le.
CLIENTES = {"claude": "Claude Code", "codex": "Codex"}

_ID_DE_SESSAO = re.compile(r"^[0-9a-f]{8}(-|$)")
_ID_DO_CODEX = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
_EXPORTADA_EM = re.compile(r"^exported_at:\s*[\"']?(\S+?)[\"']?\s*$", re.M)
_NOME_DE_TRANSCRICAO = re.compile(r"transcript-([0-9a-f]{8}).*\.md$")
_ID_NA_NOTA = re.compile(r"^session_id:[ \t]*[\"']?(.+?)[\"']?[ \t]*$", re.M)
_FALAS_NA_NOTA = re.compile(r"^messages:\s*(\d+)\s*$", re.M)


def pasta_de_sessoes(vault: Path, pastas: list | None) -> Path:
    """A pasta de sessoes do vault, na caixa em que esta configurada (como o gancho resolve)."""
    for pasta in pastas or []:
        if isinstance(pasta, str) and pasta.strip().lower() == "sessions":
            return vault / pasta.strip()
    return vault / "Sessions"


class SemAcesso(Exception):
    """A pasta de sessoes, ou o registro das notas ja vistas, nao pode ser lida: nao da para dizer o que falta."""


def _da_nota(nota: Path) -> tuple[float, int | None]:
    """(quando a nota foi exportada, quantas falas ela tem), do frontmatter que o gancho escreve.

    Sem `exported_at` (hora local), vale a data do arquivo; sem `messages`, None. Nota ilegivel: OSError.
    """
    with nota.open(encoding="utf-8", errors="ignore") as f:
        cab = f.read(2000)
    m = _FALAS_NA_NOTA.search(cab)
    falas = int(m.group(1)) if m else None
    m = _EXPORTADA_EM.search(cab)
    if m:
        try:
            return datetime.fromisoformat(m.group(1)).timestamp(), falas
        except (ValueError, OverflowError, OSError):
            pass
    return nota.stat().st_mtime, falas


def _nomes_da_nota(ident: str) -> tuple[str, str]:
    """Os dois nomes que `_destino` da a nota de uma sessao: com os 8 primeiros do id e com o id inteiro."""
    return f"transcript-{ident[:8]}.md", f"transcript-{re.sub(r'[^A-Za-z0-9_-]', '_', ident)}.md"


def _nota_de(sessoes: Path, nomes: set[str], ident: str) -> tuple[Path, bool]:
    """(a nota desta sessao, se ela existe em `nomes`, a listagem da pasta). Nota ilegivel: OSError."""
    from .hooks.session_export import _destino

    curto, inteiro = _nomes_da_nota(ident)
    if curto in nomes:
        with (sessoes / curto).open("rb") as f:
            f.read(1)  # `_destino` trata a nota que nao se le como se fosse desta sessao
        nota = _destino(sessoes, ident)
        return nota, nota.name in nomes
    return (sessoes / inteiro, True) if inteiro in nomes else (sessoes / curto, False)


def _transcricoes_noutras_pastas(sessoes: Path) -> dict[str, list[Path]]:
    """{8 primeiros do id: notas} das transcricoes do vault fora da pasta de sessoes, com as pastas ocultas:
    a lixeira guarda a nota esquecida com o nome que ela tinha."""
    achadas: dict[str, list[Path]] = {}
    for raiz, _, arquivos in os.walk(sessoes.parent):
        if Path(raiz) == sessoes:
            continue
        for nome in arquivos:
            m = _NOME_DE_TRANSCRICAO.search(nome)
            if m:
                achadas.setdefault(m.group(1), []).append(Path(raiz) / nome)
    return achadas


def _e_da_sessao(nota: Path, ident: str) -> bool:
    try:
        with nota.open(encoding="utf-8", errors="ignore") as f:
            dono = _ID_NA_NOTA.search(f.read(4000))
    except OSError:
        dono = None
    return dono.group(1) == ident if dono else nota.name in _nomes_da_nota(ident)


def _falas(conversa: Path) -> int:
    """Quantas falas o gancho exportaria desta conversa, contadas pelo leitor do proprio gancho.

    Contada de outro jeito, uma conversa em que as duas contas nao batessem seria exportada de novo a cada
    conferencia."""
    from .hooks import session_export

    return len(session_export._parse_transcript(str(conversa)))


def _conversas_do_claude(home: Path):
    """(id, arquivo) de cada `.jsonl` de topo em ~/.claude/projects/*/. Subagentes ficam em subpastas."""
    raiz = home / ".claude" / "projects"
    if not raiz.is_dir():
        return None
    return [(p.stem, p) for p in sorted(raiz.glob("*/*.jsonl")) if _ID_DE_SESSAO.match(p.stem)]


def _conversas_do_codex(home: Path):
    """(id, arquivo) de cada sessao em ~/.codex/sessions/AAAA/MM/DD/rollout-<data>-<id>.jsonl.

    O id e o do fim do nome, o mesmo do `session_meta` e o que o gancho recebe: a nota e
    `transcript-<8 do id>.md`, como a do Claude Code.
    """
    raiz = home / ".codex" / "sessions"
    if not raiz.is_dir():
        return None
    achadas = []
    for p in sorted(raiz.rglob("rollout-*.jsonl")):
        m = _ID_DO_CODEX.search(p.stem)
        if m:
            achadas.append((m.group(1), p))
    return achadas


def _conferir(conversas, sessoes: Path, nomes: set[str], vistas: set[str], noutras, agora: float) -> dict:
    saida = {"conversas": 0, "em_dia": 0, "em_uso": 0, "sem_leitura": 0, "sem_nota": [], "nota_velha": [],
             "removidas": [], "com_nota": []}
    for ident, arquivo in conversas:
        try:
            escrita = arquivo.stat().st_mtime
        except OSError:
            continue
        try:
            # O nome pode ter o id inteiro, quando os 8 primeiros sao tambem de outra sessao.
            nota, existe = _nota_de(sessoes, nomes, ident)
            exportada, na_nota = _da_nota(nota) if existe else (0.0, None)
        except OSError:
            saida["conversas"] += 1
            saida["sem_leitura"] += 1  # ha uma nota ali e ela nao se le: nem falta, nem se grava por cima
            continue
        item = {"id": ident, "conversa": str(arquivo), "nota": nota.name,
                "parada_ha_s": round(max(0.0, agora - escrita))}
        if existe:
            saida["conversas"] += 1
            saida["com_nota"].append(ident)
            atraso = escrita - exportada
            if atraso <= TOLERANCIA_S:
                saida["em_dia"] += 1
                continue
            if na_nota is not None:
                # O arquivo mudou depois da nota. So e atraso se ha fala que a nota nao tem.
                na_conversa = _falas(arquivo)
                if na_conversa <= na_nota:
                    saida["em_dia"] += 1
                    continue
                item = {**item, "falas_na_nota": na_nota, "falas_na_conversa": na_conversa}
            if agora - escrita < EM_USO_S:
                saida["em_uso"] += 1
            else:
                saida["nota_velha"].append({**item, "atraso_s": round(atraso)})
            continue
        if ident not in vistas and not _falas(arquivo):
            continue  # nada a exportar: nao e conversa que falta
        saida["conversas"] += 1
        if ident in vistas or any(_e_da_sessao(p, ident) for p in noutras().get(ident[:8], ())):
            saida["removidas"].append(item)
        elif agora - escrita < EM_USO_S:
            saida["em_uso"] += 1
        else:
            saida["sem_nota"].append(item)
    return saida


def conferir(sessoes: Path, home: Path | None = None, agora: float | None = None) -> dict:
    """Confere as conversas do Claude Code e do Codex desta maquina contra as notas em `sessoes`.

    Por cliente, `None` se ele nao tem conversas aqui, ou: `conversas` (as que tem o que exportar),
    `em_dia`, `em_uso` (escritas ha menos de EM_USO_S, ainda sem nota atual), `sem_leitura` (a nota existe e
    nao se le), `sem_nota`, `nota_velha` e `removidas` (listas de `{id, conversa, nota, parada_ha_s[, atraso_s,
    falas_na_nota, falas_na_conversa]}`) e `com_nota` (ids). A nota esta atrasada quando a conversa tem mais
    falas que o `messages` dela; sem `messages`, decide a data.

    `removidas` sao as que alguem tirou da pasta: a nota ja foi vista ou gravada aqui e nao esta mais, ou esta
    noutra pasta do vault (a lixeira entre elas). Nada e gravado sobre elas: a nota que volta e contada de novo.

    Com a pasta de sessoes ausente ou ilegivel, levanta SemAcesso: uma pasta que nao montou nao pode ser lida
    como uma pasta em que tudo foi apagado.
    """
    from .hooks.session_export import notas_vistas

    home = home or Path.home()
    agora = time.time() if agora is None else agora
    claude, codex = _conversas_do_claude(home), _conversas_do_codex(home)
    if claude is None and codex is None:
        return {"claude": None, "codex": None}
    try:
        nomes = set(os.listdir(sessoes))
        vistas = notas_vistas(sessoes)
    except OSError as e:
        raise SemAcesso(f"{type(e).__name__}: {e}") from e
    noutras = functools.cache(lambda: _transcricoes_noutras_pastas(sessoes))  # so varre o vault se precisar
    return {
        "claude": None if claude is None else _conferir(claude, sessoes, nomes, vistas, noutras, agora),
        "codex": None if codex is None else _conferir(codex, sessoes, nomes, vistas, noutras, agora),
    }


def pedido_de_exportacao(item: dict) -> str:
    """O JSON que o gancho de fim de sessao recebe do cliente, montado para uma conversa parada.

    O `cwd` vem do primeiro registro que o traz: no Claude Code ele esta no registro, no Codex dentro do
    `payload` do `session_meta`.
    """
    cwd = ""
    try:
        with Path(item["conversa"]).open(encoding="utf-8", errors="ignore") as f:
            for linha in f:
                if '"cwd"' in linha:
                    try:
                        obj = json.loads(linha)
                    except ValueError:
                        continue
                    dentro = obj.get("payload") if isinstance(obj, dict) else None
                    cwd = str((obj.get("cwd") if isinstance(obj, dict) else "")
                              or (dentro.get("cwd") if isinstance(dentro, dict) else "") or "")
                    if cwd:
                        break
    except OSError:
        pass
    return json.dumps({"transcript_path": item["conversa"], "session_id": item["id"], "cwd": cwd})


def _mais_completa_por_ultimo(itens: list[dict]) -> list[dict]:
    """A mesma sessao em duas pastas de projeto vai para a mesma nota, e a ultima exportada e a que fica: a de mais
    falas vai por ultimo. A mais curta nao sai da lista, porque vale se a exportacao da outra falhar."""
    por_nota: dict[str, list[dict]] = {}
    for item in itens:
        por_nota.setdefault(item["nota"], []).append(item)
    return [i for g in por_nota.values()
            for i in (g if len(g) == 1 else sorted(g, key=lambda x: _falas(Path(x["conversa"]))))]


def exportar_pendentes(sessoes: Path, home: Path | None = None, agora: float | None = None,
                       parar=None, falhas: list | None = None) -> list[str]:
    """Exporta as sessoes paradas do Claude Code e do Codex que estao sem nota ou com a nota atrasada.

    Chama `session_export.main`, a funcao do gancho de fim de sessao, e so ela: a nota e reescrita
    inteira, com o filtro de segredos, e nenhum outro passo do fim de sessao roda. O gancho grava no
    vault do config.json dele. Sessao em uso fica para o gancho. Devolve os nomes das notas pedidas; quem
    confere se foram gravadas e uma nova `conferir`. `parar()` verdadeiro interrompe o lote entre uma sessao
    e outra. A reindexacao e pedida uma vez, no fim, e so se algo foi exportado (o gancho a pediria a cada
    sessao).

    A sessao em que o gancho levanta excecao nao para o lote: fica fora das pedidas, entra em `falhas`
    como `(nota, excecao)` quando a lista e passada, e as seguintes sao exportadas. Sem isso, uma conversa
    que o gancho nao le parava todas as outras em toda conferencia, e o estado nem era gravado.

    A transcricao que alguem apagou ou moveu (`removidas`) fica de fora. Com a pasta de sessoes sem acesso,
    `conferir` levanta SemAcesso; se ela some no meio do lote, o lote para, porque o gancho criaria outra.

    So com a captura em `automatic`. Em `off` o gancho nao grava nada. Em `manual` ele grava uma sessao
    por autorizacao de uso unico (`capture_next_session`): chamado aqui, gastaria com uma sessao parada
    qualquer a autorizacao que o usuario deixou para a proxima que fechar.
    """
    from .hooks import session_export

    if session_export.transcript_mode(session_export._load_config()) != "automatic":
        return []
    achado = conferir(sessoes, home, agora)
    session_export.lembrar_notas(sessoes, [i for c in achado.values() if c is not None
                                           for i in c["com_nota"] + [r["id"] for r in c["removidas"]]])
    pedidas = []
    for cliente in CLIENTES:
        do_cliente = achado[cliente] or {"sem_nota": [], "nota_velha": []}
        for item in _mais_completa_por_ultimo(do_cliente["sem_nota"] + do_cliente["nota_velha"]):
            if (parar is not None and parar()) or not sessoes.is_dir():
                break
            try:
                session_export.main(pedido_de_exportacao(item), client=cliente, reindexar=False)
            except Exception as e:  # noqa: BLE001 - uma conversa que o gancho nao le nao para as outras
                if falhas is not None:
                    falhas.append((item["nota"], e))
                continue
            pedidas.append(item["nota"])
    if pedidas:
        session_export._trigger_reindex()
    return pedidas


def _arquivo_de_estado(home: Path) -> Path:
    return home / ".delegation_core" / ESTADO


def ler_estado(home: Path | None = None) -> dict:
    """O que a ultima conferencia em segundo plano gravou; {} se nunca rodou ou o arquivo nao se le."""
    try:
        dados = json.loads(_arquivo_de_estado(home or Path.home()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


def _no_intervalo(estado: dict, agora: float) -> bool:
    """Se a ultima conferencia e recente o bastante para nao repetir. A que parou pelo prazo nao conta."""
    if estado.get("interrompida"):
        return False
    try:
        return 0 <= agora - float(estado.get("conferido_em") or 0) < INTERVALO_S
    except (TypeError, ValueError, OverflowError):
        return False


def em_segundo_plano(home: Path | None = None, relogio=time.time) -> dict | None:
    """A conferencia que o gancho de inicio de sessao dispara: exporta o que parou e anota o que sobrou.

    Devolve o estado gravado, ou None quando nao rodou: outra esta em andamento (trava de arquivo, sem
    espera), a ultima foi ha menos de INTERVALO_S, nao ha vault configurado, ou a pasta de sessoes esta ausente
    ou ilegivel (nada e exportado nem anotado, e a proxima sessao tenta de novo). Gasta ate PRAZO_S
    exportando. Com a captura em `off` ou `manual` nao exporta e grava o estado sem pendencias: quem
    desligou a captura nao recebe aviso de transcricao que falta.

    `faltam` e o que continua sem nota em dia depois da exportacao: por cliente, `[{nota, parada_ha_s}]`.
    So sobra o que o gancho nao conseguiu exportar ou o que nao coube no prazo. `falharam`, quando ha, traz
    `[{nota, erro}]` das sessoes em que o gancho levantou excecao, com o tipo dela: este processo roda
    solto, sem saida de erro, e e so aqui que o motivo fica.
    """
    from .hooks import session_export
    from .arquivos_json import gravar_json
    from .locking import TravaIndisponivel, arquivo_travado

    home = home or Path.home()
    arq = _arquivo_de_estado(home)
    try:
        with arquivo_travado(arq, espera=0):
            agora = relogio()
            if _no_intervalo(ler_estado(home), agora):
                return None
            cfg = session_export._load_config()
            vault = Path(str(cfg.get("vault_path") or "")).expanduser()
            if not cfg.get("vault_path") or not vault.is_dir():
                return None
            sessoes = pasta_de_sessoes(vault, cfg.get("vault_folders"))
            estado: dict = {"conferido_em": agora, "modo": session_export.transcript_mode(cfg),
                            "exportadas": [], "faltam": {}}
            if estado["modo"] == "automatic":
                fim = agora + PRAZO_S
                falhas: list = []
                estado["exportadas"] = exportar_pendentes(sessoes, home, agora, parar=lambda: relogio() >= fim,
                                                          falhas=falhas)
                if falhas:
                    estado["falharam"] = [{"nota": nota, "erro": type(e).__name__} for nota, e in falhas]
                if relogio() >= fim:
                    estado["interrompida"] = True
                for cliente, c in conferir(sessoes, home, relogio()).items():
                    falta = [] if c is None else c["sem_nota"] + c["nota_velha"]
                    if falta:
                        estado["faltam"][cliente] = [{"nota": i["nota"], "parada_ha_s": i["parada_ha_s"]}
                                                     for i in falta]
            gravar_json(arq, estado)
            return estado
    except (TravaIndisponivel, SemAcesso):
        return None


def disparar(home: Path | None = None, relogio=time.time) -> bool:
    """Abre a conferencia em segundo plano noutro processo e volta sem esperar por ele.

    E o passo do gancho de inicio de sessao, entao o custo aqui e ler dois arquivos pequenos e abrir um
    processo: nada de conferir conversa nem de tocar no vault. Nao abre processo com a captura fora de
    `automatic` nem dentro do intervalo da ultima conferencia.
    """
    from .hooks import session_export

    if session_export.transcript_mode(session_export._load_config()) != "automatic":
        return False
    if _no_intervalo(ler_estado(home), relogio()):
        return False
    pasta = _arquivo_de_estado(home or Path.home()).parent
    pasta.mkdir(parents=True, exist_ok=True)
    # `-m` poe a pasta corrente na frente dos modulos, e o gancho nasce na pasta do projeto aberto: um json.py de la
    # rodaria no lugar do da biblioteca padrao. `-P` tira essa pasta da busca.
    subprocess.Popen(
        [sys.executable, "-P", "-X", "utf8", "-m", "delegation_core.sessoes_sem_transcricao", "--em-segundo-plano"],
        cwd=pasta,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        **session_export._detached_popen_kwargs(),
    )
    return True


def exportar_pedidas(ids: list[str], home: Path | None = None) -> tuple[list[str], list[str]]:
    """Exporta estas sessoes porque alguem pediu, tambem as removidas: (ids pedidos, ids que nao apontam uma conversa daqui).

    Cada id pode vir inteiro ou so com os primeiros caracteres (8 ou mais). As conversas de uma mesma sessao vao
    da mais curta para a mais completa.
    """
    from .hooks import session_export

    home = home or Path.home()
    pedidas, sem_conversa = [], []
    for pedido in dict.fromkeys(ids):
        achadas = [(cliente, ident, arquivo)
                   for cliente, conversas in (("claude", _conversas_do_claude(home)),
                                              ("codex", _conversas_do_codex(home)))
                   for ident, arquivo in conversas or []
                   if ident == pedido or (len(pedido) >= 8 and ident.startswith(pedido))]
        if len({ident for _, ident, _ in achadas}) != 1:  # nenhuma, ou o comeco e de mais de uma
            sem_conversa.append(pedido)
            continue
        for cliente, ident, arquivo in sorted(achadas, key=lambda a: _falas(a[2])):
            session_export.main(pedido_de_exportacao({"id": ident, "conversa": str(arquivo)}),
                                client=cliente, reindexar=False)
            pedidas.append(ident)
    if pedidas:
        session_export._trigger_reindex()
    return pedidas, sem_conversa


def _main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--em-segundo-plano"]:
        em_segundo_plano()
        return 0
    if args and (args[0] != "--exportar" or any(a.startswith("-") for a in args[1:])):
        print("usage: python -m delegation_core.sessoes_sem_transcricao "
              "[--exportar [<session id> ...] | --em-segundo-plano]")
        return 2
    cfg_path = Path.home() / ".delegation_core" / "config.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        if not isinstance(cfg, dict):
            raise ValueError("not a JSON object")
    except (OSError, ValueError) as e:
        print(f"could not read {cfg_path}: {e}")
        return 2
    vault = Path(str(cfg.get("vault_path") or "")).expanduser()
    if not cfg.get("vault_path") or not vault.is_dir():
        print(f"vault folder not found: {vault}")
        return 2
    sessoes = pasta_de_sessoes(vault, cfg.get("vault_folders"))
    try:
        if args:
            from .hooks import session_export

            modo = session_export.transcript_mode(cfg)
            if modo != "automatic":
                print(f"transcript capture is '{modo}' in {cfg_path}: nothing was exported")
            elif args[1:]:
                pedidas, sem_conversa = exportar_pedidas(args[1:])
                print(f"asked the session-end hook to export {len(pedidas)} session(s)"
                      + (": " + ", ".join(pedidas) if pedidas else ""))
                for i in sem_conversa:
                    print(f"no single conversation on this machine for {i}")
            else:
                falhas: list = []
                pedidas = exportar_pendentes(sessoes, falhas=falhas)
                print(f"asked the session-end hook to export {len(pedidas)} stopped session(s)"
                      + (": " + ", ".join(pedidas) if pedidas else ""))
                for nota, e in falhas:
                    print(f"could not export {nota}: {type(e).__name__}: {e}")
        r = conferir(sessoes)
    except SemAcesso as e:
        print(f"could not read {sessoes}, so nothing was checked or exported: {e}")
        return 2
    faltam = 0
    for cliente, nome in CLIENTES.items():
        c = r[cliente]
        if c is None:
            print(f"{nome}: no conversations on this machine")
            continue
        print(f"{nome}: {c['conversas']} conversations, {c['em_dia']} with a current transcript, "
              f"{c['em_uso']} in use, {len(c['sem_nota'])} without a transcript, "
              f"{len(c['nota_velha'])} newer than their transcript, {len(c['removidas'])} deleted or moved, "
              f"{c['sem_leitura']} with a transcript that could not be read")
        for item in c["sem_nota"] + c["nota_velha"]:
            faltam += 1
            print(f"  {item['nota']}: idle for {item['parada_ha_s'] // 60} min"
                  + (f", {item['falas_na_conversa']} messages against {item['falas_na_nota']} in the transcript"
                     if "falas_na_nota" in item
                     else f", written {item['atraso_s'] // 60} min after the transcript" if "atraso_s" in item
                     else ", no transcript"))
        for item in c["removidas"]:
            print(f"  {item['nota']}: deleted or moved, not exported again; to export it: --exportar {item['id']}")
    return 1 if faltam else 0


if __name__ == "__main__":
    raise SystemExit(_main())
