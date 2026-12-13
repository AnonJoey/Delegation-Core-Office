"""O Observatorio (dashboard/src/grimstone): os dados que ele mostra, as rotas que ele chama e como e servido.

A pagina e so de leitura e nao tem etapa de build, entao o que pode quebrar em silencio e o que estes testes
guardam:

1. `dados/codigo.json` e gerado do proprio repositorio. Guardado e desatualizado, a pagina afirmaria numeros
   de um codigo que ja mudou.
2. A pagina chama a API por texto, como o painel classico. Rota renomeada no Python nao quebra nada em lugar
   nenhum e aparece como tela vazia (ver `test_contrato_do_painel.py`).
3. A janela do Tauri roda com `style-src 'self'; script-src 'self'`: estilo ou script dentro do HTML e
   bloqueado la e funciona no navegador, que e onde se testa.
4. A pagina nao pode pedir nada a rede: fonte, script ou imagem de fora.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import re
import threading
from delegation_core.servidor_http import ServidorHTTP
from pathlib import Path

import pytest

from delegation_core import dashboard_api

RAIZ = Path(__file__).resolve().parents[1]
PASTA = RAIZ / "dashboard" / "src" / "grimstone"
ARQUIVOS_DA_PAGINA = ("index.html", "observatorio.css", "observatorio.js", "ceu.js")


def _script(nome: str):
    spec = importlib.util.spec_from_file_location(nome, RAIZ / "scripts" / f"{nome}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- os dados

def test_mapa_do_codigo_guardado_e_o_que_o_gerador_produz_hoje():
    gerador = _script("gerar_mapa_do_codigo")
    assert (PASTA / "dados" / "codigo.json").read_text(encoding="utf-8") == gerador.serializar(gerador.montar()), (
        "rode: python3 scripts/gerar_mapa_do_codigo.py")


def test_mapa_do_codigo_fecha_a_conta():
    d = json.loads((PASTA / "dados" / "codigo.json").read_text(encoding="utf-8"))
    tt = d["totais"]
    assert tt["linhas"] == sum(m["linhas"] for m in d["modulos"])
    assert tt["linhas"] == tt["linhas_autorais"] + sum(o["linhas"] for o in d["origens"])
    assert tt["ferramentas"] == len(d["ferramentas"]) == sum(tt["ferramentas_por_classe"].values())
    assert tt["modulos"] == len(d["modulos"]) and all(m["linhas"] > 0 for m in d["modulos"])
    for m in d["modulos"]:
        assert m["linhas"] == sum(m["por_origem"].values()), m["nome"]
    # Toda origem declarada no arquivo de terceiros aparece, com licenca e endereco de onde veio.
    assert {o["nome"] for o in d["origens"]} >= {"Graphify", "RTK", "Headroom", "ai-memory"}
    for o in d["origens"]:
        assert o["licencas"] and o["upstream"].startswith("https://github.com/") and o["linhas"] > 0, o["nome"]


def test_toda_ferramenta_destrutiva_do_mapa_e_destrutiva_na_politica():
    from delegation_core.governanca.politica import DESTRUTIVAS, classe_de
    d = json.loads((PASTA / "dados" / "codigo.json").read_text(encoding="utf-8"))
    nomes = {"leitura": "read", "escrita": "write", "destrutiva": "destructive"}
    for f in d["ferramentas"]:
        assert classe_de(f["nome"]) == nomes[f["classe"]], f["nome"]
    assert {f["nome"] for f in d["ferramentas"] if f["classe"] == "destrutiva"} <= DESTRUTIVAS


def test_estante_marca_so_o_que_tem_origem_declarada():
    d = json.loads((PASTA / "dados" / "codigo.json").read_text(encoding="utf-8"))
    marcados = {r["nome"].lower() for c in d["biblioteca"] for r in c["repos"] if r["aqui"]}
    assert marcados == {o["nome"].lower() for o in d["origens"]}
    nomes = [r["nome"].lower() for c in d["biblioteca"] for r in c["repos"]]
    assert len(nomes) == len(set(nomes)), "repositorio repetido na estante"


def test_vault_de_demonstracao_e_o_que_o_gerador_produz(tmp_path, monkeypatch):
    gerador = _script("gerar_demo_do_observatorio")
    monkeypatch.setattr(gerador, "DESTINO", tmp_path / "demo.json")
    monkeypatch.setattr(gerador, "RAIZ", tmp_path)
    assert gerador.main() == 0
    assert (tmp_path / "demo.json").read_text(encoding="utf-8") == (PASTA / "dados" / "demo.json").read_text(encoding="utf-8")
    d = json.loads((PASTA / "dados" / "demo.json").read_text(encoding="utf-8"))
    ids = {n["id"] for n in d["graph"]["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in d["graph"]["edges"])


# ---------------------------------------------------------------- o contrato com a API

def _rotas_chamadas() -> set[str]:
    texto = (PASTA / "observatorio.js").read_text(encoding="utf-8")
    return set(re.findall(r"""api\(\s*[`"'](/api/[a-z_/]+)""", texto))


def _rotas_servidas() -> set[str]:
    texto = (RAIZ / "src" / "delegation_core" / "dashboard_api.py").read_text(encoding="utf-8")
    return set(re.findall(r'(?:parsed\.path|caminho) == "(/api/[^"]+)"', texto))


def test_toda_rota_que_a_pagina_chama_e_servida():
    chamadas = _rotas_chamadas()
    assert {"/api/status", "/api/vault/graph", "/api/vault/note", "/api/vault/backlinks"} <= chamadas
    assert chamadas - _rotas_servidas() == set()


def test_o_vault_de_demonstracao_responde_as_mesmas_rotas():
    texto = (PASTA / "observatorio.js").read_text(encoding="utf-8")
    no_demo = set(re.findall(r'case "(/api/[a-z_/]+)"', texto))
    assert _rotas_chamadas() == no_demo


def test_a_pagina_so_le():
    texto = (PASTA / "observatorio.js").read_text(encoding="utf-8") + (PASTA / "ceu.js").read_text(encoding="utf-8")
    assert not re.search(r"""method:\s*["'](POST|PUT|DELETE|PATCH)""", texto)


def test_a_porta_padrao_e_a_do_painel_classico():
    padrao = r"const PORTA_PADRAO_DO_PAINEL = (\d+);"
    classico = re.search(padrao, (RAIZ / "dashboard" / "src" / "main.js").read_text(encoding="utf-8"))
    novo = re.search(padrao, (PASTA / "observatorio.js").read_text(encoding="utf-8"))
    assert classico and novo and classico.group(1) == novo.group(1)


# ---------------------------------------------------------------- a pagina na janela do Tauri e sem rede

def test_html_sem_estilo_nem_script_embutido():
    html = (PASTA / "index.html").read_text(encoding="utf-8")
    assert "<style" not in html and not re.search(r"\sstyle\s*=", html)
    assert not re.search(r"\son[a-z]+\s*=", html), "manipulador de evento no HTML"
    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S):
        assert "src=" in m.group(1) and not m.group(2).strip()


def test_a_pagina_nao_pede_nada_a_rede():
    for nome in ARQUIVOS_DA_PAGINA:
        texto = (PASTA / nome).read_text(encoding="utf-8")
        de_fora = [u for u in re.findall(r"https?://[^\s\"'`)<>]+", texto)
                   if not u.startswith(("http://127.0.0.1", "http://www.w3.org/", "http://demo"))]
        assert de_fora == [], f"{nome}: {de_fora}"
        assert "@import" not in texto and "innerHTML" not in texto, nome


# ---------------------------------------------------------------- as fontes da identidade vem junto

FONTES = PASTA / "fontes"
FAMILIAS = {"titulo": "Saira", "texto": "IBM Plex Sans", "mono": "IBM Plex Mono"}


def _regras_de_fonte() -> list[dict[str, str]]:
    css = (FONTES / "fontes.css").read_text(encoding="utf-8")
    regras = []
    for corpo in re.findall(r"@font-face\s*\{(.*?)\}", css, re.S):
        regras.append({k.strip(): v.strip() for k, v in (d.split(":", 1) for d in corpo.split(";") if ":" in d)})
    return regras


def test_as_fontes_sao_arquivos_desta_pasta_e_nao_enderecos():
    css = (FONTES / "fontes.css").read_text(encoding="utf-8")
    assert "http" not in css and "@import" not in css
    regras = _regras_de_fonte()
    assert len(regras) == 8
    for r in regras:
        nome = re.fullmatch(r'url\("([a-z0-9-]+\.woff2)"\) format\("woff2"\)', r["src"]).group(1)
        assert (FONTES / nome).read_bytes()[:4] == b"wOF2", nome
    usados = {re.search(r'url\("([^"]+)"', r["src"]).group(1) for r in regras}
    assert usados == {f.name for f in FONTES.glob("*.woff2")}, "arquivo de fonte sem regra, ou regra sem arquivo"
    assert sum(f.stat().st_size for f in FONTES.glob("*.woff2")) < 400_000


def test_as_fontes_guardadas_sao_as_que_foram_baixadas():
    import hashlib
    somas = dict(reversed(linha.split()) for linha in (FONTES / "SHA256SUMS").read_text().splitlines())
    assert set(somas) == {f.name for f in FONTES.glob("*.woff2")}
    for nome, soma in somas.items():
        assert hashlib.sha256((FONTES / nome).read_bytes()).hexdigest() == soma, nome


def test_cada_fonte_embutida_tem_a_licenca_ao_lado():
    for arquivo, dono in (("OFL-Saira.txt", "The Saira Project Authors"), ("OFL-IBM-Plex.txt", "IBM Corp.")):
        texto = (FONTES / arquivo).read_text(encoding="utf-8")
        assert "SIL OPEN FONT LICENSE Version 1.1" in texto and dono in texto.splitlines()[0]
    leiame = (FONTES / "README.md").read_text(encoding="utf-8")
    for f in FONTES.glob("*.woff2"):
        assert f.name in leiame, f.name


def test_todo_peso_que_a_pagina_pede_existe_na_fonte_embutida():
    """Peso pedido e nao embutido vira negrito sintetico ou cai na fonte do sistema, sem erro nenhum."""
    faixas: dict[str, list[tuple[int, int]]] = {}
    for r in _regras_de_fonte():
        ns = [int(n) for n in r["font-weight"].split()]
        faixas.setdefault(r["font-family"].strip('"'), []).append((ns[0], ns[-1]))
    assert set(faixas) == set(FAMILIAS.values())
    css = (PASTA / "observatorio.css").read_text(encoding="utf-8")
    for var, familia in FAMILIAS.items():
        assert re.search(rf'--{var}:\s*"{familia}"', css), f"--{var} nao comeca por {familia}"
    pedidos = re.findall(r"font:\s*(\d{3})\s[^;]*var\(--(titulo|texto|mono)\)", css)
    assert len(pedidos) > 30
    for peso, var in pedidos:
        assert any(a <= int(peso) <= b for a, b in faixas[FAMILIAS[var]]), f"{FAMILIAS[var]} {peso} nao esta embutida"


def test_a_pagina_carrega_as_fontes_antes_do_estilo():
    html = (PASTA / "index.html").read_text(encoding="utf-8")
    folhas = re.findall(r'<link rel="stylesheet" href="([^"]+)">', html)
    assert folhas == ["fontes/fontes.css", "observatorio.css"]


def test_sem_travessao_nos_arquivos_do_observatorio():
    for arq in [*(PASTA / n for n in ARQUIVOS_DA_PAGINA), PASTA / "dados" / "biblioteca.json", PASTA / "dados" / "demo.json",
                RAIZ / "scripts" / "gerar_mapa_do_codigo.py", RAIZ / "scripts" / "gerar_demo_do_observatorio.py"]:
        texto = arq.read_text(encoding="utf-8")
        assert chr(0x2014) not in texto and chr(0x2013) not in texto, arq.name


def test_todo_texto_tem_as_duas_linguas():
    texto = (PASTA / "observatorio.js").read_text(encoding="utf-8")
    pt = texto[texto.index("  pt: {"):texto.index("  en: {")]
    en = texto[texto.index("  en: {"):texto.index("};", texto.index("  en: {"))]
    chaves = lambda trecho: set(re.findall(r"(?:^|[{,\s])([a-z_]+): \"", trecho))  # noqa: E731
    assert chaves(pt) == chaves(en) and len(chaves(pt)) > 60
    html = (PASTA / "index.html").read_text(encoding="utf-8")
    assert set(re.findall(r'data-t="([a-z_]+)"', html)) <= chaves(pt)
    assert set(re.findall(r'\bt\("([a-z_]+)"', texto)) <= chaves(pt)


# ---------------------------------------------------------------- como e servido

@pytest.fixture
def porta():
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _pegar(porta: int, caminho: str) -> tuple[int, str, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    conn.request("GET", caminho)                      # sem token: e arquivo estatico
    r = conn.getresponse()
    corpo = r.read()
    conn.close()
    return r.status, r.getheader("Content-Type") or "", corpo


@pytest.mark.parametrize("caminho, tipo", [
    ("/grimstone/", "text/html"), ("/grimstone", "text/html"), ("/grimstone/index.html", "text/html"),
    ("/grimstone/observatorio.css", "text/css"), ("/grimstone/observatorio.js", "application/javascript"),
    ("/grimstone/ceu.js", "application/javascript"), ("/grimstone/dados/codigo.json", "application/json"),
    ("/grimstone/dados/demo.json", "application/json"),
    ("/grimstone/fontes/fontes.css", "text/css"), ("/grimstone/fontes/saira-variavel-latin.woff2", "font/woff2"),
    ("/grimstone/fontes/ibm-plex-mono-400-latin.woff2", "font/woff2"),
])
def test_o_sidecar_entrega_os_arquivos_do_observatorio_sem_token(porta, caminho, tipo):
    status, ct, corpo = _pegar(porta, caminho)
    assert status == 200 and ct.startswith(tipo) and len(corpo) > 100


@pytest.mark.parametrize("caminho", [
    "/grimstone/../main.js",                                   # sai da pasta do Observatorio
    "/grimstone/../../../pyproject.toml",
    "/grimstone/../../../src/delegation_core/versoes_entregues_docs.json",
    "/grimstone/%2e%2e/main.js",
    "/grimstone/dados/nao-existe.json",
    "/grimstone/dados/",
    "/grimstone/observatorio.py",
    "/grimstone/fontes/OFL-Saira.txt",                          # so os sufixos conhecidos saem sem token
    "/grimstone/fontes/../../main.js",
    "/grimstoneX/index.html",
])
def test_o_que_nao_e_do_observatorio_nao_sai_por_essa_porta(porta, caminho):
    status, _ct, corpo = _pegar(porta, caminho)
    assert status in (401, 404), (caminho, status)
    assert b"PORTA_PADRAO_DO_PAINEL" not in corpo and b"[project]" not in corpo


def test_a_api_continua_pedindo_token(porta):
    assert _pegar(porta, "/api/status")[0] == 401
    assert _pegar(porta, "/api/vault/graph")[0] == 401


def test_o_painel_classico_tem_o_atalho_para_o_observatorio():
    html = (RAIZ / "dashboard" / "src" / "index.html").read_text(encoding="utf-8")
    assert 'href="grimstone/index.html"' in html
