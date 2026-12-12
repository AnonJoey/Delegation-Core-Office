"""Trecho da busca e consulta das vizinhas sem o frontmatter da nota.

Medido em 12/12/2026 no daemon do servidor gss:
- search_vault com snippet_chars=60 devolveu, nos quatro resultados, so `---` e `title:`: o primeiro
  pedaco de uma nota no indice comeca pelo frontmatter, e o trecho era esse comeco;
- vault_find_similar buscava pelos 1000 primeiros caracteres da nota, e numa nota de 12/12 o
  frontmatter tinha 449 deles. As "parecidas" eram tres notas de 10/11 sobre o fork; buscando pelo
  corpo da mesma nota, entrou o catalogo de repositorios open source, que e do mesmo assunto.
"""
from __future__ import annotations

import pytest

from delegation_core.cabeca_da_nota import sem_frontmatter
from delegation_core.config import Config
from delegation_core.vault import VaultManager

FM = '---\ntitle: "Rota de câmbio"\ndate: 2026-12-12\nwritten_by: "claude-code"\naliases:\n  - "Rota"\n---\n\n'
CORPO = "# Rota de câmbio\n\nA remessa pela Wise saiu mais barata em outubro."


# ── o recorte ────────────────────────────────────────────────────────────────

def test_frontmatter_fechado_sai_com_as_linhas_em_branco():
    assert sem_frontmatter(FM + CORPO) == CORPO


def test_texto_sem_frontmatter_volta_igual():
    assert sem_frontmatter(CORPO) == CORPO
    assert sem_frontmatter("") == ""


def test_frontmatter_que_nao_fecha_fica():
    """Pedaco do indice cortado no meio do frontmatter: sem o `---` final nao ha onde cortar."""
    cortado = '---\ntitle: "Rota"\ndate: 2026-12-12\naliases:\n  - "Ro'
    assert sem_frontmatter(cortado) == cortado


def test_frontmatter_do_windows_tambem_sai():
    assert sem_frontmatter(FM.replace("\n", "\r\n") + CORPO) == CORPO


def test_traco_triplo_no_meio_do_corpo_nao_e_frontmatter():
    texto = CORPO + "\n\n---\n\nOutra seção."
    assert sem_frontmatter(texto) == texto


# ── o trecho da busca, num indice de verdade ─────────────────────────────────

class _Embedder:
    """Vetores de saco de palavras, deterministicos: sem modelo e sem GPU."""

    def __call__(self, input):
        out = []
        for text in input:
            v = [0.0] * 16
            for w in str(text).lower().split():
                v[hash(w) % 16] += 1.0
            n = sum(x * x for x in v) ** 0.5 or 1.0
            out.append([x / n for x in v])
        return out

    def embed_documents(self, input):
        return self(input)

    def embed_query(self, input):
        if isinstance(input, str):
            return self([input])[0]
        return self(list(input))

    def name(self):
        return "probe"

    def is_legacy(self):
        return True


@pytest.fixture
def vm(tmp_path):
    import chromadb
    cfg = Config(vault_path=str(tmp_path), vault_folders=["Notes"], search_threshold=0.0)
    (tmp_path / "Notes").mkdir()
    v = VaultManager(cfg)
    client = chromadb.PersistentClient(path=str(tmp_path / "chroma"))
    v.collection = client.get_or_create_collection(
        "probe_trecho", embedding_function=_Embedder(), metadata={"hnsw:space": "cosine"})
    v._initialized = True
    v._disk_state = None
    v._read_disk_state = lambda: None
    v._ensure_ready = lambda: None
    yield v
    client.close()


def test_trecho_da_busca_comeca_no_corpo(vm):
    rel = "Notes/rota.md"
    (vm.cfg.vault / rel).write_text(FM + CORPO, encoding="utf-8")
    vm.index_note(FM + CORPO, vm.note_metadata(rel, "Rota de câmbio", "Notes", FM + CORPO))
    hit = vm.search("remessa Wise outubro", limit=3, snippet_chars=60)[0]
    assert hit["path"] == rel
    assert hit["snippet"] == CORPO[:60]


# ── a consulta das vizinhas ──────────────────────────────────────────────────

class _VaultQueGuardaAConsulta:
    find_similar = VaultManager.find_similar
    collection = object()

    def __init__(self, cfg):
        self.cfg = cfg
        self.consultas: list[str] = []

    def _ensure_ready(self):
        pass

    def search(self, consulta, limit=5, **k):
        self.consultas.append(consulta)
        return []

    def find_notes_by_stem(self, nome):
        return [f for f in (self.cfg.vault / "Notes").glob("*.md") if nome.lower() in f.stem.lower()]


def test_vizinhas_buscam_pelo_corpo_e_nao_pelo_cabecalho(tmp_path):
    (tmp_path / "Notes").mkdir()
    (tmp_path / "Notes" / "rota.md").write_text(FM + CORPO, encoding="utf-8")
    v = _VaultQueGuardaAConsulta(Config(vault_path=str(tmp_path), vault_folders=["Notes"]))
    v.find_similar("Notes/rota.md")
    assert v.consultas == [CORPO]


# ── separador de atualização no começo do pedaço (12/12/2026) ────────────────

from delegation_core.cabeca_da_nota import sem_frontmatter as _sem_fm


def test_pedaco_que_comeca_pelo_separador_de_atualizacao_guarda_o_texto():
    pedaco = ("---\n*Updated 2026-12-11 22:10*\n\nPrimeira atualização com a decisão R1.\n\n"
              "---\n*Updated 2026-12-12 01:00*\n\nSegunda.\n")
    assert _sem_fm(pedaco) == pedaco


@pytest.mark.parametrize("cabeca", [
    'title: "Nota"\ndate: 2026-12-12',
    "title: A: B",                                   # YAML quebrado continua sendo frontmatter
    "tags:\n  - gss\n  - fork\naliases: []",
    "title: x\n# comentário\nwritten_by: claude",
])
def test_frontmatter_de_verdade_continua_saindo(cabeca):
    assert _sem_fm(f"---\n{cabeca}\n---\n\nCorpo.\n") == "Corpo.\n"
