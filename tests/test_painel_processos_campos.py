"""Guard ensuring the Tasks tab reads only fields actually stored by ProcessTracker."""
from __future__ import annotations

import re
from pathlib import Path

from delegation_core.tracker import ProcessTracker

JS = (Path(__file__).resolve().parents[1] / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")


def _corpo(nome: str) -> str:
    i = JS.index(f"function {nome}(")
    return JS[i:JS.index("\n}\n", i)]


def _registro(tmp_path):
    proc = ProcessTracker(tmp_path / "processes.json").create("um", "descricao", ["passo"])
    return set(proc), set(proc["steps"][0])


def test_campos_do_processo_existem_no_registro(tmp_path):
    chaves, _ = _registro(tmp_path)
    lidos = set()
    for nome in ("loadProcessList", "selectProcess", "setupProcesses"):
        lidos |= set(re.findall(r"\b(?:p|proc)\.([A-Za-z_]+)", _corpo(nome)))
    assert lidos, "nenhum campo lido: o padrao da busca deixou de casar com o main.js"
    assert lidos <= chaves, f"campos que o tracker nao grava: {sorted(lidos - chaves)}"


def test_campos_do_passo_existem_no_registro(tmp_path):
    _, chaves = _registro(tmp_path)
    lidos = set(re.findall(r"\bs\.([A-Za-z_]+)", _corpo("selectProcess") + _corpo("loadProcessList")))
    assert lidos, "nenhum campo de passo lido"
    assert lidos <= chaves, f"campos de passo que o tracker nao grava: {sorted(lidos - chaves)}"
