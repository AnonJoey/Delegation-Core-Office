"""Perguntas em aberto: o que ainda nao se sabe, com a evidencia de cada lado.

Trazido do REA (`record_unknown`, `update_unknown`, `list_unknowns`,
`verify_unknown_resolution`). O vault guarda o que foi decidido e o que foi
feito; o que ainda e duvida ficava espalhado em fim de nota ou se perdia. Aqui
cada duvida tem:

- severidade e assunto;
- notas que apoiam e notas que contradizem (caminhos do vault);
- proximos passos sugeridos para responder;
- uma revisao, e toda mudanca exige a revisao esperada: dois agentes nao
  sobrescrevem a atualizacao um do outro em silencio.

Responder exige evidencia: pelo menos uma nota do vault que exista. "Nao achei
nada contra" nao fecha pergunta, que e a regra do REA e a do usuario (falta de
evidencia nao e um "nao").
"""

from __future__ import annotations

import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from .arquivos_json import gravar_json, ler_json, ler_json_para_gravar

SEVERIDADES = ("low", "medium", "high")
ESTADOS = ("open", "investigating", "answered", "wont_answer")
ABERTOS = ("open", "investigating")

_TRAVA = threading.Lock()


class ErroDePergunta(ValueError):
    pass


def _arquivo() -> Path:
    from . import config
    return config.CONFIG_DIR / "open_questions.json"


def _ler() -> list[dict]:
    return ler_json(_arquivo(), list)


def conferir_registro() -> None:
    """Levanta `ArquivoIlegivel` se o registro existe e nao da para gravar nele sem perder o que tem."""
    ler_json_para_gravar(_arquivo(), list)


@contextmanager
def _travado():
    """Trava de thread e de processo: daemon e CLI gravam o mesmo arquivo.

    As duas num `with` so: se a de arquivo falha, a de thread e solta (ver `tracker._travado`)."""
    from .locking import arquivo_travado
    with _TRAVA, arquivo_travado(_arquivo()):
        yield


def _gravar(itens: list[dict]) -> None:
    gravar_json(_arquivo(), itens)


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _notas(raiz: Path, caminhos) -> list[str]:
    """Normaliza e confere: cada caminho tem que ser uma nota do vault que existe."""
    from .notes import resolve_in_vault
    saida = []
    for c in caminhos or []:
        c = str(c).strip()
        if not c:
            continue
        p = resolve_in_vault(Path(raiz), c)
        if p is None or not p.is_file():
            raise ErroDePergunta(f"evidence must be an existing vault note: {c}")
        saida.append(p.relative_to(Path(raiz).resolve()).as_posix())
    return sorted(set(saida))


def _achar(itens, qid):
    # Todo id comeca com "": sem a guarda, o id vazio mudava a unica pergunta da lista.
    achados = [i for i in itens if i["id"] == qid or i["id"].startswith(qid)] if (qid or "").strip() else []
    if len(achados) != 1:
        raise ErroDePergunta(f"question not found: {qid}")
    return achados[0]


def registrar(raiz: Path, pergunta: str, severidade: str = "medium", assunto: str = "",
              apoio=None, contra=None, passos=None, autor: str = "") -> dict:
    if not pergunta.strip():
        raise ErroDePergunta("question is required")
    if severidade not in SEVERIDADES:
        raise ErroDePergunta(f"severity must be one of {', '.join(SEVERIDADES)}")
    item = {
        "id": "q_" + uuid.uuid4().hex[:8], "question": pergunta.strip(), "severity": severidade,
        "topic": assunto.strip(), "status": "open", "revision": 1,
        "supporting": _notas(raiz, apoio), "contradicting": _notas(raiz, contra),
        "probes": [str(p).strip() for p in passos or [] if str(p).strip()],
        "by": autor, "created": _agora(), "updated": _agora(), "resolution": None,
    }
    with _travado():
        itens = ler_json_para_gravar(_arquivo(), list)
        itens.append(item)
        _gravar(itens)
    return item


def atualizar(raiz: Path, qid: str, revisao_esperada: int, *, estado: str = "", severidade: str = "",
              apoio=None, contra=None, passos=None, autor: str = "") -> dict:
    with _travado():
        itens = ler_json_para_gravar(_arquivo(), list)
        q = _achar(itens, qid)
        if q["revision"] != revisao_esperada:
            raise ErroDePergunta(f"conflict: question is at revision {q['revision']}, not {revisao_esperada}. "
                                 "Re-read it with question_list and retry.")
        if estado:
            if estado not in ("open", "investigating", "wont_answer"):
                raise ErroDePergunta("status: open, investigating or wont_answer (answer with question_resolve)")
            q["status"] = estado
        if severidade:
            if severidade not in SEVERIDADES:
                raise ErroDePergunta(f"severity must be one of {', '.join(SEVERIDADES)}")
            q["severity"] = severidade
        if apoio:
            q["supporting"] = sorted(set(q["supporting"]) | set(_notas(raiz, apoio)))
        if contra:
            q["contradicting"] = sorted(set(q["contradicting"]) | set(_notas(raiz, contra)))
        if passos:
            q["probes"] = [str(p).strip() for p in passos if str(p).strip()]
        q["revision"] += 1
        q["updated"] = _agora()
        q.setdefault("history", []).append({"when": q["updated"], "by": autor, "revision": q["revision"]})
        _gravar(itens)
        return q


def responder(raiz: Path, qid: str, revisao_esperada: int, resposta: str, evidencia, autor: str = "") -> dict:
    notas = _notas(raiz, evidencia)
    if not notas:
        raise ErroDePergunta("an answer needs at least one vault note as evidence; "
                             "absence of contrary evidence does not answer a question")
    if not resposta.strip():
        raise ErroDePergunta("answer is required")
    with _travado():
        itens = ler_json_para_gravar(_arquivo(), list)
        q = _achar(itens, qid)
        if q["revision"] != revisao_esperada:
            raise ErroDePergunta(f"conflict: question is at revision {q['revision']}, not {revisao_esperada}")
        if q["status"] not in ABERTOS:
            raise ErroDePergunta(f"question is already {q['status']}")
        q["status"] = "answered"
        q["revision"] += 1
        q["updated"] = _agora()
        q["resolution"] = {"answer": resposta.strip(), "evidence": notas, "by": autor, "when": q["updated"]}
        _gravar(itens)
        return q


def _evidencia(i: dict) -> list[str]:
    r = i.get("resolution")
    e = r.get("evidence") if isinstance(r, dict) else None
    return [c for c in e if isinstance(c, str)] if isinstance(e, list) else []


def listar(estado: str = "open", assunto: str = "", raiz: Path | None = None) -> list[dict]:
    # Entrada editada a mao sem um campo derrubava a lista inteira.
    vazia = {"id": "", "question": "", "topic": "", "status": "open", "severity": "medium", "created": "",
             "supporting": [], "contradicting": []}
    itens = [{**vazia, **{k: x for k, x in i.items() if x is not None}} for i in _ler() if isinstance(i, dict)]
    for i in itens:
        for k in ("supporting", "contradicting"):
            i[k] = [c for c in i[k] if isinstance(c, str)] if isinstance(i[k], list) else []
    if estado == "open":
        itens = [i for i in itens if i["status"] in ABERTOS]
    elif estado != "all":
        itens = [i for i in itens if i["status"] == estado]
    if assunto:
        itens = [i for i in itens if assunto.lower() in f"{i['topic']} {i['question']}".lower()]
    ordem = {s: n for n, s in enumerate(reversed(SEVERIDADES))}
    itens = sorted(itens, key=lambda i: (ordem.get(str(i["severity"]), 0), str(i["created"])))
    if raiz is not None:
        # Evidencia que sumiu do vault (nota esquecida, renomeada) aparece, nao some em silencio.
        for i in itens:
            todas = i["supporting"] + i["contradicting"] + _evidencia(i)
            perdidas = [c for c in todas if not (Path(raiz) / c).is_file()]
            if perdidas:
                i["missing_evidence"] = perdidas
    return itens
