"""Transcricao que alguem apagou ou moveu nao volta sozinha pela conferencia das sessoes paradas.

A conversa continua no cliente, entao so a ausencia da nota nao diz se ela falta ou se foi tirada. O que diz e
o registro das notas ja vistas ou gravadas (`sessoes-vistas.jsonl`) ou a nota noutra pasta do vault. Pasta que
nao se le nao e pasta vazia: sem acesso, nada e exportado nem anotado.
"""
from __future__ import annotations

import json
import os

import pytest

from delegation_core import doctor
from delegation_core import sessoes_sem_transcricao as sst
from delegation_core.hooks import session_start_brief
from tests.test_sessoes_em_segundo_plano import C_FALA, C_RESPOSTA, META, _codex, _Relogio
from tests.test_sessoes_sem_transcricao import (  # noqa: F401 - `casa` e `gancho_ligado` sao fixtures
    FALA, HORA, ID_A, ID_B, RESPOSTA, T0, _cfg, _conversa, casa, gancho_ligado)

NOTA_A = "transcript-1a2b3c4d.md"
NOTA_B = "transcript-5e6f7a8b.md"
AGORA = T0 + 2 * HORA


@pytest.fixture
def conferencia(casa, gancho_ligado):
    """Roda a conferencia em segundo plano, cada vez uma hora depois da anterior."""
    relogio = [AGORA]

    def rodar():
        relogio[0] += HORA
        return sst.em_segundo_plano(casa.home, _Relogio(relogio[0]))

    return rodar


def _vistas(gancho):
    return gancho.CONFIG_PATH.with_name(gancho.VISTAS)


def _claude(casa):
    return sst.conferir(casa.sessoes, casa.home, T0 + 48 * HORA)["claude"]


# ---------- 1: a nota conhecida que sumiu

def test_nota_apagada_nao_volta_mesmo_com_a_conversa_maior(casa, conferencia):
    _conversa(casa)
    _codex(casa)
    assert sorted(conferencia()["exportadas"]) == ["transcript-0c0d0e0f.md", NOTA_A]
    for p in casa.sessoes.glob("*.md"):
        p.unlink()

    assert conferencia()["exportadas"] == []
    _conversa(casa, linhas=[FALA, RESPOSTA, FALA, RESPOSTA], escrita=T0 + HORA)
    _codex(casa, linhas=[META, C_FALA, C_RESPOSTA, C_FALA], escrita=T0 + HORA)
    estado = conferencia()
    assert (estado["exportadas"], estado["faltam"]) == ([], {})
    assert list(casa.sessoes.glob("*.md")) == []


def test_nota_que_a_conferencia_so_viu_tambem_e_lembrada(casa, conferencia, gancho_ligado):
    """Gravada por uma versao que nao anotava nada: basta a conferencia a ter visto no vault uma vez."""
    _conversa(casa)
    assert conferencia()["exportadas"] == [NOTA_A]
    _vistas(gancho_ligado).unlink()
    assert conferencia()["exportadas"] == []
    (casa.sessoes / NOTA_A).unlink()
    assert conferencia()["exportadas"] == [] and not (casa.sessoes / NOTA_A).exists()


def test_nota_gravada_pelo_gancho_e_apagada_antes_da_primeira_conferencia_nao_volta(casa, conferencia, gancho_ligado):
    """O caso comum de quem apaga por privacidade: fecha a sessao, apaga a nota, abre outra sessao."""
    conversa = _conversa(casa)
    gancho_ligado.main(json.dumps({"transcript_path": str(conversa), "session_id": ID_A, "cwd": "/tmp/x"}))
    (casa.sessoes / NOTA_A).unlink()
    assert conferencia()["exportadas"] == [] and not (casa.sessoes / NOTA_A).exists()


def test_a_nota_que_volta_a_pasta_e_acompanhada_de_novo(casa, conferencia):
    """Nada e marcado como apagado: vale so a nota nao estar na pasta agora."""
    _conversa(casa)
    conferencia()
    guardada = (casa.sessoes / NOTA_A).read_text(encoding="utf-8")
    (casa.sessoes / NOTA_A).unlink()
    assert conferencia()["exportadas"] == []
    (casa.sessoes / NOTA_A).write_text(guardada.replace("messages: 2", "messages: 1").replace(
        "exported_at: 20", "exported_at: 19"), encoding="utf-8")
    assert conferencia()["exportadas"] == [NOTA_A]


def test_a_memoria_e_de_cada_pasta_de_sessoes(casa, conferencia, gancho_ligado, tmp_path):
    """Trocar de vault nao e apagar: a pasta nova recebe as sessoes."""
    _conversa(casa)
    conferencia()
    (tmp_path / "outro" / "Sessions").mkdir(parents=True)
    gancho_ligado.CONFIG_PATH.write_text(
        json.dumps({"vault_path": str(tmp_path / "outro"), "vault_folders": ["Sessions"]}), encoding="utf-8")
    assert conferencia()["exportadas"] == [NOTA_A]
    assert (tmp_path / "outro" / "Sessions" / NOTA_A).exists()


# ---------- 2: a nota noutra pasta

@pytest.mark.parametrize("pasta", ["Reference", "Sessions/2026", ".lixeira/2026-12-22/Sessions"])
def test_nota_movida_nao_ganha_copia_mesmo_sem_registro(casa, conferencia, gancho_ligado, pasta):
    _conversa(casa)
    _conversa(casa, ident=ID_B)
    conferencia()
    destino = casa.vault / pasta
    destino.mkdir(parents=True)
    (casa.sessoes / NOTA_A).rename(destino / NOTA_A)
    assert conferencia()["exportadas"] == []

    _vistas(gancho_ligado).unlink()                      # movida antes de qualquer conferencia
    assert conferencia()["exportadas"] == [] and not (casa.sessoes / NOTA_A).exists()
    (destino / NOTA_A).unlink()                          # vista la, ela e lembrada depois de sair de la
    assert conferencia()["exportadas"] == [] and not (casa.sessoes / NOTA_A).exists()


def test_nota_de_outra_sessao_com_o_mesmo_comeco_de_id_noutra_pasta_nao_conta(casa, conferencia):
    _conversa(casa)
    (casa.vault / "Reference").mkdir()
    (casa.vault / "Reference" / NOTA_A).write_text(
        "---\nsession_id: 1a2b3c4d-9999-9999-9999-999999999999\n---\n", encoding="utf-8")
    assert conferencia()["exportadas"] == [NOTA_A]


def test_apagada_a_nota_de_nome_curto_a_outra_do_mesmo_comeco_segue_vista(casa, conferencia):
    """As duas dividem os 8 primeiros do id; a segunda tem o id inteiro no nome."""
    outra = "1a2b3c4d-9999-9999-9999-999999999999"
    _conversa(casa)
    _conversa(casa, ident=outra)
    assert len(conferencia()["exportadas"]) == 2
    curta = casa.sessoes / NOTA_A
    dona = ID_A if ID_A in curta.read_text(encoding="utf-8") else outra
    curta.unlink()
    assert conferencia()["exportadas"] == []
    c = _claude(casa)
    assert [i["id"] for i in c["removidas"]] == [dona] and c["em_dia"] == 1


# ---------- 3: sem acesso nao e apagado

def _sem_efeito(casa, conferencia, gancho, desfazer):
    """Nada exportado nem anotado enquanto nao ha acesso; com o acesso de volta, tudo segue como antes."""
    antes, estado = _vistas(gancho).read_bytes(), sst.ler_estado(casa.home)
    _conversa(casa, ident=ID_B)                          # uma sessao nova, que faltaria
    assert conferencia() is None
    assert _vistas(gancho).read_bytes() == antes and sst.ler_estado(casa.home) == estado
    desfazer()
    assert conferencia()["exportadas"] == [NOTA_B]
    assert _claude(casa)["removidas"] == [] and (casa.sessoes / NOTA_A).exists()


@pytest.mark.parametrize("o_que", ["vault", "sessoes"])
def test_vault_ou_pasta_de_sessoes_ausente_nao_exporta_nem_cria_a_pasta(casa, conferencia, gancho_ligado, o_que):
    _conversa(casa)
    conferencia()
    pasta = getattr(casa, o_que)
    longe = pasta.with_name(pasta.name + "-desmontado")
    pasta.rename(longe)

    def voltar():
        assert not pasta.exists()                        # a conferencia nao criou uma pasta no lugar
        longe.rename(pasta)

    _sem_efeito(casa, conferencia, gancho_ligado, voltar)


@pytest.mark.parametrize("qual", ["pasta", "registro"])
def test_pasta_ou_registro_que_nao_se_le_nao_exporta(casa, conferencia, gancho_ligado, monkeypatch, qual):
    _conversa(casa)
    conferencia()
    with monkeypatch.context() as m:
        def negado(*a, **k):
            raise PermissionError(13, "Permission denied")

        if qual == "pasta":
            m.setattr(sst.os, "listdir", negado)
        else:
            m.setattr(gancho_ligado, "open", negado, raising=False)
        _sem_efeito(casa, conferencia, gancho_ligado, m.undo)


def test_nota_que_nao_se_le_nao_e_regravada_nem_cobrada(casa, conferencia, monkeypatch):
    _conversa(casa)
    conferencia()
    _conversa(casa, linhas=[FALA, RESPOSTA, FALA], escrita=T0 + 24 * 365 * 100 * HORA)
    abrir = sst.Path.open
    monkeypatch.setattr(sst.Path, "open", lambda self, *a, **k: abrir(self, *a, **k) if self.name != NOTA_A
                        else (_ for _ in ()).throw(OSError(5, "Input/output error")))
    c = sst.conferir(casa.sessoes, casa.home, T0 + 24 * 365 * 101 * HORA)["claude"]
    assert (c["sem_leitura"], c["nota_velha"], c["sem_nota"], c["removidas"]) == (1, [], [], [])


def test_pasta_que_some_no_meio_do_lote_para_a_exportacao(casa, conferencia, gancho_ligado, monkeypatch):
    _conversa(casa)
    _conversa(casa, ident=ID_B)
    exportar, longe = gancho_ligado.main, casa.vault.with_name("desmontado")

    def main(*a, **k):
        exportar(*a, **k)
        casa.vault.rename(longe)
        casa.vault.mkdir()                               # o ponto de montagem vazio

    monkeypatch.setattr(gancho_ligado, "main", main)
    assert conferencia() is None
    assert list(casa.vault.iterdir()) == [] and len(list((longe / "Sessions").glob("*.md"))) == 1


# ---------- 4: registro ausente ou corrompido

def test_linha_estragada_perde_so_a_si_mesma_e_a_seguinte_nao_se_junta_a_ela(casa, conferencia, gancho_ligado):
    _conversa(casa)
    conferencia()
    arq = _vistas(gancho_ligado)
    arq.write_bytes(b'\xff\xfe[]\n5\n{"pasta": 1}\n' + arq.read_bytes() + b'{"pasta": "corta')
    _conversa(casa, ident=ID_B)
    assert conferencia()["exportadas"] == [NOTA_B]
    for nota in (NOTA_A, NOTA_B):
        (casa.sessoes / nota).unlink()
    assert conferencia()["exportadas"] == []


def test_estado_da_conferencia_corrompido_nao_traz_a_nota_de_volta(casa, conferencia):
    _conversa(casa)
    conferencia()
    (casa.sessoes / NOTA_A).unlink()
    (casa.home / ".delegation_core" / sst.ESTADO).write_text("{cortado", encoding="utf-8")
    assert conferencia()["exportadas"] == [] and not (casa.sessoes / NOTA_A).exists()


@pytest.mark.parametrize("conteudo", [None, b"\x00\xff lixo"])
def test_sem_o_registro_a_conferencia_roda_e_a_nota_apagada_volta_uma_vez(casa, conferencia, gancho_ligado, conteudo):
    """O limite: sem registro nenhum, uma nota apagada do disco e uma que nunca existiu sao iguais."""
    _conversa(casa)
    conferencia()
    (casa.sessoes / NOTA_A).unlink()
    if conteudo is None:
        _vistas(gancho_ligado).unlink()
    else:
        _vistas(gancho_ligado).write_bytes(conteudo)
    assert conferencia()["exportadas"] == [NOTA_A]
    (casa.sessoes / NOTA_A).unlink()
    assert conferencia()["exportadas"] == []


def test_registro_que_nao_se_grava_nao_para_a_exportacao(casa, conferencia, gancho_ligado, monkeypatch, capsys):
    _conversa(casa)

    def sem_espaco(caminho, modo="r", **k):
        if modo == "a":
            raise OSError(28, "No space left on device")
        return open(caminho, modo, **k)

    monkeypatch.setattr(gancho_ligado, "open", sem_espaco, raising=False)
    assert conferencia()["exportadas"] == [NOTA_A]
    assert "could not record the exported session" in capsys.readouterr().err


def test_a_mesma_nota_e_anotada_uma_vez(casa, conferencia, gancho_ligado):
    _conversa(casa)
    for _ in range(3):
        conferencia()
    assert _vistas(gancho_ligado).read_text(encoding="utf-8").count(ID_A) == 1


# ---------- 5: o pedido explicito e o gancho de fim de sessao

@pytest.fixture
def linha_de_comando(casa, gancho_ligado, monkeypatch, capsys):
    monkeypatch.setattr(sst.Path, "home", classmethod(lambda cls: casa.home))
    (casa.home / ".delegation_core").mkdir(parents=True, exist_ok=True)
    (casa.home / ".delegation_core" / "config.json").write_text(
        json.dumps({"vault_path": str(casa.vault), "vault_folders": ["Sessions"]}), encoding="utf-8")
    monkeypatch.setattr(sst.time, "time", lambda: T0 + 48 * HORA)

    def rodar(*args):
        codigo = sst._main(list(args))
        return codigo, capsys.readouterr().out

    return rodar


@pytest.mark.parametrize("pedido", [ID_A, ID_A[:8]])
def test_exportar_com_o_id_grava_a_apagada_e_so_ela(casa, conferencia, linha_de_comando, pedido):
    _conversa(casa)
    _conversa(casa, ident=ID_B)
    conferencia()
    for nota in (NOTA_A, NOTA_B):
        (casa.sessoes / nota).unlink()

    codigo, saida = linha_de_comando("--exportar")        # sem id, as apagadas ficam de fora e a saida diz como pedir
    assert codigo == 0 and "export 0 stopped session(s)" in saida and "2 deleted or moved" in saida
    assert f"--exportar {ID_A}" in saida and list(casa.sessoes.glob("*.md")) == []

    codigo, saida = linha_de_comando("--exportar", pedido)
    assert codigo == 0 and f"export 1 session(s): {ID_A}" in saida
    assert [p.name for p in casa.sessoes.glob("*.md")] == [NOTA_A]


def test_exportar_com_id_que_nao_aponta_uma_conversa_nao_exporta(casa, linha_de_comando):
    _conversa(casa)
    _conversa(casa, ident="1a2b3c4d-9999-9999-9999-999999999999")
    _conversa(casa, ident=ID_B)
    for pedido in ("1a2b3c4d", "5e6f", "ffffffff"):       # de duas sessoes, curto demais, de nenhuma
        _, saida = linha_de_comando("--exportar", pedido)
        assert f"no single conversation on this machine for {pedido}" in saida
    assert list(casa.sessoes.glob("*.md")) == []
    assert linha_de_comando("--exportar", "--id")[0] == 2


def test_a_linha_de_comando_diz_que_nao_leu_a_pasta(casa, linha_de_comando):
    _conversa(casa)
    casa.sessoes.rmdir()
    for args in ([], ["--exportar"]):
        codigo, saida = linha_de_comando(*args)
        assert codigo == 2 and "nothing was checked or exported" in saida and not casa.sessoes.exists()


def test_o_gancho_de_fim_de_sessao_grava_de_novo_a_apagada_quando_a_conversa_e_retomada(
        casa, conferencia, gancho_ligado):
    """O que ele ja fazia, e segue fazendo: a pessoa voltou a conversa e a captura esta em `automatic`."""
    conversa = _conversa(casa)
    conferencia()
    (casa.sessoes / NOTA_A).unlink()
    gancho_ligado.main(json.dumps({"transcript_path": str(conversa), "session_id": ID_A, "cwd": "/tmp/x"}))
    assert (casa.sessoes / NOTA_A).exists()


# ---------- 6: o resumo e o doctor

def test_resumo_e_doctor_nao_cobram_a_apagada(casa, conferencia, monkeypatch):
    _conversa(casa)
    conferencia()
    (casa.sessoes / NOTA_A).unlink()
    conferencia()
    monkeypatch.setattr(session_start_brief, "SESSOES_PATH", casa.home / ".delegation_core" / sst.ESTADO)
    assert session_start_brief._sessoes_sem_transcricao({}, AGORA, {}) == []
    r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 48 * HORA)
    assert r["status"] == "ok" and "0 without a transcript" in r["detail"]
    assert "1 deleted or moved (not exported again)" in r["detail"]


def test_doctor_avisa_quando_nao_le_a_pasta(casa):
    _conversa(casa)
    casa.sessoes.rmdir()
    r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 48 * HORA)
    assert r["status"] == "warn" and "no session was checked" in r["detail"] and str(casa.sessoes) in r["detail"]


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs POSIX permissions")
def test_pasta_sem_permissao_de_verdade_para_a_conferencia(casa, conferencia, gancho_ligado):
    _conversa(casa)
    conferencia()
    casa.sessoes.chmod(0)
    try:
        assert conferencia() is None
    finally:
        casa.sessoes.chmod(0o755)
    assert _claude(casa)["em_dia"] == 1
