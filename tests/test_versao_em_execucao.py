"""O heartbeat diz qual commit o daemon carregou na partida (12/12/2026).

Sem isso, conferir um deploy era ler o checkout no disco, que diz o que esta la
agora e nao o que o processo carregou.
"""

import asyncio
import json
import subprocess

import delegation_core
from delegation_core import installer, server, versao_em_execucao
from delegation_core.config import Config


def _git(raiz, *args):
    return subprocess.run(["git", "-C", str(raiz), *args], capture_output=True, text=True, check=True).stdout.strip()


def _commit(raiz, msg):
    (raiz / "f.txt").write_text(msg)
    _git(raiz, "add", "-A")
    _git(raiz, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg)
    return _git(raiz, "rev-parse", "--short", "HEAD")


def _repo(raiz, msg):
    (raiz / "src" / "delegation_core").mkdir(parents=True)
    (raiz / "src" / "delegation_core" / "__init__.py").write_text("")
    _git(raiz, "init", "-q")
    return _commit(raiz, msg)


def test_fixa_o_commit_da_partida_e_nao_segue_o_checkout(tmp_path, monkeypatch):
    raiz = tmp_path / "fonte"
    primeiro = _repo(raiz, "um")
    monkeypatch.setattr(delegation_core, "__file__", str(raiz / "src" / "delegation_core" / "__init__.py"))
    monkeypatch.setattr(installer, "source_root", lambda: raiz)
    monkeypatch.setattr(versao_em_execucao, "_NA_PARTIDA", None)

    assert versao_em_execucao.na_partida()["commit"] is None
    assert versao_em_execucao.fixar()["commit"] == primeiro
    segundo = _commit(raiz, "dois")
    assert segundo != primeiro
    assert versao_em_execucao.na_partida()["commit"] == primeiro
    assert versao_em_execucao.ler()["commit"] == segundo


class _Vault:
    ja_ficou_pronto = False
    init_error = None


def test_heartbeat_traz_a_versao_mesmo_na_partida(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_engine", type("E", (), {"cfg": Config(vault_path=str(tmp_path), engine_mode="agent")})())
    monkeypatch.setattr(server, "_vault", _Vault())
    monkeypatch.setattr(versao_em_execucao, "_NA_PARTIDA", {"package": "x", "commit": "abc1234", "branch": "main"})
    r = json.loads(asyncio.run(server.heartbeat()))
    assert r["status"] == "starting" and r["version"]["commit"] == "abc1234"


def test_codigo_carregado_de_outro_checkout_diz_o_commit_dele(tmp_path, monkeypatch):
    """O venv instalado (editavel) de um checkout e o processo rodando o codigo de outro, por PYTHONPATH: o
    commit e o do checkout de onde o codigo veio."""
    instalado, carregado = tmp_path / "principal", tmp_path / "worktree"
    do_instalado = _repo(instalado, "instalado")
    do_carregado = _repo(carregado, "carregado")
    assert do_instalado != do_carregado
    monkeypatch.setattr(delegation_core, "__file__", str(carregado / "src" / "delegation_core" / "__init__.py"))
    monkeypatch.setattr(installer, "source_root", lambda: instalado)
    r = versao_em_execucao.ler()
    assert (r["commit"], r["editable"]) == (do_carregado, True)


def test_em_site_packages_vale_a_fonte_da_instalacao(tmp_path, monkeypatch):
    fonte = tmp_path / "fonte"
    da_fonte = _repo(fonte, "fonte")
    copia = tmp_path / "venv" / "lib" / "site-packages" / "delegation_core"
    copia.mkdir(parents=True)
    monkeypatch.setattr(delegation_core, "__file__", str(copia / "__init__.py"))
    monkeypatch.setattr(installer, "source_root", lambda: fonte)
    r = versao_em_execucao.ler()
    assert (r["commit"], r["editable"]) == (da_fonte, False)
