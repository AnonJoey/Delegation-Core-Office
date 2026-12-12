"""process_get com last_notes: retomar um processo sem ler todas as notas.

Medido em 12/12/2026 no processes.json do servidor: proc_06d0e2, com 22 notas,
voltava com 20.118 caracteres; com as 5 ultimas notas, 5.177.
"""

import json

from delegation_core import server
from delegation_core.tracker import ProcessTracker


def test_last_notes_corta_notas_e_evidencias_e_conta_o_total(tmp_path, monkeypatch):
    tr = ProcessTracker(tmp_path / "p.json")
    p = tr.create("retomar")
    for i in range(7):
        tr.update(p["id"], note=f"nota {i} com acento: ação")
    tr.update(p["id"], evidence="prova")
    monkeypatch.setattr(server, "_tracker", tr)

    tudo = json.loads(server.process_get(p["id"]))
    assert len(tudo["notes"]) == 7 and "notes_total" not in tudo

    curto = server.process_get(p["id"], last_notes=3)
    r = json.loads(curto)
    assert [n["text"][:6] for n in r["notes"]] == ["nota 4", "nota 5", "nota 6"]
    assert r["notes_total"] == 7
    assert r["evidence"][0]["text"] == "prova" and "evidence_total" not in r
    assert "ação" in curto  # sem ção
    # o registro guardado nao perdeu nada
    assert len(json.loads(server.process_get(p["id"]))["notes"]) == 7
