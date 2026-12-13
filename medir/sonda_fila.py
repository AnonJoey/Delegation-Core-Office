"""Sonda de medicao (ramo medir/, nao vai para o master).

O que connect() faz quando a fila de listen() esta cheia e ninguem chama accept():
conexoes em sequencia, prazo de 0,25 s (o TEMPO_CONEXAO do cliente fino), por fila.
"""
import json
import platform
import socket
import time


def rodada(fila, n=30, prazo=0.25):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(fila)
    porta = srv.getsockname()[1]
    abertas, res = [], []
    for _ in range(n):
        t0 = time.perf_counter()
        try:
            c = socket.create_connection(("127.0.0.1", porta), timeout=prazo)
            abertas.append(c)
            res.append(["ok", None])
        except ConnectionRefusedError as e:
            res.append(["recusada", getattr(e, "winerror", None) or e.errno])
        except (socket.timeout, TimeoutError):
            res.append(["prazo", None])
        except OSError as e:
            res.append([f"outro:{type(e).__name__}", getattr(e, "winerror", None) or e.errno])
        res[-1].append(round(time.perf_counter() - t0, 4))
    for c in abertas:
        c.close()
    srv.close()
    resumo = {}
    for tipo, cod, dt in res:
        chave = f"{tipo}:{cod}" if cod is not None else tipo
        r = resumo.setdefault(chave, {"n": 0, "maior_s": 0.0})
        r["n"] += 1
        r["maior_s"] = max(r["maior_s"], dt)
    return resumo


if __name__ == "__main__":
    for fila in (5, socket.SOMAXCONN):
        for i in range(3):
            print("SONDA", json.dumps({"sistema": platform.system(), "fila": fila, "rodada": i,
                                       "resultado": rodada(fila)}, sort_keys=True), flush=True)
