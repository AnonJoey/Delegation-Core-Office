"""Portao: teste novo nao poe teto no tempo de parede sem dizer por que aguenta.

Testes presos ao relogio falham sem defeito com carga ou com relogio grosso. Em 12/12/2026,
no CI do Windows, a sincronia da busca deu 1,29 s contra o teto de 1 s com o codigo certo e
deixou o master vermelho (run 49021765255); no fork, a mistura ou o IRC caiu em 13 de 48
suites numa noite. A regra "nao meca tempo de parede" estava escrita e voltou; por isso
este portao.

O detector acha, dentro de um `assert`, uma comparacao que poe teto numa diferenca de
relogio (`time.time()`, `time.monotonic()`, `time.perf_counter()` e os `_ns`), direto ou
por um nome atribuido a ela na mesma funcao. Piso (`decorrido > 0.9`) nao conta: a maquina
lenta nao o derruba.

Para provar "nao esperou", use `tests/_espera.py`: o trabalho lento fica preso e o teste
pergunta se ele ja saiu. Quando o teto e o proprio requisito (um prazo de matar processo,
um limite de outro programa), ponha o teste em EXCECOES com a margem: o esperado, o teto e
o que o defeito daria.
"""
from __future__ import annotations

import ast
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
RELOGIOS = {"time", "monotonic", "perf_counter", "time_ns", "monotonic_ns", "perf_counter_ns"}

#: "arquivo::funcao" -> por que o teto aguenta. Medido no codigo de cada teste em 13/12/2026.
EXCECOES = {
    "tests/test_sintese_divisao_e_servico_30_12.py::test_texto_repetido_nao_custa_o_quadrado":
        "custo linear, 0,03 s medidos em 30/12; teto 5 s; o defeito (quadratico) passa dos 5 s",
    "tests/test_daemon_travado.py::test_call_tool_contra_um_daemon_mudo_levanta_daemon_unresponsive":
        "prazo de 1,5 s; teto 20 s; o defeito e esperar o daemon mudo para sempre",
}


def _e_relogio(no: ast.AST) -> bool:
    if not isinstance(no, ast.Call):
        return False
    f = no.func
    if isinstance(f, ast.Attribute):
        return f.attr in RELOGIOS
    return isinstance(f, ast.Name) and f.id in RELOGIOS - {"time"}


def _mede(no: ast.AST, nomes: set[str]) -> bool:
    if isinstance(no, ast.Name):
        return no.id in nomes
    if isinstance(no, ast.BinOp) and isinstance(no.op, ast.Sub):
        return any(_e_relogio(x) for lado in (no.left, no.right) for x in ast.walk(lado))
    if isinstance(no, ast.Call) and isinstance(no.func, ast.Name) and no.func.id in ("round", "abs", "float"):
        return any(_mede(a, nomes) for a in no.args)
    return False


def tetos_de_relogio(fonte: str) -> list[tuple[str, int]]:
    """(funcao, linha) de cada `assert` que poe teto numa diferenca de relogio."""
    achados = []
    for fn in ast.walk(ast.parse(fonte)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nomes = set()
        for no in ast.walk(fn):
            if isinstance(no, ast.Assign) and _mede(no.value, set()):
                nomes |= {t.id for t in no.targets if isinstance(t, ast.Name)}
        for no in ast.walk(fn):
            if not isinstance(no, ast.Assert):
                continue
            for c in ast.walk(no.test):
                if not isinstance(c, ast.Compare):
                    continue
                lados = [c.left, *c.comparators]
                for i, op in enumerate(c.ops):
                    if (isinstance(op, (ast.Lt, ast.LtE)) and _mede(lados[i], nomes)) or \
                       (isinstance(op, (ast.Gt, ast.GtE)) and _mede(lados[i + 1], nomes)):
                        achados.append((fn.name, no.lineno))
    return achados


def _no_repositorio() -> dict[str, int]:
    achados = {}
    for arq in sorted((RAIZ / "tests").rglob("*.py")):
        rel = arq.relative_to(RAIZ).as_posix()
        for fn, linha in tetos_de_relogio(arq.read_text(encoding="utf-8")):
            achados.setdefault(f"{rel}::{fn}", linha)
    return achados


def test_o_detector_acha_os_jeitos_conhecidos():
    fonte = '''
import time
def test_direto():
    t0 = time.monotonic()
    assert time.monotonic() - t0 < 1
def test_pelo_nome():
    inicio = time.time()
    dt = time.time() - inicio
    assert ok and dt < 1.5
def test_intervalo():
    assert 0.9 < time.perf_counter() - t < 30
def test_invertido():
    assert 2 > __import__("time").time() - t
def test_piso_nao_conta():
    assert time.monotonic() - t0 >= 0.9
def test_sem_relogio():
    assert len(x) - 1 < 3
'''
    assert [f for f, _ in tetos_de_relogio(fonte)] == ["test_direto", "test_pelo_nome", "test_intervalo",
                                                     "test_invertido"]


def test_nenhum_teto_de_relogio_fora_das_excecoes():
    novos = {k: v for k, v in _no_repositorio().items() if k not in EXCECOES}
    assert not novos, (
        "teste com teto de tempo de parede (falha sem defeito com carga ou relogio grosso): "
        f"{novos}. Prove 'nao esperou' com tests/_espera.py, ou ponha o teste em EXCECOES com a margem.")


def test_toda_excecao_ainda_existe():
    sobrando = sorted(set(EXCECOES) - set(_no_repositorio()))
    assert not sobrando, f"excecao sem teto no codigo (tire de EXCECOES): {sobrando}"
