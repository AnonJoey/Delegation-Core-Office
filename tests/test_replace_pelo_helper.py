"""Gate: in the core, every file replace goes through `arquivos_json.substituir`.

On Windows `os.replace` is denied (PermissionError, WinError 5) while the destination is open, whatever
the sharing mode of whoever opened it (bpo-46003). `substituir` retries for up to 1.81 s; a direct call
failed with the first reader in the middle, and config.json, for one, is read by every session hook. The
rule alone would come back: this test refuses a new direct call. Port of fork PRs 313 and 314.

The gate sees four forms: `os.replace(a, b)`, `os.rename(a, b)` and the `Path` ones, `p.replace(b)` and
`p.rename(b)` (one positional argument and no keyword: `str.replace` takes two, `datetime.replace` and
`dataclasses.replace` take keywords). `os.rename` on Windows also refuses an existing destination, so it
only becomes `substituir` where writing over is the intent; where the refusal protects, the exception
says why.

Out of scope: `cores/` (ported cores) and `graph/` (copy of Graphify), and `shutil.move`.
"""
from __future__ import annotations

import ast
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent / "src" / "delegation_core"

#: Exceptions, with what each one replaces. They are out of this gate, not proven safe.
PERMITIDOS = {
    "arquivos_json.py": "it is substituir itself",
    "migracao_indice.py": "swaps whole index folders (destination to -anterior, temporary to destination), not files",
    "stdio_nulo.py": "rotates its own log to .1 inside write, under the instance lock",
    "hooks/session_export.py": "the hook stays standard-library only, on purpose, and runs as a loose script",
    "agenda/agenda.py": "package that does not import the core (test_agenda_alertas)",
    "alertas/motor.py": "package that does not import the core (test_agenda_alertas)",
    "historico/armazem.py": "package that does not import the core (test_historico)",
    "notewriter.py": ("rename_note moves the note to a name that must not exist (checked before): on Windows "
                      "os.rename refuses an existing destination, and writing over would erase another note"),
    "recuperacao.py": ("pos_em_quarentena moves the index folder aside, with a new name every second: it is a "
                       "folder, not a file, and must not write over"),
}


def _forma(n: ast.Call) -> str | None:
    f = n.func
    if not isinstance(f, ast.Attribute) or f.attr not in ("replace", "rename"):
        return None
    if isinstance(f.value, ast.Name) and f.value.id == "os":
        return f"os.{f.attr}"
    if isinstance(f.value, ast.Name) and f.value.id == "dataclasses":
        return None
    if len(n.args) == 1 and not n.keywords:
        return f"Path.{f.attr}"
    return None


def _chamadas_diretas(arquivo: Path) -> list[tuple[int, str]]:
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    achados = []
    for n in ast.walk(arvore):
        if isinstance(n, ast.Call):
            forma = _forma(n)
            if forma:
                achados.append((n.lineno, forma))
    return sorted(achados)


def test_nenhuma_troca_direta_no_nucleo():
    achados = []
    for f in sorted(RAIZ.rglob("*.py")):
        rel = f.relative_to(RAIZ).as_posix()
        if rel.startswith(("cores/", "graph/")) or rel in PERMITIDOS:
            continue
        achados += [f"{rel}:{ln} {forma}" for ln, forma in _chamadas_diretas(f)]
    assert not achados, ("direct replace in the core (use arquivos_json.substituir, which retries on Windows "
                         f"while the destination is open): {achados}")


def test_as_excecoes_ainda_existem():
    """An exception that no longer replaces a file directly leaves the list, so it does not become a free pass."""
    for rel in PERMITIDOS:
        assert _chamadas_diretas(RAIZ / rel), f"{rel} no longer replaces a file directly: remove it from the list"


def test_a_varredura_pega_cada_forma(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("import os\n\ndef g(a, b, p):\n    os.replace(a, b)\n    os.rename(a, b)\n"
                 "    p.replace(b)\n    p.rename(b)\n", encoding="utf-8")
    assert _chamadas_diretas(f) == [(4, "os.replace"), (5, "os.rename"), (6, "Path.replace"), (7, "Path.rename")]


def test_a_varredura_ignora_o_que_nao_e_troca(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("import dataclasses\n\ndef g(s, d, c, df):\n    s.replace('a', 'b')\n"
                 "    d.replace(microsecond=0)\n    dataclasses.replace(c, x=1)\n    dataclasses.replace(c)\n"
                 "    df.rename(columns={'a': 'b'})\n", encoding="utf-8")
    assert _chamadas_diretas(f) == []
