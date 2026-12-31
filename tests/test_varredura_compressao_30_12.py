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


def test_git_show_grande_comeca_pelo_commit():
    for primeiro in ((5,), (5, 30)):  # o primeiro arquivo cortado, ou mantido no meio dos outros
        arquivos = [_arquivo("a0.txt", primeiro)] + [_arquivo(f"b{i}.txt", (5, 30) if i % 2 else (5, 30, 60)) for i in range(29)]
        t = "\n".join(_commit("1", *arquivos))
        r = roteador.comprimir(t, tipo="diff", kompress=False)
        assert r["compressor"] == "diff" and "files omitted" in r["output"]
        assert r["output"].split("\n")[:4] == t.split("\n")[:4]


SEM_HUNK = {
    "binario": ["diff --git a/b.dat b/b.dat", "index 1..2 100644", "Binary files a/b.dat and b/b.dat differ"],
    "renomeado": ["diff --git a/x b/y", "similarity index 100%", "rename from x", "rename to y"],
    "modo": ["diff --git a/x.sh b/x.sh", "old mode 100644", "new mode 100755"],
    "vazio": ["diff --git a/v b/v", "new file mode 100644", "index 0000000..e69de29"],
}


@pytest.mark.parametrize("fim", SEM_HUNK)
@pytest.mark.parametrize("abre", ["commit " + "2" * 40, "commit " + "2" * 40 + " (HEAD -> main)", "2222222 assunto curto",
                                  "From " + "2" * 40 + " Mon Sep 17 00:00:00 2001", "Submodule lib 1111111..2222222:"])
def test_commit_depois_de_arquivo_sem_hunk(fim, abre):
    t = "\n".join([*_commit("1", _arquivo("a.md"), SEM_HUNK[fim]), abre, "    assunto do segundo", "", *_arquivo("c.md"),
                   *_arquivo("d.md")])
    s = DiffCompressor().compress(t).compressed
    assert s.index("a.md") < s.index(SEM_HUNK[fim][0]) < s.index(abre) < s.index("assunto do segundo") < s.index("b/c.md")


def test_linha_do_hunk_que_parece_cabecalho_fica_no_hunk():
    cab = _arquivo("m.sql", (5, 30, 60, 90, 120, 150))
    cab[4:4] = ["--- a/velho comentario", "+++ b/novo comentario", "--- outro"]
    r = DiffCompressor().compress("\n".join(cab))
    linhas = r.compressed.split("\n")
    assert linhas[1:3] == ["--- a/m.sql", "+++ b/m.sql"]
    assert "--- a/velho comentario" in linhas[4:] and "+++ b/novo comentario" in linhas[4:]
    assert (r.additions, r.deletions) == (7, 8)


def test_diff_com_crlf():
    a = _arquivo("a.md", (5, 30, 60, 90))
    a[5] = ""  # contexto vazio sem o espaco: em CRLF a linha e so "\r"
    t = "\r\n".join(a + _arquivo("nota\\303\\247.md"))
    r = DiffCompressor().compress(t)
    assert r.files_affected == 2 and r.compressed_line_count < r.original_line_count


@pytest.mark.parametrize("tipo", ["diff", "search", "log", "text"])
def test_meio_emoji_na_saida_nao_derruba(tipo):
    t = "\n".join(_arquivo("a.md", tuple(range(5, 400, 30))) + [f"src/a.py:{i}:achado \ud83d" for i in range(80)])
    assert roteador.comprimir(t, tipo=tipo, kompress=False)["output"]
