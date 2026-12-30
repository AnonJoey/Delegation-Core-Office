"""Compressao de saidas (30/12/2026): nada sai cortado sem o caminho de volta, e o diff diz de quem e cada linha."""

import random

import pytest

from delegation_core import config
from delegation_core.compressao import roteador
from delegation_core.compressao.ccr import Guarda
from delegation_core.compressao.diff import DiffCompressor
from delegation_core.compressao.logs import LogCompressor


@pytest.fixture(autouse=True)
def _pasta(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr("delegation_core.cliente_fino.guardar_ccr", lambda *a: False)


def _arquivo(nome, muda=(5, 30), cab=()):
    a, b = (f'"{x}/{nome}"' if "\\" in nome else f"{x}/{nome}" for x in "ab")
    linhas = [f"diff --git {a} {b}", *cab, f"--- {a}", f"+++ {b}"]
    for m in muda:
        linhas += [f"@@ -{m - 3},7 +{m - 3},7 @@", *(f" linha {m + i}" for i in (-3, -2, -1)), f"-linha {m}",
                   f"+linha {m} mudou", *(f" linha {m + i}" for i in (1, 2, 3))]
    return linhas


def _commit(n, *arquivos):
    return [f"commit {n * 40}", "Author: a <a@b>", "", f"    assunto do commit {n}", "",
            *(x for a in arquivos for x in a), ""]


def test_log_p_mantem_os_commits_e_da_a_dica():
    t = "\n".join(_commit("1", _arquivo("a.md"), _arquivo("b.md")) + _commit("2", _arquivo("a.md")) + _commit("3", _arquivo("c.md")))
    r = roteador.comprimir(t, tipo="diff", kompress=False)
    assert r["compressor"] == "diff"
    for n in "123":
        assert f"commit {n * 40}" in r["output"] and f"assunto do commit {n}" in r["output"]
    assert "[4 files changed, +8 -8 lines]" in r["output"]
    assert r["cache_key"] in r["output"] and Guarda().get(r["cache_key"]) == t


def test_log_p_com_muitos_arquivos_mantem_cada_um_no_seu_commit():
    um = [_arquivo(f"p{i}.md", (5,)) for i in range(15)]
    dois = [_arquivo(f"q{i}.md", (5, 30)) for i in range(15)]
    s = DiffCompressor().compress("\n".join(_commit("1", *um) + _commit("2", *dois))).compressed
    primeiro, segundo = s.split("commit " + "2" * 40)
    assert "q0.md" not in primeiro and "assunto do commit 1" in primeiro
    assert "p0.md" not in segundo.split("[30 files changed")[0] and "10 files omitted" in segundo


def test_nome_entre_aspas_e_modo_do_arquivo():
    novo = ["diff --git a/x.sh b/x.sh", "new file mode 100755", "--- /dev/null", "+++ b/x.sh", "@@ -0,0 +1 @@", "+oi"]
    so_modo = ["diff --git a/y.sh b/y.sh", "old mode 100644", "new mode 100755"]
    renome = [r'diff --git "a/\303\241.md" "b/\303\251.md"', "similarity index 100%", r'rename from "\303\241.md"',
              r'rename to "\303\251.md"']
    t = "\n".join(_arquivo("a.md") + novo + _arquivo(r"relat\303\263rio.md") + so_modo + _arquivo("z.md") + renome)
    s = DiffCompressor().compress(t).compressed
    assert "[6 files changed, +7 -6 lines]" in s
    assert "new file mode 100755" in s and "old mode 100644\nnew mode 100755" in s
    assert s.index(r'diff --git "a/\303\241.md"') < s.index("similarity index 100%")


def test_busca_mostra_o_que_nao_e_achado_e_da_a_dica():
    achados = [f"src/a{i % 4}.py:{i}:valor distinto numero {i * 7919} do arquivo com texto comprido {i * 31}" for i in range(24)]
    t = "\n".join([*achados, "grep: segredo/x: Permission denied", "Binary file dados.bin matches"])
    r = roteador.comprimir(t, tipo="search", kompress=False)
    assert r["compressor"] == "search" and r["shown_tokens"] < r["raw_tokens"]
    assert "Permission denied" in r["output"] and "Binary file dados.bin" in r["output"]
    assert Guarda().get(r["cache_key"]) == t and r["cache_key"] in r["output"]


def test_log_cortado_em_menos_da_metade_da_a_dica():
    sorteio = random.Random(3)
    linhas = [sorteio.choice([f"ERROR modulo_{sorteio.randint(1, 999)}: falha {sorteio.random()}", f'  File "/a/b{i}.py", line {i}',
                              f"passo {i} {sorteio.random()} " + "x" * 40, f"WARNING w{i}: {sorteio.random()}"]) for i in range(60)]
    t = "\n".join(linhas)
    r = roteador.comprimir(t, tipo="log", kompress=False)
    assert r["compressor"] == "log" and [x for x in linhas if x not in r["output"]]
    assert LogCompressor().compress(t, store=Guarda()).cache_key is None, "o caso e o do corte em que o compressor nao da a dica"
    assert Guarda().get(r["cache_key"]) == t and r["cache_key"] in r["output"]
