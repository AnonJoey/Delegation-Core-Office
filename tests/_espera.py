"""Provar que uma chamada nao esperou um trabalho lento, sem medir tempo de parede.

Um teste que diz "nao esperou" com `time.monotonic() - t0 < 2` falha sem defeito quando a
maquina esta carregada ou o relogio e grosso. No CI do Windows do Office (12/12/2026, run
49021765255), a sincronia da busca deu 1,29 s contra o teto de 1 s, e o codigo estava certo.

Aqui o trabalho lento fica preso ate o teste solta-lo, e o teste pergunta se ele ja saiu:
quem esperou por ele so volta depois que ele sai. O prazo de `PRAZO_S` so corre quando o
codigo espera de fato (a mutacao), e entao o teste falha pela pergunta, nao pelo relogio.
"""
from __future__ import annotations

import threading

#: Quanto o trabalho preso espera ser solto. So se esgota quando o codigo testado espera o
#: trabalho dentro da chamada, que e o defeito que o teste existe para pegar.
PRAZO_S = 30.0


class Preso:
    """Embrulha `original`: cada chamada entra, espera `soltar()`, roda `original` e sai.

    Sem `original`, devolve `retorno`. `ainda_preso()` e verdade enquanto nenhuma chamada saiu.
    """

    def __init__(self, original=None, retorno=None):
        self.original = original
        self.retorno = retorno
        self.entradas = 0
        self.entrou = threading.Event()
        self.saiu = threading.Event()
        self._solta = threading.Event()
        self._trava = threading.Lock()

    def __call__(self, *a, **k):
        with self._trava:
            self.entradas += 1
        self.entrou.set()
        try:
            if not self._solta.wait(PRAZO_S):
                raise AssertionError("o teste nunca soltou o trabalho preso: a chamada esperou por ele")
            return self.original(*a, **k) if self.original is not None else self.retorno
        finally:
            self.saiu.set()

    def soltar(self) -> None:
        self._solta.set()

    def ainda_preso(self) -> bool:
        return not self.saiu.is_set()


class FiosNovos:
    """Os fios que nasceram depois da criacao deste objeto.

    `esperar()` junta todos eles, para o teste contar o que o trabalho de fundo fez depois
    que ele terminou, e nao enquanto ainda pode estar comecando.
    """

    def __init__(self):
        self._antes = set(threading.enumerate())

    def novos(self) -> list[threading.Thread]:
        return [t for t in threading.enumerate() if t not in self._antes and t is not threading.current_thread()]

    def esperar(self, prazo: float = PRAZO_S) -> None:
        for t in self.novos():
            t.join(prazo)
        vivos = [t.name for t in self.novos() if t.is_alive()]
        assert not vivos, f"fios de fundo ainda vivos depois de {prazo} s: {vivos}"
