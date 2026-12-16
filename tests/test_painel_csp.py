"""Strict Tauri CSP guard for dashboard/src (index.html, main.js, and grimstone/*).

With `style-src 'self'` and `script-src 'self'` (no 'unsafe-inline'), the Tauri webview rejects
inline style attributes, <style> tags, setAttribute("style", ...), inline event handlers
(onclick=...), and javascript: URLs. This guard enforces compliance across all frontend files
and verifies that connect-src permits Tauri's IPC protocol (ipc: and http://ipc.localhost).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
SRC = RAIZ / "dashboard" / "src"
CONF = RAIZ / "dashboard" / "src-tauri" / "tauri.conf.json"

ATRIBUTO = re.compile(r"""(?<![\w.$-])style\s*=\s*(?:\\?["'`]|\$\{)""", re.I)
SET_ATTRIBUTE = re.compile(r"""setAttribute\(\s*["'`]style["'`]""", re.I)
ELEMENTO = re.compile(r"""<style\b|createElement\(\s*["'`]style["'`]""", re.I)
MANIPULADOR = re.compile(r"""(?<![\w.$-])on[a-z]+\s*=\s*(?:\\?["'`]|\$\{)""", re.I)
URL_JAVASCRIPT = re.compile(r"""(?<![\w.$-])(?:href|src|action|formaction)\s*=\s*\\?["'`]?\s*javascript:""", re.I)


def _diretivas() -> dict[str, list[str]] | None:
    csp = json.loads(CONF.read_text(encoding="utf-8"))["app"]["security"].get("csp")
    if csp is None:
        return None
    if isinstance(csp, str):
        return {partes[0]: partes[1:] for partes in (d.split() for d in csp.split(";")) if partes}
    return {nome: (v.split() if isinstance(v, str) else list(v)) for nome, v in csp.items()}


def _bloqueia(diretivas: dict[str, list[str]] | None, *recuo: str) -> bool:
    if diretivas is None:
        return False
    fontes = next((diretivas[d] for d in (*recuo, "default-src") if d in diretivas), None)
    if fontes is None:
        return False
    nonce_ou_hash = any(f.strip("'").startswith(("nonce-", "sha256-", "sha384-", "sha512-")) for f in fontes)
    return "'unsafe-inline'" not in fontes or nonce_ou_hash


def _arquivos() -> list[Path]:
    grimstone = SRC / "grimstone"
    lista = [SRC / "index.html", SRC / "main.js", *sorted(grimstone.glob("*.html")), *sorted(grimstone.glob("*.js"))]
    assert all(a.is_file() for a in lista) and len(lista) >= 5, lista
    return lista


def _achados(padroes: list[tuple[str, re.Pattern[str]]]) -> list[str]:
    achados = []
    for arq in _arquivos():
        for n, linha in enumerate(arq.read_text(encoding="utf-8").splitlines(), 1):
            for nome, padrao in padroes:
                if padrao.search(linha):
                    achados.append(f"{arq.relative_to(SRC)}:{n}: {nome}: {linha.strip()[:100]}")
    return achados


def test_a_csp_do_app_e_lida_do_tauri_conf():
    diretivas = _diretivas()
    assert diretivas, diretivas
    assert "style-src" in diretivas or "default-src" in diretivas, diretivas
    assert "script-src" in diretivas or "default-src" in diretivas, diretivas


def test_sem_estilo_embutido_que_a_csp_do_app_recusa():
    diretivas = _diretivas()
    padroes = []
    if _bloqueia(diretivas, "style-src-attr", "style-src"):
        padroes += [("atributo style", ATRIBUTO), ('setAttribute("style")', SET_ATTRIBUTE)]
    if _bloqueia(diretivas, "style-src-elem", "style-src"):
        padroes += [("elemento <style>", ELEMENTO)]
    if not padroes:
        pytest.skip("a CSP do app deixa estilo embutido")
    achados = _achados(padroes)
    assert not achados, (
        "estilo embutido que a CSP do app (tauri.conf.json) recusa; use classe no styles.css ou, se depende do "
        "dado, data-* e aplicarEstiloDosDados() no main.js:\n" + "\n".join(achados))


def test_sem_script_embutido_que_a_csp_do_app_recusa():
    diretivas = _diretivas()
    padroes = []
    if _bloqueia(diretivas, "script-src-attr", "script-src"):
        padroes += [("manipulador on<evento>=", MANIPULADOR)]
    if _bloqueia(diretivas, "script-src-elem", "script-src"):
        padroes += [("URL javascript:", URL_JAVASCRIPT)]
    if not padroes:
        pytest.skip("a CSP do app deixa script embutido")
    achados = _achados(padroes)
    assert not achados, (
        "script embutido que a CSP do app (tauri.conf.json) recusa; ligue o evento com addEventListener depois do "
        "innerHTML:\n" + "\n".join(achados))


def test_connect_src_deixa_o_invoke_usar_o_protocolo_ipc():
    js = (RAIZ / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")
    if "invoke(" not in js:
        pytest.skip("o painel nao chama o invoke do Tauri")
    csp = json.loads(CONF.read_text(encoding="utf-8"))["app"]["security"]["csp"]
    diretivas = {d.split()[0]: d.split()[1:] for d in (x.strip() for x in csp.split(";")) if d}
    connect = diretivas.get("connect-src", diretivas.get("default-src", []))
    assert "ipc:" in connect and "http://ipc.localhost" in connect, connect
