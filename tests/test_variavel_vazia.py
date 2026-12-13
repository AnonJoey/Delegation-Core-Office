"""Variavel de ambiente que existe vazia nao vira a pasta atual.

`os.environ.get("X", padrao)` devolve "" quando X existe vazia, e `Path("")` e a
pasta atual. Medido em 13/12/2026 no fork com DELEGATION_CORE_HOME vazia: o
`dag_executions.db` ficava relativo a pasta atual (e mais 8 lugares que o Office
nao tem). Mesma classe dos campos vazios do config (doctor, raiz do vault,
ferramentas de disco).
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


def _path_de_variavel_com_padrao(arvore: ast.AST) -> list[int]:
    """`Path(...)` cujo argumento usa `os.environ.get(X, padrao)` ou `os.getenv(X, padrao)`."""
    linhas = []
    for no in ast.walk(arvore):
        if isinstance(no, ast.Call) and ast.unparse(no.func) in ("Path", "pathlib.Path") and no.args:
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
