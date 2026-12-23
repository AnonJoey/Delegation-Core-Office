"""Registro de grafos: a leitura que falhava virava registro vazio e era gravada por cima.

`_load_registry` devolve `{}` para qualquer falha de leitura, e esta certo para
quem so consulta (vigia, atencao, doctor). Mas o `atualizar_registro` usa a
mesma leitura para ler, modificar e gravar: com UMA leitura negada no fim de um
build, o registro com todos os grafos da maquina era trocado por um registro so
com o grafo novo. Os outros continuavam no disco, sem dono: nenhum rebuild
limpava mais as notas deles no vault.

O criterio e o do tracker: arquivo que existe e nao da para ler nao e gravado
por cima. Ausente ou em branco segue como vazio. O `build_graph` ja responde
"built but the registry could not be updated" para qualquer excecao daqui.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from delegation_core import registro_grafos

TRES = {n: {"source_path": f"/repos/{n}", "node_count": 10, "vault_paths": [f"Grafos/{n}.md"]}
        for n in ("alfa", "beta", "gama")}


@pytest.fixture
def cfg(tmp_path):
    pasta = tmp_path / "graphs"
    return SimpleNamespace(graphs_dir=pasta, graphs_registry_path=pasta / "graphs_registry.json")


@pytest.fixture
def com_tres(cfg):
    cfg.graphs_dir.mkdir()
    cfg.graphs_registry_path.write_text(json.dumps(TRES, indent=2), encoding="utf-8")
    return cfg


def _registrar_novo(registro: dict) -> None:
    registro["novo"] = {"source_path": "/repos/novo", "node_count": 3, "vault_paths": []}


def _negar_leitura(monkeypatch, vezes: int):
    de_verdade = Path.read_text
    resta = [vezes]

    def read_text(self, *a, **k):
        if self.name == "graphs_registry.json" and resta[0] > 0:
            resta[0] -= 1
            raise PermissionError(13, "Acesso negado", str(self))
        return de_verdade(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)


def _no_disco(cfg) -> list[str]:
    return sorted(json.loads(cfg.graphs_registry_path.read_text(encoding="utf-8")))


def test_leitura_negada_uma_vez_nao_troca_o_registro_por_um_grafo_so(com_tres, monkeypatch):
    _negar_leitura(monkeypatch, 1)

    try:
        registro_grafos.atualizar_registro(com_tres, _registrar_novo)
    except OSError:
        pass

    assert _no_disco(com_tres) == ["alfa", "beta", "gama"], "os grafos que ja estavam registrados sumiram"
    registro_grafos.atualizar_registro(com_tres, _registrar_novo)      # a leitura voltou
    assert _no_disco(com_tres) == ["alfa", "beta", "gama", "novo"]


def test_a_leitura_negada_levanta_e_diz_que_e_para_tentar_de_novo(com_tres, monkeypatch):
    _negar_leitura(monkeypatch, 1)

    with pytest.raises(OSError) as erro:
        registro_grafos.atualizar_registro(com_tres, _registrar_novo)

    assert getattr(erro.value, "transitorio", None) is True
    assert "nothing was written" in str(erro.value)


def test_registro_truncado_nao_e_gravado_por_cima(com_tres):
    inteiro = com_tres.graphs_registry_path.read_bytes()
    com_tres.graphs_registry_path.write_bytes(inteiro[: len(inteiro) // 2])
    truncado = com_tres.graphs_registry_path.read_bytes()

    with pytest.raises(OSError) as erro:
        registro_grafos.atualizar_registro(com_tres, _registrar_novo)

    assert com_tres.graphs_registry_path.read_bytes() == truncado
    assert getattr(erro.value, "transitorio", None) is False


def test_registro_ausente_segue_como_vazio(cfg):
    registro_grafos.atualizar_registro(cfg, _registrar_novo)

    assert _no_disco(cfg) == ["novo"]


def test_registro_em_branco_segue_como_vazio(cfg):
    cfg.graphs_dir.mkdir()
    cfg.graphs_registry_path.write_text("\n", encoding="utf-8")

    registro_grafos.atualizar_registro(cfg, _registrar_novo)

    assert _no_disco(cfg) == ["novo"]


def test_quem_so_consulta_continua_recebendo_vazio(com_tres, monkeypatch):
    com_tres.graphs_registry_path.write_text('{"alfa": {"source_path": "/rep', encoding="utf-8")
    assert registro_grafos._load_registry(com_tres) == {}

    com_tres.graphs_registry_path.write_text(json.dumps(TRES), encoding="utf-8")
    _negar_leitura(monkeypatch, 1)
    assert registro_grafos._load_registry(com_tres) == {}
    assert sorted(registro_grafos._load_registry(com_tres)) == ["alfa", "beta", "gama"]
