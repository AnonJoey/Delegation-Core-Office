"""A pasta de configuracao nasce so para o dono (0o700) e a subida do daemon aperta a que uma
versao anterior criou com o umask (0o755). Em POSIX: no Windows a pasta nao tem modo."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from delegation_core import config, installer
from delegation_core.filtros_saida import execucao

so_posix = pytest.mark.skipif(os.name != "posix", reason="modo de pasta so existe em POSIX")


def _modo(caminho) -> int:
    return stat.S_IMODE(os.stat(caminho).st_mode)


@pytest.fixture
def pasta(tmp_path, monkeypatch):
    """Uma pasta de configuracao que ainda nao existe, com o umask comum (022)."""
    raiz = tmp_path / "pasta_de_config"
    monkeypatch.setattr(config, "CONFIG_DIR", raiz)
    monkeypatch.setattr(config, "CONFIG_FILE", raiz / "config.json")
    monkeypatch.setattr(execucao, "_CON", {})
    anterior = os.umask(0o022)
    yield raiz
    os.umask(anterior)


@so_posix
def test_save_cria_a_pasta_so_para_o_dono(pasta):
    config.Config().save()
    assert _modo(pasta) == 0o700 and _modo(pasta / "config.json") == 0o600


@so_posix
def test_save_changed_cria_a_pasta_so_para_o_dono(pasta):
    config.Config().save_changed(["redigir_segredos"])
    assert _modo(pasta) == 0o700


@so_posix
def test_o_arquivo_de_saidas_cria_a_pasta_so_para_o_dono(pasta):
    execucao._con()
    assert (pasta / "saidas.sqlite3").exists() and _modo(pasta) == 0o700


@so_posix
def test_o_instalador_cria_a_pasta_so_para_o_dono(pasta, tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "CONFIG_DIR", pasta)
    installer.refresh_shipped_files(tmp_path)
    assert _modo(pasta) == 0o700


def test_ninguem_cria_a_pasta_de_config_por_fora():
    """Quem chama CONFIG_DIR.mkdir direto cria a pasta com o umask: o caminho e criar_pasta_de_config."""
    nucleo = Path(config.__file__).parent
    fora = [str(p.relative_to(nucleo)) for p in nucleo.rglob("*.py") if "CONFIG_DIR.mkdir(" in p.read_text(encoding="utf-8")]
    assert fora == []


@so_posix
def test_a_subida_do_daemon_aperta_a_pasta_que_estava_aberta(pasta):
    pasta.mkdir(mode=0o755)
    dado = pasta / "server.log"
    dado.write_text("linha\n")
    os.chmod(dado, 0o644)
    assert _modo(pasta) == 0o755
    execucao.marcar_escritor()
    assert _modo(pasta) == 0o700
    # So a pasta: o modo de cada arquivo fica como estava.
    assert _modo(dado) == 0o644


@so_posix
@pytest.mark.parametrize("aberta", [0o755, 0o750, 0o711, 0o770, 0o777, 0o705])
def test_apertar_fecha_qualquer_acesso_de_grupo_ou_de_outros(pasta, aberta):
    pasta.mkdir()
    os.chmod(pasta, aberta)
    assert config.apertar_pasta_de_config() is True and _modo(pasta) == 0o700


@so_posix
def test_apertar_nao_mexe_em_pasta_que_ja_e_so_do_dono(pasta, monkeypatch):
    pasta.mkdir(mode=0o700)
    chamadas = []
    monkeypatch.setattr(config.os, "chmod", lambda *a, **k: chamadas.append(a))
    assert config.apertar_pasta_de_config() is False and chamadas == []


def test_apertar_sem_a_pasta_nao_levanta(pasta):
    assert not pasta.exists()
    assert config.apertar_pasta_de_config() is False
    execucao.marcar_escritor()
    assert execucao.e_escritor()


def test_onde_a_pasta_nao_tem_modo_ninguem_chama_chmod_nela(pasta, monkeypatch):
    """O caminho do Windows, exercitado aqui pela chave do modulo: cria a pasta e nao mexe em modo."""
    monkeypatch.setattr(config, "_PASTA_TEM_MODO", False)
    chamadas = []
    monkeypatch.setattr(config.os, "chmod", lambda *a, **k: chamadas.append(a))
    modos = []
    original = config.Path.mkdir
    monkeypatch.setattr(config.Path, "mkdir", lambda self, *a, **k: (modos.append((a, k)), original(self, *a, **k))[1])
    config.criar_pasta_de_config()
    assert pasta.is_dir()
    # do Python 3.12.4 em diante, mode=0o700 no Windows troca a ACL herdada
    assert modos and all(not a and "mode" not in k for a, k in modos)
    assert config.apertar_pasta_de_config() is False and chamadas == []
