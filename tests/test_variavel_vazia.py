"""Variavel de ambiente que existe vazia nao vira a pasta atual.

`os.environ.get("X", padrao)` devolve "" quando X existe vazia, e `Path("")` e a
pasta atual. Medido em 13/12/2026 no fork com DELEGATION_CORE_HOME vazia: o
`dag_executions.db` ficava relativo a pasta atual (e mais 8 lugares que o Office
nao tem). Mesma classe dos campos vazios do config (doctor, raiz do vault,
ferramentas de disco).

O mesmo vale para numero: `int(os.environ.get(X, "2"))` com X vazia levanta
ValueError. Medido em 13/12/2026: DC_GRAFOS_EM_MEMORIA vazia derrubava o import do
motor de grafos, e GRAPHIFY_GOOGLE_WORKSPACE_TIMEOUT cada export do Google Workspace.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def _path_de_variavel_com_padrao(arvore: ast.AST, conversores=("Path", "pathlib.Path")) -> list[int]:
    """`Path(...)` (ou outro conversor) cujo argumento usa `os.environ.get(X, padrao)` ou `os.getenv(X, padrao)`."""
    # leitura dentro de try que pega ValueError ja trata o vazio (kompress_compressor)
    protegidas = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Try) and any(
                h.type is not None and any(x in ast.unparse(h.type) for x in ("ValueError", "Exception"))
                for h in no.handlers):
            for corpo in no.body:
                protegidas |= {id(sub) for sub in ast.walk(corpo)}
    linhas = []
    for no in ast.walk(arvore):
        if isinstance(no, ast.Call) and ast.unparse(no.func) in conversores and no.args and id(no) not in protegidas:
            for sub in ast.walk(no.args[0]):
                if isinstance(sub, ast.Call) and ast.unparse(sub.func) in ("os.environ.get", "os.getenv") \
                        and len(sub.args) == 2:
                    linhas.append(no.lineno)
    return linhas


def test_nenhum_path_de_variavel_com_padrao_no_get():
    achados = []
    for p in sorted((RAIZ / "src").rglob("*.py")):
        try:
            arvore = ast.parse(p.read_bytes())
        except SyntaxError:
            continue
        achados += [f"{p.relative_to(RAIZ)}:{n}" for n in _path_de_variavel_com_padrao(arvore)]
    assert not achados, ("Path(os.environ.get(X, padrao)): com X vazia vira a pasta atual; use "
                         "os.environ.get(X) or padrao\n  " + "\n  ".join(achados))


def test_nenhum_numero_de_variavel_com_padrao_no_get():
    achados = []
    for p in sorted((RAIZ / "src").rglob("*.py")):
        try:
            arvore = ast.parse(p.read_bytes())
        except SyntaxError:
            continue
        achados += [f"{p.relative_to(RAIZ)}:{n}" for n in _path_de_variavel_com_padrao(arvore, ("int", "float"))]
    assert not achados, ("int/float(os.environ.get(X, padrao)): com X vazia levanta ValueError; use "
                         "os.environ.get(X) or padrao\n  " + "\n  ".join(achados))


@pytest.mark.parametrize("trecho, pega", [
    ('int(os.environ.get("X", "2"))', True),
    ('float(os.getenv("X", "3600"))', True),
    ('int(os.environ.get("X") or "2")', False),
    ('try:\n    v = float(os.environ.get("X", "20000"))\nexcept ValueError:\n    v = 20.0', False),
])
def test_a_varredura_de_numero_pega_o_padrao_no_get(trecho, pega):
    assert bool(_path_de_variavel_com_padrao(ast.parse(trecho), ("int", "float"))) is pega


@pytest.mark.parametrize("trecho, pega", [
    ('Path(os.environ.get("X", Path.home() / ".x"))', True),
    ('Path(base or os.environ.get("X", "/srv"))', True),
    ('Path(os.getenv("X", "/srv"))', True),
    ('Path(os.environ.get("X") or Path.home() / ".x")', False),
    ('Path(os.environ["X"])', False),
])
def test_a_varredura_pega_o_padrao_no_get_e_so_ele(trecho, pega):
    assert bool(_path_de_variavel_com_padrao(ast.parse(trecho))) is pega


def test_com_as_variaveis_vazias_nada_cai_na_pasta_atual(tmp_path):
    programa = (
        "import os\n"
        "from delegation_core import dag_runner\n"
        "caminhos = [dag_runner.DB_PATH]\n"
        # sem raiz e relativo a pasta atual; "/srv/data/house" nao e absoluto no Windows (falta a unidade),
        # mas tem raiz
        "print(sum(not c.anchor for c in caminhos))\n"
        "print(sorted(os.listdir('.')))\n"
    )
    casa = tmp_path / "casa"
    casa.mkdir()
    atual = tmp_path / "atual"
    atual.mkdir()
    # o ambiente do teste (no Windows o filho precisa dele inteiro), com a casa trocada e as tres vazias
    amb = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    amb.update({"HOME": str(casa), "USERPROFILE": str(casa), "PYTHONPATH": str(RAIZ / "src"),
                "DELEGATION_CORE_HOME": "", "XDG_CACHE_HOME": "", "HOUSE_ROOT": ""})
    r = subprocess.run([sys.executable, "-P", "-c", programa], cwd=atual, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=amb, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    sem_raiz, conteudo = r.stdout.splitlines()
    assert sem_raiz == "0"
    assert conteudo == "[]"

def test_com_a_variavel_numerica_vazia_o_motor_de_grafos_importa_e_vale_o_padrao(tmp_path):
    programa = "from delegation_core.consulta_grafo import motor\nprint(motor.MAX_EM_MEMORIA)\n"
    amb = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    amb.update({"PYTHONPATH": str(RAIZ / "src"), "DC_GRAFOS_EM_MEMORIA": ""})
    r = subprocess.run([sys.executable, "-P", "-c", programa], cwd=tmp_path, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=amb, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.split() == ["2"]


def test_export_do_workspace_com_o_prazo_vazio_vale_120_s(tmp_path, monkeypatch):
    from delegation_core.graph import google_workspace as gw
    visto = {}

    def run_falso(cmd, **kw):
        visto["timeout"] = kw.get("timeout")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setenv("GRAPHIFY_GOOGLE_WORKSPACE_TIMEOUT", "")
    monkeypatch.setattr(gw.shutil, "which", lambda nome: "/bin/gws-falso")
    monkeypatch.setattr(gw.subprocess, "run", run_falso)
    gw._run_gws_export("id", "text/plain", tmp_path / "saida.txt")
    assert visto["timeout"] == 120
