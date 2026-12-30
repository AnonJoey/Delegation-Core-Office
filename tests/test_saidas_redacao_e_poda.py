"""saidas.sqlite3: a saida de comando vai para o disco com as credenciais cobertas e sai de la
depois do prazo. As duas tabelas: `s` (filtros_saida) e `ccr` (compressores e proxy)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time

import pytest

from delegation_core import config
from delegation_core.compressao.ccr import Guarda
from delegation_core.filtros_saida import execucao

# Montados por concatenacao: nenhum e credencial de verdade.
TOKEN = "ghp_" + "c" * 36
SENHA = "Tr0ub4dor" + "&3x"
DIA = 86400


@pytest.fixture
def banco(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(execucao, "_CON", {})
    # Este processo grava direto, como o daemon: sem isso o teste procuraria um daemon para pedir.
    monkeypatch.setattr(execucao, "_ESCRITOR", True)
    return tmp_path / "saidas.sqlite3"


def _no_disco(banco, sql, *args):
    c = sqlite3.connect(str(banco))
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def test_saida_guardada_fica_sem_a_credencial_no_disco(banco):
    original = "linha 1\nexport GITHUB_TOKEN=" + TOKEN + "\ndb_password=" + SENHA + "\nlinha 4\n"
    g = execucao.guardar(original, "env", 1)
    guardado = _no_disco(banco, "SELECT conteudo FROM s WHERE hash = ?", g["hash"])[0][0].decode()
    assert TOKEN not in guardado and SENHA not in guardado
    assert guardado == "linha 1\nexport GITHUB_TOKEN=[REDIGIDO:github:cccc]\ndb_password=[REDIGIDO:atribuicao]\nlinha 4\n"
    r = execucao.recuperar(g["hash"])
    assert TOKEN not in r["output"] and r["total_lines"] == 4


def test_o_hash_continua_sendo_o_do_original(banco):
    """Quem tem a dica `recall <hash>` acha a saida: a chave e do texto que o comando devolveu."""
    original = "saida com " + TOKEN + "\n"
    g = execucao.guardar(original, "printenv", 0)
    assert g["hash"] == hashlib.sha256(b"printenv" + b"\x00" + original.encode()).hexdigest()[:12]
    assert execucao.recuperar(g["hash"])["command"] == "printenv"


def test_ccr_guardado_fica_sem_a_credencial_no_disco(banco):
    Guarda().put("a" * 24, "resultado de ferramenta com " + TOKEN + " no meio")
    guardado = _no_disco(banco, "SELECT conteudo FROM ccr WHERE chave = ?", "a" * 24)[0][0]
    assert guardado == "resultado de ferramenta com [REDIGIDO:github:cccc] no meio"
    assert Guarda().get("a" * 24) == guardado


def test_saida_sem_credencial_e_guardada_byte_a_byte(banco):
    original = "USER PID COMMAND\n" + "".join(f"root {i} proc{i}\n" for i in range(50))
    g = execucao.guardar(original, "ps aux", 0)
    assert execucao.recuperar(g["hash"])["output"] == original
    Guarda().put("b" * 24, original)
    assert Guarda().get("b" * 24) == original


def test_redacao_desligada_na_config_guarda_o_original(banco):
    """A mesma chave que vale para as notas (`redigir_segredos`)."""
    config.CONFIG_FILE.write_text(json.dumps({"redigir_segredos": False}))
    original = ("export GITHUB_TOKEN=" + TOKEN + "\n-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n"
                "-----END OPENSSH PRIVATE KEY-----\n")
    g = execucao.guardar(original, "env", 1)
    assert execucao.recuperar(g["hash"])["output"] == original
    Guarda().put("c" * 24, original)
    assert Guarda().get("c" * 24) == original


def test_o_token_do_daemon_tambem_e_coberto(banco):
    token_do_daemon = "TokenDoDaemon" + "ComMaisDe12Letras"
    config.CONFIG_FILE.write_text(json.dumps({"server_token": token_do_daemon}))
    g = execucao.guardar("curl -H 'X-Token: " + token_do_daemon + "' http://127.0.0.1\n", "history", 1)
    assert token_do_daemon not in execucao.recuperar(g["hash"])["output"]


def test_chave_privada_coberta_nao_muda_o_numero_das_linhas(banco):
    """`recall --from N` conta linhas do que o agente ja viu: a marca ocupa as linhas do bloco."""
    pem = ["-----BEGIN OPENSSH PRIVATE KEY-----", "AAAA", "BBBB", "CCCC", "-----END OPENSSH PRIVATE KEY-----"]
    linhas = ["um", "dois"] + pem + ["oito", "nove", "dez"]
    g = execucao.guardar("\n".join(linhas) + "\n", "cat chave", 1)
    inteiro = execucao.recuperar(g["hash"])
    assert "AAAA" not in inteiro["output"] and "[REDIGIDO:chave_privada]" in inteiro["output"]
    assert inteiro["total_lines"] == 10 and g["hidden_lines"] == 10
    assert execucao.recuperar(g["hash"], 8)["output"] == "oito\nnove\ndez\n"


def _plantar(banco, idade_dias):
    """Uma linha em cada tabela com a idade pedida, gravada direto no arquivo."""
    execucao._con()
    Guarda()._con()
    quando = time.time() - idade_dias * DIA
    nome = f"{idade_dias:g}d"
    c = sqlite3.connect(str(banco))
    c.execute("INSERT INTO s VALUES (?, 'ls', ?, 1, 1, 0, ?)", (nome, b"saida", quando))
    c.execute("INSERT INTO ccr VALUES (?, 'saida', ?)", (nome, quando))
    c.commit()
    c.close()
    return nome


def _restam(banco):
    return (sorted(h for (h,) in _no_disco(banco, "SELECT hash FROM s")),
            sorted(k for (k,) in _no_disco(banco, "SELECT chave FROM ccr")))


def test_guardar_poda_as_duas_tabelas_pelo_prazo(banco):
    velha = _plantar(banco, execucao.MANTER_DIAS + 1)
    recente = _plantar(banco, execucao.MANTER_DIAS - 1)
    g = execucao.guardar("saida nova\n", "pwd", 1)
    em_s, em_ccr = _restam(banco)
    assert em_s == sorted([recente, g["hash"]]) and em_ccr == [recente]
    assert execucao.recuperar(velha) is None


def test_put_do_ccr_tambem_poda_as_duas_tabelas(banco):
    _plantar(banco, 90)
    recente = _plantar(banco, 1)
    Guarda().put("d" * 24, "nova")
    assert _restam(banco) == ([recente], sorted([recente, "d" * 24]))


def test_poda_sem_a_tabela_ccr_nao_impede_a_guarda(banco):
    """Instalacao que nunca usou os compressores so tem a tabela `s`."""
    execucao._con()
    c = sqlite3.connect(str(banco))
    c.execute("INSERT INTO s VALUES ('velha', 'ls', ?, 1, 1, 0, ?)", (b"saida", time.time() - 90 * DIA))
    c.commit()
    c.close()
    g = execucao.guardar("saida nova\n", "pwd", 1)
    assert g is not None and [h for (h,) in _no_disco(banco, "SELECT hash FROM s")] == [g["hash"]]
    assert _no_disco(banco, "SELECT name FROM sqlite_master WHERE name = 'ccr'") == []


def test_o_prazo_e_de_30_dias():
    assert execucao.MANTER_DIAS == 30


def test_redacao_que_falha_nao_guarda_nem_levanta(banco, monkeypatch):
    """Sem conseguir cobrir, nada vai cru para o disco; `exibir` mostra a saida inteira nesse caso."""
    def quebrada(_conteudo):
        raise RuntimeError("padrao quebrado")
    monkeypatch.setattr(execucao, "cobrir", quebrada)
    execucao._con()
    assert execucao.guardar("saida com " + TOKEN + "\n", "env", 1) is None
    assert _no_disco(banco, "SELECT count(*) FROM s") == [(0,)]
