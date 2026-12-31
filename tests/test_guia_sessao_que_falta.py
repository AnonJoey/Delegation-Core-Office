"""Os guias dizem o que fazer com uma sessao que falta no vault, e o guia curto segue cabendo.

A conferencia reconhece a nota pelo nome (`transcript-<8 do id>.md`) ou pelo cabecalho que o gancho grava: a copia
escrita a mao, sem ele, nao e vista, a sessao segue listada como faltando e o gancho grava a segunda. Os dois guias
dizem isso, e o que eles citam tem que existir.

O guia curto e carregado inteiro em toda sessao, ao lado das regras da propria pessoa, e o doctor
avisa acima de 16.000 bytes.
"""
from __future__ import annotations

import re
from pathlib import Path

from delegation_core import doctor
from delegation_core import sessoes_sem_transcricao as sst
from delegation_core.hooks import session_export

RAIZ = Path(__file__).resolve().parents[1]
CURTO = (RAIZ / "AGENT_GUIDE_CURTO.md").read_text(encoding="utf-8")
LONGO = (RAIZ / "AGENT_GUIDE.md").read_text(encoding="utf-8")


def _corrido(texto: str) -> str:
    return re.sub(r"\s+", " ", texto)


def _secao(texto: str, titulo: str) -> str:
    return texto.split(f"\n## {titulo}\n", 1)[1].split("\n## ", 1)[0]


def test_o_guia_curto_tem_a_regra_entre_as_regras():
    regras = [_corrido(r) for r in _secao(CURTO, "Rules").split("\n- ")]
    (regra,) = [r for r in regras if "missing from the vault" in r]
    assert "not exported by hand under another name" in regra
    assert "`delegation-core doctor` (check `session_transcripts`)" in regra
    assert "on the machine where it ran" in regra


def test_o_guia_longo_diz_o_que_roda_sozinho_e_como_conferir():
    (paragrafo,) = [_corrido(p) for p in LONGO.split("\n\n") if p.startswith("**A session that is missing from the vault**")]
    for trecho in ("not exported by hand under another name",
                   "`delegation-core doctor` (check `session_transcripts`)",
                   "`python -m delegation_core.sessoes_sem_transcricao`", "`--exportar`",
                   "`transcript-<first 8 of the session id>.md`",
                   "nothing with capture in `manual` or `off`", "Claude Code and Codex"):
        assert trecho in paragrafo, trecho


def test_o_que_os_guias_citam_existe_e_os_numeros_sao_os_do_codigo(tmp_path, monkeypatch, capsys):
    cfg = type("C", (), {"vault": tmp_path / "vault", "vault_folders": ["Sessions"],
                         "session_transcripts": {"mode": "automatic"}})()
    assert doctor.check_session_transcripts(cfg, home=tmp_path)["check"] == "session_transcripts"
    # numa casa sem configuracao: a opcao que nao existe para no uso, a que existe chega a ler a configuracao
    monkeypatch.setattr(sst.Path, "home", classmethod(lambda cls: tmp_path))
    assert sst._main(["--nao-existe"]) == 2 and capsys.readouterr().out.startswith("usage: ")
    assert sst._main(["--exportar"]) == 2 and capsys.readouterr().out.startswith("could not read ")
    paragrafo = _corrido(LONGO.split("**A session that is missing from the vault**", 1)[1].split("\n---\n", 1)[0])
    assert (f"at least {int(sst.INTERVALO_S // 60)} minutes after the last one, unless that one was stopped by its "
            f"{int(sst.PRAZO_S)}-second limit") in paragrafo
    assert sst.EM_USO_S == 3600 and "idle for more than one hour" in paragrafo
    assert list(sst.CLIENTES.values()) == ["Claude Code", "Codex"]


def test_a_pagina_de_configuracao_diz_os_numeros_do_codigo_e_o_que_a_primeira_conferencia_leva():
    pagina = _corrido((RAIZ / "docs" / "INGEST_CONFIGURATION.md").read_text(encoding="utf-8"))
    assert f"at least {int(sst.INTERVALO_S // 60)} minutes apart, except after one stopped by that limit" in pagina
    assert f"starts no new export after {int(sst.PRAZO_S)} seconds" in pagina
    assert f"`{session_export.ID_DO_VAULT.as_posix()}`" in pagina
    assert "The first check exports the stored history" in pagina
    assert f"`~/.delegation_core/{session_export.VISTAS}`" in pagina and "is not exported again by the check" in pagina


def test_os_guias_nao_dizem_que_a_transcricao_apagada_volta():
    pagina = _corrido((RAIZ / "docs" / "INGEST_CONFIGURATION.md").read_text(encoding="utf-8"))
    mudancas = _corrido((RAIZ / "CHANGELOG.md").read_text(encoding="utf-8").split("\n## ", 2)[1])
    for texto in (pagina, mudancas, _corrido(LONGO)):
        assert "--exportar <session id>`" in texto
        assert "at most once every" not in texto             # nao vale depois da parada pelo prazo
        assert "exported again for as long as" not in texto and "is exported again while" not in texto


def test_o_guia_curto_cabe_no_contexto_ao_lado_das_regras_da_pessoa():
    assert len(CURTO.encode("utf-8")) <= doctor.LIMITE_CONTEXTO_BYTES // 2


def test_o_changelog_fala_da_captura_na_versao_que_ainda_nao_saiu():
    partes = (RAIZ / "CHANGELOG.md").read_text(encoding="utf-8").split("\n## ")
    assert partes[1].startswith("Unreleased")
    for trecho in ("`session_transcripts` counts, per client", "`digestao_parada` opens when"):
        assert [p.split("\n", 1)[0] for p in partes if trecho in p] == ["Unreleased"]
