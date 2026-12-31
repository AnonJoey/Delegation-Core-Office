"""O arquivo do usuario e a nota escrita a mao atravessam a ingestao e a manutencao sem perder texto.

Cada teste reproduz uma perda medida em 30/12/2026 com o `VaultManager` de verdade sobre SQLite.
"""

from __future__ import annotations

import asyncio
import json
import os
import types

import pytest

from delegation_core import cli, ingest, linker, markitdown, organizer, repair
from delegation_core import vault as vault_mod
from delegation_core.config import Config
from delegation_core.engine import DelegationEngine
from delegation_core.vault import VaultManager
from tests.test_indice_sqlite_vault import _Embedder

T = ("O faturamento de novembro fechou em 120 mil reais com margem de 32 por cento segundo a planilha enviada "
     "pelo contador na sexta feira.\n")
U = "Outra coisa, sem relacao com a primeira, tratando de estoque, de frete maritimo e do prazo do container.\n"


@pytest.fixture
def v(tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    for d in ("Reference", "Sessions", "_inbox"):
        (raiz / d).mkdir(parents=True)
    monkeypatch.setattr(vault_mod, "make_bge_embedding_function", lambda *a, **k: _Embedder())
    from delegation_core import config
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "conf")
    monkeypatch.setattr(ingest, "_REGISTRY_FILE", tmp_path / "registro.json")
    return VaultManager(Config(
        vault_path=str(raiz), vault_folders=["Reference", "Sessions"], index_backend="sqlite",
        embed_device="cpu", engine_mode="agent", search_threshold=0.0))


def _manter(v):
    return asyncio.run(organizer.run(DelegationEngine(v.cfg), v))


def _inbox(v, nome, texto):
    f = v.cfg.vault / "_inbox" / nome
    f.write_bytes(texto if isinstance(texto, bytes) else texto.encode("utf-8"))
    return f


def _notas(v, pasta="Reference"):
    return {p.name: p.read_text(encoding="utf-8") for p in (v.cfg.vault / pasta).glob("*.md")}


def _docs(v):
    return v.collection.get(include=["documents"])["documents"]


# ── arquivos do usuario ───────────────────────────────────────────────────────

@pytest.mark.parametrize("no_merge", [False, True])
def test_manutencao_nao_escreve_no_arquivo_ingerido(v, tmp_path, no_merge):
    f = tmp_path / "docs" / "contrato.md"
    f.parent.mkdir()
    f.write_text(T * 3, encoding="utf-8")
    ingest.IngestManager(v).ingest(str(f.parent))
    antes = f.read_bytes()
    _inbox(v, "copia.txt", T * 3)
    if no_merge:
        (v.cfg.vault / "Reference" / "n.md").write_text(T * 3, encoding="utf-8")
        v.reindex_vault()
        _inbox(v, "copia.meta.yaml", "no_merge: true\n")
    r = _manter(v)
    assert f.read_bytes() == antes
    assert not r["merged"] and len(r["classified"]) == 1


def test_original_de_mesmo_nome_fica_ao_lado_com_o_sidecar_dele(v):
    for texto, tipo in ((T, "um"), (U, "dois")):
        _inbox(v, "r.txt", texto)
        _inbox(v, "r.meta.yaml", f"type: {tipo}\n")
        _manter(v)
    p = v.cfg.vault / "_processed"
    assert (p / "r.txt").read_text() == T and (p / "r-2.txt").read_text() == U
    assert "um" in (p / "r.meta.yaml").read_text() and "dois" in (p / "r-2.meta.yaml").read_text()


def test_arquivo_que_nao_sai_do_inbox_vira_uma_nota_so(v, monkeypatch):
    from delegation_core import notes
    f = _inbox(v, "doc.txt", T * 2)
    _inbox(v, "doc.meta.yaml", "type: ata\n")
    mover = notes.shutil.move

    def em_uso(a, b):
        if str(a).endswith("doc.txt"):
            raise PermissionError("em uso")
        return mover(a, b)

    monkeypatch.setattr(notes.shutil, "move", em_uso)
    assert any("could not leave _inbox" in e for e in _manter(v)["errors"])
    _manter(v)
    assert len(_notas(v)) == 1 and f.exists()
    monkeypatch.setattr(notes.shutil, "move", mover)
    _manter(v)
    p = v.cfg.vault / "_processed"
    assert len(_notas(v)) == 1 and not f.exists() and (p / "doc.txt").exists() and (p / "doc.meta.yaml").exists()
    _inbox(v, "doc.txt", U * 2)
    _manter(v)
    assert len(_notas(v)) == 2


def test_arquivo_que_falha_nao_troca_o_anterior_em_failed(v):
    for texto in ("\n\n", "\n\n\n"):
        _inbox(v, "vazio.txt", texto)
        _manter(v)
    assert sorted(p.name for p in (v.cfg.vault / "_failed").iterdir()) == ["vazio-2.txt", "vazio.txt"]


def test_registro_cronologico_nao_recebe_fusao(v):
    s = v.cfg.vault / "Sessions" / "2026-01-01-s.md"
    s.write_text(T * 3, encoding="utf-8")
    v.reindex_vault()
    _inbox(v, "doc.txt", T * 3)
    assert not _manter(v)["merged"]
    assert "Merged from" not in s.read_text(encoding="utf-8")


def test_sem_modelo_a_nota_e_o_texto_inteiro(v):
    longo = "Oi, notas do servidor.\n\nThis is o primeiro passo.\n\nCOFRE com a Ana\n" + "linha comum\n" * 1500 + "FIM\n"
    _inbox(v, "p.txt", longo.replace("\n\n", "\n"))
    _inbox(v, "q.md", "Oi, notas do servidor.\n\nThis is o primeiro passo.\n\nCOFRE com a Ana\n")
    _manter(v)
    junto = "".join(_notas(v).values())
    assert junto.count("COFRE com a Ana") == 2 and "FIM\n" in junto


@pytest.mark.parametrize("codec", ["cp1252", "utf-16", "utf-8-sig"])
def test_codificacao_do_arquivo_que_chega(v, codec):
    _inbox(v, "ata.txt", ("Reunião de conciliação bancária. " * 4).encode(codec))
    _manter(v)
    nota = next(iter(_notas(v).values()))
    assert "Reunião de conciliação bancária." in nota and "\ufffd" not in nota and "\x00" not in nota


def test_utf8_com_um_byte_estragado_segue_utf8(tmp_path):
    from delegation_core.notes import ler_texto_de_fora
    f = tmp_path / "a.txt"
    f.write_bytes("ação, reunião e café ".encode() + b"\xe3" + " fim".encode())
    assert ler_texto_de_fora(f).startswith("ação, reunião e café ")


def test_markdown_dividido_leva_o_frontmatter_para_as_secoes(v):
    _inbox(v, "doc.md", "---\ntitle: Doc\nclient: acme\ntags: [x]\n---\n# Um\n" + T * 15 + "\n# Dois\n" + U * 15)
    _manter(v)
    notas = _notas(v)
    assert len(notas) == 2
    assert all("client: acme" in n and "tags: [x]" in n and "title: Doc" not in n for n in notas.values())


def test_folder_hint_nao_sai_do_vault(v, tmp_path):
    _inbox(v, "doc.txt", T * 2)
    _inbox(v, "doc.meta.yaml", "folder_hint: Reference/../../fora\n")
    _manter(v)
    assert not (tmp_path / "fora").exists() and len(_notas(v)) == 1


# ── heal e reparo ─────────────────────────────────────────────────────────────

class _Modelo:
    def __init__(self, cfg, saida):
        self.cfg, self.saida = cfg, saida

    def budget(self, *a):
        return 2500

    async def invoke(self, prompt, **k):
        return self.saida


_BOA = ('---\ntitle: "Outro"\ndate: 2026-11-30\ntags: [x]\n---\n\n## Summary\nFaturamento de novembro em 120 mil '
        "reais, margem de 32 por cento.\n")


def test_heal_guarda_o_frontmatter_e_o_que_vem_depois_de_related(v):
    v.cfg.engine_mode = "local"
    n = v.cfg.vault / "Reference" / "n.md"
    n.write_text("---\ntitle: N\nclient: acme\ntags:\n  - a\n  - b\naliases: [Painel]\nneeds_review: true\n"
                 "quality_score: 0.2\n---\n" + T * 2 + "\n## Related\n- [[x]]\n\n---\n*Updated 2026-12-01*\n\n"
                 "DECISAO NOVA: trocar o fornecedor.\n", encoding="utf-8")
    assert asyncio.run(organizer.heal(_Modelo(v.cfg, _BOA), v))["healed"] == 1
    t = n.read_text(encoding="utf-8")
    assert "## Summary" in t and "needs_review: false" in t and t.count("quality_score:") == 1
    for guardado in ("title: N\n", "client: acme", "tags:\n  - a\n  - b\n", "aliases: [Painel]", "- [[x]]", "DECISAO NOVA"):
        assert guardado in t, guardado


def test_heal_sem_modelo_nao_toca_na_nota(v):
    n = v.cfg.vault / "Reference" / "n.md"
    n.write_text("---\ntitle: N\nneeds_review: true\n---\n" + T * 2, encoding="utf-8")
    antes = n.read_bytes()
    r = asyncio.run(organizer.heal(DelegationEngine(v.cfg), v))
    assert r["skipped"] == "agent_mode" and n.read_bytes() == antes


def test_heal_chega_na_nota_atras_das_que_nao_melhoram(v):
    v.cfg.engine_mode, v.cfg.heal_per_run = "local", 1
    R = v.cfg.vault / "Reference"
    (R / "curta.md").write_text("---\nquality_score: 0.0\n---\nok\n", encoding="utf-8")
    (R / "enorme.md").write_text("---\nquality_score: 0.0\n---\n" + T * 300, encoding="utf-8")
    (R / "a.md").write_text("---\nquality_score: 0.1\n---\n" + T * 2, encoding="utf-8")
    (R / "b.md").write_text("---\nquality_score: 0.3\n---\n" + T * 2, encoding="utf-8")
    for _ in range(2):
        r = asyncio.run(organizer.heal(_Modelo(v.cfg, "curto"), v))
        assert r["failed"] == 1 and r["not_healable"] == 2
    from delegation_core.organizer import _arquivo_das_tentativas
    assert set(json.loads(_arquivo_das_tentativas().read_text())) == {"Reference/a.md", "Reference/b.md"}


def test_reparo_nao_alcanca_nota_que_so_contem_o_nome(v):
    p = v.cfg.vault / "_processed"
    p.mkdir()
    (p / "plano.html").write_text("<div id=root></div>")
    alheia = v.cfg.vault / "Reference" / "2026-10-01-Plano de migracao do servidor.md"
    alheia.write_text("# Plano\n\nescrito a mao\n", encoding="utf-8")
    dela = v.cfg.vault / "Reference" / "2026-10-01-plano.md"
    dela.write_text("# inventada\n", encoding="utf-8")
    r = repair.aplicar(v.cfg)
    assert [x["note"] for x in r["applied"]] == ["Reference/2026-10-01-plano.md"]
    assert "escrito a mao" in alheia.read_text(encoding="utf-8")


def test_reparo_nao_escolhe_entre_duas_origens_de_mesmo_nome(v):
    p = v.cfg.vault / "_processed"
    p.mkdir()
    (p / "plano.html").write_text("<div id=root></div>")
    (p / "plano-2.txt").write_text(T * 3)
    n = v.cfg.vault / "Reference" / "2026-10-01-plano.md"
    n.write_text(T, encoding="utf-8")
    r = repair.aplicar(v.cfg)
    assert r["ambiguous_sources"] == ["plano.html"] and n.read_text(encoding="utf-8") == T


# ── indice ────────────────────────────────────────────────────────────────────

@pytest.fixture
def fonte(tmp_path):
    d = tmp_path / "src"
    d.mkdir()
    return d


def _gravar(f, texto, mtime):
    f.write_text(texto, encoding="utf-8")
    os.utime(f, (mtime, mtime))


_X = "".join(f"linha {k} do contrato de aluguel com clausula numero {k * 7} e fiador\n" for k in range(12))


def test_texto_comum_fica_no_indice_quando_o_primeiro_arquivo_muda(v, fonte):
    a, b = fonte / "a.md", fonte / "b.md"
    m = ingest.IngestManager(v)
    _gravar(a, _X, 1000)
    _gravar(b, _X + "\nparte propria de b, sobre obras no telhado\n", 2000)
    m.ingest(str(fonte))
    _gravar(a, _X + "\nadendo de a, sobre o reajuste anual\n", 3000)
    m.ingest(str(fonte))
    assert any("clausula numero 77" in d for d in _docs(v))
    _gravar(a, "agora outra coisa, sem o contrato: " + U, 4000)
    m.ingest(str(fonte))
    assert any("clausula numero 77" in d for d in _docs(v)), "b ainda tem o contrato no disco"
    assert m.ingest(str(fonte))["indexed"] == 0


def test_copia_entra_no_indice_quando_o_original_e_esquecido(v, fonte):
    a, b = fonte / "a.md", fonte / "b.md"
    m = ingest.IngestManager(v)
    _gravar(a, _X, 1000)
    _gravar(b, _X, 2000)
    assert m.ingest(str(fonte))["skipped_duplicate"] == 1
    a.unlink()
    m.forget(str(a))
    m.ingest(str(fonte))
    assert any("clausula numero 77" in d for d in _docs(v))


def test_arquivo_recusado_pelo_indice_nao_rele_os_outros_sem_fim(v, fonte, monkeypatch):
    a, b, d = fonte / "a.md", fonte / "b.md", fonte / "d.md"
    m = ingest.IngestManager(v)
    _gravar(a, U * 3, 1000)
    _gravar(b, _X, 2000)
    _gravar(d, _X, 3000)
    m.ingest(str(fonte))
    gravar = v.index_note
    monkeypatch.setattr(v, "index_note", lambda c, meta, doc_id=None: False if meta["path"] == str(a)
                        else gravar(c, meta, doc_id=doc_id))
    chamadas = []
    ingerir = m.ingest
    monkeypatch.setattr(m, "ingest", lambda *x, **k: (chamadas.append(1), ingerir(*x, **k))[1])
    _gravar(a, "outro texto, sem nada do anterior. " * 5, 4000)
    r = m.ingest(str(fonte))
    assert len(chamadas) == 1 and len(r["errors"]) == 1 and "a.md" in r["errors"][0]


def test_segredo_coberto_nao_conta_como_linha_perdida(v, fonte):
    a, b = fonte / "a.md", fonte / "b.md"
    m = ingest.IngestManager(v)
    segredo = "token do robo: ghp_" + "a1B2" * 9 + "\n"
    _gravar(a, _X + segredo, 1000)
    _gravar(b, _X + "\nparte propria de b\n", 2000)
    m.ingest(str(fonte))
    _gravar(a, _X + segredo + "\nadendo\n", 3000)
    assert m.ingest(str(fonte))["indexed"] == 1


def test_arquivo_que_so_cresce_nao_reindexa_os_outros(v, fonte):
    a, b = fonte / "a.md", fonte / "b.md"
    m = ingest.IngestManager(v)
    _gravar(a, _X, 1000)
    _gravar(b, _X + "\nparte propria de b\n", 2000)
    m.ingest(str(fonte))
    _gravar(a, _X + "\nadendo\n", 3000)
    assert m.ingest(str(fonte))["indexed"] == 1


def test_fontes_aninhadas_nao_se_reindexam_para_sempre(v, fonte):
    (fonte / "sub").mkdir()
    (fonte / "sub" / "a.md").write_text(T, encoding="utf-8")
    v.cfg.ingest_sources = [{"name": "tudo", "path": str(fonte)}, {"name": "sub", "path": str(fonte / "sub")}]
    m = ingest.IngestManager(v)
    m.ingest_configured()
    m.ingest_configured()
    assert m.ingest_configured()["indexed"] == 0


def test_erro_de_arquivo_chega_ao_total_da_ingestao_configurada(v, fonte):
    (fonte / "ruim.pdf").write_bytes(b"nao e pdf")
    v.cfg.ingest_sources = [{"name": "s", "path": str(fonte)}]
    assert any("ruim.pdf" in e for e in ingest.IngestManager(v).ingest_configured()["errors"])


@pytest.mark.skipif(os.name == "nt", reason="atalho pede privilegio no Windows")
def test_atalho_sem_alvo_nao_derruba_o_reindex_nem_a_listagem(v):
    R = v.cfg.vault / "Reference"
    (R / "a.md").write_text(T, encoding="utf-8")
    os.symlink("alguem@maquina.1:2", R / ".#a.md")
    assert v.reindex_vault() == 1
    assert "error" not in linker.relink_folder(v, "Reference", days=7)
    assert any(n["path"] == "Reference/a.md" for n in v.list_notes("Reference"))
    assert v.list_notes_in("Reference")["total"] >= 1


def test_relink_da_raiz_nao_altera_os_originais(v):
    p = v.cfg.vault / "_processed"
    p.mkdir()
    (p / "orig.md").write_text(T + "x", encoding="utf-8")
    (v.cfg.vault / "Reference" / "a.md").write_text(T, encoding="utf-8")
    (v.cfg.vault / "Reference" / "b.md").write_text(T + "y", encoding="utf-8")
    v.reindex_vault()
    linker.relink_folder(v, "")
    assert (p / "orig.md").read_text(encoding="utf-8") == T + "x"


def test_cli_relink_conta_e_recusa_pasta_que_nao_existe(v, monkeypatch, capsys):
    for n in "ab":
        (v.cfg.vault / "Reference" / f"{n}.md").write_text(T + n, encoding="utf-8")
    v.reindex_vault()
    monkeypatch.setattr(Config, "load", classmethod(lambda c: v.cfg))
    monkeypatch.setattr(cli, "_delegate", lambda *a, **k: None)
    args = dict(days=None, min_similarity=None, max_links=8)
    cli.cmd_relink(types.SimpleNamespace(folder="Reference", **args))
    assert " 0 notes updated" not in capsys.readouterr().out
    assert cli.cmd_relink(types.SimpleNamespace(folder="NaoExiste", **args)) == 1
    assert "✓" not in capsys.readouterr().out


def test_planilha_com_barra_e_quebra_de_linha_continua_tabela(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.active.append(["Item", "Obs"])
    wb.active.append(["a|b", "um\ndois"])
    wb.save(tmp_path / "p.xlsx")
    assert "| a\\|b | um dois |" in markitdown.convert_document(str(tmp_path / "p.xlsx"))


# ── regressoes achadas na revisao do lote ────────────────────────────────────

def test_texto_entre_reguas_nao_e_frontmatter():
    from delegation_core.notes import herdar_frontmatter, partir_frontmatter
    t = "---\n\nCOFRE paragrafo\n\n---\n\n# A\n"
    assert partir_frontmatter(t) == ("", t)
    assert "COFRE" in herdar_frontmatter(t, "client: acme")
    assert partir_frontmatter("---\n# nota\ntitle: x\n---\ncorpo") == ("# nota\ntitle: x", "corpo")


def test_herdar_mantem_comentario_e_nao_duplica_chave_com_aspas():
    from delegation_core.notes import herdar_frontmatter
    r = herdar_frontmatter("---\ntitle: M\n---\ncorpo\n", '# topo\n"title": N\nquality_score: 1\n# depois\nx: 1',
                           vence=True, fora={"quality_score"})
    assert '"title": N' in r and "title: M" not in r
    assert "# topo" in r and "# depois" in r and "quality_score" not in r


@pytest.mark.parametrize("dados,esperado", [
    ("Reuni\ufffdo de concilia\ufffdo".encode(), "Reuni\ufffdo de concilia\ufffdo"),
    ("\u201cok\u201d ".encode() + b"\xff\xfe\xfd\xfc", "\u201cok\u201d "),
    ("Reuni\u00e3o de concilia\u00e7\u00e3o".encode("cp1252"), "Reuni\u00e3o de concilia\u00e7\u00e3o"),
], ids=["troca_ja_escrita", "bytes_seguidos", "cp1252"])
def test_codificacao_do_arquivo_de_fora(tmp_path, dados, esperado):
    from delegation_core.notes import ler_texto_de_fora
    f = tmp_path / "a.txt"
    f.write_bytes(dados)
    assert ler_texto_de_fora(f).startswith(esperado)


def test_reparo_nao_troca_nota_sem_a_data_do_organizer(tmp_path):
    from delegation_core.repair import _notas_da_origem
    (tmp_path / "Reference").mkdir()
    (tmp_path / "Reference/Plano.md").write_text("a mao")
    dele = tmp_path / "Reference/2026-12-01-plano.md"
    dele.write_text("do organizer")
    assert _notas_da_origem(tmp_path, tmp_path / "plano.html") == [dele]


def test_recusa_parcial_nao_deixa_o_texto_comum_fora_do_indice(v, fonte, monkeypatch):
    v.cfg.ingest_chunk_size, v.cfg.ingest_chunk_overlap = 400, 0
    a, b = fonte / "a.md", fonte / "b.md"
    m = ingest.IngestManager(v)
    _gravar(a, _X, 1000)
    _gravar(b, _X + "\nparte propria de b, sobre obras no telhado\n", 2000)
    m.ingest(str(fonte))
    gravar = v.index_note
    monkeypatch.setattr(v, "index_note", lambda c, meta, doc_id=None: False if meta["path"] == str(a)
                        and meta["chunk"] == "2" else gravar(c, meta, doc_id=doc_id))
    _gravar(a, "".join(f"outra coisa {i} bem diferente, sem repetir nada do que havia\n" for i in range(20)), 3000)
    m.ingest(str(fonte))
    texto = "".join(_docs(v))
    assert all(f"clausula numero {k * 7} " in texto for k in range(12)), "b ainda tem o contrato no disco"


def test_comentario_dentro_de_lista_mantem_o_yaml_valido():
    import yaml
    from delegation_core.notes import herdar_frontmatter
    r = herdar_frontmatter("---\ntags: [z]\n---\ncorpo\n", "tags:\n# minhas\n- a\n- b\nx: 1")
    assert yaml.safe_load(r.split("---")[1]) == {"tags": ["z"], "x": 1}


def test_mover_sem_poder_apagar_a_origem_nao_acumula_copias(tmp_path, monkeypatch):
    from delegation_core import notes
    (tmp_path / "p").mkdir()
    f = tmp_path / "doc.txt"
    f.write_text("x")

    def copia_e_falha(a, b):
        notes.Path(b).write_text("x")
        raise PermissionError("em uso")

    monkeypatch.setattr(notes.shutil, "move", copia_e_falha)
    with pytest.raises(PermissionError):
        notes.mover_sem_sobrescrever(f, tmp_path / "p")
    assert f.exists() and not list((tmp_path / "p").iterdir())
