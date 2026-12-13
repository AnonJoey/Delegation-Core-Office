"""`gravar_json` on Windows: `os.replace` is denied while a reader has the destination open (bpo-46003).

Port of fork PR 312. `perguntas.listar` reads `open_questions.json` without the lock, and the cards
lock is a thread lock another process does not see, so a reader in the middle made the write fail.
"""
from __future__ import annotations

import os

import pytest

from delegation_core import arquivos_json


def _replace_que_nega(vezes, chamadas):
    real = os.replace

    def replace(origem, alvo):
        chamadas.append(1)
        if len(chamadas) <= vezes:
            raise PermissionError(13, "Access is denied")
        return real(origem, alvo)
    return replace


def _pasta(tmp_path):
    d = tmp_path / "so_o_alvo"
    d.mkdir()
    alvo = d / "a.json"
    alvo.write_text('"velho"', encoding="utf-8")
    return d, alvo


def test_gravar_json_tenta_de_novo_o_replace_negado(tmp_path, monkeypatch):
    monkeypatch.setattr(arquivos_json, "_TENTATIVAS_REPLACE", 4)
    esperas, chamadas = [], []
    monkeypatch.setattr(arquivos_json.time, "sleep", esperas.append)
    monkeypatch.setattr(arquivos_json.os, "replace", _replace_que_nega(2, chamadas))
    d, alvo = _pasta(tmp_path)
    arquivos_json.gravar_json(alvo, "novo")
    assert arquivos_json.ler_json(alvo, str) == "novo"
    assert len(chamadas) == 3 and esperas == [0.01, 0.02]
    assert [p.name for p in d.iterdir()] == ["a.json"]


def test_gravar_json_desiste_depois_das_tentativas_sem_deixar_temporario(tmp_path, monkeypatch):
    monkeypatch.setattr(arquivos_json, "_TENTATIVAS_REPLACE", 3)
    chamadas = []
    monkeypatch.setattr(arquivos_json.time, "sleep", lambda s: None)
    monkeypatch.setattr(arquivos_json.os, "replace", _replace_que_nega(99, chamadas))
    d, alvo = _pasta(tmp_path)
    with pytest.raises(PermissionError):
        arquivos_json.gravar_json(alvo, "novo")
    assert len(chamadas) == 3
    assert alvo.read_text(encoding="utf-8") == '"velho"'
    assert [p.name for p in d.iterdir()] == ["a.json"]


def test_no_posix_o_replace_negado_nao_e_repetido(tmp_path, monkeypatch):
    if os.name == "nt":
        assert arquivos_json._TENTATIVAS_REPLACE > 1
        return
    assert arquivos_json._TENTATIVAS_REPLACE == 1
    chamadas = []
    monkeypatch.setattr(arquivos_json.os, "replace", _replace_que_nega(1, chamadas))
    d, alvo = _pasta(tmp_path)
    with pytest.raises(PermissionError):
        arquivos_json.gravar_json(alvo, "novo")
    assert len(chamadas) == 1


@pytest.mark.skipif(os.name != "nt", reason="only Windows denies the replace with the destination open")
def test_no_windows_o_replace_com_o_destino_aberto_e_negado_e_a_escrita_passa(tmp_path, monkeypatch):
    """Measures on Windows what bpo-46003 says: the first attempt is denied with a reader open; the reader
    closes when the denial happens (no clock), and the next attempt goes through."""
    d, alvo = _pasta(tmp_path)
    leitor = open(alvo, "rb")
    negados = []
    real = os.replace

    def replace(origem, destino):
        try:
            return real(origem, destino)
        except PermissionError:
            negados.append(1)
            leitor.close()
            raise

    monkeypatch.setattr(arquivos_json.os, "replace", replace)
    try:
        arquivos_json.gravar_json(alvo, "novo")
    finally:
        leitor.close()
    assert negados == [1]
    assert arquivos_json.ler_json(alvo, str) == "novo"


def test_a_espera_entre_tentativas_tem_teto(tmp_path, monkeypatch):
    """Review of fork PR 312: 0.31 s could run out with a reader that holds longer (antivirus, indexer).
    The wait doubles up to the cap, 1.81 s in all on Windows."""
    monkeypatch.setattr(arquivos_json, "_TENTATIVAS_REPLACE", 12)
    esperas, chamadas = [], []
    monkeypatch.setattr(arquivos_json.time, "sleep", esperas.append)
    monkeypatch.setattr(arquivos_json.os, "replace", _replace_que_nega(11, chamadas))
    d, alvo = _pasta(tmp_path)
    arquivos_json.gravar_json(alvo, "novo")
    assert esperas == [0.01, 0.02, 0.04, 0.08, 0.16] + [0.25] * 6
    assert round(sum(esperas), 2) == 1.81


def test_no_laco_de_eventos_o_replace_negado_nao_dorme(tmp_path, monkeypatch):
    """Review of fork PR 313: sleeping up to 1.81 s inside `async def` would stall the whole loop. One
    attempt only, and the error goes up to the caller."""
    import asyncio

    monkeypatch.setattr(arquivos_json, "_TENTATIVAS_REPLACE", 4)
    monkeypatch.setattr(arquivos_json, "_SERVIDOR_NA_THREAD_PRINCIPAL", True)
    esperas, chamadas = [], []
    monkeypatch.setattr(arquivos_json.time, "sleep", esperas.append)
    monkeypatch.setattr(arquivos_json.os, "replace", _replace_que_nega(2, chamadas))
    d, alvo = _pasta(tmp_path)

    async def dentro():
        arquivos_json.gravar_json(alvo, "novo")

    with pytest.raises(PermissionError):
        asyncio.run(dentro())
    assert len(chamadas) == 1 and esperas == []
    assert [p.name for p in d.iterdir()] == ["a.json"]


def test_thread_de_fundo_com_o_proprio_laco_ainda_tenta_de_novo(tmp_path, monkeypatch):
    """Second review of fork PR 313: maintenance and `_bg` jobs run `asyncio.run` in a thread, where
    waiting stalls no session."""
    import asyncio
    import threading

    monkeypatch.setattr(arquivos_json, "_TENTATIVAS_REPLACE", 4)
    monkeypatch.setattr(arquivos_json, "_SERVIDOR_NA_THREAD_PRINCIPAL", True)
    esperas, chamadas = [], []
    monkeypatch.setattr(arquivos_json.time, "sleep", esperas.append)
    monkeypatch.setattr(arquivos_json.os, "replace", _replace_que_nega(2, chamadas))
    d, alvo = _pasta(tmp_path)
    erro = []

    async def dentro():
        arquivos_json.gravar_json(alvo, "novo")

    def fundo():
        try:
            asyncio.run(dentro())
        except BaseException as e:  # noqa: BLE001 - the test checks it below
            erro.append(e)

    t = threading.Thread(target=fundo)
    t.start()
    t.join(10)
    assert erro == [] and len(chamadas) == 3 and esperas == [0.01, 0.02]
    assert [p.name for p in d.iterdir()] == ["a.json"]


def test_cli_com_asyncio_run_na_thread_principal_ainda_tenta_de_novo(tmp_path, monkeypatch):
    """Third review of fork PR 313: the CLI runs `asyncio.run` on the main thread and does not set the
    server mark; there is no session to protect there."""
    import asyncio

    monkeypatch.setattr(arquivos_json, "_TENTATIVAS_REPLACE", 4)
    monkeypatch.setattr(arquivos_json, "_SERVIDOR_NA_THREAD_PRINCIPAL", False)
    esperas, chamadas = [], []
    monkeypatch.setattr(arquivos_json.time, "sleep", esperas.append)
    monkeypatch.setattr(arquivos_json.os, "replace", _replace_que_nega(2, chamadas))
    d, alvo = _pasta(tmp_path)

    async def dentro():
        arquivos_json.gravar_json(alvo, "novo")

    asyncio.run(dentro())
    assert len(chamadas) == 3 and esperas == [0.01, 0.02]
    assert [p.name for p in d.iterdir()] == ["a.json"]


def test_o_servidor_liga_a_marca_antes_do_mcp_run():
    import ast
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "src" / "delegation_core" / "server.py").read_text(encoding="utf-8")
    run_server = next(n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef) and n.name == "run_server")
    linhas = {}
    for n in ast.walk(run_server):
        if isinstance(n, ast.Call):
            nome = ast.unparse(n.func)
            if nome in ("servidor_na_thread_principal", "mcp.run"):
                linhas.setdefault(nome, n.lineno)
    assert linhas.get("servidor_na_thread_principal", 10**9) < linhas.get("mcp.run", 0)
