"""`write_note` com etiquetas (`tags`).

O procedimento do vault pede pelo menos duas etiquetas por nota, e o `write_note`
nao tinha onde recebe-las: em 10/12/2026 o livro do gss tinha tres chamadas recusadas
so naquele dia, todas com `tags`, e cada uma custava ao agente uma volta a mais.
"""
from __future__ import annotations

import asyncio
import json

import pytest
import yaml

from delegation_core import notewriter
from delegation_core.config import Config


class _Vault:
    def __init__(self, cfg):
        self.cfg = cfg
        self.indexadas = []

    def index_note(self, conteudo, meta):
        self.indexadas.append(meta)
        return True

    def stamp_indexed(self, rels):
        return len(rels)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    (tmp_path / "Reference").mkdir()
    return _Vault(Config(vault_path=str(tmp_path), vault_folders=["Reference"]))


def _frontmatter(vault, r) -> dict:
    texto = (vault.cfg.vault / r["path"]).read_text(encoding="utf-8")
    return yaml.safe_load(texto.split("---\n", 2)[1])


@pytest.mark.parametrize("tags, esperadas", [
    (["deploy", "gss"], ["deploy", "gss"]),
    ("deploy, gss", ["deploy", "gss"]),
    (["#deploy", " gss ", "deploy", ""], ["deploy", "gss"]),
    (["a: b", 'com "aspas"', "acento e travessao \u2014"], ["a: b", 'com "aspas"', "acento e travessao \u2014"]),
])
def test_etiquetas_entram_no_frontmatter_como_lista(vault, tags, esperadas):
    r = notewriter.create_note(vault, "Reference", "Com etiquetas", "## Corpo\n", tags=tags)
    assert _frontmatter(vault, r)["tags"] == esperadas


@pytest.mark.parametrize("tags", [None, [], "", ["", "#"]])
def test_sem_etiqueta_nao_ha_chave_tags(vault, tags):
    r = notewriter.create_note(vault, "Reference", "Sem etiquetas", "x", tags=tags)
    assert "tags" not in _frontmatter(vault, r)


def test_as_do_frontmatter_do_chamador_vencem(vault):
    r = notewriter.create_note(vault, "Reference", "Dele", "---\ntags: [minha]\n---\n\ncorpo", tags=["outra"])
    texto = (vault.cfg.vault / r["path"]).read_text(encoding="utf-8")
    assert _frontmatter(vault, r)["tags"] == ["minha"] and texto.count("tags:") == 1


def test_a_ferramenta_mcp_aceita_lista_e_texto(vault, monkeypatch):
    """Pela validacao do fastmcp, com a assinatura de producao: e ali que o `tags` era recusado."""
    from fastmcp import Client, FastMCP

    from delegation_core import server
    monkeypatch.setattr(server, "_vault", vault)
    app = FastMCP("t")
    app.tool()(server.write_note)

    async def chamar(args):
        async with Client(app) as c:
            r = await c.call_tool("write_note", args, raise_on_error=False)
            return r.is_error, json.loads(r.content[0].text)

    for i, tags in enumerate((["deploy", "gss"], "deploy, gss")):
        erro, d = asyncio.run(chamar({"folder": "Reference", "title": f"Pela ferramenta {i}", "content": "x", "tags": tags}))
        assert not erro and d["status"] == "ok", d
        assert _frontmatter(vault, {"path": f"Reference/{d['path']}"})["tags"] == ["deploy", "gss"]
