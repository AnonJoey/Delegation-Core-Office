"""Liga o pacote `digestao` ao vault: quais transcricoes resumir, e onde o resumo vai.

Resume so transcricao bruta de dia sem NENHUMA sessao curada (ou sem data no
nome), que e onde o bruto e o unico registro: 60 + 18 em 27/09. Da mais nova
para a mais antiga, no maximo `maximo` por execucao, para o modelo local nao
passar a noite inteira nisso. O resumo vai para `Sessions/` com
`gerado_por: digestao` (o sonho nao o compara) e `digere: <transcricao>`, que e
como a proxima execucao sabe que aquela ja foi feita.

Medido numa transcricao real de 35 KB (Palworld, 18/06): 4 pedacos, 61 s,
nenhuma citacao sem lastro, e o conteudo bate com a correcao registrada na
memoria. O primeiro teste cortou o resumo no meio por falta de tokens: a etapa
de reduzir precisa de ~1.200, e nao dos 400 do sonho.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path
from .arquivos_json import substituir

_BRUTA = re.compile(r"transcript|transcri[cç][aã]o", re.IGNORECASE)
_DATA = re.compile(r"(\d{4}-\d{2}-\d{2})")
_DATA_NO_CABECALHO = re.compile(r"^date:\s*[\"']?(\d{4}-\d{2}-\d{2})", re.M)
_DIGERE = re.compile(r"^digere:[ \t]*(\S.*?)[ \t]*$", re.M)
_COMPACTADA = re.compile(r"^compacted:[ \t]*true\b", re.M)
_TITULO = re.compile(r"^title:\s*[\"']?(.*?)[\"']?\s*$", re.M)
_PARTE = re.compile(r"^(.+)-parte-\d+$")
_HORA_DO_EXPORT = re.compile(r"^\*Exported automatically at [^\n]*$", re.M)

logger = logging.getLogger("digestao")

# Tamanho dos pedacos do map. Vai no cabecalho do progresso guardado: com outro corte, os indices
# guardados apontariam para outros pedacos.
ALVO = 10_000


def _digere(cabecalho: str) -> str | None:
    """A transcricao que esta nota resume. So sai aspa que esteja em par: um nome terminado em aspa perdia a ultima,
    e a transcricao era resumida de novo a cada execucao."""
    m = _DIGERE.search(cabecalho)
    if m is None:
        return None
    valor = m.group(1)
    if len(valor) > 1 and valor[0] == valor[-1] == '"':
        return re.sub(r'\\(["\\])', r"\1", valor[1:-1])
    if len(valor) > 1 and valor[0] == valor[-1] == "'":
        return valor[1:-1].replace("''", "'")
    return valor


def _linha_digere(stem: str) -> str:
    # Aspas so onde o YAML precisa delas: o nome comum fica como sempre foi gravado, legivel tambem por versao anterior.
    if re.match(r"\w", stem) and not re.search(r"""[:#"'\\]|\s$""", stem):
        return f"digere: {stem}"
    return 'digere: "' + stem.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _como_gravado(cfg, stem: str) -> str:
    """O nome como a gravacao o deixa: o que parece credencial sai coberto, e comparar com o nome cru nunca batia."""
    from .notewriter import _proteger
    return _digere(_proteger(cfg, _linha_digere(stem))[0]) or stem


def _sem_travessao(texto: str) -> str:
    """Travessao e meia-risca viram hifen. O titulo vem da transcricao e ia direto para o nome do arquivo
    e para o frontmatter; so o corpo era limpo."""
    return re.sub(r"(?:\s*-\s*)?\s*[\u2014\u2013]\s*(?:-\s*)?", " - ", texto).strip()


def _arquivo_de_vazias(cfg) -> Path:
    return Path(cfg.vault) / ".digestao" / "vazias.json"


def _hash_do_corpo(texto: str) -> str:
    """O que a digestao le, sem o que muda a cada export: o frontmatter (`exported_at`) e a linha do corpo em
    que o gancho `session_export` repete a hora."""
    from .digestao.resumo import corpo
    return hashlib.sha256(_HORA_DO_EXPORT.sub("", corpo(texto), count=1).encode("utf-8")).hexdigest()


def _assinatura(p: Path) -> str:
    """tamanho:mtime:hash do corpo.

    Era so tamanho:mtime. Num Mac de 15/12/2026 a rotina diaria regravou 79 de 1.634 transcricoes, e duas
    que estavam fora da fila por falhar sempre voltaram para ela, com o mesmo tamanho e outro mtime."""
    st = p.stat()
    return f"{st.st_size}:{st.st_mtime_ns}:{_hash_do_corpo(p.read_text(encoding='utf-8', errors='ignore'))}"


def _mesmo_corpo(guardada, p: Path) -> bool:
    """Se `p` ainda e o arquivo da assinatura guardada. So le o corpo quando tamanho ou mtime mudaram.

    Assinatura gravada antes do hash (`tamanho:mtime`) vale enquanto o arquivo nao for regravado."""
    if not isinstance(guardada, str):
        return False
    tamanho_mtime, hash_guardado = guardada.split(":")[:2], guardada.split(":")[2:]
    st = p.stat()
    if tamanho_mtime == [str(st.st_size), str(st.st_mtime_ns)]:
        return True
    return bool(hash_guardado) and hash_guardado[0] == _assinatura(p).split(":")[2]


def _vazias_conhecidas(cfg) -> dict:
    """Notas em que o modelo nao achou o que resumir: {nome: assinatura}. Mudou o corpo, volta a ser tentada."""
    try:
        dados = json.loads(_arquivo_de_vazias(cfg).read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, ValueError):
        return {}


def _lembrar_vazias(cfg, vazias: dict) -> None:
    arq = _arquivo_de_vazias(cfg)
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_name(arq.name + ".tmp")
        tmp.write_text(json.dumps(vazias, ensure_ascii=False, indent=1), encoding="utf-8")
        substituir(tmp, arq)
    except OSError:
        pass  # perder a lista custa uma chamada rapida por nota na proxima noite; nao derruba o job


# Falha que se repete: a mesma transcricao derruba o modelo local toda vez. Medido em 06/12/2026:
# 9 transcricoes falhavam em todo lote (llama.cpp respondia com tool_calls e mensagem vazia),
# voltavam a frente da fila e ocupavam 9 das 20 vagas de cada lote. Depois de LIMITE_FALHAS
# falhas com o corpo igual, a transcricao sai da fila; se o corpo mudar, volta.
LIMITE_FALHAS = 3

# Pedido de prova, feito so quando a execucao inteira falhou: um pedaco pequeno e conhecido, com o mesmo
# prompt do map. Respondeu, o modelo esta no ar e as falhas sao das transcricoes. O texto nao cita arquivo
# nem comando de proposito: no Mac de 15/12/2026, 3 das 4 transcricoes falhavam porque o modelo respondia
# com uma chamada de ferramenta, e uma prova que parecesse uma tarefa poderia falhar do mesmo jeito.
_PROVA = ("### You\n\nWhich color did we pick for the kitchen wall?\n\n"
          "### Claude\n\nWe decided on blue, because the room gets little sun.\n")


def _modelo_responde(pergunta) -> bool:
    from .digestao.resumo import MAPA
    try:
        return bool((pergunta(MAPA, _PROVA) or "").strip())
    except Exception as e:  # noqa: BLE001 - qualquer erro aqui quer dizer que nao respondeu
        logger.info("digestao: o modelo tambem nao respondeu ao pedido de prova (%s); as falhas nao contam",
                    str(e)[:200])
        return False


def _arquivo_de_falhas(cfg) -> Path:
    return Path(cfg.vault) / ".digestao" / "falhas.json"


def _falhas_conhecidas(cfg) -> dict:
    """{nome: {"assinatura": a de `_assinatura`, "n": falhas seguidas, "erro": ultimo erro}}."""
    try:
        dados = json.loads(_arquivo_de_falhas(cfg).read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, ValueError):
        return {}


def _lembrar_falhas(cfg, falhas: dict) -> None:
    arq = _arquivo_de_falhas(cfg)
    try:
        arq.parent.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_name(arq.name + ".tmp")
        tmp.write_text(json.dumps(falhas, ensure_ascii=False, indent=1), encoding="utf-8")
        substituir(tmp, arq)
    except OSError:
        pass  # perder a lista so faz a transcricao ser tentada de novo


def _travada(falhas: dict, p: Path) -> bool:
    f = falhas.get(p.name)
    return bool(f) and f.get("n", 0) >= LIMITE_FALHAS and _mesmo_corpo(f.get("assinatura"), p)


def travadas(cfg) -> list[str]:
    """Transcricoes fora da fila por falhar LIMITE_FALHAS vezes seguidas, com o corpo igual."""
    return sorted(n for n, f in _falhas_conhecidas(cfg).items() if f.get("n", 0) >= LIMITE_FALHAS)


# Progresso do map, por transcricao. No Mac com mlx_lm.server de 11/12/2026 a primeira da fila tinha
# 3.605 KB (a mediana da fila era 39 KB): uns 370 pedidos ao modelo antes de gravar o resumo. O servidor
# travou no meio, e o que estava feito se perdia; a transcricao recomecava do zero na execucao seguinte.
# Uma linha JSON por pedaco, acrescentada a cada resposta; a primeira linha diz de qual arquivo e de qual
# corte elas sao. Fica fora do vault, como a trava: e estado desta maquina, e o vault pode estar numa
# pasta sincronizada.
def _arquivo_de_progresso(p: Path) -> Path:
    from . import config
    return Path(config.CONFIG_DIR) / "digestao-progresso" / f"{p.name}.jsonl"


def _apagar_progresso(p: Path) -> None:
    try:
        _arquivo_de_progresso(p).unlink(missing_ok=True)
    except OSError:
        pass


def _progresso(p: Path) -> dict[int, str]:
    """Respostas do map guardadas por uma execucao anterior, se o corpo e o corte ainda sao os mesmos."""
    arq = _arquivo_de_progresso(p)
    try:
        linhas = arq.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    try:
        cab = json.loads(linhas[0]) if linhas else {}
    except ValueError:
        cab = {}
    if not isinstance(cab, dict) or cab.get("alvo") != ALVO or not _mesmo_corpo(cab.get("assinatura"), p):
        _apagar_progresso(p)  # a transcricao mudou: os pedacos de antes nao sao os de agora
        return {}
    feitas = {}
    for linha in linhas[1:]:
        try:
            d = json.loads(linha)
            feitas[int(d["i"])] = str(d["r"])
        except (ValueError, KeyError, TypeError):
            continue  # linha cortada por uma queda no meio da escrita: o pedaco e pedido de novo
    return feitas


def _guardador(p: Path, assinatura: str, partes: int):
    """`guardar(i, resposta)` para o resumir: acrescenta uma linha e, de 25 em 25 pedacos, diz no log onde esta."""
    arq = _arquivo_de_progresso(p)

    def guardar(i: int, resposta: str) -> None:
        try:
            arq.parent.mkdir(parents=True, exist_ok=True)
            with arq.open("a+b") as fh:
                linhas = []
                if fh.tell() == 0:
                    linhas.append(json.dumps({"assinatura": assinatura, "alvo": ALVO}))
                else:
                    fh.seek(-1, 2)
                    if fh.read(1) != b"\n":
                        linhas.append("")  # fecha a linha que uma queda deixou pela metade
                linhas.append(json.dumps({"i": i, "r": resposta}, ensure_ascii=False))
                fh.write(("\n".join(linhas) + "\n").encode("utf-8"))
        except OSError:
            pass  # sem o progresso, a transcricao recomeca do zero na proxima vez, como antes
        if (i + 1) % 25 == 0:
            logger.info("digestao: %s, pedaco %d de %d", p.name, i + 1, partes)

    return guardar


def _sessoes(cfg) -> Path:
    for pasta in getattr(cfg, "vault_folders", []) or []:
        if pasta.lower() == "sessions":
            return Path(cfg.vault) / pasta
    return Path(cfg.vault) / "Sessions"


def pendentes(cfg) -> list[Path]:
    base = _sessoes(cfg)
    if not base.is_dir():
        return []
    notas = [p for p in base.iterdir() if p.suffix == ".md" and p.is_file()]
    brutas, curadas = [], []
    datas = {}
    dias_curados = set()
    compactadas = set()  # so restou o esqueleto: resumi-lo gravaria um resumo sem o conteudo
    ja_digeridas = set()
    for p in notas:
        try:
            cab = p.open(encoding="utf-8", errors="ignore").read(800)
        except OSError:
            continue
        # Resumo se reconhece pelo cabecalho, nunca pelo nome. O nome do resumo herda o titulo da
        # transcricao ("Resumo da sessao - Session Transcript ..."), casa com _BRUTA e, tomado por
        # transcricao, era resumido de novo (resumo de resumo) enquanto a original seguia pendente:
        # tres resumos da mesma transcricao e dois de resumo, medidos em 2026-11-04.
        digerida = _digere(cab)
        if digerida:
            ja_digeridas.add(digerida)
            continue  # resumo gerado nao e transcricao nem conta como sessao curada do dia
        if _COMPACTADA.search(cab):
            compactadas.add(p)  # conta para o dia curado e para o indice das partes, e so nao entra na fila
        if _BRUTA.search(p.name):
            brutas.append(p)
            datas[p] = _data_da_sessao(p.name, cab)
            continue
        curadas.append(p)
        d = _DATA.match(p.name)
        if d:
            dias_curados.add(d.group(1))
    # Nota-indice de reuniao dividida (`<nome>` com links para `<nome>-parte-N`): a fala esta nas
    # partes, que ja estao na fila. Medido em 2026-11-04: eram as cinco da frente, sempre vazias.
    indices = {m.group(1) for p in brutas if (m := _PARTE.match(p.stem))}
    vazias = _vazias_conhecidas(cfg)
    falhas = _falhas_conhecidas(cfg)
    saida = []
    for p in brutas:
        if p in compactadas or p.stem in ja_digeridas or p.stem in indices or _como_gravado(cfg, p.stem) in ja_digeridas:
            continue
        try:
            if _mesmo_corpo(vazias.get(p.name), p) or _travada(falhas, p):
                continue
        except OSError:
            continue
        # So a data do nome decide o "dia ja curado", como antes: a do frontmatter muda o nome do
        # resumo e a ordem da fila, nao o que entra nela.
        d = _DATA.match(p.name)
        if d and d.group(1) in dias_curados:
            continue
        saida.append(p)
    saida.sort(key=lambda p: (datas.get(p) or "", p.stat().st_mtime), reverse=True)
    return saida


_TAG = re.compile(r"<[^>]{1,80}>")
_TURNO_VOCE = re.compile(r"^### You\b[^\n]*\n+(.*?)(?=^### |\Z)", re.S | re.M)


def _primeira_fala(texto: str) -> str:
    """A primeira fala do usuario que nao e so marcacao do Claude Code."""
    for m in _TURNO_VOCE.finditer(texto):
        corpo = m.group(1).strip()
        if not corpo or corpo.startswith("<"):
            continue
        linha = next((l.strip() for l in corpo.splitlines() if l.strip() and l.strip() != "---"), "")
        linha = re.sub(r"\s+", " ", _TAG.sub(" ", linha)).strip()
        if linha:
            return linha
    return ""


def _assunto(texto: str, stem: str) -> str:
    """Assunto do resumo: o titulo do bruto, ou a primeira fala real se o titulo for marcacao.

    Medido em 27/09: 40 das 75 transcricoes brutas tinham como titulo a
    marcacao `<local-command-caveat>Caveat: ...` que o Claude Code poe antes
    de um comando local, e o primeiro resumo saiu como "Resumo da sessao -
    _local-command-caveat_Caveat".
    """
    m = _TITULO.search(texto[:800])
    t = (m.group(1) if m else "").replace("Raw transcript", "").strip(" -:\u2014\u2013")
    if not t or "<" in t:
        t = _primeira_fala(texto)
    return (t or stem)[:70]


def _data_da_sessao(nome: str, cabecalho: str = "") -> str | None:
    """A data da sessao: a do comeco do nome, ou a do `date:` do frontmatter.

    O exportador de sessoes grava `transcript-<id>.md`, sem data no nome, com a data so no
    frontmatter: 305 das 677 transcricoes brutas do vault do servidor em 13/12/2026, e as 305 tem
    o `date:`. Sem ler o frontmatter, o resumo dessas saia com a data do dia da digestao: as tres
    sessoes de novembro resumidas em 12/12 viraram notas de 2026-12-12."""
    d = _DATA.match(nome)
    if d:
        return d.group(1)
    if cabecalho.startswith("---"):
        fim = cabecalho.find("\n---", 3)
        m = _DATA_NO_CABECALHO.search(cabecalho[:fim] if fim != -1 else cabecalho)
        if m:
            return m.group(1)
    return None


def _gravar(vault, titulo: str, corpo: str, data: str | None) -> dict:
    """Grava com a data DA SESSAO no nome, e nao a de hoje.

    O create_note sempre prefixa a data do dia; um resumo de 18/06 escrito em
    27/09 sairia como nota de 27/09, e as facetas de data e o boletim leem a
    data pelo nome. Visto no primeiro teste: `2026-09-27-Resumo da sessao
    2026-06-18...`. Segredo coberto, indexado e carimbado como no create_note.
    """
    from datetime import datetime
    from .notes import compose_note, criar_nota, safe_filename
    from .notewriter import _proteger

    cfg = vault.cfg
    dia = data or datetime.now().strftime("%Y-%m-%d")
    pasta = _sessoes(cfg)
    titulo, _ = _proteger(cfg, titulo)  # vem da primeira fala da sessao, e vira nome de arquivo
    texto, _ = _proteger(cfg, compose_note(titulo, corpo, dia))
    try:
        # O nome e tomado na criacao (-2, -3, ... se ja existe): ver notes.criar_nota.
        dest = criar_nota(pasta / f"{dia}-{safe_filename(titulo)}.md", texto)
    except OSError as e:
        return {"error": f"Write failed: {e}"}
    rel = dest.relative_to(cfg.vault).as_posix()
    if vault.index_note(texto, {"title": titulo, "path": rel, "folder": pasta.name}):
        vault.stamp_indexed([rel])
    return {"status": "ok", "path": rel}


def digerir(vault, maximo: int = 5, perguntar=None, prazo_s: float | None = None) -> dict:
    """Resume ate `maximo` transcricoes pendentes. Uma digestao por vez nesta maquina.

    A trava e de arquivo, nao de thread: a tarefa horaria, a ferramenta MCP
    `digest_transcripts` e um laco externo podem chamar ao mesmo tempo, cada um
    calculava a mesma fila e a mesma transcricao ganhava duas notas de resumo.
    Quem chega com outra em andamento volta na hora com `em_andamento`.
    """
    from . import config
    from .locking import TravaIndisponivel, arquivo_travado

    # fora do vault (que pode estar numa pasta sincronizada) e pega a parte, para
    # que uma TravaIndisponivel de dentro da digestao nao vire "em andamento"
    trava = arquivo_travado(Path(config.CONFIG_DIR) / "digestao", espera=0)
    try:
        trava.__enter__()
    except TravaIndisponivel:
        return {"em_andamento": True, "feitos": [], "falhas": [], "vazias": []}
    try:
        return _digerir(vault, maximo, perguntar, prazo_s)
    finally:
        trava.__exit__(None, None, None)


def _digerir(vault, maximo: int, perguntar, prazo_s: float | None) -> dict:
    from .digestao import pedacos, resumir
    from .engine import ServidorTravado, perguntar_local

    cfg = vault.cfg
    if not getattr(cfg, "digestao_enabled", True):
        return {"desligado": True}
    fila = pendentes(cfg)
    if perguntar is None:
        from .engine import modelo_local_liberado, resultado_adiado
        if not modelo_local_liberado(cfg):
            return resultado_adiado(len(fila))
    feitos, falhas, vazias = [], [], []
    conhecidas = _vazias_conhecidas(cfg)
    falhas_antes = _falhas_conhecidas(cfg)
    falhas_mudaram = False
    novas_falhas = {}
    mapa = perguntar or perguntar_local(cfg, max_tokens=500, tarefa="digestao")
    reduzir = perguntar or perguntar_local(cfg, max_tokens=1200, tarefa="digestao")

    def pergunta(system, prompt):
        from .digestao.resumo import REDUZIR
        return (reduzir if system == REDUZIR else mapa)(system, prompt)

    # So feito e erro real gastam a cota de `maximo`. Nota sem o que resumir custa uma resposta
    # curta do modelo e fica lembrada; o teto de tentativas evita que uma fila toda de vazias
    # prenda a execucao.
    # prazo_s para o laco entre uma transcricao e outra quando o tempo acaba, e tambem entre um pedaco e
    # outro dentro de uma transcricao: o que foi feito fica guardado e a proxima execucao continua dali.
    # Antes a que ja tinha comecado ia ate o fim, e a de 3.605 KB do Mac de 11/12/2026 segurava a tarefa
    # horaria de 900 s por mais de duas horas. O reduce, uma vez comecado, termina.
    fim = time.monotonic() + prazo_s if prazo_s is not None else None
    parar = (lambda: time.monotonic() >= fim) if fim is not None else None
    travado = ""
    interrompida = None
    for tentativa, p in enumerate(fila):
        if len(feitos) + len(falhas) >= maximo or tentativa >= maximo * 5:
            break
        if fim is not None and time.monotonic() >= fim:
            break
        partes, antes = 0, 0
        try:
            texto = p.read_text(encoding="utf-8", errors="ignore")
            assinatura = _assinatura(p)
            feitas = _progresso(p)
            partes, antes = len(pedacos(texto, ALVO)), len(feitas)
            logger.info("digestao: comeca %s (%d KB, %d pedacos%s)", p.name, len(texto) // 1024, partes,
                        f", {antes} ja feitos numa execucao anterior" if antes else "")
            r = resumir(texto, pergunta, ALVO, feitas=feitas, guardar=_guardador(p, assinatura, partes),
                        parar=parar)
        except ServidorTravado as e:
            # O servidor do modelo parou, nao a transcricao: a proxima esperaria o mesmo
            # prazo no mesmo servidor, e a falha nao conta contra esta.
            travado = str(e)[:300]
            logger.warning("digestao: servidor travado em %s; os pedacos ja respondidos ficam guardados", p.name)
            break
        except Exception as e:  # noqa: BLE001 - uma transcricao ruim nao para a fila
            logger.warning("digestao: %s falhou: %s", p.name, str(e)[:200])
            falhas.append({"transcricao": p.name, "erro": str(e)[:200]})
            try:
                ant = falhas_antes.get(p.name) or {}
                n = ant.get("n", 0) + 1 if _mesmo_corpo(ant.get("assinatura"), p) else 1
                novas_falhas[p.name] = {"assinatura": _assinatura(p), "n": n, "erro": str(e)[:200]}
            except OSError:
                pass
            continue
        if r.get("interrompido"):
            interrompida = {"transcricao": p.name, "pedacos_feitos": r["feitas"], "pedacos": r["partes"]}
            logger.info("digestao: prazo acabou em %s com %d de %d pedacos feitos; a proxima execucao continua",
                        p.name, r["feitas"], r["partes"])
            break
        if r["vazio"]:
            _apagar_progresso(p)
            if falhas_antes.pop(p.name, None) is not None:
                falhas_mudaram = True
            vazias.append(p.name)
            try:
                conhecidas[p.name] = _assinatura(p)
            except OSError:
                pass
            continue
        titulo = _sem_travessao(f"Resumo da sessao - {_assunto(texto, p.stem)}")
        rodape = ["## Fonte", "", f"Resumo automatico, pelo modelo local, da transcricao [[{p.stem}]] "
                  f"({r['partes']} partes)."]
        if r["sem_lastro"]:
            rodape.append("Citacoes que nao aparecem na transcricao, a conferir: "
                          + ", ".join(f"`{c}`" for c in r["sem_lastro"][:10]))
        # A troca do travessao e so do texto que o modelo escreveu: aplicada ao corpo inteiro ela
        # adulterava `digere:` e o wikilink de um stem que tivesse travessao, e a transcricao voltava
        # a ser resumida.
        resumo = r["resumo"].replace(chr(0x2014), ",").replace(chr(0x2013), "-")
        corpo = ("---\ngerado_por: digestao\ntype: session\n"
                 f"{_linha_digere(p.stem)}\n---\n\n" + resumo + "\n\n" + "\n".join(rodape) + "\n")
        nota = _gravar(vault, titulo, corpo, _data_da_sessao(p.name, texto))
        if nota.get("error"):
            # O resumo nao foi para o disco: os pedacos ficam guardados, e a proxima execucao so junta e grava. A
            # falha e do disco, e nao conta contra a transcricao.
            falhas.append({"transcricao": p.name, "erro": nota["error"][:200]})
            continue
        _apagar_progresso(p)
        if falhas_antes.pop(p.name, None) is not None:
            falhas_mudaram = True
        feito = {"transcricao": p.name, "resumo": nota["path"],
                 "partes": r["partes"], "sem_lastro": len(r["sem_lastro"])}
        if antes:
            feito["pedacos_de_execucao_anterior"] = antes
        feitos.append(feito)
        logger.info("digestao: %s resumida (%d pedacos) em %s", p.name, r["partes"], feito["resumo"])
    if vazias:
        _lembrar_vazias(cfg, conhecidas)
    # A falha so conta contra a transcricao se o modelo esta no ar: com ele fora, todas falham, e
    # nenhuma deve sair da fila por isso. Outra que deu certo prova isso; sem nenhuma, pergunta. So com
    # a primeira prova, uma fila feita apenas das que falham nunca se esvaziava: 4 transcricoes de um Mac
    # foram tentadas de hora em hora em 15/12/2026, das 09h29 as 13h27, sem o falhas.json mudar desde as
    # 09h36. Servidor travado nao recebe a prova: ela esperaria o mesmo prazo.
    if novas_falhas and (feitos or (not travado and _modelo_responde(pergunta))):
        falhas_antes.update(novas_falhas)
        falhas_mudaram = True
    if falhas_mudaram:
        _lembrar_falhas(cfg, falhas_antes)
    saida = {"pendentes_antes": len(fila), "feitos": feitos, "falhas": falhas, "vazias": vazias,
             "restam": max(0, len(fila) - len(feitos) - len(falhas) - len(vazias)),
             "travadas": sum(1 for f in falhas_antes.values() if f.get("n", 0) >= LIMITE_FALHAS)}
    if travado:
        saida["servidor_travado"] = travado
    if interrompida:
        saida["interrompida_pelo_prazo"] = interrompida
    return saida
