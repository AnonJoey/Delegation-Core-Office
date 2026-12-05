from pathlib import Path

from delegation_core import notas_na_nuvem, vigia


def _preparar(monkeypatch, tmp_path, nomes, falham=()):
    for n in nomes:
        p = tmp_path / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    monkeypatch.setattr(notas_na_nuvem, "_tem_st_flags", lambda v: True)
    monkeypatch.setattr(notas_na_nuvem, "is_dataless", lambda p: True)
    chamadas = []

    def materializar(p, timeout=10.0):
        chamadas.append(Path(p).name)
        return Path(p).name not in falham

    monkeypatch.setattr(notas_na_nuvem, "materialize_if_dataless", materializar)
    return chamadas


def test_conta_baixadas_e_falhas(monkeypatch, tmp_path):
    _preparar(monkeypatch, tmp_path, ["a.md", "b.md", "c.md"], falham={"c.md"})
    r = notas_na_nuvem.baixar(tmp_path)
    assert r == {"so_na_nuvem": 3, "baixadas": 2, "falharam": 1, "restam": 1}


def test_maximo_para_no_primeiro(monkeypatch, tmp_path):
    chamadas = _preparar(monkeypatch, tmp_path, ["a.md", "b.md", "c.md"])
    r = notas_na_nuvem.baixar(tmp_path, maximo=1)
    assert len(chamadas) == 1
    assert r["so_na_nuvem"] == 3 and r["baixadas"] == 1 and r["restam"] == 2


def test_pasta_com_ponto_ignorada(monkeypatch, tmp_path):
    chamadas = _preparar(monkeypatch, tmp_path, ["a.md", ".obsidian/b.md"])
    r = notas_na_nuvem.baixar(tmp_path)
    assert chamadas == ["a.md"]
    assert r["so_na_nuvem"] == 1


def test_sem_st_flags_devolve_zeros(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("x")
    monkeypatch.setattr(notas_na_nuvem, "_tem_st_flags", lambda v: False)
    assert notas_na_nuvem.baixar(tmp_path) == {"so_na_nuvem": 0, "baixadas": 0, "falharam": 0, "restam": 0}


def test_nunca_levanta(monkeypatch, tmp_path):
    def explode(v):
        raise OSError("boom")
    monkeypatch.setattr(notas_na_nuvem, "_tem_st_flags", explode)
    assert notas_na_nuvem.baixar(tmp_path)["baixadas"] == 0


def test_tarefa_na_agenda_padrao():
    t = [x for x in vigia.TAREFAS_PADRAO if x["nome"] == "baixar-notas-da-nuvem"]
    assert t and t[0]["cron"] == "*/30 * * * *" and t[0]["acao"] == "baixar_nuvem"
