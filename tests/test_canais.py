"""Canais de atualizacao e rollback, num repositorio git de verdade."""

from __future__ import annotations

import subprocess

import pytest

from delegation_core import canais, config, installer


def _g(raiz, *a):
    return subprocess.run(["git", "-C", str(raiz), *a], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    raiz = tmp_path / "src"
    raiz.mkdir()
    _g(raiz, "init", "-q", "-b", "main")
    _g(raiz, "config", "user.email", "t@t")
    _g(raiz, "config", "user.name", "t")
    for i, tag in enumerate(["v0.9.0", "v0.10.0", None]):
        (raiz / "f.txt").write_text(str(i))
        _g(raiz, "add", ".")
        _g(raiz, "commit", "-qm", f"c{i}")
        if tag:
            _g(raiz, "tag", tag)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setattr(installer, "CONFIG_DIR", tmp_path / "cfg")
    diario = []

    class Servico:
        is_up = staticmethod(lambda wait_seconds=0.0: True)
        stop = staticmethod(lambda timeout=None: {"status": "stopped"})
        start = staticmethod(lambda: {"status": "started"})
        install = staticmethod(lambda visible=False, iniciar=True: {"status": "installed"})

    monkeypatch.setattr(installer, "service", Servico)
    monkeypatch.setattr(installer, "_pip_install", lambda r: (diario.append("pip"), (True, "ok"))[1])
    monkeypatch.setattr(installer, "refresh_shipped_files", lambda r: {})
    monkeypatch.setattr(installer, "stale_dist_copies", lambda: [])
    # O fim do update roda num processo filho (`python -m delegation_core update-finish`), e
    # monkeypatch nao atravessa processo: sem este dublê o filho reescrevia de verdade a unit do
    # systemd e os hooks do Claude Code e do Codex com o python da suite, e chamava
    # `systemctl --user daemon-reload` e `enable --now`. Medido em 27/11/2026 com HOME falso: o
    # settings.json ganhou hooks apontando para o venv da suite e a unit, o ExecStart dele.
    monkeypatch.setattr(installer, "_finish_in_new_code", lambda r: (diario.append("finish"), [])[1])
    return raiz


def test_estavel_e_a_tag_de_versao_mais_nova_por_ordem_de_versao(repo):
    assert canais.tag_estavel(repo) == "v0.10.0", "v0.10 > v0.9, que a ordem alfabetica inverteria"
    assert canais.ref_para(repo, "stable") == ("v0.10.0", "")
    assert canais.ref_para(repo, "branch") == ("", "")
    assert "unknown" in canais.ref_para(repo, "nightly")[1]


def test_update_estavel_registra_e_rollback_volta(repo):
    topo = _g(repo, "rev-parse", "HEAD")
    r = installer.update(root=repo, ref="v0.10.0")
    assert r["status"] == "ok", r
    assert _g(repo, "rev-parse", "HEAD") == _g(repo, "rev-parse", "v0.10.0^{commit}")
    hist = canais.ler_historico()
    assert hist[-1]["sha"] == topo and hist[-1]["branch"] == "main" and hist[-1]["to"] == "v0.10.0"

    ref, erro = canais.ref_para(repo, "branch", reverter=True)
    assert (ref, erro) == (topo, "")
    assert installer.update(root=repo, ref=ref)["status"] == "ok"
    assert _g(repo, "rev-parse", "HEAD") == topo


def test_rollback_sem_historico(repo):
    assert "nothing to roll back" in canais.ref_para(repo, "branch", reverter=True)[1]


def test_ref_inexistente_falha_sem_trocar(repo):
    topo = _g(repo, "rev-parse", "HEAD")
    r = installer.update(root=repo, ref="v9.9.9")
    assert r["status"] == "failed" and "checkout" in r["detail"]
    assert _g(repo, "rev-parse", "HEAD") == topo


# ── o canal estavel segue as tags do remoto ──────────────────────────────────

def _com_remoto(repo, tmp_path, nome="origin", com_tags=True):
    """Um remoto nu com o main do `repo` (e as tags dele, quando `com_tags`)."""
    nu = tmp_path / f"{nome}.git"
    _g(tmp_path, "init", "-q", "--bare", str(nu))
    _g(repo, "remote", "add", nome, str(nu))
    _g(repo, "push", "-q", nome, "main")
    if com_tags:
        _g(repo, "push", "-q", nome, "--tags")
    _g(repo, "branch", "-q", "--set-upstream-to", f"{nome}/main")
    return nu


def test_estavel_ignora_tag_local_que_o_remoto_nao_tem(repo, tmp_path):
    """A tag local mais nova veio de outro remoto (o repositorio de que este e fork, por exemplo)
    e nao esta na historia daqui: o canal segue o remoto do branch."""
    _com_remoto(repo, tmp_path)
    _g(repo, "tag", "v0.17.0", "HEAD~2")
    assert canais.ref_para(repo, "stable") == ("v0.10.0", "")


def test_estavel_sem_tag_no_remoto_e_erro_mesmo_com_tag_local(repo, tmp_path):
    _com_remoto(repo, tmp_path, com_tags=False)
    ref, erro = canais.ref_para(repo, "stable")
    assert ref == "" and "no version tag" in erro and "origin" in erro


def test_estavel_traz_a_tag_nova_do_remoto(repo, tmp_path):
    _com_remoto(repo, tmp_path)
    _g(repo, "tag", "v0.11.0")
    _g(repo, "push", "-q", "origin", "v0.11.0")
    _g(repo, "tag", "-d", "v0.11.0")
    assert canais.ref_para(repo, "stable") == ("v0.11.0", "")
    assert _g(repo, "rev-parse", "v0.11.0^{commit}") == _g(repo, "rev-parse", "HEAD")
    r = installer.update(root=repo, ref="v0.11.0")
    assert r["status"] == "ok", r


def test_estavel_nao_sobrescreve_tag_local_com_outro_commit(repo, tmp_path):
    _com_remoto(repo, tmp_path)
    antes = _g(repo, "rev-parse", "v0.10.0^{commit}")
    _g(repo, "tag", "-f", "v0.10.0", "HEAD")
    ref, erro = canais.ref_para(repo, "stable")
    assert ref == "" and "v0.10.0" in erro
    assert _g(repo, "rev-parse", "v0.10.0^{commit}") != antes


def test_estavel_com_o_head_destacado_usa_origin(repo, tmp_path):
    """Depois do primeiro update estavel o checkout nao segue branch nenhum."""
    _com_remoto(repo, tmp_path)
    _com_remoto(repo, tmp_path, nome="outro", com_tags=False)
    _g(repo, "tag", "v0.17.0", "HEAD~2")
    _g(repo, "checkout", "-q", "--detach", "v0.9.0")
    assert canais.ref_para(repo, "stable") == ("v0.10.0", "")


def test_estavel_com_dois_remotos_e_nenhum_seguido_nem_origin_e_erro(repo, tmp_path):
    _com_remoto(repo, tmp_path, nome="a")
    _com_remoto(repo, tmp_path, nome="b")
    _g(repo, "checkout", "-q", "--detach", "HEAD")
    ref, erro = canais.ref_para(repo, "stable")
    assert ref == "" and "which remote" in erro


# ── rollback, candidatos e versao mais velha que o checkout ──────────────────

def test_rollback_depois_de_update_repetido_volta_a_versao_de_antes(repo):
    topo = _g(repo, "rev-parse", "HEAD")
    for _ in range(3):  # os dois ultimos nao trazem nada e registram o commit em que ja se esta
        assert installer.update(root=repo, ref="v0.10.0")["status"] == "ok"
    assert canais.ref_para(repo, "branch", reverter=True) == (topo, "")


def test_rollback_quando_so_ha_a_versao_atual_no_registro(repo):
    canais.registrar_antes(repo, "pull")
    assert "nothing to roll back" in canais.ref_para(repo, "branch", reverter=True)[1]


@pytest.mark.parametrize("com_remoto", [False, True])
def test_estavel_ignora_candidato(repo, tmp_path, com_remoto):
    for tag in ("v0.10.0-rc1", "v0.11.0-rc1", "v0.11.0rc2", "v1"):
        _g(repo, "tag", tag)
    _g(repo, "tag", "-d", "v1")
    if com_remoto:
        _com_remoto(repo, tmp_path)
    assert canais.ref_para(repo, "stable") == ("v0.10.0", "")


def test_conta_os_commits_que_o_alvo_nao_tem(repo):
    assert canais.commits_a_menos(repo, "v0.9.0") == 2
    assert canais.commits_a_menos(repo, "HEAD") == 0
    _g(repo, "checkout", "-q", "--detach", "v0.9.0")
    assert canais.commits_a_menos(repo, "v0.10.0") == 0


def test_cli_avisa_que_o_estavel_volta_commits(repo, monkeypatch, capsys):
    import argparse

    from delegation_core import cli
    monkeypatch.setattr(installer, "source_root", lambda: repo)
    monkeypatch.setenv("COLUMNS", "300")
    assert cli.cmd_update(argparse.Namespace(check=False, no_restart=False, channel="stable", rollback=False)) == 0
    assert "OLDER" in capsys.readouterr().out


def test_o_modulo_do_aviso_e_importado_antes_da_troca(repo, monkeypatch):
    """`--rollback` para uma versao sem chaves_novas.py terminava em ImportError, com tudo ja feito."""
    import argparse
    import sys

    import delegation_core
    from delegation_core import cli
    monkeypatch.setattr(installer, "source_root", lambda: repo)
    monkeypatch.delitem(sys.modules, "delegation_core.chaves_novas", raising=False)
    monkeypatch.delattr(delegation_core, "chaves_novas", raising=False)
    visto = []
    monkeypatch.setattr(installer, "update", lambda **k: (
        visto.append("delegation_core.chaves_novas" in sys.modules), {"status": "ok", "steps": []})[1])
    cli.cmd_update(argparse.Namespace(check=False, no_restart=False, channel="branch", rollback=False))
    assert visto == [True]
