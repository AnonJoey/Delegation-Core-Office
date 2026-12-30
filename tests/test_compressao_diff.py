"""Compressor de diff portado do Headroom. Medicao de 05/10/2026 contra o nucleo
compilado do mesmo codigo: 218 de 218 diffs reais deste repositorio identicos,
com cortes de arquivo, de hunk e marca CCR cobertos.

Desde 22/12/2026 ha um desvio declarado no cabecalho de `compressao/diff.py`: o diff
com mais de `max_files` arquivos lista os cortados e conta todos no resumo. Nesses
casos a saida deixou de ser a do Headroom, de proposito, e a medicao acima nao foi
refeita depois do desvio. Diff com ate `max_files` arquivos segue igual."""

from __future__ import annotations

import json
import re
from pathlib import Path

from delegation_core.compressao.diff import DiffCompressor

FIX = Path(__file__).parent / "fixtures" / "headroom"


class _G:
    def __init__(self):
        self.d = {}

    def put(self, k, v):
        self.d[k] = v


def test_casos_do_oraculo():
    casos = json.loads((FIX / "diff_oraculo.json").read_text(encoding="utf-8"))["cases"]
    for c in casos:
        r = DiffCompressor().compress(c["input"], c["context"], store=_G())
        esperado, saida = c["compressed"], r.compressed
        if re.search(r'^(?:---|\+\+\+)(?! (?:"?[ab]/|/dev/null))', c["input"], re.M):
            # Desvio declarado: a linha de hunk que comeca com `---` ou `+++` conta no resumo.
            esperado, saida = (re.sub(r"\+\d+ -\d+ lines", "N lines", x) for x in (esperado, saida))
        assert saida == esperado, c["context"]
        assert r.hunks_removed == c["hunks_removed"]


def test_curto_ou_sem_diff_passa_direto():
    assert DiffCompressor().compress("a\nb").compressed == "a\nb"
    texto = "\n".join(f"linha {i}" for i in range(80))
    assert DiffCompressor().compress(texto).compressed == texto


def test_marca_ccr_e_guarda():
    linhas = ["diff --git a/x.py b/x.py", "--- a/x.py", "+++ b/x.py", "@@ -1,200 +1,200 @@"]
    linhas += [f" contexto {i}" for i in range(100)] + ["-velho", "+novo"] + [f" contexto {i}" for i in range(100)]
    g = _G()
    r = DiffCompressor().compress("\n".join(linhas), store=g)
    assert r.cache_key in g.d and r.compressed.endswith(f"Retrieve full diff: hash={r.cache_key}]")
    assert "+novo" in r.compressed and " contexto 50" not in r.compressed


def _diff_de_arquivos(n: int, pequenos: int) -> str:
    """`n` arquivos de um hunk; os `pequenos` ultimos tem uma mudanca so (os outros, duas)."""
    linhas = []
    for i in range(n):
        nome = f"src/m{i:02d}.py"
        linhas += [f"diff --git a/{nome} b/{nome}", f"--- a/{nome}", f"+++ b/{nome}", "@@ -1,3 +1,3 @@", " antes"]
        linhas += [f"+novo {i}"] if i >= n - pequenos else [f"-velho {i}", f"+novo {i}"]
        linhas += [" depois"]
    return "\n".join(linhas)


def test_arquivo_cortado_pelo_limite_entra_no_total_e_e_listado():
    # Desvio declarado do Headroom (cabecalho do modulo). 22 arquivos, limite de 20: os dois de menos
    # mudancas sumiam, o resumo dizia "[20 files changed, +20 -20 lines]" e, com a saida acima de 80%
    # do original, nao havia nem a dica de recuperacao.
    g = _G()
    r = DiffCompressor().compress(_diff_de_arquivos(22, pequenos=2), store=g)
    linhas = r.compressed.split("\n")
    assert "[22 files changed, +22 -20 lines, 2 files omitted]" in linhas
    assert "[omitted file: src/m20.py, +1 -0 lines]" in linhas and "[omitted file: src/m21.py, +1 -0 lines]" in linhas
    assert "+novo 20" not in r.compressed and "+novo 19" in r.compressed
    assert r.cache_key in g.d and r.compressed.endswith(f"Retrieve full diff: hash={r.cache_key}]")
    assert g.d[r.cache_key] == _diff_de_arquivos(22, pequenos=2)
    assert (r.files_affected, r.additions, r.deletions) == (22, 22, 20)


def test_diff_de_54_arquivos_nao_diz_que_sao_20():
    r = DiffCompressor().compress(_diff_de_arquivos(54, pequenos=34), store=_G())
    assert "[54 files changed, +54 -20 lines, 34 files omitted]" in r.compressed
    assert r.compressed.count("[omitted file: ") == 34 and r.compressed.count("diff --git ") == 20


def test_ate_o_limite_de_arquivos_o_resumo_fica_como_no_headroom():
    r = DiffCompressor().compress(_diff_de_arquivos(20, pequenos=2), store=_G())
    assert r.compressed.endswith("[20 files changed, +20 -18 lines]") and "omitted" not in r.compressed
    assert r.cache_key is None


def _contas(texto):
    from delegation_core.compressao import diff
    antes, arquivos = diff.parse_diff(texto.split("\n"))
    return antes, [(sum(h.additions for h in f.hunks), sum(h.deletions for h in f.hunks)) for f in arquivos], arquivos


def test_a_assinatura_do_format_patch_nao_conta_como_linha_removida():
    patch = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n ctx\n-a\n+b\n-- \n2.52.0\n"
    antes, contas, _ = _contas(patch + "\n" + patch)
    assert contas == [(1, 1), (1, 1)]
    # dentro do hunk, `-- ` continua sendo uma linha removida
    assert _contas("diff --git a/x b/x\n@@ -1,2 +1 @@\n ctx\n-- \n")[1] == [(0, 1)]


def test_arquivo_sem_diff_git_depois_de_outro_nao_entra_na_conta_dele():
    _, contas, arquivos = _contas("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
                                  "--- a/y\n+++ b/y\n@@ -1 +1 @@\n-c\n+d")
    assert contas == [(1, 1)] and arquivos[0].old_file == "--- a/x"


def test_commit_do_left_right_depois_de_arquivo_sem_hunk():
    sha = "a" * 40
    antes, contas, _ = _contas(f"diff --git a/v b/v\nnew file mode 100644\nindex 0..e69\ncommit > {sha}\n\n    MENSAGEM")
    assert contas == [(0, 0)] and "    MENSAGEM" in antes
