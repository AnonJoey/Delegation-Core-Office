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


def _configurar(gancho, vault, **mais):
    gancho.CONFIG_PATH.write_text(json.dumps({"vault_path": str(vault), "vault_folders": ["Sessions"], **mais}),
                                  encoding="utf-8")


def test_a_apagada_nao_volta_quando_o_vault_muda_de_nome_ou_de_lugar(casa, conferencia, gancho_ligado, tmp_path):
    _conversa(casa)
    conferencia()
    (casa.sessoes / NOTA_A).unlink()
    novo = tmp_path / "outro lugar" / "vault novo"
    novo.parent.mkdir()
    casa.vault.rename(novo)
    _configurar(gancho_ligado, novo)
    _conversa(casa, ident=ID_B)
    assert conferencia()["exportadas"] == [NOTA_B]
    assert [p.name for p in (novo / "Sessions").glob("*.md")] == [NOTA_B]


def test_a_memoria_e_de_cada_vault(casa, conferencia, gancho_ligado, tmp_path):
    """Trocar de vault nao e apagar: o outro recebe as sessoes, e o que se apaga nele nao volta. Vale com o
    primeiro ainda no lugar e com ele desmontado."""
    _conversa(casa)
    conferencia()
    for nome in ("outro", "terceiro"):
        (tmp_path / nome / "Sessions").mkdir(parents=True)
        _configurar(gancho_ligado, tmp_path / nome)
        assert conferencia()["exportadas"] == [NOTA_A]
        (tmp_path / nome / "Sessions" / NOTA_A).unlink()
        assert conferencia()["exportadas"] == []
        if casa.vault.exists():
            casa.vault.rename(tmp_path / "desmontado")


def test_indo_e_voltando_entre_dois_vaults_cada_um_recebe_o_que_so_o_outro_viu(
        casa, conferencia, gancho_ligado, tmp_path):
    """Os dois ja tem id: a sessao apagada num deles, que o outro nunca viu, vai para o outro."""
    outro = tmp_path / "outro"
    (outro / "Sessions").mkdir(parents=True)
    _conversa(casa)
    for vault in (outro, casa.vault):
        _configurar(gancho_ligado, vault)
        assert conferencia()["exportadas"] == [NOTA_A]
    _conversa(casa, ident=ID_B)
    assert conferencia()["exportadas"] == [NOTA_B]
    (casa.sessoes / NOTA_B).unlink()
    _configurar(gancho_ligado, outro)
    assert conferencia()["exportadas"] == [NOTA_B]
    _configurar(gancho_ligado, casa.vault)
    assert conferencia()["exportadas"] == [] and not (casa.sessoes / NOTA_B).exists()


def test_registro_sem_o_id_do_vault_vale_pelo_caminho_e_ganha_o_id(casa, conferencia, gancho_ligado, tmp_path):
    """O id do vault apagado (a pasta oculta limpa a mao): o caminho segura a apagada, e o id novo passa a valer."""
    _conversa(casa)
    conferencia()
    (casa.sessoes / NOTA_A).unlink()
    (casa.vault / gancho_ligado.ID_DO_VAULT).unlink()
    assert conferencia()["exportadas"] == []
    casa.vault.rename(tmp_path / "novo")
    _configurar(gancho_ligado, tmp_path / "novo")
    assert conferencia()["exportadas"] == []


# ---------- 2: a nota noutra pasta

@pytest.mark.parametrize("nome", ["2026-12-01-" + NOTA_A, "Reuniao de ontem.md"])
def test_nota_com_outro_nome_na_pasta_de_sessoes_nao_ganha_copia(casa, conferencia, gancho_ligado, nome):
    _conversa(casa)
    _conversa(casa, ident=ID_B)
    conferencia()
    (casa.sessoes / NOTA_A).rename(casa.sessoes / nome)
    _vistas(gancho_ligado).unlink()                      # nada a lembrar: vale o que esta na nota
    assert conferencia()["exportadas"] == []
    c = _claude(casa)
    assert [i["id"] for i in c["removidas"]] == [ID_A] and (c["em_dia"], c["sem_nota"]) == (1, [])


def test_nota_que_so_cita_a_sessao_nao_passa_por_transcricao_dela(casa, conferencia):
    _conversa(casa)
    (casa.sessoes / "2026-12-22-Resumo.md").write_text(
        f"---\ntype: note\nsession_id: {ID_A}\n---\n\ntype: session-transcript\n", encoding="utf-8")
    assert conferencia()["exportadas"] == [NOTA_A]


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
    exportar, longe = gancho_ligado.exportar, casa.vault.with_name("desmontado")

    def some(*a, **k):
        exportar(*a, **k)
        casa.vault.rename(longe)
        casa.vault.mkdir()                               # o ponto de montagem vazio

    monkeypatch.setattr(gancho_ligado, "exportar", some)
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


def test_registro_que_nao_se_grava_para_a_exportacao_e_aparece_no_estado_e_no_doctor(
        casa, conferencia, gancho_ligado, monkeypatch, linha_de_comando):
    """Exportar sem poder anotar traria de volta a nota apagada, a cada inicio de sessao e sem aviso."""
    _conversa(casa)
    conferencia()

    def negado(caminho, modo="r", **k):
        if modo == "a":
            raise PermissionError(13, "Permission denied")
        return open(caminho, modo, **k)

    (casa.sessoes / NOTA_A).unlink()
    _conversa(casa, ident=ID_B)
    with monkeypatch.context() as m:
        m.setattr(gancho_ligado, "open", negado, raising=False)
        estado = conferencia()
        assert (estado["exportadas"], estado["sem_registro"]) == ([], "PermissionError")
        assert [i["nota"] for i in estado["faltam"]["claude"]] == [NOTA_B]
        assert list(casa.sessoes.glob("*.md")) == []
        r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 48 * HORA)
        assert r["status"] == "warn" and "PermissionError" in r["detail"] and gancho_ligado.VISTAS in r["detail"]
        codigo, saida = linha_de_comando("--exportar")
        assert codigo == 2 and "nothing was exported: PermissionError" in saida
    # a permissao voltou: o doctor ainda diz o que a ultima conferencia achou, ate a seguinte
    r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 48 * HORA)
    assert "PermissionError" in r["detail"]
    estado = conferencia()
    assert estado["exportadas"] == [NOTA_B] and "sem_registro" not in estado
    assert doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 48 * HORA)["status"] == "ok"


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs POSIX permissions")
def test_registro_so_leitura_de_verdade_e_visto_pelo_doctor_antes_de_qualquer_conferencia(
        casa, conferencia, gancho_ligado):
    _conversa(casa)
    conferencia()
    _vistas(gancho_ligado).chmod(0o444)
    try:
        r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 48 * HORA)
        assert r["status"] == "warn" and "PermissionError" in r["detail"]
        assert conferencia()["sem_registro"] == "PermissionError"      # tambem sem id novo a anotar
    finally:
        _vistas(gancho_ligado).chmod(0o644)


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
    assert codigo == 0 and "exported 0 stopped session(s)" in saida and "2 deleted, moved or renamed" in saida
    assert f"--exportar {ID_A}" in saida and list(casa.sessoes.glob("*.md")) == []

    codigo, saida = linha_de_comando("--exportar", pedido)
    assert codigo == 0 and f"exported 1 session(s): {ID_A}" in saida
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
    assert "1 deleted, moved or renamed (not exported again)" in r["detail"]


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


# ---------- 7: o que muda com o lote em andamento

def _durante_o_lote(gancho, monkeypatch, fazer):
    """`fazer()` roda logo depois da primeira nota gravada."""
    exportar, feito = gancho.exportar, []

    def depois(*a, **k):
        r = exportar(*a, **k)
        if not feito:
            feito.append(1)
            fazer()
        return r

    monkeypatch.setattr(gancho, "exportar", depois)


def test_captura_que_passa_a_manual_no_meio_do_lote_para_e_nao_gasta_a_autorizacao(
        casa, conferencia, gancho_ligado, monkeypatch):
    autorizacao = casa.home / "capture_next_session"
    monkeypatch.setattr(gancho_ligado, "MANUAL_CAPTURE_FILE", autorizacao)
    _conversa(casa)
    _conversa(casa, ident=ID_B)

    def manual():
        _configurar(gancho_ligado, casa.vault, session_transcripts={"mode": "manual"})
        autorizacao.write_text("", encoding="utf-8")

    _durante_o_lote(gancho_ligado, monkeypatch, manual)
    estado = conferencia()
    assert len(estado["exportadas"]) == len(list(casa.sessoes.glob("*.md"))) == 1 and autorizacao.exists()
    assert (estado["modo"], estado["faltam"]) == ("manual", {})


def test_nota_apagada_com_o_lote_em_andamento_nao_e_recriada(casa, conferencia, gancho_ligado, monkeypatch):
    _conversa(casa)
    _conversa(casa, ident=ID_B)
    conferencia()
    for ident in (ID_A, ID_B):
        _conversa(casa, ident=ident, linhas=[FALA, RESPOSTA, FALA], escrita=T0 + 24 * 365 * 100 * HORA)
    _durante_o_lote(gancho_ligado, monkeypatch, lambda: (casa.sessoes / NOTA_B).unlink())
    monkeypatch.setattr(sst, "EM_USO_S", -1e12)
    assert conferencia()["exportadas"] == [NOTA_A]
    assert [p.name for p in casa.sessoes.glob("*.md")] == [NOTA_A]


def test_nota_gravada_pelo_gancho_e_apagada_com_o_lote_em_andamento_nao_e_recriada(
        casa, conferencia, gancho_ligado, monkeypatch):
    """A sessao nao tinha nota quando o lote comecou; o gancho de outra janela a gravou e a pessoa a apagou."""
    _conversa(casa)
    outra = _conversa(casa, ident=ID_B)

    def grava_e_apaga():
        gancho_ligado.main(json.dumps({"transcript_path": str(outra), "session_id": ID_B, "cwd": "/tmp/x"}))
        (casa.sessoes / NOTA_B).unlink()

    _durante_o_lote(gancho_ligado, monkeypatch, grava_e_apaga)
    assert conferencia()["exportadas"] == [NOTA_A] and not (casa.sessoes / NOTA_B).exists()


def test_sessao_em_dois_projetos_apagada_entre_uma_copia_e_outra_nao_volta(
        casa, conferencia, gancho_ligado, monkeypatch):
    _conversa(casa)
    _conversa(casa, linhas=[FALA, RESPOSTA, FALA, RESPOSTA], projeto="-tmp-y")
    _durante_o_lote(gancho_ligado, monkeypatch, lambda: (casa.sessoes / NOTA_A).unlink())
    assert conferencia()["exportadas"] == [NOTA_A] and list(casa.sessoes.glob("*.md")) == []


# ---------- 8: a nota que nao foi gravada

def test_falha_de_gravacao_nao_conta_como_exportada_nem_pede_reindexacao(
        casa, conferencia, gancho_ligado, monkeypatch, linha_de_comando):
    pedidos: list = []
    monkeypatch.setattr(gancho_ligado, "_trigger_reindex", lambda: pedidos.append(1) or True)
    conversa = _conversa(casa)
    (casa.sessoes / NOTA_A).with_suffix(".tmp").mkdir()  # o nome provisorio esta ocupado: nao da para gravar
    estado = conferencia()
    assert estado["exportadas"] == [] and [i["nota"] for i in estado["faltam"]["claude"]] == [NOTA_A]
    (falhou,) = estado["falharam"]
    assert falhou["nota"] == NOTA_A and falhou["erro"].endswith("Error")          # o erro do sistema, e nao o nosso
    for args, qual in ((["--exportar"], NOTA_A), (["--exportar", ID_A], ID_A)):
        codigo, saida = linha_de_comando(*args)
        assert codigo == 1 and "exported 0 " in saida and f"could not export {qual}: NaoExportada: write failed" in saida
    assert pedidos == []
    # o gancho de fim de sessao segue sem falhar
    assert gancho_ligado.main(json.dumps({"transcript_path": str(conversa), "session_id": ID_A})) == 0
