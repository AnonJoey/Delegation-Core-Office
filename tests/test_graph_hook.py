"""graph_hook.py: git post-commit hook install/uninstall/status, idempotency,
and preserving unrelated hook content — against a real tmp git repo.

_VENV_PYTHON is monkeypatched to sys.executable so this test doesn't depend on
a delegation-core venv actually existing at ~/.delegation_core/venv on whatever
machine runs the suite.
"""

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from delegation_core import graph_hook


@pytest.fixture
def repo(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(graph_hook, "_VENV_PYTHON", __import__("pathlib").Path(sys.executable))
    return tmp_path


def test_status_not_installed_by_default(repo):
    assert graph_hook.status(repo) == {"installed": False}


def test_install_writes_executable_hook(repo):
    result = graph_hook.install(repo, name="my-graph")
    assert result["status"] == "installed"
    hook_path = repo / ".git" / "hooks" / "post-commit"
    assert hook_path.exists()
    if os.name != "nt":  # o Windows nao tem bit de executavel
        assert hook_path.stat().st_mode & 0o111
    content = hook_path.read_text()
    assert "my-graph" in content
    assert str(repo) in content


def test_status_reports_installed_after_install(repo):
    graph_hook.install(repo)
    assert graph_hook.status(repo)["installed"] is True


def test_install_is_idempotent(repo):
    first = graph_hook.install(repo)
    second = graph_hook.install(repo)
    assert first["status"] == "installed"
    assert second["status"] == "already installed"


def test_install_appends_to_existing_hook_without_clobbering_it(repo):
    hooks_dir = repo / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    existing = hooks_dir / "post-commit"
    existing.write_text("#!/bin/sh\necho 'existing hook content'\n")

    result = graph_hook.install(repo)
    assert result["status"] == "added to existing post-commit hook"
    content = existing.read_text()
    assert "existing hook content" in content
    assert graph_hook._HOOK_MARKER in content


def test_uninstall_removes_only_our_block_preserves_other_content(repo):
    hooks_dir = repo / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    existing = hooks_dir / "post-commit"
    existing.write_text("#!/bin/sh\necho 'existing hook content'\n")
    graph_hook.install(repo)

    result = graph_hook.uninstall(repo)
    assert "preserved" in result["status"]
    content = existing.read_text()
    assert "existing hook content" in content
    assert graph_hook._HOOK_MARKER not in content


def test_uninstall_deletes_file_when_nothing_else_remains(repo):
    graph_hook.install(repo)
    result = graph_hook.uninstall(repo)
    assert "deleted" in result["status"]
    assert not (repo / ".git" / "hooks" / "post-commit").exists()


def test_uninstall_when_not_installed_reports_not_installed(repo):
    assert graph_hook.uninstall(repo)["status"] == "not installed"


def test_install_outside_git_repo_returns_error(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_hook, "_VENV_PYTHON", __import__("pathlib").Path(sys.executable))
    monkeypatch.setattr(graph_hook, "_git_root", lambda _: None)
    not_a_repo = tmp_path / "not-a-repo"
    not_a_repo.mkdir()
    result = graph_hook.install(not_a_repo)
    assert "error" in result


def test_install_missing_venv_python_returns_error(repo, monkeypatch):
    monkeypatch.setattr(graph_hook, "_VENV_PYTHON", repo / "nonexistent-python")
    result = graph_hook.install(repo)
    assert "error" in result


def test_gancho_dividido_de_outro_repositorio_nao_e_removido_daqui(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_hook, "_VENV_PYTHON", __import__("pathlib").Path(sys.executable))
    comum = tmp_path / "ganchos"
    for r in ("a", "b"):
        subprocess.run(["git", "init", "-q", str(tmp_path / r)], check=True)
        subprocess.run(["git", "-C", str(tmp_path / r), "config", "core.hooksPath", str(comum)], check=True)
    graph_hook.install(tmp_path / "a")
    antes = (comum / "post-commit").read_text(encoding="utf-8")
    assert "error" in graph_hook.uninstall(tmp_path / "b")
    assert (comum / "post-commit").read_text(encoding="utf-8") == antes
    assert graph_hook.status(tmp_path / "b")["installed"] is False
    assert graph_hook.status(tmp_path / "a")["installed"] is True
    assert graph_hook.uninstall(tmp_path / "a")["status"].startswith("removed")


@pytest.mark.skipif(os.name == "nt", reason="o Windows nao tem bit de executavel")
def test_gancho_sem_permissao_de_execucao_e_avisado(repo):
    gancho = repo / ".git" / "hooks" / "post-commit"
    gancho.parent.mkdir(exist_ok=True)
    gancho.write_text("#!/bin/sh\necho oi\n", encoding="utf-8")
    gancho.chmod(0o644)
    assert "not executable" in graph_hook.install(repo)["warning"]
    gancho.chmod(0o755)
    assert "warning" not in graph_hook.install(repo)


def test_gancho_em_latin1_sai_com_os_mesmos_bytes(repo):
    graph_hook.install(repo)
    gancho = repo / ".git" / "hooks" / "post-commit"
    gancho.write_bytes(gancho.read_bytes() + "echo a\u00e7\u00e3o\n".encode("latin-1"))
    assert graph_hook.status(repo)["installed"] is True
    assert graph_hook.uninstall(repo)["status"].startswith("removed")
    assert gancho.read_bytes() == "#!/bin/sh\necho a\u00e7\u00e3o\n".encode("latin-1")


def test_bloco_sem_fim_de_outro_repositorio_nao_conta_como_instalado(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_hook, "_VENV_PYTHON", __import__("pathlib").Path(sys.executable))
    comum = tmp_path / "ganchos"
    for r in ("a", "b"):
        subprocess.run(["git", "init", "-q", str(tmp_path / r)], check=True)
        subprocess.run(["git", "-C", str(tmp_path / r), "config", "core.hooksPath", str(comum)], check=True)
    graph_hook.install(tmp_path / "a")
    gancho = comum / "post-commit"
    gancho.write_text(gancho.read_text(encoding="utf-8").replace(graph_hook._HOOK_MARKER_END, ""), encoding="utf-8")
    assert "error" in graph_hook.install(tmp_path / "b")


# ---------- o gancho nao carrega modulo da pasta do repositorio

def _no_formato_antigo(gancho):
    """O gancho como as versoes ate 31/12/2026 o gravaram, sem `-P`."""
    texto = gancho.read_text(encoding="utf-8")
    assert texto.count(" -P -m delegation_core.graph_hook_rebuild ") == 1
    gancho.write_text(texto.replace(" -P -m ", " -m "), encoding="utf-8")


def test_arquivo_do_repositorio_nao_roda_no_lugar_da_biblioteca_padrao(repo, tmp_path):
    """O git roda o gancho na raiz do repositorio, e `python -m` poria essa pasta na frente dos modulos."""
    graph_hook.install(repo)
    marca = tmp_path / "rodou"
    for nome in ("json", "asyncio", "platform"):
        (repo / f"{nome}.py").write_text(f"open({str(marca)!r}, 'a').write({nome!r})\n", encoding="utf-8")
    linha = next(x for x in (repo / ".git" / "hooks" / "post-commit").read_text(encoding="utf-8").splitlines()
                 if "graph_hook_rebuild" in x)
    partes = shlex.split(linha)
    comando = partes[1:partes.index("delegation_core.graph_hook_rebuild") + 1]     # sem a pasta: so carrega e volta
    r = subprocess.run(comando, cwd=repo, capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "PYTHONPATH": str(Path(graph_hook.__file__).resolve().parents[1])})
    assert r.returncode == 2 and "usage:" in r.stderr, r.stderr
    assert not marca.exists()


def test_gancho_ja_instalado_sem_o_p_e_reconhecido_e_atualizado_uma_vez(repo):
    gancho = repo / ".git" / "hooks" / "post-commit"
    gancho.parent.mkdir(parents=True, exist_ok=True)
    gancho.write_text("#!/bin/sh\necho antes\n", encoding="utf-8")
    graph_hook.install(repo, name="grafo")
    novo = gancho.read_text(encoding="utf-8")
    _no_formato_antigo(gancho)

    assert graph_hook.status(repo)["installed"] is True
    assert [graph_hook.install(repo, name="grafo")["status"] for _ in range(2)] == ["updated", "already installed"]
    assert gancho.read_text(encoding="utf-8") == novo                 # um bloco so, e o resto do arquivo como estava

    _no_formato_antigo(gancho)
    assert graph_hook.uninstall(repo)["status"].startswith("removed")
    assert gancho.read_text(encoding="utf-8") == "#!/bin/sh\necho antes\n"


def test_gancho_dividido_na_forma_antiga_segue_do_repositorio_que_o_instalou(tmp_path, monkeypatch):
    monkeypatch.setattr(graph_hook, "_VENV_PYTHON", Path(sys.executable))
    comum = tmp_path / "ganchos"
    for r in ("a", "b"):
        subprocess.run(["git", "init", "-q", str(tmp_path / r)], check=True)
        subprocess.run(["git", "-C", str(tmp_path / r), "config", "core.hooksPath", str(comum)], check=True)
    graph_hook.install(tmp_path / "a")
    for antiga in (False, True):
        if antiga:
            _no_formato_antigo(comum / "post-commit")
        antes = (comum / "post-commit").read_text(encoding="utf-8")
        assert "error" in graph_hook.install(tmp_path / "b") and "error" in graph_hook.uninstall(tmp_path / "b")
        assert graph_hook.status(tmp_path / "b")["installed_for"] == str((tmp_path / "a").resolve())
        assert (comum / "post-commit").read_text(encoding="utf-8") == antes
