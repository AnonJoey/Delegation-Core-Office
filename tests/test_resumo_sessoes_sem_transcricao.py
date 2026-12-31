"""A linha das sessoes sem transcricao no resumo de inicio de sessao.

A conferencia em segundo plano (sessoes_sem_transcricao.em_segundo_plano) exporta o que parou e grava o que
sobrou. O que sobra e a sessao que o gancho nao conseguiu exportar ou que nao coube no prazo. Isso tem que aparecer sem ninguem pedir, e sem virar ruido: uma linha com
os numeros quando ha pendencia, nenhuma com tudo em dia.
"""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from delegation_core.hooks import session_start_brief

T0 = 1_800_000_000.0


@pytest.fixture
def resumo(monkeypatch, tmp_path):
    monkeypatch.setattr(session_start_brief, "SESSOES_PATH", tmp_path / "sessoes-sem-transcricao.json")
    return session_start_brief


def _gravar_estado(resumo, faltam: dict, conferido_em: float = T0) -> None:
    resumo.SESSOES_PATH.write_text(json.dumps({
        "conferido_em": conferido_em, "modo": "automatic", "exportadas": [],
        "faltam": {c: [{"nota": n, "parada_ha_s": 7200} for n in notas] for c, notas in faltam.items()}}),
        encoding="utf-8")


def test_o_resumo_mostra_uma_linha_com_os_numeros_e_nao_repete_no_mesmo_dia(resumo):
    _gravar_estado(resumo, {"claude": ["transcript-1a2b3c4d.md", "transcript-5e6f7a8b.md"],
                            "codex": ["transcript-9c0d1e2f.md"]})
    estado: dict = {}
    linhas = resumo._sessoes_sem_transcricao(estado, T0 + 60, {})
    assert linhas == [
        "Stopped sessions without a current transcript in the vault (checked "
        f"{datetime.fromtimestamp(T0).strftime('%Y-%m-%d %H:%M')}): Claude Code 2; Codex 1. "
        "`delegation-core doctor` lists them.", ""]

    assert resumo._sessoes_sem_transcricao(estado, T0 + 120, {}) == []                     # mesma pendencia
    assert resumo._sessoes_sem_transcricao(estado, T0 + 60 + resumo.SESSOES_REPETE - 1, {}) == []
    assert len(resumo._sessoes_sem_transcricao(estado, T0 + 60 + resumo.SESSOES_REPETE, {})) == 2   # um dia depois

    _gravar_estado(resumo, {"claude": ["transcript-5e6f7a8b.md"], "codex": ["transcript-0c0d0e0f.md"]})
    (linha, _) = resumo._sessoes_sem_transcricao(estado, T0 + 60 + resumo.SESSOES_REPETE + 5, {})   # o conjunto mudou
    assert "): Claude Code 1; Codex 1. " in linha


def test_com_tudo_em_dia_o_resumo_nao_mostra_linha_e_a_pendencia_que_volta_aparece_na_hora(resumo):
    estado: dict = {}
    assert resumo._sessoes_sem_transcricao(estado, T0, {}) == []                           # a conferencia nunca rodou
    _gravar_estado(resumo, {"codex": ["transcript-9c0d1e2f.md"]})
    assert len(resumo._sessoes_sem_transcricao(estado, T0, {})) == 2
    _gravar_estado(resumo, {})
    assert resumo._sessoes_sem_transcricao(estado, T0 + 10, {}) == []
    assert "sessoes_chave" not in estado and "sessoes_mostrada_em" not in estado
    _gravar_estado(resumo, {"codex": ["transcript-9c0d1e2f.md"]})
    assert len(resumo._sessoes_sem_transcricao(estado, T0 + 20, {})) == 2                  # a mesma, de volta


@pytest.mark.parametrize("secao", [{"mode": "off"}, {"mode": "manual"}, False, "Off", {"enabled": False}])
def test_com_a_captura_desligada_o_resumo_nao_mostra_pendencia_antiga(resumo, secao):
    _gravar_estado(resumo, {"claude": ["transcript-1a2b3c4d.md"]})
    assert resumo._sessoes_sem_transcricao({}, T0, {"session_transcripts": secao}) == []
    assert len(resumo._sessoes_sem_transcricao({}, T0, {"session_transcripts": {"mode": "automatic"}})) == 2


@pytest.mark.parametrize("conteudo", ["{cortado", "[]", json.dumps({"faltam": ["x"]}),
                                      json.dumps({"faltam": {"claude": "x", "codex": [1, {"sem": "nota"}]}}),
                                      json.dumps({"faltam": {"claude": 5}}),
                                      json.dumps({"faltam": {"claude": [{"nota": 5}]}}),
                                      json.dumps({"faltam": {"claude": [{"nota": ["a"]}]}})])
def test_estado_ilegivel_nao_derruba_o_resumo(resumo, conteudo):
    """As tres ultimas formas levantavam TypeError dentro do resumo, antes de qualquer linha sair: o
    resumo inteiro daquela sessao sumia."""
    resumo.SESSOES_PATH.write_text(conteudo, encoding="utf-8")
    assert resumo._sessoes_sem_transcricao({}, T0, {}) == []


def test_estado_com_parte_ilegivel_mostra_o_que_se_le(resumo):
    resumo.SESSOES_PATH.write_text(json.dumps({"conferido_em": T0, "faltam": {
        "claude": [{"nota": 5}, {"nota": "transcript-1a2b3c4d.md"}], "codex": 3}}), encoding="utf-8")
    linhas = resumo._sessoes_sem_transcricao({}, T0, {})
    assert len(linhas) == 2 and "): Claude Code 1. " in linhas[0]


def test_a_linha_sai_no_resumo_de_inicio_de_sessao_e_a_chave_fica_gravada(resumo, monkeypatch, tmp_path, capsys):
    vault = tmp_path / "vault"
    (vault / "Reference").mkdir(parents=True)
    (tmp_path / "config.json").write_text(
        json.dumps({"vault_path": str(vault), "vault_folders": ["Reference"]}), encoding="utf-8")
    for nome, arq in (("CONFIG_PATH", "config.json"), ("STATE_PATH", "brief.json"), ("ATENCAO_PATH", "atencao.json"),
                      ("PROCESSOS_PATH", "processes.json"), ("CLAUDE_JSON_PATH", "claude.json")):
        monkeypatch.setattr(resumo, nome, tmp_path / arq)
    monkeypatch.setattr(resumo, "_trigger_reindex", lambda: False)
    monkeypatch.setattr(resumo, "_trigger_maintenance", lambda: False)
    _gravar_estado(resumo, {"codex": ["transcript-9c0d1e2f.md"]})

    resumo.main()
    assert "Stopped sessions without a current transcript" in capsys.readouterr().out
    assert json.loads((tmp_path / "brief.json").read_text(encoding="utf-8"))["sessoes_chave"]
    resumo.main()                                                         # a sessao seguinte, no mesmo dia
    assert "Stopped sessions" not in capsys.readouterr().out
