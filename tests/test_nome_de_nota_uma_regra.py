"""O nome de uma nota segue uma regra so, para ler e para escrever.

Caminho relativo ao vault (com ou sem `.md`), nome exato do arquivo, ou uma
parte dele que so uma nota tem. Parte que varias notas tem e `invalid_input`
com os candidatos. Ate 09/12/2026, sem `expected_hash`, o `vault_update_note`
acrescentava o texto na primeira nota cujo nome CONTINHA o pedido: com
`deploy.md` e `deploy-antigo.md` na mesma pasta, pedir "deploy" escrevia na
antiga (o hifen vem antes do ponto na ordem). O `read_note` devolvia essa mesma
primeira, e um caminho relativo nao era achado.

O `update_note` aqui e o do `VaultManager` de verdade, sobre um vault falso que
so troca o indice; a busca por parte segue a regra real (substring, sem caixa).
"""
from __future__ import annotations

import asyncio
import json
import types
from types import SimpleNamespace

import pytest

import delegation_core.cli as cli
import delegation_core.config as config_mod
import delegation_core.server as server
from delegation_core import historico_vault, memoria
from delegation_core.config import Config
from delegation_core.vault import VaultManager


class VaultFalso:
    update_note = VaultManager.update_note
    find_similar = VaultManager.find_similar
    _parse_frontmatter = VaultManager._parse_frontmatter
    collection = object()

    def __init__(self, cfg):
        self.cfg = cfg
        self.indexadas: list[str] = []

    def _ensure_ready(self):
        pass

    def search(self, consulta, limit=5, **k):
        return [{"path": "Decisions/unica.md", "title": "unica", "similarity": 0.95}][:limit]

    def index_note(self, texto, meta, doc_id: str = ""):
        self.indexadas.append(meta["path"])
        return True

    def stamp_indexed(self, rels):
        return len(rels)

    def find_notes_by_stem(self, nome):
        saida = []
        for pasta in self.cfg.vault_folders:
            for f in sorted((self.cfg.vault / pasta).rglob("*.md")):
                if nome.lower() in f.name[:-3].lower():
                    saida.append(f)
        return saida


def _vault_em(raiz):
    (raiz / "Fixes").mkdir(parents=True)
    (raiz / "Decisions").mkdir()
    (raiz / "Fixes" / "deploy.md").write_text("# deploy\n", encoding="utf-8")
    (raiz / "Fixes" / "deploy-antigo.md").write_text("# antigo\n", encoding="utf-8")
    (raiz / "Decisions" / "unica.md").write_text("# unica\n", encoding="utf-8")


@pytest.fixture
def vault(tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    _vault_em(raiz)
    v = VaultFalso(SimpleNamespace(vault=raiz, vault_folders=["Fixes", "Decisions"], historico_enabled=True,
                                   redigir_segredos=True))
    links = []
    monkeypatch.setattr(server, "_vault", v)
    # O arquivo e o caminho: a nota que ganha os links e o `f`, o `rel` so a nomeia.
    monkeypatch.setattr(server, "_post_write_links",
                        lambda f, rel, *a, **k: links.append(f"{f.relative_to(raiz).as_posix()}|{rel}"))
    v.links = links
    historico_vault._INSTANCIAS.clear()
    yield v
    for h in historico_vault._INSTANCIAS.values():
        h.fechar()
    historico_vault._INSTANCIAS.clear()


def _texto(v, rel):
    return (v.cfg.vault / rel).read_text(encoding="utf-8")


def test_nome_que_varias_notas_tem_e_recusado_e_nada_e_escrito(vault):
    antes = {rel: _texto(vault, rel) for rel in ("Fixes/deploy.md", "Fixes/deploy-antigo.md")}
    r = json.loads(server.vault_update_note(note_name="dep", append_content="X"))
    assert r["error_type"] == "invalid_input"
    assert sorted(r["candidates"]) == ["Fixes/deploy-antigo.md", "Fixes/deploy.md"]
    assert {rel: _texto(vault, rel) for rel in antes} == antes
    assert vault.indexadas == [] and vault.links == []


def test_nome_exato_escreve_nele_e_nao_na_primeira_que_o_contem(vault):
    r = json.loads(server.vault_update_note(note_name="deploy", append_content="NOVO"))
    assert r["status"] == "ok" and r["path"] == "Fixes/deploy.md"
    assert "NOVO" in _texto(vault, "Fixes/deploy.md") and "NOVO" not in _texto(vault, "Fixes/deploy-antigo.md")
    assert vault.indexadas == ["Fixes/deploy.md"] and vault.links == ["Fixes/deploy.md|Fixes/deploy.md"]


@pytest.mark.parametrize("nome", ["Fixes/deploy-antigo", "Fixes/deploy-antigo.md", "deploy-antigo", "ANTIGO"])
def test_caminho_com_ou_sem_md_e_parte_unica_acham_a_mesma_nota(vault, nome):
    r = json.loads(server.vault_update_note(note_name=nome, append_content="Y"))
    assert r["path"] == "Fixes/deploy-antigo.md" and "Y" in _texto(vault, "Fixes/deploy-antigo.md")


def test_read_note_segue_a_mesma_regra(vault):
    assert server.read_note(note_name="deploy").startswith("# deploy")
    assert server.read_note(note_name="Fixes/deploy-antigo").startswith("# antigo")
    r = json.loads(server.read_note(note_name="dep"))
    assert r["error_type"] == "invalid_input" and len(r["candidates"]) == 2


def test_caminho_que_nao_existe_e_nao_achado_e_nao_sai_do_vault(vault):
    assert memoria.resolver_unica(vault, "Fixes/nao-tem")[1]["error_type"] == "not_found"
    assert memoria.resolver_unica(vault, "../fora")[1]["error_type"] == "not_found"
    (vault.cfg.vault.parent / "fora.md").write_text("segredo", encoding="utf-8")
    assert memoria.resolver_unica(vault, "../fora.md")[0] is None


@pytest.fixture
def cli_local(tmp_path, monkeypatch):
    _vault_em(tmp_path / "v")
    cfg = Config(vault_path=str(tmp_path / "v"), vault_folders=["Fixes", "Decisions"], engine_mode="agent")
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path / "cfgdir")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "cfgdir" / "config.json")
    monkeypatch.setattr(config_mod.Config, "load", staticmethod(lambda: cfg))
    import delegation_core.vault as vault_mod
    monkeypatch.setattr(vault_mod, "VaultManager", VaultFalso)
    links = []
    monkeypatch.setattr(cli, "_inject_related_links",
                        lambda v, f, rel, *a: links.append(f"{f.relative_to(v.cfg.vault).as_posix()}|{rel}"))
    cfg.links = links
    return cfg


def _args(tmp_path, nome, texto=""):
    entrada = tmp_path / "entrada.md"
    entrada.write_text(texto, encoding="utf-8")
    return types.SimpleNamespace(name=nome, file=str(entrada), local=True, timeout=None)


def test_cli_update_local_recusa_o_ambiguo_e_mostra_os_candidatos(cli_local, tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.cmd_note_update(_args(tmp_path, "dep", "X"))
    saida = capsys.readouterr().out
    assert "Fixes/deploy-antigo.md" in saida and "Fixes/deploy.md" in saida
    assert "X" not in _texto(SimpleNamespace(cfg=cli_local), "Fixes/deploy.md") and cli_local.links == []


def test_cli_update_local_liga_os_links_na_nota_em_que_escreveu(cli_local, tmp_path):
    cli.cmd_note_update(_args(tmp_path, "deploy", "Z"))
    assert "Z" in (cli_local.vault / "Fixes" / "deploy.md").read_text(encoding="utf-8")
    assert cli_local.links == ["Fixes/deploy.md|Fixes/deploy.md"]


def test_cli_read_recusa_o_ambiguo(cli_local, tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.cmd_note_read(types.SimpleNamespace(name="dep"))
    assert "Fixes/deploy.md" in capsys.readouterr().out
    cli.cmd_note_read(types.SimpleNamespace(name="deploy"))
    assert "# deploy" in capsys.readouterr().out


def _duas_versoes_da_antiga(vault):
    historico_vault.fotografar(vault.cfg)
    (vault.cfg.vault / "Fixes" / "deploy-antigo.md").write_text("# antigo, revisto\n", encoding="utf-8")
    historico_vault.fotografar(vault.cfg)


def test_restaurar_por_nome_de_varias_notas_e_recusado_e_nenhuma_muda(vault):
    """Antes caia na primeira (a antiga) e a sobrescrevia com a versao anterior dela."""
    _duas_versoes_da_antiga(vault)
    r = json.loads(asyncio.run(server.vault_note_restore(note="deploy", version=2)))
    assert r.get("status") == "ok" or r.get("error_type") == "not_found", "nome exato: a nota deploy.md"
    assert _texto(vault, "Fixes/deploy-antigo.md") == "# antigo, revisto\n"
    r = json.loads(asyncio.run(server.vault_note_restore(note="dep", version=2)))
    assert r["error_type"] == "invalid_input" and len(r["candidates"]) == 2
    assert _texto(vault, "Fixes/deploy-antigo.md") == "# antigo, revisto\n"


def test_historico_por_caminho_sem_md_e_por_nome_ambiguo(vault):
    _duas_versoes_da_antiga(vault)
    r = json.loads(server.vault_note_history(note="Fixes/deploy-antigo"))
    assert r["path"] == "Fixes/deploy-antigo.md" and len(r["versions"]) == 2
    assert json.loads(server.vault_note_history(note="dep"))["error_type"] == "invalid_input"
    # Nota apagada: so o caminho a acha, com ou sem .md (o nome ja nao esta no disco).
    (vault.cfg.vault / "Fixes" / "deploy-antigo.md").unlink()
    for nome in ("Fixes/deploy-antigo", "Fixes/deploy-antigo.md"):
        r = json.loads(server.vault_note_history(note=nome))
        assert r["path"] == "Fixes/deploy-antigo.md" and len(r["versions"]) == 2, nome
    r = json.loads(server.vault_note_diff(note="deploy"))
    assert r.get("path", "Fixes/deploy.md") == "Fixes/deploy.md" and "antigo" not in json.dumps(r)


def test_vizinhas_de_nome_ambiguo_e_erro_no_topo_e_nao_lista_vazia(vault):
    r = json.loads(server.vault_find_similar(note_name="dep"))
    assert r["error_type"] == "invalid_input" and len(r["candidates"]) == 2 and "similar" not in r
    r = json.loads(server.vault_find_similar(note_name="Fixes/deploy-antigo"))
    assert r["similar"] == [{"path": "Decisions/unica.md", "title": "unica", "similarity": 0.95}]


# ── vault configurado por um link simbólico (12/12/2026) ─────────────────────

@pytest.fixture
def vault_por_link(tmp_path, monkeypatch):
    """O config aponta para um link; o `resolve_in_vault` devolve o caminho resolvido. Até 12/12 o
    `vault_update_note` por caminho levantava ValueError no relative_to, e o `read_note` deixava de
    registrar a leitura (o erro era engolido)."""
    real = tmp_path / "vault-real"
    _vault_em(real)
    link = tmp_path / "vault"
    link.symlink_to(real, target_is_directory=True)
    v = VaultFalso(SimpleNamespace(vault=link, vault_folders=["Fixes", "Decisions"], historico_enabled=True,
                                   redigir_segredos=True))
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_post_write_links", lambda *a, **k: None)
    historico_vault._INSTANCIAS.clear()
    yield v
    for h in historico_vault._INSTANCIAS.values():
        h.fechar()
    historico_vault._INSTANCIAS.clear()


@pytest.mark.parametrize("nome", ["Decisions/unica.md", "Decisions/unica", "unica"])
def test_vault_por_link_resolver_devolve_caminho_sob_a_raiz_do_config(vault_por_link, nome):
    alvo, erro = memoria.resolver_unica(vault_por_link, nome)
    assert erro is None
    assert alvo.relative_to(vault_por_link.cfg.vault).as_posix() == "Decisions/unica.md"


def test_vault_por_link_update_por_caminho_escreve_na_nota(vault_por_link):
    r = server.vault_update_note(note_name="Decisions/unica.md", append_content="acrescimo pelo link")
    assert "error" not in json.loads(r), r
    assert "acrescimo pelo link" in _texto(vault_por_link, "Decisions/unica.md")
