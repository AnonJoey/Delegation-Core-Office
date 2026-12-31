"""Aviso de sessao sem transcricao no vault, ou com a transcricao atras da conversa.

Numa instalacao, em 22/12/2026, 15 transcricoes do Claude Code estavam atras da conversa (sessoes
exportadas no reinicio do aplicativo e retomadas depois), e nada avisava.

Sem relogio de parede: a hora de cada arquivo e a hora "de agora" sao postas pelo teste.
"""
from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core import doctor
from delegation_core import sessoes_sem_transcricao as sst

T0 = 1_800_000_000.0
HORA = 3600.0
ID_A = "1a2b3c4d-1111-2222-3333-444444444444"
ID_B = "5e6f7a8b-1111-2222-3333-444444444444"

FALA = {"type": "user", "cwd": "/tmp/x", "timestamp": "2026-12-22T15:00:00Z",
        "message": {"role": "user", "content": "organize a pasta Documents"}}
RESPOSTA = {"type": "assistant", "timestamp": "2026-12-22T15:00:05Z",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "Movi 40 arquivos."}]}}
SO_FERRAMENTA = {"type": "user", "message": {"role": "user", "content": [
    {"type": "tool_result", "tool_use_id": "t1", "content": "saida"}]}}
SEM_FALA = {"type": "file-history-snapshot", "snapshot": {"user": "x", "assistant": "y"}}


@pytest.fixture
def casa(tmp_path):
    (tmp_path / "vault" / "Sessions").mkdir(parents=True)
    return SimpleNamespace(home=tmp_path / "home", sessoes=tmp_path / "vault" / "Sessions",
                           vault=tmp_path / "vault")


def _conversa(casa, ident=ID_A, linhas=(FALA, RESPOSTA), escrita=T0, projeto="-tmp-x", nome=None):
    p = casa.home / ".claude" / "projects" / projeto / (nome or f"{ident}.jsonl")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(linha) for linha in linhas) + "\n", encoding="utf-8")
    os.utime(p, (escrita, escrita))
    return p


def _nota(casa, nome, exportada=T0, com_exported_at=True, arquivo_em=None, falas=1):
    p = casa.sessoes / nome
    quando = datetime.fromtimestamp(exportada).isoformat(timespec="seconds")
    cab = ["---", 'title: "Raw transcript"', "date: 2026-12-22"]
    if com_exported_at:
        cab.append(f"exported_at: {quando}")
    if falas is not None:
        cab.append(f"messages: {falas}")
    p.write_text("\n".join(cab + ["type: session-transcript", "---", "", "# Session transcript", ""]),
                 encoding="utf-8")
    em = exportada if arquivo_em is None else arquivo_em
    os.utime(p, (em, em))
    return p


def _conferir(casa, agora):
    return sst.conferir(casa.sessoes, casa.home, agora)


def test_maquina_sem_cliente_nenhum_nao_tem_o_que_conferir(casa):
    assert _conferir(casa, T0) == {"claude": None, "codex": None}


def test_sessao_parada_e_sem_nota_e_listada(casa):
    conversa = _conversa(casa)
    c = _conferir(casa, T0 + 2 * HORA)["claude"]
    assert c["conversas"] == 1 and c["em_dia"] == 0 and c["em_uso"] == 0 and c["nota_velha"] == []
    assert c["sem_nota"] == [{"id": ID_A, "conversa": str(conversa), "nota": "transcript-1a2b3c4d.md",
                              "parada_ha_s": 7200}]


def test_sessao_em_uso_nao_e_cobrada(casa):
    _conversa(casa)
    c = _conferir(casa, T0 + sst.EM_USO_S - 1)["claude"]
    assert c["em_uso"] == 1 and c["sem_nota"] == []
    assert len(_conferir(casa, T0 + sst.EM_USO_S)["claude"]["sem_nota"]) == 1


def test_conversa_que_seguiu_depois_da_transcricao_e_listada_com_o_atraso(casa):
    """As tres de 22/12: exportadas as 12:53 no reinicio do aplicativo, seguiram ate 15:15 e 15:33."""
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0)
    conversa = _conversa(casa, escrita=T0 + 2 * HORA)
    c = _conferir(casa, T0 + 4 * HORA)["claude"]
    assert c["sem_nota"] == [] and c["em_dia"] == 0
    assert c["nota_velha"] == [{"id": ID_A, "conversa": str(conversa), "nota": "transcript-1a2b3c4d.md",
                                "parada_ha_s": 7200, "atraso_s": 7200, "falas_na_nota": 1,
                                "falas_na_conversa": 2}]
    # ainda em uso: a transcricao vai ser regravada no fim da sessao
    c = _conferir(casa, T0 + 2 * HORA + 60)["claude"]
    assert c["nota_velha"] == [] and c["em_uso"] == 1


def test_o_que_o_cliente_escreve_logo_depois_do_gancho_nao_e_atraso(casa):
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0, falas=2)
    _conversa(casa, linhas=[FALA, RESPOSTA] + METADADOS, escrita=T0 + sst.TOLERANCIA_S)
    c = _conferir(casa, T0 + 10 * HORA)["claude"]
    assert c["em_dia"] == 1 and c["nota_velha"] == []
    # nota sem `messages`: so resta a data, e ai vale a tolerancia
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0, falas=None)
    assert _conferir(casa, T0 + 10 * HORA)["claude"]["em_dia"] == 1
    _conversa(casa, escrita=T0 + sst.TOLERANCIA_S + 1)
    assert len(_conferir(casa, T0 + 10 * HORA)["claude"]["nota_velha"]) == 1


def test_fala_escrita_dentro_da_tolerancia_e_vista_quando_a_conversa_para(casa, monkeypatch):
    """Duas falas na nota e quatro na conversa, 90 s depois da exportacao: ninguem mais voltaria a ela."""
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0, falas=2)
    _conversa(casa, linhas=[FALA, RESPOSTA] * 2, escrita=T0 + 90)
    velha = _conferir(casa, T0 + 90 + sst.EM_USO_S)["claude"]["nota_velha"]
    assert [(i["falas_na_nota"], i["falas_na_conversa"], i["atraso_s"]) for i in velha] == [(2, 4, 90)]
    # em uso, ou sem nada escrito depois da nota, ela nao e aberta
    monkeypatch.setattr(sst, "_falas", lambda p: pytest.fail("abriu a conversa"))
    assert _conferir(casa, T0 + 89 + sst.EM_USO_S)["claude"]["em_dia"] == 1
    _conversa(casa, linhas=[FALA, RESPOSTA] * 2, escrita=T0)
    assert _conferir(casa, T0 + 10 * HORA)["claude"]["em_dia"] == 1


def test_a_conversa_que_nao_mudou_nao_e_lida_de_novo_na_conferencia_seguinte(casa, gancho_ligado, monkeypatch):
    lidas: list = []
    contar = sst._falas
    monkeypatch.setattr(sst, "_falas", lambda p: lidas.append(p.stem) or contar(p))
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0, falas=2)
    _conversa(casa, linhas=[FALA, RESPOSTA] + METADADOS, escrita=T0 + 60)
    _conversa(casa, ident=ID_B, linhas=[SEM_FALA])                  # nada a exportar
    memoria = casa.home / ".delegation_core" / sst.CONTAGENS

    _conferir(casa, T0 + 10 * HORA)
    assert len(lidas) == 2 and not memoria.exists()                 # listar nao grava
    for _ in range(2):
        assert sst.exportar_pendentes(casa.sessoes, casa.home, T0 + 10 * HORA) == []
    assert len(lidas) == 4
    # a que cresceu e lida, e so ela; o mesmo tamanho com outra data tambem
    _conversa(casa, linhas=[FALA, RESPOSTA] * 2, escrita=T0 + 60)
    assert len(_conferir(casa, T0 + 10 * HORA)["claude"]["nota_velha"]) == 1 and len(lidas) == 5
    _conversa(casa, linhas=[FALA, RESPOSTA] + METADADOS, escrita=T0 + 61)
    _conferir(casa, T0 + 10 * HORA)
    assert lidas[5:] == [ID_A]
    _conversa(casa, linhas=[FALA, RESPOSTA] + METADADOS, escrita=T0 + 60)

    guardada = json.loads(memoria.read_text(encoding="utf-8"))
    for estragada in ("{cortado", "[]", json.dumps({**guardada, "versao": "0"}),
                      json.dumps({**guardada, "conversas": [1]}),
                      json.dumps({**guardada, "conversas": {k: ["x"] for k in guardada["conversas"]}})):
        memoria.write_text(estragada, encoding="utf-8")
        del lidas[:]
        assert _conferir(casa, T0 + 10 * HORA)["claude"]["em_dia"] == 1 and len(lidas) == 2


def test_a_hora_da_exportacao_e_a_de_antes_de_ler_a_conversa(casa, gancho_ligado, monkeypatch):
    """Tirada depois, a fala escrita durante a leitura ficava antes da hora da nota e nunca era contada."""
    ordem: list = []

    class _Hora(datetime):
        @classmethod
        def now(cls, tz=None):
            ordem.append("hora")
            return cls(2027, 1, 15, 10, 0, tzinfo=tz)

    ler = gancho_ligado._parse_transcript
    monkeypatch.setattr(gancho_ligado, "datetime", _Hora)
    monkeypatch.setattr(gancho_ligado, "_parse_transcript", lambda p: ordem.append("leitura") or ler(p))
    gancho_ligado.exportar(json.dumps({"transcript_path": str(_conversa(casa)), "session_id": ID_A}))
    assert ordem == ["hora", "leitura"]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")
def test_o_instante_da_exportacao_vale_em_outro_fuso(casa, gancho_ligado, monkeypatch):
    """A nota gravada num fuso e lida noutro: sem o deslocamento, 40 falas novas passavam por ja exportadas."""
    from delegation_core import digestao_vault

    try:
        monkeypatch.setenv("TZ", "America/Sao_Paulo")
        time.tzset()
        _conversa(casa)
        antes = time.time()
        assert sst.exportar_pendentes(casa.sessoes, casa.home, T0 + 2 * HORA) == ["transcript-1a2b3c4d.md"]
        nota = casa.sessoes / "transcript-1a2b3c4d.md"
        cab = nota.read_text(encoding="utf-8")
        monkeypatch.setenv("TZ", "Asia/Tokyo")
        time.tzset()
        for quando in (sst._da_nota(nota)[0], digestao_vault._exportada_em(cab)):
            assert antes - 1 <= quando <= time.time()
        # a de versao anterior, sem deslocamento, segue lida como hora local
        nota.write_text("---\nexported_at: 2026-12-22T12:53:00\n---\n", encoding="utf-8")
        local = datetime(2026, 12, 22, 12, 53).timestamp()
        assert sst._da_nota(nota)[0] == digestao_vault._exportada_em(nota.read_text(encoding="utf-8")) == local
    finally:
        monkeypatch.undo()
        time.tzset()


METADADOS = [{"type": "ai-title", "title": "organizar"}, {"type": "cost-state", "user": 1, "assistant": 2},
             {"type": "bridge-session", "id": "x"}]


def test_registro_que_nao_e_fala_escrito_depois_da_nota_nao_e_atraso(casa):
    """Medido em 22/12/2026: nota de 15:57 com 31 falas, arquivo da conversa de 19:33 com as mesmas 31.

    O cliente acrescenta titulo, custo e registros de ponte horas depois da ultima fala.
    """
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0, falas=2)
    _conversa(casa, linhas=[FALA, RESPOSTA] + METADADOS, escrita=T0 + 4 * HORA)
    c = _conferir(casa, T0 + 9 * HORA)["claude"]
    assert c["em_dia"] == 1 and c["nota_velha"] == []
    # com uma fala a mais que a nota, e atraso
    _conversa(casa, linhas=[FALA, RESPOSTA] + METADADOS + [FALA], escrita=T0 + 4 * HORA)
    velha = _conferir(casa, T0 + 9 * HORA)["claude"]["nota_velha"]
    assert [(i["falas_na_nota"], i["falas_na_conversa"]) for i in velha] == [(2, 3)]
    # nota sem `messages` (escrita a mao): resta a data
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0, falas=None)
    _conversa(casa, linhas=[FALA, RESPOSTA] + METADADOS, escrita=T0 + 4 * HORA)
    assert len(_conferir(casa, T0 + 9 * HORA)["claude"]["nota_velha"]) == 1


def test_vale_o_exported_at_da_nota_e_nao_a_data_do_arquivo_dela(casa):
    """A sincronia e a manutencao do vault reescrevem a nota sem a sessao ter sido exportada de novo."""
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0, arquivo_em=T0 + 9 * HORA)
    _conversa(casa, escrita=T0 + 2 * HORA)
    assert len(_conferir(casa, T0 + 10 * HORA)["claude"]["nota_velha"]) == 1
    # sem exported_at (nota escrita a mao), resta a data do arquivo
    _nota(casa, "transcript-1a2b3c4d.md", com_exported_at=False, arquivo_em=T0 + 9 * HORA)
    assert _conferir(casa, T0 + 10 * HORA)["claude"]["em_dia"] == 1


@pytest.fixture(scope="module")
def gancho():
    caminho = Path(sst.__file__).parent / "hooks" / "session_export.py"
    spec = importlib.util.spec_from_file_location("session_export_para_teste", caminho)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("linhas, exporta", [
    ((FALA, RESPOSTA), True),
    ((FALA, RESPOSTA, SO_FERRAMENTA, FALA, SEM_FALA, RESPOSTA), True),
    ((SEM_FALA, RESPOSTA), True),
    ((SEM_FALA, SO_FERRAMENTA), False),
    ((SEM_FALA,), False),
    ((), False),
])
def test_so_e_cobrada_a_conversa_de_que_o_gancho_exportaria_algo(casa, gancho, linhas, exporta):
    conversa = _conversa(casa, linhas=linhas)
    assert bool(gancho._parse_transcript(str(conversa))) is exporta      # a regra e a do gancho
    assert sst._falas(conversa) == len(gancho._parse_transcript(str(conversa)))
    c = _conferir(casa, T0 + 2 * HORA)["claude"]
    assert (len(c["sem_nota"]), c["conversas"]) == ((1, 1) if exporta else (0, 0))


def test_subagente_e_arquivo_que_nao_e_sessao_ficam_fora(casa):
    _conversa(casa, nome="agent-a1b2c3d.jsonl")
    _conversa(casa, projeto=f"-tmp-x/{ID_A}/subagents", ident=ID_B)
    c = _conferir(casa, T0 + 2 * HORA)["claude"]
    assert c["conversas"] == 0 and c["sem_nota"] == []


@pytest.fixture
def gancho_ligado(casa, monkeypatch, tmp_path):
    """O gancho de verdade do pacote, apontado para o vault do teste e sem disparar reindexacao."""
    from delegation_core.hooks import session_export
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"vault_path": str(casa.vault), "vault_folders": ["Sessions"]}), encoding="utf-8")
    monkeypatch.setattr(session_export, "CONFIG_PATH", config)
    monkeypatch.setattr(session_export, "_trigger_reindex", lambda: False)
    return session_export


def test_exportar_passa_pelo_gancho_as_sessoes_paradas_e_deixa_as_em_uso(casa, gancho_ligado):
    parada = _conversa(casa)
    atrasada = _conversa(casa, ident=ID_B, linhas=[FALA, RESPOSTA, FALA], escrita=T0)
    _nota(casa, "transcript-5e6f7a8b.md", exportada=T0 - 5 * HORA, falas=2)
    _conversa(casa, ident="aaaaaaaa-0000-0000-0000-000000000000", escrita=T0 + 2 * HORA - 60)   # em uso
    item = _conferir(casa, T0 + 2 * HORA)["claude"]["sem_nota"][0]
    assert json.loads(sst.pedido_de_exportacao(item)) == {
        "transcript_path": str(parada), "session_id": ID_A, "cwd": "/tmp/x"}

    pedidas = sst.exportar_pendentes(casa.sessoes, casa.home, T0 + 2 * HORA)
    assert sorted(pedidas) == ["transcript-1a2b3c4d.md", "transcript-5e6f7a8b.md"]
    assert sorted(p.name for p in casa.sessoes.glob("*.md")) == pedidas == sorted(pedidas)
    texto = (casa.sessoes / "transcript-1a2b3c4d.md").read_text(encoding="utf-8")
    assert "organize a pasta Documents" in texto and "messages: 2" in texto
    assert "messages: 3" in (casa.sessoes / "transcript-5e6f7a8b.md").read_text(encoding="utf-8")

    # O `exported_at` que o gancho de verdade escreve e o que a conferencia le: com as conversas escritas
    # 5 s antes dele e os arquivos das notas datados de um mes antes, as duas sessoes estao em dia.
    exportada = datetime.fromisoformat(re.search(r"^exported_at: (\S+)$", texto, re.M).group(1)).timestamp()
    for conversa in (parada, atrasada):
        os.utime(conversa, (exportada - 5, exportada - 5))
    for nota in casa.sessoes.glob("*.md"):
        os.utime(nota, (exportada - 720 * HORA, exportada - 720 * HORA))
    r = sst.conferir(casa.sessoes, casa.home, exportada + 10 * HORA)
    assert r["claude"]["em_dia"] == 2 and r["claude"]["nota_velha"] == [] and r["claude"]["sem_nota"] == []


@pytest.mark.parametrize("modo", ["off", "manual"])
def test_exportar_nao_grava_nem_gasta_a_autorizacao_com_a_captura_em_off_ou_manual(
        casa, gancho_ligado, monkeypatch, tmp_path, capsys, modo):
    """Em `manual` o gancho grava uma sessao por autorizacao de uso unico. Passar as sessoes paradas por
    ele gastaria com uma delas a autorizacao deixada para a proxima sessao que fechar."""
    cfg = {"vault_path": str(casa.vault), "vault_folders": ["Sessions"], "session_transcripts": {"mode": modo}}
    gancho_ligado.CONFIG_PATH.write_text(json.dumps(cfg), encoding="utf-8")
    autorizacao = tmp_path / "capture_next_session"
    autorizacao.touch()
    monkeypatch.setattr(gancho_ligado, "MANUAL_CAPTURE_FILE", autorizacao)
    _conversa(casa)
    _conversa(casa, ident=ID_B)

    assert sst.exportar_pendentes(casa.sessoes, casa.home, T0 + 2 * HORA) == []
    assert list(casa.sessoes.glob("*.md")) == [] and autorizacao.exists()

    monkeypatch.setattr(sst.Path, "home", classmethod(lambda cls: casa.home))
    (casa.home / ".delegation_core").mkdir(parents=True)
    (casa.home / ".delegation_core" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(sst.time, "time", lambda: T0 + 2 * HORA)
    assert sst._main(["--exportar"]) == 1                         # segue listando o que falta
    saida = capsys.readouterr().out
    assert f"transcript capture is '{modo}'" in saida and "nothing was exported" in saida
    assert "2 without a transcript" in saida
    assert list(casa.sessoes.glob("*.md")) == [] and autorizacao.exists()


def test_a_linha_de_comando_so_lista_e_com_exportar_exporta(casa, gancho_ligado, monkeypatch, capsys):
    monkeypatch.setattr(sst.Path, "home", classmethod(lambda cls: casa.home))
    (casa.home / ".delegation_core").mkdir(parents=True)
    (casa.home / ".delegation_core" / "config.json").write_text(
        json.dumps({"vault_path": str(casa.vault), "vault_folders": ["Sessions"]}), encoding="utf-8")
    monkeypatch.setattr(sst.time, "time", lambda: T0 + 2 * HORA)
    _conversa(casa)

    assert sst._main([]) == 1
    assert "1 without a transcript" in capsys.readouterr().out and list(casa.sessoes.glob("*.md")) == []
    assert sst._main(["--qualquer"]) == 2
    sst._main(["--exportar"])
    assert "exported 1 stopped session(s): transcript-1a2b3c4d.md" in (
        capsys.readouterr().out)
    assert [p.name for p in casa.sessoes.glob("*.md")] == ["transcript-1a2b3c4d.md"]


def _cfg(casa, modo="automatic"):
    return SimpleNamespace(vault=casa.vault, vault_folders=["Decisions", "Sessions"],
                           session_transcripts={"mode": modo})


def test_doctor_avisa_com_a_contagem_e_o_que_fazer(casa):
    _conversa(casa)
    _conversa(casa, ident=ID_B, escrita=T0 + 2 * HORA)
    _nota(casa, "transcript-5e6f7a8b.md", exportada=T0)
    r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 5 * HORA)
    assert r["check"] == "session_transcripts" and r["status"] == "warn"
    assert "Claude Code: 2 conversations, 1 without a transcript, 1 newer than their transcript, 0 in use" in r["detail"]
    assert "transcript-1a2b3c4d.md (idle 5 h)" in r["detail"]
    assert "transcript-5e6f7a8b.md (idle 3 h)" in r["detail"]
    assert "-m delegation_core.sessoes_sem_transcricao" in r["fix"] and "--exportar" in r["fix"]


def test_doctor_fica_ok_com_tudo_em_dia_com_sessao_em_uso_e_sem_cliente(casa):
    assert doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0)["status"] == "ok"
    _conversa(casa)
    r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 60)
    assert r["status"] == "ok" and "1 in use" in r["detail"]
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0)
    r = doctor.check_session_transcripts(_cfg(casa), home=casa.home, agora=T0 + 5 * HORA)
    assert r["status"] == "ok" and "0 without a transcript" in r["detail"]


@pytest.mark.parametrize("modo", ["off", "manual"])
def test_doctor_nao_cobra_transcricao_de_quem_desligou_a_captura(casa, modo):
    _conversa(casa)
    r = doctor.check_session_transcripts(_cfg(casa, modo), home=casa.home, agora=T0 + 5 * HORA)
    assert r["status"] == "skip" and modo in r["detail"]


def test_doctor_usa_a_pasta_de_sessoes_na_caixa_configurada(casa):
    (casa.vault / "Sessions").rename(casa.vault / "sessions")
    casa.sessoes = casa.vault / "sessions"
    _conversa(casa)
    _nota(casa, "transcript-1a2b3c4d.md", exportada=T0)
    cfg = SimpleNamespace(vault=casa.vault, vault_folders=["sessions"], session_transcripts={"mode": "automatic"})
    assert doctor.check_session_transcripts(cfg, home=casa.home, agora=T0 + 5 * HORA)["status"] == "ok"


def test_a_checagem_entra_no_run_all():
    assert "check_session_transcripts(cfg)" in inspect.getsource(doctor.run_all)


def test_duas_sessoes_do_codex_no_mesmo_minuto_sao_conferidas_cada_uma_na_sua_nota(tmp_path):
    from delegation_core.sessoes_sem_transcricao import _conferir as conferir_um

    a, b = "01a01553-8ef3-7abc-8000-000000000001", "01a01553-f0a1-7def-8000-000000000002"
    conversa = tmp_path / "c.jsonl"
    conversa.write_text(json.dumps(FALA) + "\n")
    agora = conversa.stat().st_mtime + 10 * 86400
    (tmp_path / "transcript-01a01553.md").write_text(f"---\nsession_id: {a}\nmessages: 1\n---\n")

    def r():
        nomes = {p.name for p in tmp_path.iterdir()}
        return conferir_um([(a, conversa), (b, conversa)], tmp_path, nomes, set(), dict, agora)

    assert r()["em_dia"] == 1 and [i["id"] for i in r()["sem_nota"]] == [b]
    (tmp_path / f"transcript-{b}.md").write_text(f"---\nsession_id: {b}\nmessages: 1\n---\n")
    assert r()["em_dia"] == 2 and not r()["sem_nota"]


@pytest.mark.parametrize("modo", ["Off", False, {"enabled": False}, {"mode": "MANUAL"}])
def test_doctor_le_o_modo_escrito_a_mao_como_o_gancho_le(casa, modo):
    _conversa(casa)
    cfg = SimpleNamespace(vault=casa.vault, vault_folders=["Sessions"], session_transcripts=modo)
    esperado = "manual" if isinstance(modo, dict) and "mode" in modo else "off"
    if modo is False:                       # o Config ja entrega {"mode": "off"} para o `false` do arquivo
        cfg.session_transcripts = {"mode": "off"}
    r = doctor.check_session_transcripts(cfg, home=casa.home, agora=T0 + 5 * HORA)
    assert r["status"] == "skip" and f"capture is {esperado}:" in r["detail"]


def test_linha_torta_na_conversa_conta_como_o_gancho_conta(casa, gancho):
    """Contas diferentes fariam a mesma conversa ser exportada de novo a cada conferencia."""
    conversa = _conversa(casa, linhas=[
        FALA, ["lista"], 5, {"type": "user", "message": "texto"}, RESPOSTA,
        {"type": "response_item", "payload": {"role": "user", "content": [
            {"type": "input_text", "text": "# AGENTS.md instructions for x"}]}}])
    assert sst._falas(conversa) == len(gancho._parse_transcript(str(conversa))) == 2


def test_sessao_em_duas_pastas_de_projeto_fica_com_a_mais_completa(casa, gancho_ligado):
    """A mesma sessao em duas pastas vai para a mesma nota: a ordem das pastas decidia qual das duas ficava."""
    _conversa(casa, projeto="-a", linhas=(FALA, RESPOSTA, FALA, RESPOSTA))
    _conversa(casa, projeto="-b", linhas=(FALA, RESPOSTA))
    sst.exportar_pendentes(casa.sessoes, casa.home, T0 + 2 * HORA)
    assert "messages: 4" in (casa.sessoes / "transcript-1a2b3c4d.md").read_text(encoding="utf-8")
    c = _conferir(casa, T0 + 2 * HORA)["claude"]
    assert c["sem_nota"] == c["nota_velha"] == []
