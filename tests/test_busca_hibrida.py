"""A busca hibrida ligada ao search_vault: quando vale, o que devolve, e quando cai para densa."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import busca_hibrida
# importado antes do fixture autouse trocar a funcao: e o original
from delegation_core.busca_hibrida import reordenador as REORDENADOR_REAL
from tests._espera import FiosNovos, Preso
from delegation_core.config import Config


class Dublê:
    """Pontua pela contagem da palavra 'alvo' no texto que recebe."""

    def __init__(self):
        self.textos = []

    def pontuar(self, consulta, textos):
        self.textos.extend(textos)
        return [float(t.count("alvo")) for t in textos]


class VaultFalso:
    def __init__(self, cfg, densos):
        self.cfg = cfg
        self._densos = densos
        self.chamadas = []

    def search(self, query, limit=5, scope="all", graph="", snippet_chars=800, client="", folder=""):
        # mesma assinatura do VaultManager.search: um duble que recusa um
        # parametro que a API aceita faz a busca cair para densa por TypeError,
        # e o teste mede o fallback em vez da regra
        self.chamadas.append({"limit": limit, "scope": scope, "folder": folder})
        return [dict(h) for h in self._densos if not folder or h["path"].startswith(folder + "/")][:limit]


def _hit(path, sim):
    return {"title": path, "path": path, "folder": path.split("/")[0], "kind": "note",
            "subkind": "curated", "client": "", "snippet": "trecho de " + path, "similarity": sim}


@pytest.fixture
def cfg(tmp_path):
    raiz = tmp_path / "vault"
    for pasta in ("Fixes", "Reference"):
        (raiz / pasta).mkdir(parents=True)
    (raiz / "Fixes" / "denso.md").write_text("---\ntitle: Denso\n---\nnada aqui\n")
    (raiz / "Fixes" / "lexico.md").write_text(
        "---\ntitle: Lexico\n---\nfala de embed_device e alvo alvo\n\n## Related\n- [[denso]]\n")
    (raiz / "Fixes" / "related.md").write_text(
        "---\ntitle: So related\n---\ncorpo curto embed_device\n\n## Related\n- [[alvo alvo alvo]]\n")
    (raiz / "Reference" / "gerada.md").write_text("---\nsource: graph_build\n---\nembed_device alvo\n")
    return Config(vault_path=str(raiz), vault_folders=["Fixes", "Reference"])


def test_aplicavel_so_em_all_e_notes_sem_graph_e_sem_cliente(cfg):
    assert busca_hibrida.aplicavel(cfg, "all", "", "")
    assert busca_hibrida.aplicavel(cfg, "notes", "", "")
    assert busca_hibrida.aplicavel(cfg, "external", "", "")
    # o escopo padrao quando mais da metade do vault e artigo gerado (server._default_scope)
    assert busca_hibrida.aplicavel(cfg, "notes+external", "", "")
    assert not busca_hibrida.aplicavel(cfg, "generated", "", "")
    assert not busca_hibrida.aplicavel(cfg, "all", "meu-grafo", "")
    assert not busca_hibrida.aplicavel(cfg, "all", "", "gazin")
    cfg.busca_hibrida = False
    assert not busca_hibrida.aplicavel(cfg, "all", "", "")


def test_sem_reordenador_alterna_com_a_densa_na_frente(cfg):
    """A RRF sem reordenador piorou a parafrase (R@1 0,433 -> 0,250): nao roda sozinha. Alternando, o primeiro
    lugar continua o da densa, e a nota que so o lexico acha entra em seguida."""
    v = VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7), _hit("Reference/outra.md", 0.6)])
    r, modo = busca_hibrida.buscar_com_modo(v, "embed_device", limit=3)
    assert modo == "hybrid"
    assert [h["fonte"] for h in r] == ["denso", "lexico", "denso"]
    assert [r[0]["path"], r[2]["path"]] == ["Fixes/denso.md", "Reference/outra.md"]


def test_sem_reordenador_a_nota_que_esta_nas_duas_listas_nao_passa_a_primeira_da_densa(cfg):
    """A RRF poria lexico.md no topo por estar nas duas; a alternada nao."""
    v = VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7), _hit("Fixes/lexico.md", 0.6)])
    r = busca_hibrida.buscar(v, "embed_device", limit=5)
    assert r[0]["path"] == "Fixes/denso.md"
    assert len({h["path"] for h in r}) == len(r)


def test_o_reordenador_le_o_trecho_que_casou_e_nao_so_o_comeco(cfg, monkeypatch):
    """Uma transcricao longa: o assunto esta no meio, longe do que o reordenador lia."""
    enchimento = "conversa sem relacao com a pergunta. " * 200
    (cfg.vault / "Fixes" / "longa.md").write_text(
        f"---\ntitle: Longa\n---\n{enchimento}livros de estratégia, alvo alvo alvo. {enchimento}", encoding="utf-8")
    d = Dublê()
    d.max_caracteres = 1000
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: d)
    r, modo = busca_hibrida.buscar_com_modo(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)]), "livros estrategia", limit=5)
    assert modo == "hybrid+rerank" and r[0]["path"] == "Fixes/longa.md"
    lido = next(x for x in d.textos if x.startswith("Longa"))
    assert "livros de estratégia" in lido and len(lido) <= 1000


def test_hibrida_traz_acerto_so_lexico_e_reordena(cfg, monkeypatch):
    d = Dublê()
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: d)
    v = VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)])
    r = busca_hibrida.buscar(v, "embed_device", limit=5)
    assert r[0]["path"] == "Fixes/lexico.md" and r[0]["fonte"] == "lexico"
    assert r[0]["similarity"] == 0.0 and r[0]["title"] == "Lexico"
    assert {h["path"] for h in r} >= {"Fixes/denso.md", "Fixes/lexico.md"}
    assert v.chamadas[0]["limit"] == 30  # pede candidatos alem do limite


def test_related_sai_do_texto_que_o_reordenador_le(cfg, monkeypatch):
    """Sem tirar o Related, 'related.md' pontuaria 3 pelo nome de outra nota."""
    d = Dublê()
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: d)
    r = busca_hibrida.buscar(VaultFalso(cfg, []), "embed_device", limit=5)
    assert [h["path"] for h in r][0] == "Fixes/lexico.md"
    assert not any("alvo alvo alvo" in t for t in d.textos)


def test_nota_gerada_fica_fora_do_indice_lexico(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Dublê())
    r = busca_hibrida.buscar(VaultFalso(cfg, []), "embed_device", limit=10)
    assert "Reference/gerada.md" not in [h["path"] for h in r]


def test_erro_do_denso_cai_para_densa(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Dublê())
    v = VaultFalso(cfg, [{"error": "Vault not initialized"}])
    assert busca_hibrida.buscar(v, "x") is None


def test_reordenador_que_quebra_nao_perde_a_busca_por_palavras(cfg, monkeypatch):
    """Sem memoria na GPU, a busca sai como se nao houvesse reordenador, e nao so com a densa."""
    class Quebra:
        def pontuar(self, q, t):
            raise RuntimeError("CUDA out of memory")
    densos = [_hit("Fixes/denso.md", 0.7)]
    esperado = [h["path"] for h in busca_hibrida.buscar(VaultFalso(cfg, densos), "embed_device")]
    assert "Fixes/lexico.md" in esperado
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Quebra())
    r, modo = busca_hibrida.buscar_com_modo(VaultFalso(cfg, densos), "embed_device")
    assert modo == "hybrid" and [h["path"] for h in r] == esperado


def test_indice_lexico_que_quebra_cai_para_densa(cfg, monkeypatch):
    def quebra(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(busca_hibrida, "_indice", quebra)
    assert busca_hibrida.buscar_com_modo(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)]), "embed_device") == (None, "dense")


def test_com_e_sem_reordenador_os_dez_primeiros_sao_as_mesmas_notas(cfg, monkeypatch):
    """Com 10 candidatos (o Mac) o reordenador so muda a ordem: o que aparece nao depende de ele estar em pausa.
    Pela RRF, a nota que so a densa acha saia da lista quando outras estavam nas duas."""
    for i in range(12):
        (cfg.vault / "Fixes" / f"n{i}.md").write_text(f"---\ntitle: N{i}\n---\nembed_device {'alvo ' * i}\n")
    so_densa = [_hit(f"Reference/d{i}.md", 0.9 - i / 100) for i in range(4)]
    densos = so_densa + [_hit(f"Fixes/n{i}.md", 0.6 - i / 100) for i in range(12)]
    sem = {h["path"] for h in busca_hibrida.buscar(VaultFalso(cfg, densos), "embed_device", limit=10)}
    d = Dublê()
    d.profundidade_max = 10
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: d)
    r, modo = busca_hibrida.buscar_com_modo(VaultFalso(cfg, densos), "embed_device", limit=10)
    assert modo == "hybrid+rerank" and {h["path"] for h in r} == sem and len(r) == 10
    assert {h["path"] for h in so_densa} <= sem


def test_o_que_cabe_no_reordenador_e_lido_inteiro(cfg, monkeypatch):
    """Na GPU ele le 2.000 caracteres: uma nota de 1.600 nao pode ser cortada em 950, com a resposta no fim."""
    (cfg.vault / "Fixes" / "media.md").write_text("---\ntitle: Media\n---\nembed_device " + "x " * 780 + "alvo alvo alvo alvo")
    d = Dublê()
    d.max_caracteres = 2000
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: d)
    r = busca_hibrida.buscar(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7), _hit("Fixes/media.md", 0.6)]), "embed_device")
    assert r[0]["path"] == "Fixes/media.md"


def test_vault_ausente_nao_renasce_pela_busca(cfg):
    """Abrir o indice cria `.lexico/` com os pais: a busca recriava a pasta de um vault renomeado (raiz_vault.py)."""
    cfg.vault.rename(cfg.vault.with_name("renomeado"))
    assert busca_hibrida.buscar_com_modo(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)]), "embed_device") == (None, "dense")
    assert busca_hibrida.buscar_com_modo(VaultFalso(cfg, []), "embed_device", scope="external") == (None, "dense")
    assert not cfg.vault.exists()


@pytest.mark.parametrize("com_reordenador", [False, True])
def test_nota_apagada_do_disco_nao_rouba_lugar_no_limite(cfg, monkeypatch, com_reordenador):
    for i in range(6):
        (cfg.vault / "Fixes" / f"some{i}.md").write_text(f"---\ntitle: S{i}\n---\nembed_device\n")
    busca_hibrida._indice(cfg)
    for i in range(6):
        (cfg.vault / "Fixes" / f"some{i}.md").unlink()
    if com_reordenador:
        monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Dublê())
    r = busca_hibrida.buscar(VaultFalso(cfg, [_hit(f"Reference/d{i}.md", 0.9 - i / 100) for i in range(8)]),
                             "embed_device", limit=6)
    assert len(r) == 6 and not any("some" in h["path"] for h in r)


def test_indice_lexico_com_erro_do_sqlite_nao_se_diz_hibrido(cfg):
    busca_hibrida._indice(cfg)._con.execute("DROP TABLE docs")
    assert busca_hibrida.buscar_com_modo(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)]), "embed_device") == (None, "dense")


def test_buscar_sem_modelo_acha_pelas_palavras_e_nem_escolhe_reordenador(cfg, monkeypatch):
    def proibido(c):
        raise AssertionError("nao pode escolher nem carregar o reordenador")
    monkeypatch.setattr(busca_hibrida, "reordenador", proibido)
    r = busca_hibrida.buscar_sem_modelo(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)]), "embed_device")
    assert r[0]["path"] == "Fixes/denso.md" and "Fixes/lexico.md" in [h["path"] for h in r]
    cfg.busca_hibrida = False
    r = busca_hibrida.buscar_sem_modelo(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)]), "embed_device")
    assert [h["path"] for h in r] == ["Fixes/denso.md"]


# ── escolha do reordenador ──────────────────────────────────────────────────

def test_reordenador_desligado_por_config(cfg):
    cfg.busca_reordenar = False
    assert REORDENADOR_REAL(cfg) is None
    assert busca_hibrida._estado["motivo_sem_reordenador"] == "busca_reordenar=false"


def test_reordenador_nunca_baixa_modelo_no_meio_da_busca(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: False)
    assert REORDENADOR_REAL(cfg) is None
    assert "cache local" in busca_hibrida._estado["motivo_sem_reordenador"]


def test_auto_sem_gpu_nao_reordena_em_cpu(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    monkeypatch.setattr(busca_hibrida, "_gpu_livre_mb", lambda: 800)
    monkeypatch.setattr(busca_hibrida, "_mps_disponivel", lambda: False)
    assert REORDENADOR_REAL(cfg) is None
    assert "GPU" in busca_hibrida._estado["motivo_sem_reordenador"]


def test_auto_com_gpu_escolhe_cuda_sem_carregar(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    monkeypatch.setattr(busca_hibrida, "_gpu_livre_mb", lambda: 4000)
    r = REORDENADOR_REAL(cfg)
    assert r.dispositivo == "cuda" and r._ce is None and r.max_caracteres == 2000
    assert REORDENADOR_REAL(cfg) is r  # uma vez por processo


def test_auto_num_mac_com_chip_da_apple_roda_na_cpu_e_nao_na_gpu(cfg, monkeypatch):
    """A GPU da Apple derrubou o daemon tres vezes: no Mac o reordenador vai para a CPU."""
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    monkeypatch.setattr(busca_hibrida, "_gpu_livre_mb", lambda: 0)
    monkeypatch.setattr(busca_hibrida, "_mps_disponivel", lambda: True)
    r = REORDENADOR_REAL(cfg)
    assert r is not None and r.dispositivo == "cpu" and r._ce is None
    # na CPU por escolha nossa, le menos: 10 candidatos de 1.000 caracteres
    assert r.max_caracteres == 1000 and r.profundidade_max == 10


def test_mps_pedido_explicitamente_tambem_vai_para_a_cpu(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    cfg.busca_reordenador_dispositivo = "mps"
    r = REORDENADOR_REAL(cfg)
    assert r.dispositivo == "cpu" and r.max_caracteres == 1000 and r.profundidade_max == 10


def test_cpu_forcado_e_respeitado(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    monkeypatch.setattr(busca_hibrida, "_gpu_livre_mb", lambda: 0)
    cfg.busca_reordenador_dispositivo = "cpu"
    r = REORDENADOR_REAL(cfg)
    # CPU pedida pela pessoa: perfil inteiro, ela aceitou o custo
    assert r.dispositivo == "cpu" and r.max_caracteres == 2000 and r.profundidade_max is None


# ── ligacao no search_vault ─────────────────────────────────────────────────

def _search_vault(monkeypatch, cfg, densos, **kw):
    v = VaultFalso(cfg, densos)
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_engine", SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(cfg, "route", lambda **k: "agent", raising=False)
    return json.loads(asyncio.run(server.search_vault(query="embed_device", **kw))), v


def test_search_vault_diz_que_foi_hibrida(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Dublê())
    r, _ = _search_vault(monkeypatch, cfg, [_hit("Fixes/denso.md", 0.7)], scope="all")
    assert r["quality"]["retrieval"] == "hybrid+rerank"
    assert r["sources"][0]["path"] == "Fixes/lexico.md"
    assert r["quality"]["top_similarity"] == 0.7


def test_search_vault_sem_reordenador_diz_hybrid(cfg, monkeypatch):
    r, _ = _search_vault(monkeypatch, cfg, [_hit("Fixes/denso.md", 0.7)], scope="all")
    assert r["quality"]["retrieval"] == "hybrid" and r["quality"]["top_similarity"] == 0.7
    assert [s["path"] for s in r["sources"]][0] == "Fixes/denso.md"
    assert "Fixes/lexico.md" in [s["path"] for s in r["sources"]]


def test_search_vault_com_a_hibrida_desligada_e_densa(cfg, monkeypatch):
    cfg.busca_hibrida = False
    r, _ = _search_vault(monkeypatch, cfg, [_hit("Fixes/denso.md", 0.7)], scope="all")
    assert r["quality"]["retrieval"] == "dense" and [s["path"] for s in r["sources"]] == ["Fixes/denso.md"]


def test_search_vault_diz_dense_quando_o_indice_lexico_quebra(cfg, monkeypatch):
    def quebra(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(busca_hibrida, "_indice", quebra)
    r, _ = _search_vault(monkeypatch, cfg, [_hit("Fixes/denso.md", 0.7)], scope="all")
    assert r["quality"]["retrieval"] == "dense" and [s["path"] for s in r["sources"]] == ["Fixes/denso.md"]


def test_search_vault_com_grafo_nao_passa_pela_hibrida(cfg, monkeypatch):
    chamado = []
    monkeypatch.setattr(busca_hibrida, "buscar", lambda *a, **k: chamado.append(1))
    r, _ = _search_vault(monkeypatch, cfg, [_hit("Fixes/denso.md", 0.7)], graph="g")
    assert chamado == [] and r["quality"]["retrieval"] == "dense"


def test_acerto_lexico_dominante_nao_e_desmontado_pelo_reordenador(cfg, monkeypatch):
    """O Dublê pontua 'alvo'; related.md so tem embed_device no corpo curto, e
    lexico.md tem 'alvo alvo'. A busca por um termo que so uma nota tem, com BM25
    muito acima das outras, deixa essa nota no topo mesmo com o reordenador contra."""
    (cfg.vault / "Fixes" / "unica.md").write_text("---\ntitle: Unica\n---\nzebrafenix zebrafenix zebrafenix\n")
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Dublê())
    r = busca_hibrida.buscar(VaultFalso(cfg, [_hit("Fixes/lexico.md", 0.7)]), "zebrafenix", limit=5)
    assert r[0]["path"] == "Fixes/unica.md"
    cfg.busca_razao_lexico_dominante = 0
    busca_hibrida._estado["sincronizado_em"] = 0
    r = busca_hibrida.buscar(VaultFalso(cfg, [_hit("Fixes/lexico.md", 0.7)]), "zebrafenix", limit=5)
    assert r[0]["path"] == "Fixes/lexico.md"


def test_pasta_vale_tambem_para_o_candidato_lexico(cfg, monkeypatch):
    """O unico acerto lexico de embed_device fora de Reference esta em Fixes: com
    folder=Reference ele nao pode entrar, mesmo sendo o melhor lexico."""
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Dublê())
    r = busca_hibrida.buscar(VaultFalso(cfg, []), "embed_device", limit=5, folder="Reference")
    assert all(h["path"].startswith("Reference/") for h in r)



# ── arquivos ingeridos (scope external) ─────────────────────────────────────

class ColecaoFalsa:
    """Imita o get paginado do Chroma e RECUSA pagina grande demais, como o real."""

    def __init__(self, linhas):
        self.linhas = linhas  # id -> (meta, doc)
        self.paginas = 0

    def get(self, where=None, ids=None, include=(), limit=None, offset=0):
        if ids is not None:
            sel = [i for i in ids if i in self.linhas]
        else:
            if limit is None or limit > 5000:
                raise RuntimeError("too many SQL variables")
            self.paginas += 1
            todos = [i for i, (m, _) in self.linhas.items() if m.get("is_external") == "true"]
            sel = todos[offset:offset + limit]
        return {"ids": sel, "metadatas": [self.linhas[i][0] for i in sel],
                "documents": [self.linhas[i][1] for i in sel]}


def _ext(path, n, texto, quando="2026-09-01T10:00:00"):
    return {f"{path}::chunk_{n}": ({"is_external": "true", "title": path.rsplit("/", 1)[-1],
                                    "ingested_at": quando}, texto)}


def test_sincronia_externa_pagina_e_so_regrava_o_que_mudou(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "_PAGINA", 2)
    linhas = {}
    for i in range(5):
        linhas.update(_ext(f"/docs/a{i}.md", 0, f"texto numero {i}"))
    linhas["nota"] = ({"is_external": "false"}, "nao entra")
    v = SimpleNamespace(cfg=cfg, collection=ColecaoFalsa(linhas))
    r = busca_hibrida.sincronizar_externo(v)
    assert r == {"gravados": 5, "removidos": 0, "total": 5} and v.collection.paginas == 3
    linhas.update(_ext("/docs/a0.md", 0, "texto trocado", quando="2026-09-02T10:00:00"))
    del linhas["/docs/a4.md::chunk_0"]
    assert busca_hibrida.sincronizar_externo(v) == {"gravados": 1, "removidos": 1, "total": 4}


def test_lexico_externo_colapsa_pedacos_no_arquivo(cfg):
    linhas = {**_ext("/docs/guia.md", 0, "zebrafenix aqui"), **_ext("/docs/guia.md", 1, "zebrafenix zebrafenix"),
              **_ext("/docs/outro.md", 0, "zebrafenix")}
    v = SimpleNamespace(cfg=cfg, collection=ColecaoFalsa(linhas))
    busca_hibrida.sincronizar_externo(v)
    r = busca_hibrida.buscar_externo_lexico(v, "zebrafenix")
    assert [c for c, _, _ in r] == ["/docs/guia.md", "/docs/outro.md"]
    assert r[0][2] == "/docs/guia.md::chunk_1"


def test_busca_externa_traz_acerto_so_lexico_com_o_texto_do_pedaco(cfg, monkeypatch):
    linhas = {**_ext("/docs/guia.md", 0, "o downloader procura o asset avx2 alvo alvo"),
              **_ext("/docs/ruido.md", 0, "nada a ver")}
    d = Dublê()
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: d)
    v = VaultFalso(cfg, [])
    v.collection = ColecaoFalsa(linhas)
    # a primeira busca nao espera a montagem do indice: fica densa (aqui, vazia).
    # A sincronia de fundo e segurada, senao a corrida com a thread decide o teste.
    real = busca_hibrida.sincronizar_externo
    monkeypatch.setattr(busca_hibrida, "sincronizar_externo", lambda vault, idx=None: {})
    assert busca_hibrida.buscar(v, "downloader asset avx2", limit=3, scope="external") is None
    monkeypatch.setattr(busca_hibrida, "sincronizar_externo", real)
    busca_hibrida.sincronizar_externo(v)
    r = busca_hibrida.buscar(v, "downloader asset avx2", limit=3, scope="external")
    assert r[0]["path"] == "/docs/guia.md" and r[0]["kind"] == "external" and r[0]["fonte"] == "lexico"
    assert any("asset avx2" in t for t in d.textos)



def test_sincronia_externa_roda_em_segundo_plano_uma_de_cada_vez(cfg, monkeypatch):
    """A busca nunca espera a sincronia (a primeira levou 183 s no indice real).

    Sem relogio: o teto de 1 s caiu no CI do Windows do Office com 1,29 s (12/12/2026)."""
    lenta = Preso(retorno={})
    monkeypatch.setattr(busca_hibrida, "sincronizar_externo", lenta)
    v = SimpleNamespace(cfg=cfg, collection=ColecaoFalsa({}))
    fios = FiosNovos()
    busca_hibrida._indice_externo(v)
    busca_hibrida._indice_externo(v)
    assert lenta.ainda_preso()  # as duas voltaram com a sincronia presa
    lenta.soltar()
    fios.esperar()
    assert lenta.entradas == 1  # uma sincronia, nao uma por busca


def test_nota_que_sumiu_entre_sincronias_nao_derruba_a_busca(cfg, monkeypatch):
    """Achado no test-drive de 05/10: esquecer uma nota e buscar no mesmo
    segundo dava FileNotFoundError, porque o indice lexico so sincroniza a
    cada 30 s e ainda apontava para o arquivo."""
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: Dublê())
    v = VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)])
    assert busca_hibrida.buscar(v, "embed_device")[0]["path"] == "Fixes/lexico.md"
    (Path(cfg.vault) / "Fixes" / "lexico.md").unlink()
    r = busca_hibrida.buscar(v, "embed_device")
    assert "Fixes/lexico.md" not in [h["path"] for h in r]
    assert "Fixes/lexico.md" not in [p for p, _ in busca_hibrida._abrir(cfg).buscar("embed_device", 30)]


def test_search_vault_poe_depois_o_acerto_cuja_fonte_sumiu(cfg, monkeypatch):
    r, _ = _search_vault(monkeypatch, cfg, [_hit("Fixes/sumiu.md", 0.9), _hit("Fixes/denso.md", 0.7)],
                         scope="all")
    caminhos = [s["path"] for s in r["sources"]]
    assert caminhos[-1] == "Fixes/sumiu.md" and "Fixes/denso.md" in caminhos
    assert [bool(s.get("source_missing")) for s in r["sources"]] == [False] * (len(caminhos) - 1) + [True]


# ── guarda da CPU: uma busca lenta demais desliga o reordenador ate reiniciar ──

class _RelogioFalso:
    """O relogio que o busca_hibrida ve nestes testes: so anda quando um duble gasta tempo, nunca pela carga.

    Com o relogio de verdade, o duble "rapido" (sleep(0)) passou do prazo de 0,01 s no CI do Windows com a suite em
    paralelo, e a guarda desligou o reordenador no meio de test_uma_busca_rapida_no_meio_zera_a_contagem: la o
    time.monotonic anda em passos de cerca de 15,6 ms, e a carga atrasa o sleep(0)."""

    def __init__(self):
        self.agora = 1000.0

    def monotonic(self):
        return self.agora

    def avancar(self, segundos):
        self.agora += segundos

    def __getattr__(self, nome):
        import time as _t
        return getattr(_t, nome)


class _DubleNaCpu(Dublê):
    dispositivo = "cpu"

    def __init__(self, espera=0.0, carregado=True, profundidade_max=None):
        super().__init__()
        self.espera = espera
        self._ce = object() if carregado else None
        self.profundidade_max = profundidade_max

    def pontuar(self, consulta, textos):
        busca_hibrida.time.avancar(self.espera)
        return super().pontuar(consulta, textos)


def _buscar_com(cfg, monkeypatch, duble):
    if not isinstance(busca_hibrida.time, _RelogioFalso):
        monkeypatch.setattr(busca_hibrida, "time", _RelogioFalso())
    monkeypatch.setattr(busca_hibrida, "reordenador", lambda c: duble)
    return busca_hibrida.buscar(VaultFalso(cfg, [_hit("Fixes/denso.md", 0.7)]), "embed_device", limit=5)


def test_duas_buscas_lentas_seguidas_no_perfil_reduzido_desligam_e_dizem_por_que(cfg, monkeypatch):
    cfg.busca_reordenador_prazo_s = 0.01
    lento = _DubleNaCpu(espera=0.05, profundidade_max=10)
    assert _buscar_com(cfg, monkeypatch, lento) is not None
    # uma busca lenta so pode ser a maquina ocupada: ainda nao desliga
    assert not busca_hibrida._estado.get("reordenador_desligado")
    assert _buscar_com(cfg, monkeypatch, lento) is not None  # esta ainda saiu reordenada
    assert "busca_reordenador_prazo_s" in busca_hibrida._estado["reordenador_desligado"]
    monkeypatch.setattr(busca_hibrida, "_modelo_no_cache", lambda m: True)
    assert REORDENADOR_REAL(cfg) is None
    assert "duas buscas seguidas" in busca_hibrida._estado["motivo_sem_reordenador"]


def test_uma_busca_rapida_no_meio_zera_a_contagem(cfg, monkeypatch):
    cfg.busca_reordenador_prazo_s = 0.01
    lento, rapido = _DubleNaCpu(espera=0.05, profundidade_max=10), _DubleNaCpu(profundidade_max=10)
    for d in (lento, rapido, lento, rapido, lento):
        _buscar_com(cfg, monkeypatch, d)
    assert not busca_hibrida._estado.get("reordenador_desligado")


def test_cpu_escolhida_a_mao_nunca_desliga(cfg, monkeypatch):
    """Quem pos `cpu` aceitou o custo da carga cheia (5,8 a 6,5 s medidos no PC)."""
    cfg.busca_reordenador_prazo_s = 0.01
    for _ in range(3):
        _buscar_com(cfg, monkeypatch, _DubleNaCpu(espera=0.05, profundidade_max=None))
    assert not busca_hibrida._estado.get("reordenador_desligado")


def test_busca_rapida_ou_com_a_carga_do_modelo_nao_desliga(cfg, monkeypatch):
    cfg.busca_reordenador_prazo_s = 0.01
    for _ in range(2):
        _buscar_com(cfg, monkeypatch, _DubleNaCpu(espera=0.0, profundidade_max=10))
    assert not busca_hibrida._estado.get("reordenador_desligado")
    # a primeira busca carrega o modelo: esse tempo nao conta
    for _ in range(2):
        _buscar_com(cfg, monkeypatch, _DubleNaCpu(espera=0.05, carregado=False, profundidade_max=10))
    assert not busca_hibrida._estado.get("reordenador_desligado")


def test_prazo_zero_desliga_a_guarda(cfg, monkeypatch):
    cfg.busca_reordenador_prazo_s = 0
    for _ in range(2):
        _buscar_com(cfg, monkeypatch, _DubleNaCpu(espera=0.05, profundidade_max=10))
    assert not busca_hibrida._estado.get("reordenador_desligado")


def test_perfil_reduzido_manda_no_maximo_profundidade_max_candidatos(cfg, monkeypatch):
    d = _DubleNaCpu(profundidade_max=2)
    _buscar_com(cfg, monkeypatch, d)
    assert 0 < len(d.textos) <= 2


def test_nota_lenta_no_disco_nao_conta_contra_o_reordenador(cfg, monkeypatch):
    """A leitura das notas acontece antes da pontuacao; uma nota que a nuvem demora
    a entregar desligava o reordenador ate o daemon reiniciar."""
    original = busca_hibrida.ler_nota

    def lenta(caminho):
        busca_hibrida.time.avancar(0.05)  # o relogio falso de _buscar_com: se a leitura contasse, passaria do prazo
        return original(caminho)

    monkeypatch.setattr(busca_hibrida, "ler_nota", lenta)
    cfg.busca_reordenador_prazo_s = 0.04
    for _ in range(2):
        _buscar_com(cfg, monkeypatch, _DubleNaCpu(espera=0.0, profundidade_max=10))
    assert not busca_hibrida._estado.get("reordenador_desligado")


def _espera_sincronia_em_fundo():
    import time
    for _ in range(1500):  # ate 30 s: o prazo so se esgota se a sincronia travar
        if not busca_hibrida._sincronizando.locked():
            return
        time.sleep(0.02)
    raise AssertionError("a sincronia em fundo nao terminou")


def test_primeira_sincronia_do_processo_e_na_hora(cfg):
    """Sem nenhuma sincronia ainda (a partida), a busca espera: sem ela o indice pode estar vazio."""
    busca_hibrida._estado["sincronizado_em"] = 0
    (cfg.vault / "Fixes" / "nova.md").write_text("---\ntitle: Nova\n---\nquetzalcoatl\n")
    idx = busca_hibrida._indice(cfg)
    assert [c for c, _ in idx.buscar("quetzalcoatl")] == ["Fixes/nova.md"]


def test_sincronia_vencida_nao_segura_a_busca_e_roda_uma_vez(cfg, monkeypatch):
    """Medido em 10/12/2026: com o passe de saude rodando, a sincronia levou o passe inteiro (12,9 s numa busca)."""
    busca_hibrida._indice(cfg)  # primeira, na hora
    monkeypatch.setattr(busca_hibrida, "ESPERA_SINCRONIA", 0.01)
    lenta = Preso(original=busca_hibrida.sincronizar)
    monkeypatch.setattr(busca_hibrida, "sincronizar", lenta)
    busca_hibrida._estado["sincronizado_em"] = 1.0  # vencida, mas ja sincronizou uma vez
    fios = FiosNovos()
    busca_hibrida._indice(cfg)
    busca_hibrida._indice(cfg)
    assert lenta.ainda_preso()  # as duas buscas voltaram com a sincronia presa
    lenta.soltar()
    fios.esperar()
    assert lenta.entradas == 1


def test_nota_nova_ja_aparece_na_primeira_busca(cfg, monkeypatch):
    """Uma rotina diaria grava de manha e busca em seguida: a busca espera a sincronia curta, em vez de responder
    com o indice do dia anterior."""
    monkeypatch.setattr(busca_hibrida, "ESPERA_SINCRONIA", 60.0)  # a carga da maquina nao decide o teste
    busca_hibrida._indice(cfg)
    (cfg.vault / "Fixes" / "depois.md").write_text("---\ntitle: Depois\n---\nxilofonema\n")
    busca_hibrida._estado["sincronizado_em"] = 1.0
    idx = busca_hibrida._indice(cfg)
    assert [c for c, _ in idx.buscar("xilofonema")] == ["Fixes/depois.md"]


def test_busca_simultanea_espera_a_sincronia_que_ja_anda_e_a_espera_nao_soma(cfg, monkeypatch):
    monkeypatch.setattr(busca_hibrida, "ESPERA_SINCRONIA", 60.0)
    busca_hibrida._indice(cfg)
    (cfg.vault / "Fixes" / "depois.md").write_text("---\ntitle: Depois\n---\nxilofonema\n")
    lenta = Preso(original=busca_hibrida.sincronizar)
    monkeypatch.setattr(busca_hibrida, "sincronizar", lenta)
    busca_hibrida._estado["sincronizado_em"] = 1.0
    assert busca_hibrida._sincronizar_em_fundo(cfg, busca_hibrida._abrir(cfg)) is True
    fio, _ = busca_hibrida._sincronia_atual
    # a espera conta do inicio da sincronia: passado o prazo, a busca nao espera mais nada
    monkeypatch.setattr(busca_hibrida, "_sincronia_atual", (fio, busca_hibrida.time.monotonic() - 61))
    assert busca_hibrida._indice(cfg).buscar("xilofonema") == [] and lenta.ainda_preso()
    # dentro do prazo, a segunda busca espera a sincronia da primeira e acha a nota
    monkeypatch.setattr(busca_hibrida, "_sincronia_atual", (fio, busca_hibrida.time.monotonic()))
    achou = []
    segunda = threading.Thread(target=lambda: achou.extend(busca_hibrida._indice(cfg).buscar("xilofonema")))
    segunda.start()
    lenta.soltar()
    segunda.join(60)
    assert [c for c, _ in achou] == ["Fixes/depois.md"] and lenta.entradas == 1


def test_relatorio_de_grafo_antigo_fica_fora_do_indice_lexico(cfg):
    """Sem `source: graph_build` no comeco: so o nome diz que e gerado, como na densa (notes.classificar_caminho)."""
    for nome in (f"2026-10-14-Code Graph Report {chr(0x2014)} repo.md", "2026-10-14-Code Graph Report - repo.md"):
        (cfg.vault / "Reference" / nome).write_text("---\ntitle: R\n---\nxilofonema\n")
    assert busca_hibrida._indice(cfg).buscar("xilofonema") == []


def test_sincronia_em_fundo_que_falha_nao_trava_a_seguinte(cfg, monkeypatch):
    busca_hibrida._indice(cfg)

    def quebra(c, idx=None):
        raise OSError("vault fora do ar")

    monkeypatch.setattr(busca_hibrida, "sincronizar", quebra)
    busca_hibrida._estado["sincronizado_em"] = 1.0
    busca_hibrida._indice(cfg)
    _espera_sincronia_em_fundo()
    assert busca_hibrida._sincronizar_em_fundo(cfg, busca_hibrida._abrir(cfg)) is True
    _espera_sincronia_em_fundo()
