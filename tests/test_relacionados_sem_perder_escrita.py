"""O `## Related` acrescentado depois da busca nao apaga o que entrou na nota durante ela.

`post_write_links` (depois de write_note e vault_update_note) e `relink_folder` liam a nota, faziam a
busca semantica (BGE e Chroma: de decimos a segundos) e gravavam a copia lida mais os links. Medido em
13/12/2026: um append feito durante a busca sumia, e a nota ficava so com o `## Related`. O FastMCP 3
roda ferramenta sincrona numa thread do pool, entao dois vault_update_note na mesma nota correm juntos;
o Obsidian e o sync tambem escrevem no vault. Aqui a busca falsa escreve na nota, sem thread nem relogio.
"""
from __future__ import annotations

import pathlib

import pytest

from delegation_core.config import Config
from tests.test_carimbo_na_escrita import VaultFalso

APPEND = "APPEND QUE ENTROU DURANTE A BUSCA"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    import delegation_core.config as config_mod
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path / "cfgdir")
    c = Config(vault_path=str(tmp_path / "vault"), vault_folders=["Reference", "Sessions"])
    (c.vault / "Reference").mkdir(parents=True)
    (c.vault / "Sessions").mkdir(parents=True)
    return c


def _escreve_durante_a_busca(cfg, alvo_rel, marca, hits):
    """Busca falsa que escreve na nota alvo uma vez, durante a busca DELA (texto com `marca`): a busca
    roda para cada nota da pasta, e escrever nas outras poria o append antes da leitura do alvo."""
    escrito = []

    def search(text, limit=5, scope=None):
        if marca in text and not escrito:
            escrito.append(1)
            f = cfg.vault / alvo_rel
            f.write_text(f.read_text(encoding="utf-8") + f"\n\n{APPEND}\n", encoding="utf-8")
        return hits
    search.escrito = escrito
    return search


def test_post_write_links_nao_apaga_o_que_entrou_durante_a_busca(cfg, monkeypatch):
    from delegation_core.notewriter import create_note, post_write_links

    v = VaultFalso(cfg)
    vizinha = create_note(v, "Reference", "Vizinha", "corpo da vizinha")
    alvo = create_note(v, "Reference", "Alvo", "corpo do alvo")
    hits = [{"path": vizinha["path"], "title": "Vizinha", "similarity": 0.95}]
    busca = _escreve_durante_a_busca(cfg, alvo["path"], "corpo do alvo", hits)
    monkeypatch.setattr(v, "search", busca)
    f = cfg.vault / alvo["path"]
    post_write_links(v, f, alvo["path"], "Reference", f.stem)
    assert busca.escrito, "a busca do alvo nao rodou"
    final = f.read_text(encoding="utf-8")
    assert APPEND in final
    assert "## Related" in final


def test_relink_folder_nao_apaga_o_que_entrou_durante_a_busca(cfg, monkeypatch):
    from delegation_core.linker import relink_folder
    from delegation_core.notewriter import create_note

    v = VaultFalso(cfg)
    a = create_note(v, "Reference", "Nota A", "conteudo sobre grafos e sql")
    b = create_note(v, "Reference", "Nota B", "conteudo relacionado sobre sql")
    monkeypatch.setattr(v, "resolvable_link_targets", lambda: {
        pathlib.Path(a["path"]).stem: cfg.vault / a["path"],
        pathlib.Path(b["path"]).stem: cfg.vault / b["path"],
    }, raising=False)
    busca = _escreve_durante_a_busca(cfg, a["path"], "grafos",
                                     [{"path": b["path"], "title": "Nota B", "similarity": 0.92}])
    monkeypatch.setattr(v, "search", busca)
    res = relink_folder(v, "Reference", min_similarity=0.80)
    assert busca.escrito, "a busca da nota A nao rodou"
    assert res["updated"] >= 1, res
    final = (cfg.vault / a["path"]).read_text(encoding="utf-8")
    assert APPEND in final
    assert pathlib.Path(b["path"]).stem in final


def test_relink_folder_nao_repete_o_link_que_a_nota_ganhou_durante_a_busca(cfg, monkeypatch):
    from delegation_core.linker import format_link, relink_folder
    from delegation_core.notewriter import create_note

    v = VaultFalso(cfg)
    a = create_note(v, "Reference", "Nota A", "conteudo sobre grafos e sql")
    b = create_note(v, "Reference", "Nota B", "conteudo relacionado sobre sql")
    monkeypatch.setattr(v, "resolvable_link_targets", lambda: {
        pathlib.Path(a["path"]).stem: cfg.vault / a["path"],
        pathlib.Path(b["path"]).stem: cfg.vault / b["path"],
    }, raising=False)

    escrito = []

    def search(text, limit=5, scope=None):
        fa = cfg.vault / a["path"]
        if "grafos" in text and not escrito:  # so na busca da nota A, uma vez
            escrito.append(1)
            fa.write_text(fa.read_text(encoding="utf-8") + f"\n\n## Related\n- {format_link(b['path'], 'Nota B')}\n",
                          encoding="utf-8")
        return [{"path": b["path"], "title": "Nota B", "similarity": 0.92}]

    monkeypatch.setattr(v, "search", search)
    relink_folder(v, "Reference", min_similarity=0.80)
    assert escrito, "a busca da nota A nao rodou"
    final = (cfg.vault / a["path"]).read_text(encoding="utf-8")
    assert final.count(pathlib.Path(b["path"]).stem) == 1, final


def test_post_write_links_nao_repete_secao_nem_link(cfg, monkeypatch):
    """Revisao do PR 311: cada chamada acrescentava um `## Related` novo com os mesmos links, em sequencia
    (dois vault_update_note) e, com a releitura, tambem com dois juntos. Agora o link que a nota ja tem nao
    volta, e o novo entra na secao que ela ja tiver."""
    from delegation_core.notewriter import create_note, post_write_links

    v = VaultFalso(cfg)
    vizinha = create_note(v, "Reference", "Vizinha", "corpo da vizinha")
    outra = create_note(v, "Reference", "Outra", "corpo da outra")
    alvo = create_note(v, "Reference", "Alvo", "corpo do alvo")
    f = cfg.vault / alvo["path"]
    hits = [{"path": vizinha["path"], "title": "Vizinha", "similarity": 0.95}]
    monkeypatch.setattr(v, "search", lambda text, limit=5, scope=None: list(hits))
    post_write_links(v, f, alvo["path"], "Reference", f.stem)
    f.write_text(f.read_text(encoding="utf-8") + "\n\nmais texto\n", encoding="utf-8")  # um update depois
    post_write_links(v, f, alvo["path"], "Reference", f.stem)
    hits.append({"path": outra["path"], "title": "Outra", "similarity": 0.95})
    post_write_links(v, f, alvo["path"], "Reference", f.stem)
    final = f.read_text(encoding="utf-8")
    assert final.count("## Related") == 1, final
    assert final.count(pathlib.Path(vizinha["path"]).stem) == 1, final
    assert final.count(pathlib.Path(outra["path"]).stem) == 1, final
