"""Toda chamada de encode na GPU da Apple (MPS) passa por uma trava de processo.

Um Mac caiu tres vezes com falha de Metal dentro do PyTorch. A hipotese
principal e encode concorrente no MPS (agenda, buscas do MCP e reindex em
threads diferentes). Estes testes usam um modelo falso: nao provam a causa,
so que duas threads nunca entram juntas no encode em "mps".
"""
import threading
import time

from delegation_core import embeddings


class ModeloFalso:
    def __init__(self):
        self.eventos = []
        self._t = threading.Lock()

    def encode(self, documentos, **_):
        with self._t:
            self.eventos.append(("entra", time.monotonic()))
        time.sleep(0.05)
        with self._t:
            self.eventos.append(("sai", time.monotonic()))
        return [[0.0, 1.0] for _ in documentos]


def _embedder(dispositivo, modelo):
    e = embeddings.EmbedderSentenceTransformer.__new__(embeddings.EmbedderSentenceTransformer)
    e.model_name = "falso"
    e.device = dispositivo
    e.normalize_embeddings = True
    e.max_seq_length = None
    e.batch_size = None
    e._model = modelo
    return e


def _rodar_em_duas_threads(emb):
    barreira = threading.Barrier(2)

    def alvo():
        barreira.wait()
        emb(["texto"])

    ts = [threading.Thread(target=alvo) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)


def _maior_concorrencia(eventos):
    ativos = maior = 0
    for tipo, _ in sorted(eventos, key=lambda ev: ev[1]):
        ativos += 1 if tipo == "entra" else -1
        maior = max(maior, ativos)
    return maior


def test_duas_threads_em_mps_nunca_se_sobrepoem():
    modelo = ModeloFalso()
    _rodar_em_duas_threads(_embedder("mps", modelo))
    assert [t for t, _ in modelo.eventos] == ["entra", "sai", "entra", "sai"]
    assert _maior_concorrencia(modelo.eventos) == 1


class TravaEspia:
    def __init__(self):
        self.adquirida = 0

    def __enter__(self):
        self.adquirida += 1
        return self

    def __exit__(self, *a):
        return False


def test_cpu_nao_adquire_a_trava(monkeypatch):
    espia = TravaEspia()
    monkeypatch.setattr(embeddings, "_TRAVA_MPS", espia)
    _rodar_em_duas_threads(_embedder("cpu", ModeloFalso()))
    assert espia.adquirida == 0


def test_mps_adquire_a_trava_a_cada_encode(monkeypatch):
    espia = TravaEspia()
    monkeypatch.setattr(embeddings, "_TRAVA_MPS", espia)
    emb = _embedder("mps", ModeloFalso())
    emb(["a"])
    emb.embed_query("b")
    assert espia.adquirida == 2
