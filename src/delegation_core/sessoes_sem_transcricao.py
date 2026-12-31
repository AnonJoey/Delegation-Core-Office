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
ids das notas ja vistas ou gravadas em cada vault, e a que sumiu da pasta de sessoes fica de fora. O vault e
reconhecido por um id gravado dentro dele (`.digestao/id-do-vault`), que o acompanha quando muda de nome ou de lugar.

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

from . import __version__

#: Quanto o arquivo da conversa pode ser mais novo que a exportacao sem que valha a pena abri-lo: o
#: cliente ainda escreve nele depois que o gancho roda. Medido em 22/12/2026 em 65 sessoes do Claude Code
#: com nota: 39 sem diferenca, 22 ate 5 s, 3 ate 60 s e 1 com 216 min. Essa ultima nao tinha fala nova
#: (31 na nota, 31 na conversa): o cliente acrescenta registros que nao sao fala (titulo, custo, ponte)
#: horas depois. Por isso, passada a tolerancia, o que decide e o numero de falas. Dentro dela a conversa
#: ainda em uso e dada como em dia sem abrir; a parada tem as falas contadas, porque ninguem mais voltaria a ela.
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

#: As falas ja contadas de cada conversa, em ~/.delegation_core: so e lida de novo a que mudou de tamanho ou data.
CONTAGENS = "sessoes-falas.json"

#: Os clientes cujas sessoes o gancho de fim de sessao exporta, com o nome que o usuario le.
CLIENTES = {"claude": "Claude Code", "codex": "Codex"}

_ID_DE_SESSAO = re.compile(r"^[0-9a-f]{8}(-|$)")
_ID_DO_CODEX = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
_EXPORTADA_EM = re.compile(r"^exported_at:\s*[\"']?(\S+?)[\"']?\s*$", re.M)
_NOME_DE_TRANSCRICAO = re.compile(r"transcript-([0-9a-f]{8}).*\.md$")
_ID_NA_NOTA = re.compile(r"^session_id:[ \t]*[\"']?(.+?)[\"']?[ \t]*$", re.M)
_FALAS_NA_NOTA = re.compile(r"^messages:\s*(\d+)\s*$", re.M)
_E_TRANSCRICAO = re.compile(r"^type:[ \t]*[\"']?session-transcript\b", re.M)


def pasta_de_sessoes(vault: Path, pastas: list | None) -> Path:
    """A pasta de sessoes do vault, na caixa em que esta configurada (como o gancho resolve)."""
    for pasta in pastas or []:
        if isinstance(pasta, str) and pasta.strip().lower() == "sessions":
            return vault / pasta.strip()
    return vault / "Sessions"


class SemAcesso(Exception):
    """A pasta de sessoes, ou o registro das notas ja vistas, nao pode ser lida: nao da para dizer o que falta."""


class SemRegistro(Exception):
    """O registro das notas ja vistas nao pode ser gravado. Exportar assim traria de volta a nota que alguem apagar."""


def _da_nota(nota: Path) -> tuple[float, int | None]:
    """(quando a nota foi exportada, quantas falas ela tem), do frontmatter que o gancho escreve.

    Sem `exported_at`, vale a data do arquivo; o de versao anterior nao tem fuso e e lido no desta maquina; sem `messages`, None. Nota ilegivel: OSError.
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


def _transcricoes_noutro_lugar(sessoes: Path) -> dict[str, list[Path]]:
    """{8 primeiros do id: notas} das transcricoes do vault que nao estao onde o gancho as grava.

    Fora da pasta de sessoes valem pelo nome, com as pastas ocultas: a lixeira guarda a nota esquecida com o nome
    que ela tinha. Na propria pasta, com qualquer outro nome, valem pelo `session_id` do cabecalho."""
    achadas: dict[str, list[Path]] = {}
    for raiz, _, arquivos in os.walk(sessoes.parent):
        if Path(raiz) == sessoes:
            for nome in arquivos:
                dono = _dono_da_transcricao(sessoes / nome) if nome.endswith(".md") else None
                if dono:
                    achadas.setdefault(dono[:8], []).append(sessoes / nome)
            continue
        for nome in arquivos:
            m = _NOME_DE_TRANSCRICAO.search(nome)
            if m:
                achadas.setdefault(m.group(1), []).append(Path(raiz) / nome)
    return achadas


def _dono_da_transcricao(nota: Path) -> str | None:
    """O `session_id` da nota, se ela e uma transcricao que o gancho gravou (o `type` ou a contagem `messages`), e
    nao uma nota que so cita a sessao."""
    try:
        with nota.open(encoding="utf-8", errors="ignore") as f:
            cab = f.read(4000).partition("\n---")[0]
    except OSError:
        return None
    m = _ID_NA_NOTA.search(cab)
    return m.group(1) if m and (_E_TRANSCRICAO.search(cab) or _FALAS_NA_NOTA.search(cab)) else None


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


class _Contagens:
    """`_falas` com memoria em CONTAGENS: contar e ler a conversa inteira, e a parada nao muda mais."""

    def __init__(self, home: Path):
        self.arq = home / ".delegation_core" / CONTAGENS
        self.usadas: dict[str, list] = {}
        self.novas = False
        try:
            dados = json.loads(self.arq.read_text(encoding="utf-8"))
            # Outra versao pode contar de outro jeito.
            self.antes = dados["conversas"] if dados["versao"] == __version__ else {}
        except (OSError, ValueError, KeyError, TypeError):
            self.antes = {}
        if not isinstance(self.antes, dict):
            self.antes = {}

    def __call__(self, conversa: Path) -> int:
        st = conversa.stat()  # antes de ler: a que crescer durante a leitura e contada de novo na proxima
        chave, marca = str(conversa), [st.st_size, st.st_mtime_ns]
        visto = self.usadas.get(chave) or self.antes.get(chave)
        if not (isinstance(visto, list) and visto[:2] == marca and len(visto) == 3 and type(visto[2]) is int):
            visto, self.novas = marca + [_falas(conversa)], True
        self.usadas[chave] = visto
        return visto[2]

    def gravar(self) -> None:
        from .arquivos_json import gravar_json

        if not self.novas:
            return
        try:
            gravar_json(self.arq, {"versao": __version__, "conversas": self.usadas})
        except OSError:
            pass  # sem ela, a conferencia seguinte conta de novo


def _conversas_do_claude(home: Path):
    """(id, arquivo) de cada `.jsonl` de topo em ~/.claude/projects/*/. Subagentes ficam em subpastas."""
    raiz = home / ".claude" / "projects"
    if not raiz.is_dir():
        return None
    return [(p.stem, p) for p in sorted(raiz.glob("*/*.jsonl")) if _ID_DE_SESSAO.match(p.stem)]


def _e_de_subagente(rollout: Path) -> bool:
    """Se o Codex abriu esta conversa sozinho: subagente, revisao, compactacao ou consolidacao de memoria.

    O Codex grava um rollout para cada uma, ao lado dos da pessoa. O `session_meta` da primeira linha diz a origem:
    `source` e um texto ("cli", "exec") na conversa da pessoa e `{"subagent": ...}` ou `{"internal": ...}` nessas,
    e `thread_source` traz o mesmo nas versoes que o gravam (protocol.rs do Codex, lido em 31/12/2026)."""
    try:
        with rollout.open(encoding="utf-8", errors="ignore") as f:
            meta = json.loads(f.readline())["payload"]
        origem = meta.get("source")
        return (isinstance(origem, dict) and bool({"subagent", "internal"} & set(origem))
                or meta.get("thread_source") in ("subagent", "guardian_review", "memory_consolidation"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False


def _conversas_do_codex(home: Path):
    """(id, arquivo) de cada sessao em ~/.codex/sessions/AAAA/MM/DD/rollout-<data>-<id>.jsonl, sem as de subagente.

    O id e o do fim do nome, o mesmo do `session_meta` e o que o gancho recebe: a nota e
    `transcript-<8 do id>.md`, como a do Claude Code.
    """
    raiz = home / ".codex" / "sessions"
    if not raiz.is_dir():
        return None
    achadas = []
    for p in sorted(raiz.rglob("rollout-*.jsonl")):
        m = _ID_DO_CODEX.search(p.stem)
        if m and not _e_de_subagente(p):
            achadas.append((m.group(1), p))
    return achadas


def _conferir(conversas, sessoes: Path, nomes: set[str], vistas: set[str], noutras, agora: float,
              falas=_falas) -> dict:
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
            parada = agora - escrita >= EM_USO_S
            if atraso <= 0 or atraso <= TOLERANCIA_S and (na_nota is None or not parada):
                saida["em_dia"] += 1
                continue
            if na_nota is not None:
                # O arquivo mudou depois da nota. So e atraso se ha fala que a nota nao tem.
                try:
                    na_conversa = falas(arquivo)
                except OSError:
                    continue
                if na_conversa <= na_nota:
                    saida["em_dia"] += 1
                    continue
                item = {**item, "falas_na_nota": na_nota, "falas_na_conversa": na_conversa}
            if not parada:
                saida["em_uso"] += 1
            else:
                saida["nota_velha"].append({**item, "atraso_s": round(atraso)})
            continue
        try:
            if ident not in vistas and not falas(arquivo):
                continue  # nada a exportar: nao e conversa que falta
        except OSError:
            continue  # sumiu ou nao se le: nao ha o que exportar dela
        saida["conversas"] += 1
        if ident in vistas or any(_e_da_sessao(p, ident) for p in noutras().get(ident[:8], ())):
            saida["removidas"].append(item)
        elif agora - escrita < EM_USO_S:
            saida["em_uso"] += 1
        else:
            saida["sem_nota"].append(item)
    return saida


def conferir(sessoes: Path, home: Path | None = None, agora: float | None = None, guardar: bool = False) -> dict:
    """Confere as conversas do Claude Code e do Codex desta maquina contra as notas em `sessoes`.

    Por cliente, `None` se ele nao tem conversas aqui, ou: `conversas` (as que tem o que exportar),
    `em_dia`, `em_uso` (escritas ha menos de EM_USO_S, ainda sem nota atual), `sem_leitura` (a nota existe e
    nao se le), `sem_nota`, `nota_velha` e `removidas` (listas de `{id, conversa, nota, parada_ha_s[, atraso_s,
    falas_na_nota, falas_na_conversa]}`) e `com_nota` (ids). A nota esta atrasada quando a conversa tem mais
    falas que o `messages` dela; sem `messages`, decide a data.

    `removidas` sao as que alguem tirou do lugar: a nota ja foi vista ou gravada aqui e nao esta mais, esta
    noutra pasta do vault (a lixeira entre elas), ou segue na pasta de sessoes com outro nome. Nada e gravado sobre elas: a nota que volta e contada de novo.

    Com a pasta de sessoes ausente ou ilegivel, levanta SemAcesso: uma pasta que nao montou nao pode ser lida
    como uma pasta em que tudo foi apagado.

    `guardar` grava as falas contadas (CONTAGENS), para a conferencia seguinte nao reler as mesmas conversas.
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
    noutras = functools.cache(lambda: _transcricoes_noutro_lugar(sessoes))  # so varre o vault se precisar
    falas = _Contagens(home)
    r = {cliente: None if c is None else _conferir(c, sessoes, nomes, vistas, noutras, agora, falas)
         for cliente, c in (("claude", claude), ("codex", codex))}
    if guardar:
        falas.gravar()
    return r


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


def _tirada_agora(item: dict, sessoes: Path, gravadas: set[str]) -> bool:
    """Se alguem apagou ou moveu a nota desta sessao depois que o lote comecou.

    A nota que a sessao tinha, ou que este lote gravou, nao esta mais na pasta; ou a sessao, que nao tinha nota,
    ganhou uma pelo gancho de fim de sessao e ja a perdeu."""
    from .hooks.session_export import notas_vistas

    if _nota_de(sessoes, set(os.listdir(sessoes)), item["id"])[1]:
        return False
    return "atraso_s" in item or item["id"] in gravadas or item["id"] in notas_vistas(sessoes)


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

    Chama `session_export.exportar`, a funcao do gancho de fim de sessao, e so ela: a nota e reescrita inteira,
    com o filtro de segredos, e nenhum outro passo do fim de sessao roda. O gancho grava no vault do config.json
    dele. Sessao em uso fica para o gancho. Devolve os nomes das notas gravadas. `parar()` verdadeiro interrompe o
    lote entre uma sessao e outra. A reindexacao e pedida uma vez, no fim, e so se algo foi gravado.

    A sessao que o gancho nao grava, ou em que ele levanta excecao, nao para o lote: fica fora das gravadas, entra
    em `falhas` como `(nota, excecao)` quando a lista e passada, e as seguintes sao exportadas.

    A transcricao que alguem apagou, moveu ou renomeou (`removidas`) fica de fora, tambem quando isso acontece com
    o lote em andamento. Com a pasta de sessoes sem acesso, `conferir` levanta SemAcesso; se ela some no meio do
    lote, o lote para, porque o gancho criaria outra. Sem poder gravar o registro das notas vistas, levanta
    SemRegistro antes da primeira: a nota gravada sem registro voltaria depois de apagada.

    So com a captura em `automatic`, lida de novo antes de cada sessao. Em `off` o gancho nao grava nada. Em
    `manual` ele grava uma sessao por autorizacao de uso unico (`capture_next_session`): chamado aqui, gastaria com
    uma sessao parada qualquer a autorizacao que o usuario deixou para a proxima que fechar.
    """
    from .hooks import session_export

    def automatica() -> bool:
        return session_export.transcript_mode(session_export._load_config()) == "automatic"

    if not automatica():
        return []
    achado = conferir(sessoes, home, agora, guardar=True)
    erro = session_export.lembrar_notas(sessoes, [i for c in achado.values() if c is not None
                                                  for i in c["com_nota"] + [r["id"] for r in c["removidas"]]])
    if erro is not None:
        raise SemRegistro(f"{type(erro).__name__}: {erro}") from erro
    fila = [(cliente, item) for cliente in CLIENTES if achado[cliente]
            for item in _mais_completa_por_ultimo(achado[cliente]["sem_nota"] + achado[cliente]["nota_velha"])]
    notas, gravadas = [], set()
    for cliente, item in fila:
        if (parar is not None and parar()) or not automatica():
            break
        try:
            if _tirada_agora(item, sessoes, gravadas):
                continue
        except OSError:
            break  # a pasta de sessoes ou o registro sumiu no meio do lote
        try:
            session_export.exportar(pedido_de_exportacao(item), client=cliente, reindexar=False)
        except Exception as e:  # noqa: BLE001 - uma conversa que o gancho nao le nao para as outras
            if falhas is not None:
                falhas.append((item["nota"], e))
            continue
        notas.append(item["nota"])
        gravadas.add(item["id"])
    if notas:
        session_export._trigger_reindex()
    return notas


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
    `[{nota, erro}]` das sessoes que o gancho nao gravou, com o tipo do erro: este processo roda solto, sem saida de
    erro, e e so aqui que o motivo fica. `sem_registro`, quando ha, e o tipo do erro que impediu gravar o registro
    das notas ja vistas: nada foi exportado por isso.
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
                try:
                    estado["exportadas"] = exportar_pendentes(sessoes, home, agora, parar=lambda: relogio() >= fim,
                                                              falhas=falhas)
                except SemRegistro as e:
                    estado["sem_registro"] = type(e.__cause__ or e).__name__
                if falhas:
                    estado["falharam"] = [{"nota": nota, "erro": type(e.__cause__ or e).__name__}
                                          for nota, e in falhas]
                estado["modo"] = session_export.transcript_mode(session_export._load_config())
            if estado["modo"] == "automatic":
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


def exportar_pedidas(ids: list[str], home: Path | None = None) -> tuple[list[str], list[str], list]:
    """Exporta estas sessoes porque alguem pediu, tambem as removidas: (ids gravados, ids que nao apontam uma conversa
    daqui, falhas como `(id, excecao)`).

    Cada id pode vir inteiro ou so com os primeiros caracteres (8 ou mais). As conversas de uma mesma sessao vao
    da mais curta para a mais completa.
    """
    from .hooks import session_export

    home = home or Path.home()
    gravadas, sem_conversa, falhas = [], [], []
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
            try:
                session_export.exportar(pedido_de_exportacao({"id": ident, "conversa": str(arquivo)}),
                                        client=cliente, reindexar=False)
            except Exception as e:  # noqa: BLE001 - uma conversa que o gancho nao le nao para as outras
                falhas.append((ident, e))
                continue
            gravadas.append(ident)
    if gravadas:
        session_export._trigger_reindex()
    return list(dict.fromkeys(gravadas)), sem_conversa, falhas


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
    falhas: list = []
    try:
        if args:
            from .hooks import session_export

            modo = session_export.transcript_mode(cfg)
            if modo != "automatic":
                print(f"transcript capture is '{modo}' in {cfg_path}: nothing was exported")
            elif args[1:]:
                gravadas, sem_conversa, falhas = exportar_pedidas(args[1:])
                print(f"exported {len(gravadas)} session(s)" + (": " + ", ".join(gravadas) if gravadas else ""))
                for i in sem_conversa:
                    print(f"no single conversation on this machine for {i}")
            else:
                gravadas = exportar_pendentes(sessoes, falhas=falhas)
                print(f"exported {len(gravadas)} stopped session(s)"
                      + (": " + ", ".join(gravadas) if gravadas else ""))
            for qual, e in falhas:
                print(f"could not export {qual}: {type(e).__name__}: {e}")
        r = conferir(sessoes)
    except SemAcesso as e:
        print(f"could not read {sessoes}, so nothing was checked or exported: {e}")
        return 2
    except SemRegistro as e:
        print(f"could not write the record of the transcripts already seen, so nothing was exported: {e}")
        return 2
    faltam = 0
    for cliente, nome in CLIENTES.items():
        c = r[cliente]
        if c is None:
            print(f"{nome}: no conversations on this machine")
            continue
        print(f"{nome}: {c['conversas']} conversations, {c['em_dia']} with a current transcript, "
              f"{c['em_uso']} in use, {len(c['sem_nota'])} without a transcript, "
              f"{len(c['nota_velha'])} newer than their transcript, {len(c['removidas'])} deleted, moved or renamed, "
              f"{c['sem_leitura']} with a transcript that could not be read")
        for item in c["sem_nota"] + c["nota_velha"]:
            faltam += 1
            print(f"  {item['nota']}: idle for {item['parada_ha_s'] // 60} min"
                  + (f", {item['falas_na_conversa']} messages against {item['falas_na_nota']} in the transcript"
                     if "falas_na_nota" in item
                     else f", written {item['atraso_s'] // 60} min after the transcript" if "atraso_s" in item
                     else ", no transcript"))
        for item in c["removidas"]:
            print(f"  {item['nota']}: deleted, moved or renamed, not exported again; to export it: --exportar {item['id']}")
    return 1 if faltam or falhas else 0


if __name__ == "__main__":
    raise SystemExit(_main())
