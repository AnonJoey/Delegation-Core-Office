"""Standup: o que aconteceu nas ultimas horas, de todas as fontes, numa chamada.

Equivale ao agente de "briefs" do Paperclip, sem modelo: so juntar fatos que
ja existem, para o agente nao fazer seis chamadas e montar ele mesmo.

Fontes: notas criadas e modificadas no vault, processos tocados, o vigia de
processos, aprovacoes e propostas pendentes, e o uso por ferramenta do
livro-caixa. `project` filtra notas e processos por um texto no caminho ou no
nome, sem caixa.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path


_DATA_NO_NOME = re.compile(r"^\d{4}-\d{2}-\d{2}")
_MARCA_DE_ATUALIZACAO = re.compile(r"^\*Updated (\d{4}-\d{2}-\d{2} \d{2}:\d{2})\*$", re.M)


def _nasceu_na_janela(p: Path, nome: str, st, desde: float) -> bool:
    """A nota foi criada depois do corte, ou so mudou?

    O Linux nao da a hora de criacao do arquivo, entao o sinal e o nome: o
    write_note poe a data no comeco. Antes, `nome[:10] >= dia do corte` decidia
    sozinho, e errava de dois jeitos (medido em 12/12/2026, standup de 30 h com
    13 vault_update_note na janela e "modified" vazio):
    - nota com a data do proprio dia do corte, criada antes da hora do corte e
      atualizada depois, contava como criada;
    - nome sem data ("transcript-35c094db.md") contava como criado, porque letra
      vem depois de digito na comparacao de texto.
    Agora: dia do nome depois do dia do corte, criada; antes, mudada; no mesmo
    dia, mudada se tiver a marca "*Updated AAAA-MM-DD HH:MM*" do
    vault_update_note dentro da janela. Nome sem data so conta como criado
    quando o sistema da a hora de criacao.
    """
    nascida = getattr(st, "st_birthtime", None)
    if nascida is not None:
        return nascida >= desde
    if not _DATA_NO_NOME.match(nome):
        return False
    dia_nome = nome[:10]
    dia_corte = datetime.fromtimestamp(desde).strftime("%Y-%m-%d")
    if dia_nome != dia_corte:
        return dia_nome > dia_corte
    corte = datetime.fromtimestamp(desde).strftime("%Y-%m-%d %H:%M")
    try:
        texto = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    return not any(m >= corte for m in _MARCA_DE_ATUALIZACAO.findall(texto))


def notas_recentes(cfg, desde: float, filtro: str = "", limite: int = 40) -> dict:
    raiz = Path(cfg.vault)
    filtro = unicodedata.normalize("NFC", filtro or "").lower()  # o macOS grava o acento separado da letra
    criadas, mudadas = [], []
    for pasta in getattr(cfg, "vault_folders", []) or []:
        base = raiz / pasta
        if not base.is_dir():
            continue
        for dirpath, dirnames, arquivos in os.walk(base):
            dirnames[:] = [x for x in dirnames if not x.startswith(".")]
            for a in arquivos:
                if not a.endswith(".md"):
                    continue
                p = Path(dirpath) / a
                rel = p.relative_to(raiz).as_posix()
                if filtro and filtro not in unicodedata.normalize("NFC", rel).lower():
                    continue
                try:
                    st = p.stat()
                except OSError:  # atalho sem destino, como a trava `.#nota.md` do Emacs
                    continue
                if st.st_mtime < desde:
                    continue
                nova = _nasceu_na_janela(p, a, st, desde)
                (criadas if nova else mudadas).append((st.st_mtime, rel))
    ordem = lambda xs: [r for _, r in sorted(xs, reverse=True)[:limite]]  # noqa: E731
    return {"created": ordem(criadas), "modified": ordem(mudadas),
            "created_count": len(criadas), "modified_count": len(mudadas)}


def montar(cfg, tracker, horas: float = 24, projeto: str = "") -> dict:
    desde = time.time() - horas * 3600
    corte = (datetime.now() - timedelta(hours=horas)).isoformat(timespec="seconds")
    saida = {"since": corte, "project": projeto, "notes": notas_recentes(cfg, desde, projeto)}

    if tracker is not None:
        tocados = [p for p in tracker.list_processes(status="all") if p["updated"] >= corte]
        if projeto:
            tocados = [p for p in tocados if projeto.lower() in (p["name"] + " " + p["description"]).lower()]
        saida["processes"] = [{
            "id": p["id"], "name": p["name"], "status": p["status"], "owner": p.get("owner"),
            "steps_done": f"{sum(s['done'] for s in p['steps'])}/{len(p['steps'])}" if p["steps"] else "open",
            "new_notes": [n["text"] for n in p["notes"] if n["timestamp"] >= corte][-3:],
        } for p in tocados]
        w = tracker.watchdog()
        saida["attention"] = {k: len(v) for k, v in w.items() if k != "count" and v}

    from . import config
    try:
        from .governanca import Aprovacoes
        saida["pending_approvals"] = len(Aprovacoes(config.CONFIG_DIR / "approvals.json").listar("pending"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from .perguntas import listar
        abertas = listar("open", projeto)
        saida["open_questions"] = {"count": len(abertas),
                                   "high": [q["question"] for q in abertas if q["severity"] == "high"][:5]}
    except Exception:  # noqa: BLE001
        pass
    try:
        from .memoria import propostas
        saida["pending_proposals"] = len(propostas().listar("pending"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import livro_mcp
        lv = livro_mcp.livro(cfg)
        if lv is not None:
            rel = lv.relatorio(desde=desde)
            saida["usage"] = {"calls": rel["chamadas"], "clients": rel["clientes"],
                              "top_tools": [{"tool": f["ferramenta"], "calls": f["chamadas"], "errors": f["erros"]}
                                            for f in rel["ferramentas"][:5]]}
    except Exception:  # noqa: BLE001
        pass
    return saida
