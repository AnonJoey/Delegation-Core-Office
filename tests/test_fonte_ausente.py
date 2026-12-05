"""A busca poe depois o acerto cuja fonte sumiu do disco, e o marca, sem apagar nada."""

from __future__ import annotations

from delegation_core.fonte_ausente import presentes_primeiro


def _h(path):
    return {"title": path, "path": path, "similarity": 0.9}


def test_fonte_sumida_vai_para_o_fim_marcada_e_a_ordem_dos_vivos_fica(tmp_path):
    (tmp_path / "Decisions").mkdir()
    (tmp_path / "Decisions" / "viva.md").write_text("x")
    externo_vivo = tmp_path / "fora" / "doc.pdf"
    externo_vivo.parent.mkdir()
    externo_vivo.write_text("x")
    hits = [_h(str(tmp_path / "_dump" / "sumiu.md")), _h("Decisions/viva.md"),
            _h("Decisions/apagada.md"), _h(str(externo_vivo))]
    r = presentes_primeiro(tmp_path, hits)
    assert [h["path"] for h in r] == ["Decisions/viva.md", str(externo_vivo),
                                      str(tmp_path / "_dump" / "sumiu.md"), "Decisions/apagada.md"]
    assert [h.get("source_missing", False) for h in r] == [False, False, True, True]


def test_acerto_sem_arquivo_nao_e_marcado(tmp_path):
    r = presentes_primeiro(tmp_path, [{"path": ""}, {"path": "https://exemplo.org/a"}, {"title": "x"}])
    assert not any(h.get("source_missing") for h in r)
