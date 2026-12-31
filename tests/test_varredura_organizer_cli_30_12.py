"""Organizer, grafo, CLI, registros e painel: defeitos reproduzidos em 30/12/2026."""
import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from delegation_core import (busca_hibrida, cli, config, dag_runner, engine, graphbridge, organizer,
                             registros, saude_vault, sonho_vault, tracker, wizard)

TXT = "Linha de conteudo bem comum sobre o projeto e as decisoes tomadas na semana.\n"
TOKEN = "ghp_" + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF3hJ5"


class Vault:
    def __init__(self, cfg):
        self.cfg, self.titulos, self.quebra = cfg, [], ""

    def search(self, texto, *a, **k):
        if self.quebra and self.quebra in texto:
            raise RuntimeError("embedding fora")
        return []

    def index_note(self, texto, meta, *a, **k):
        self.titulos.append(meta["title"])
        return True

    def stamp_indexed(self, rels):
        pass

    def delete_notes(self, rels):
        return len(rels)

    def _parse_frontmatter(self, texto):
        return saude_vault._parse_frontmatter(self, texto)

    def get_notes_needing_repair(self):
        return saude_vault.get_notes_needing_repair(self)


@pytest.fixture
def v(tmp_path):
    raiz = tmp_path / "vault"
    (raiz / "Reference").mkdir(parents=True)
    (raiz / "_inbox").mkdir()
    return Vault(config.Config(vault_path=str(raiz), vault_folders=["Reference"], engine_mode="agent", synthesis_enabled=False))


def _motor(cfg, resposta=lambda: "Reference"):
    async def invoke(*a, **k):
        return resposta()
    return NS(cfg=cfg, budget=lambda t, n: n, invoke=invoke)


def test_heal_mantem_a_edicao_feita_durante_a_sintese(v):
    v.cfg.engine_mode = "local"
    nota = v.cfg.vault / "Reference" / "n.md"
    nota.write_text("---\ntitle: N\nneeds_review: true\nquality_score: 0.2\n---\n\n" + TXT * 4, encoding="utf-8")
    edita = [True]

    def resposta():
        if edita:
            edita.pop()
            nota.write_text(nota.read_text(encoding="utf-8") + "\nEDICAO\n", encoding="utf-8")
        return "---\ntitle: N\n---\n\n## Resumo\n\n" + TXT
    assert asyncio.run(organizer.heal(_motor(v.cfg, resposta), v))["healed"] == 0
    assert "EDICAO" in nota.read_text(encoding="utf-8")
    assert asyncio.run(organizer.heal(_motor(v.cfg, resposta), v))["healed"] == 1, "a rodada seguinte trata a nota"


def test_secao_que_falha_leva_o_arquivo_para_failed(v):
    (v.cfg.vault / "_inbox" / "longo.md").write_text("# Um\n\n" + TXT * 30 + "\n# Dois\n\nXINGU " + TXT * 30, encoding="utf-8")
    v.quebra = "XINGU"
    r = asyncio.run(organizer.run(_motor(v.cfg), v))
    assert r["errors"] and [p.name for p in (v.cfg.vault / "_failed").iterdir()] == ["longo.md"]


def test_arquivo_preso_com_secao_que_falhou_nao_vira_nota_de_novo(v, monkeypatch):
    arquivo = v.cfg.vault / "_inbox" / "longo.md"
    arquivo.write_text("# Um\n\n" + TXT * 30 + "\n# Dois\n\nXINGU " + TXT * 30, encoding="utf-8")
    v.quebra, mover = "XINGU", organizer.mover_sem_sobrescrever

    def preso(*a):
        raise PermissionError("em uso")
    monkeypatch.setattr(organizer, "mover_sem_sobrescrever", preso)
    asyncio.run(organizer.run(_motor(v.cfg), v))
    antes = sorted((v.cfg.vault / "Reference").iterdir())
    asyncio.run(organizer.run(_motor(v.cfg), v))
    assert sorted((v.cfg.vault / "Reference").iterdir()) == antes and arquivo.exists()
    monkeypatch.setattr(organizer, "mover_sem_sobrescrever", mover)
    asyncio.run(organizer.run(_motor(v.cfg), v))
    assert (v.cfg.vault / "_failed" / "longo.md").exists() and not arquivo.exists()


def test_credencial_no_titulo_e_no_nome_do_arquivo_e_coberta(v):
    (v.cfg.vault / "_inbox" / "longo.md").write_text(f"# Token {TOKEN}\n\n" + TXT * 30 + "\n# Dois\n\n" + TXT * 30, encoding="utf-8")
    (v.cfg.vault / "_inbox" / f"{TOKEN}.md").write_text(TXT * 3, encoding="utf-8")
    r = asyncio.run(organizer.run(_motor(v.cfg), v))
    notas = list((v.cfg.vault / "Reference").iterdir())
    assert len(notas) == 3 and not r["errors"]
    trecho = TOKEN[:20]
    assert not any(trecho in p.name or trecho in p.read_text(encoding="utf-8") for p in notas)
    assert not any(trecho in t for t in v.titulos)
    assert trecho not in str(r) and len(r["secrets_redacted"]) >= 2, r["secrets_redacted"]


def test_rebuild_do_grafo_nao_apaga_nota_do_usuario(v, tmp_path):
    pasta = v.cfg.vault / "Reference" / "graphs" / "app"
    pasta.mkdir(parents=True)
    (pasta / "minha.md").write_text("texto meu sobre o graph_build", encoding="utf-8")
    (pasta / "velha.md").write_text("---\ntitle: V\nsource: graph_build\n---\n\nx", encoding="utf-8")
    graphbridge._clear_previous_filing(v, [], "Reference/graphs/app")
    assert [p.name for p in pasta.iterdir()] == ["minha.md"]


def test_nota_que_cita_graph_build_fica_na_busca_e_no_sonho(tmp_path):
    nota = tmp_path / "a.md"
    texto = "---\ntitle: Conserto do graph_build\n---\n\nO zumbidor quebrou no graph_build.\n"
    nota.write_text(texto, encoding="utf-8")
    assert not busca_hibrida._e_gerada(nota) and sonho_vault._elegivel("Reference/a.md", texto)
    gerada = "---\ntitle: G\nsource: graph_build\n---\n"
    nota.write_text(gerada, encoding="utf-8")
    assert busca_hibrida._e_gerada(nota) and not sonho_vault._elegivel("Reference/a.md", gerada)


def test_evidencia_depois_do_done_conta(tmp_path):
    t = tracker.ProcessTracker(tmp_path / "p.json")
    pid = t.create("x")["id"]
    t.update(pid, status="done")
    t.update(pid, evidence="PR 12 verde")
    assert t.get(pid)["verification"] == "verified" and not t.watchdog()["done_without_evidence"]


def test_nivel_do_log(tmp_path):
    (tmp_path / "server.log").write_text("a [INFO] ola\nsolta\nb [WARNING] w\nc [ERROR] falhou\nTraceback (most recent call last):\n"
                                         "ValueError: motivo\nd [INFO] fim\n", encoding="utf-8")
    assert registros.ler(tmp_path, "server", nivel="error")["linhas"] == [
        "c [ERROR] falhou", "Traceback (most recent call last):", "ValueError: motivo"]
    assert len(registros.ler(tmp_path, "server", nivel="warn")["linhas"]) == 4
    assert "WARNING" in registros.ler(tmp_path, "server", nivel="erro")["erro"]
    assert len(registros.ler(tmp_path, "server", nivel="all")["linhas"]) == 7


@pytest.mark.parametrize("indexado,lingua,esperado", [(True, "en", "BAAI/bge-m3"), (False, "en", "BAAI/bge-base-en-v1.5"),
                                                      (False, "pt", "BAAI/bge-m3")])
def test_enter_no_wizard_mantem_o_modelo_do_indice(v, monkeypatch, indexado, lingua, esperado):
    cfg = v.cfg
    cfg.bge_model, cfg.synthesis_lang = "BAAI/bge-m3", lingua
    if indexado:
        cfg.index_dir.mkdir(parents=True)
    monkeypatch.setattr(type(cfg), "save", lambda self: None)
    monkeypatch.setattr(wizard, "_step_bge", lambda *a: None)
    monkeypatch.setattr(wizard, "_menu_index", lambda titulo, n, padrao: padrao)
    wizard._step_embedding_model(cfg)
    assert cfg.bge_model == esperado


def test_embed_model_reindexa_o_modelo_ja_em_uso(v, monkeypatch):
    feitas = []
    monkeypatch.setattr(config.Config, "load", classmethod(lambda c: v.cfg))
    monkeypatch.setattr(cli, "_reindex_everything", lambda *a: feitas.append(1))
    cli.cmd_embed_model(NS(model=v.cfg.bge_model, reindex=True))
    cli.cmd_embed_model(NS(model=v.cfg.bge_model, reindex=False))
    assert feitas == [1]


def test_reindex_de_tudo_repassa_o_exclude(v, monkeypatch):
    from delegation_core import ingest, vault
    pedidos = []
    monkeypatch.setattr(vault.VaultManager, "reindex_vault", lambda self, **k: 1)
    monkeypatch.setattr(cli, "_source_row_count", lambda *a: 1)
    monkeypatch.setattr(ingest.IngestManager, "ingest", lambda self, fonte, **k: pedidos.append(k) or {"indexed": 0})
    config.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (config.CONFIG_DIR / "ingested_sources.json").write_text(
        json.dumps({"/x": {"recursive": True, "exclude": ["privado"], "files": {}}}), encoding="utf-8")
    cli._reindex_everything(NS(print=lambda *a, **k: None), v.cfg)
    assert [p["exclude"] for p in pedidos] == [["privado"]]


def test_process_get_e_list_nao_leem_marcacao(tmp_path, monkeypatch, capsys):
    t = tracker.ProcessTracker(tmp_path / "p.json")
    monkeypatch.setattr(cli, "_process_tracker", lambda: t)
    pid = t.create("Editar [/etc/hosts]")["id"]
    t.update(pid, note="ver [ok] na lista " + "palavra " * 40)
    cli.cmd_process_get(NS(process_id=pid))
    assert "[ok]" in json.loads(capsys.readouterr().out)["notes"][0]["text"]
    cli.cmd_process_list(NS(status="active", query=""))
    assert "[/etc/hosts]" in capsys.readouterr().out


def test_compress_diz_o_que_ficou_de_fora(v, tmp_path, monkeypatch, capsys):
    v.cfg.engine_mode = "local"

    async def invoke(*a, **k):
        return "veja [x] e fim"

    async def fechar(*a):
        pass
    monkeypatch.setattr(config.Config, "load", classmethod(lambda c: v.cfg))
    monkeypatch.setattr(config.Config, "is_configured", lambda self: True)
    monkeypatch.setattr(engine.DelegationEngine, "invoke", invoke)
    monkeypatch.setattr(engine.DelegationEngine, "aclose", fechar)
    arq = tmp_path / "t.txt"
    arq.write_text("x " * 5000, encoding="utf-8")
    cli.cmd_compress(NS(file=str(arq), source="s"))
    saida = capsys.readouterr()
    assert saida.out.strip() == "veja [x] e fim" and "of 10000 characters" in saida.err


def test_note_update_local_nao_repete_related(v):
    nota = v.cfg.vault / "Reference" / "a.md"
    nota.write_text("---\ntitle: a\n---\n\nx\n\n## Related\n- [[b]]\n", encoding="utf-8")
    (v.cfg.vault / "Reference" / "b.md").write_text("b", encoding="utf-8")
    v.search = lambda *a, **k: [{"path": "Reference/b.md", "title": "b", "similarity": 0.99, "folder": "Reference"}]
    for _ in range(2):
        cli._inject_related_links(v, nota, "Reference/a.md", "Reference", "a")
    assert nota.read_text(encoding="utf-8").count("## Related") == 1


def test_dag_sem_nome_roda():
    assert dag_runner.DAGRunner.parse_yaml("name:\nsteps:\n - id: a\n   command: echo oi\n").name == "unnamed_workflow"
