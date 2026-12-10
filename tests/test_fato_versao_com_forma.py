"""`version` so guarda valor com forma de versao, na extracao e na leitura.

Medido em 09/12/2026 no banco do gss (813 fatos de 227 notas): 28 dos 82
valores de `version` nao eram versao do sujeito (tamanho, commit, licenca, a
versao de outro programa), e `vault_facts` respondia "Python 3.12.3" como a
versao atual do delegation-core-agents. Os valores abaixo sao os de la.
"""

from __future__ import annotations

import json

import pytest

from delegation_core.fatos import ArmazemDeFatos, Fato, extrair
from delegation_core.fatos.extracao import aceito

BONS = ["0.17.0", "v0.13.0", "v0.16.x", "0.17", "13", "6.18.56_1", "6.18.55-2-cachyos-lts", "1.0.0-rc.1",
        "0.17.0.dev0", "17.4.0+cu128", "2.51", "v2"]
# do banco do gss em 09/12/2026; "R0200DA" (codigo de BIOS) e a perda conhecida
RUINS = ["Python nativo", "Ubuntu 24.04 LTS", "Void Linux", "R0200DA", "4.0GB", "13.34GB", "13.2GB", "30b (MoE)",
         "Q4_K_M", "5c466b6", "Tauri v2", "master 96d34d8", "Apache-2.0", "systemd 255", "Python 3.12.3", "UE5"]


def _modelo(fatos):
    def perguntar(system, prompt):
        return json.dumps({"facts": fatos})
    return perguntar


def test_extracao_recusa_versao_sem_forma_e_guarda_a_boa():
    valores = BONS + RUINS
    texto = "Notas de versao: " + "; ".join(valores) + "."
    fatos = [{"subject": f"programa {i}", "attribute": "version", "value": v, "quote": ""} for i, v in enumerate(valores)]
    r = extrair(texto, _modelo(fatos))
    assert sorted(x.valor for x in r) == sorted(BONS)


@pytest.mark.parametrize("valor", ["13.2GB", "4.0GB", "13.34GB"])
def test_tamanho_nao_passa_pelo_ponto_do_sufixo(valor):
    # com o ponto como separador do sufixo, "13.2GB" casava como "13" mais ".2GB"
    assert not aceito("version", valor)


def test_outros_atributos_nao_mudam():
    assert aceito("port", "8892 a 8896") and aceito("model", "Gemma 4 E4B") and aceito("runtime", "Python 3.12.3")


def _armazem(tmp_path, *notas):
    arm = ArmazemDeFatos(tmp_path / "fatos.sqlite3")
    # `substituir` grava sem passar por `validar`: e o banco que ja existia antes da regra
    for nota, data, fatos in notas:
        arm.substituir(nota, data, f"assinatura-{nota}", fatos)
    return arm


def test_valor_gravado_antes_some_da_resposta(tmp_path):
    arm = _armazem(tmp_path, ("Procedures/testar.md", "2026-12-02",
                              [Fato("delegation-core-agents", "version", "Python 3.12.3")]))
    assert arm.buscar(sujeito="delegation-core-agents") == []
    assert arm.estatisticas()["facts"] == 1  # nada foi apagado do banco


def test_atual_e_o_mais_novo_com_forma(tmp_path):
    arm = _armazem(tmp_path,
                   ("Fixes/a.md", "2026-11-30", [Fato("Delegation-Core-Office", "version", "v0.17.0")]),
                   ("Projects/b.md", "2026-12-02", [Fato("Delegation-Core-Office", "version", "Apache-2.0")]))
    (g,) = arm.buscar(sujeito="Delegation-Core-Office")
    assert g["current"] == "v0.17.0" and [v["value"] for v in g["values"]] == ["v0.17.0"]


def test_commit_nao_vira_divergencia(tmp_path):
    arm = _armazem(tmp_path,
                   ("Decisions/a.md", "2026-10-19", [Fato("delegation-core", "version", "0.16.1")]),
                   ("Fixes/b.md", "2026-10-28", [Fato("delegation-core", "version", "5c466b6")]))
    assert arm.divergencias() == []


def test_versao_que_desce_continua_divergencia(tmp_path):
    # a forma nao decide o sentido: "6.1.2" (codigo de item do backlog) tem forma de versao e segue para alguem olhar
    arm = _armazem(tmp_path,
                   ("Projects/a.md", "2026-11-14", [Fato("delegation-core", "version", "6.1.2")]),
                   ("Fixes/b.md", "2026-12-02", [Fato("delegation-core", "version", "0.17.0")]))
    (g,) = arm.divergencias()
    assert {v["value"] for v in g["conflict"]} == {"0.17.0", "6.1.2"}
