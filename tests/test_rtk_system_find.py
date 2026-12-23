"""Testes do porte de `find_cmd.rs` do RTK."""

import pytest

from delegation_core.filtros_saida.modulos.ambiente import Ambiente, Capturado
from delegation_core.filtros_saida.modulos.system import find


def test_group_by_dir():
    files = ["src/a.py", "src/b.py", "tests/test_a.py", "README.md"]
    by_dir = find.group_by_dir(files)
    assert by_dir["."] == ["README.md"]
    assert by_dir["src"] == ["a.py", "b.py"]
    assert by_dir["tests"] == ["test_a.py"]


def test_filter_find_output_format():
    raw = "src/a.py\nsrc/b.py\ntests/test_a.py\nREADME.md\n"
    out = find.filter_find_output(raw)
    assert "4F 3D:" in out
    assert "./ README.md" in out
    assert "src/ a.py b.py" in out
    assert "tests/ test_a.py" in out
    assert "ext: .py(3) .md(1)" in out


def test_filter_find_output_empty():
    assert find.filter_find_output("") == ""
    assert find.filter_find_output("\n   \n") == ""


def test_filter_find_budget_exceeded():
    files = [f"src/file_{i:03d}.py" for i in range(100)]
    raw = "\n".join(files)
    out = find.filter_find_output(raw, max_results=10)
    assert "100F 1D:" in out
    assert "+90 more" in out
    assert "file_000.py" in out
    assert "file_009.py" in out
    assert "file_010.py" not in out


def test_verbatim_actions():
    assert find.executa(["-name", "*.py"]) is True
    assert find.executa(["-exec", "rm", "{}", ";"]) is False
    assert find.executa(["-delete"]) is False
    assert find.trata(["-delete"]) is False
    assert find.trata(["src", "-type", "f"]) is True


def _amb_com_saida(tmp_path, monkeypatch, stdout, stderr="", codigo=0):
    """Ambiente em memoria cujo comando devolve a saida gravada (sem depender do `find` da maquina)."""
    amb = Ambiente.em_memoria(str(tmp_path), env={"PATH": "", "HOME": str(tmp_path)})
    visto = []

    def capturar_linhas(argv, env=None, herdar_stdin=False):
        visto.append(list(argv))
        return Capturado(stdout, stderr, codigo)

    monkeypatch.setattr(amb, "capturar_linhas", capturar_linhas)
    return amb, visto


@pytest.mark.parametrize("comando", ["find", "fd"])
def test_rodar_entrega_ao_runner_um_filtro_de_um_argumento(tmp_path, monkeypatch, comando):
    # O `run_filtered` chama o filtro com UM argumento (o texto). Com um filtro de dois
    # (texto, codigo), `shell 'find ...'` e `fd` morriam em TypeError antes de imprimir.
    # Doze caminhos em duas pastas: o agrupado sai menor que o original (a guarda nao devolve o bruto).
    bruto = "".join(f"src/pacote/mod_{i}.py\n" for i in range(6)) + "".join(f"tests/unit/t_{i}.py\n" for i in range(6))
    amb, visto = _amb_com_saida(tmp_path, monkeypatch, bruto)
    assert find.rodar([".", "-name", "*.py"], amb, comando=comando) == 0
    saida, erro = (b.decode() for b in amb.saida_gravada())
    # A pasta sai com o separador da plataforma (`src\pacote/` no Windows): a assercao nao depende dele.
    assert saida.startswith("12F 2D:\n") and "pacote/ mod_0.py mod_1.py" in saida and erro == ""
    assert visto == [[comando, ".", "-name", "*.py"]]


def test_rodar_respeita_o_max_e_nao_o_repassa_ao_find(tmp_path, monkeypatch):
    bruto = "".join(f"src/file_{i:03d}.py\n" for i in range(30))
    amb, visto = _amb_com_saida(tmp_path, monkeypatch, bruto)
    assert find.rodar([".", "-m", "5", "-type", "f"], amb) == 0
    saida = amb.saida_gravada()[0].decode()
    assert "30F 1D:" in saida and "+25 more" in saida and "file_005.py" not in saida
    assert visto == [["find", ".", "-type", "f"]]
