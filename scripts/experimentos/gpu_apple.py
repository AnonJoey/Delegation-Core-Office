"""Experimento: o que derruba o daemon na GPU da Apple, e o que a correcao muda.

Hipoteses (04/12/2026), de um Mac que caiu tres vezes com falha de Metal
dentro do PyTorch:

  H1  duas threads usando o mesmo modelo no MPS ao mesmo tempo derrubam o
      processo (ou corrompem vetores sem derrubar);
  H2  a trava `embeddings._TRAVA_MPS` impede isso;
  H3  o boletim das 07h13 e o gatilho: ele grava uma nota (embedding no MPS)
      enquanto a rotina das 7h grava centenas de partes e as sessoes buscam.

E mede o custo da correcao do reordenador: quanto leva uma busca com o
reordenador na CPU de um Mac com chip da Apple, contra o MPS.

Cada tentativa roda num processo filho: uma falha de Metal mata o filho, e o
pai registra o codigo de saida (sinal negativo = abort) e o fim do stderr.

Uso: python scripts/experimentos/gpu_apple.py [--modelo M] [--segundos S] [--repeticoes N]

Num Mac de verdade, com o daemon no ar, rodar com o Python do proprio daemon:
  ~/.delegation_core/venv/bin/python <checkout>/scripts/experimentos/gpu_apple.py
Leva uns 15 a 25 minutos, so le e escreve em pastas temporarias e no arquivo
de --saida, e nada sai da maquina. Uma queda de Metal mata so a tentativa.

Resultado na CI do GitHub (04/12/2026, macOS 15 virtual, M1 de 3 nucleos): o
PyTorch recusa a GPU virtual ("Apple Paravirtual device that does not support
Metal 2.0"), entao H1 a H3 nao puderam ser testadas la. O reordenador na CPU
levou 58,5 s por busca (mediana, 30 x 2.000), 88 s na primeira com a carga.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

TEXTO = ("A reuniao de hoje tratou do orcamento da fase dois, do cronograma do cliente e das "
         "pendencias de integracao com o sistema de faturamento. ") * 20


def ambiente() -> dict:
    import torch
    info = {"python": sys.version.split()[0], "torch": torch.__version__, "maquina": platform.machine(),
            "sistema": platform.platform(), "mps_disponivel": bool(torch.backends.mps.is_available()),
            "mps_compilado": bool(torch.backends.mps.is_built())}
    try:
        info["chip"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                                      text=True, timeout=5).stdout.strip()
        info["memoria_gb"] = round(int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                                                      text=True, timeout=5).stdout) / 2**30, 1)
    except Exception:
        pass
    return info


# ── filhos ──────────────────────────────────────────────────────────────────

def _sem_trava():
    """O caminho do master: encode direto, sem a trava (desliga a do ramo)."""
    from delegation_core import embeddings
    embeddings._com_trava = lambda dispositivo, fn, *a, **k: fn(*a, **k)


def filho_e1(modelo: str, dispositivo: str, trava: bool, segundos: float) -> dict:
    """Tres threads no mesmo embedder: rotina (lotes grandes), boletim (uma nota), busca (consultas)."""
    import numpy as np
    from delegation_core.embeddings import EmbedderSentenceTransformer
    if not trava:
        _sem_trava()
    emb = EmbedderSentenceTransformer(modelo, device=dispositivo, max_seq_length=1024 if "m3" in modelo else 512)
    ref = emb(["referencia fixa para conferir corrupcao"])[0]
    cont = {"rotina": 0, "boletim": 0, "busca": 0, "vetores_divergentes": 0, "erros": []}
    fim = time.monotonic() + segundos

    def laco(nome, textos):
        while time.monotonic() < fim:
            try:
                v = emb(textos + ["referencia fixa para conferir corrupcao"])[-1]
                if float(np.dot(v, ref)) < 0.999:
                    cont["vetores_divergentes"] += 1
                cont[nome] += 1
            except Exception as e:
                cont["erros"].append(f"{nome}: {type(e).__name__}: {str(e)[:160]}")
                if len(cont["erros"]) > 20:
                    return

    ts = [threading.Thread(target=laco, args=("rotina", [TEXTO + str(i) for i in range(16)])),
          threading.Thread(target=laco, args=("boletim", ["Boletim do dia: 3 notas mudaram, 1 alerta aberto."])),
          threading.Thread(target=laco, args=("busca", ["orcamento da fase dois"]))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return cont


def filho_e2(modelo: str, dispositivo: str, trava: bool, segundos: float) -> dict:
    """O fluxo real do pacote: rotina gravando partes, boletim e busca, num vault de teste."""
    from delegation_core import boletim
    from delegation_core.config import Config
    from delegation_core.notewriter import create_note
    from delegation_core.vault import VaultManager
    if not trava:
        _sem_trava()
    raiz = Path(tempfile.mkdtemp(prefix="vault-exp-"))
    for p in ("Sessions", "Decisions"):
        (raiz / p).mkdir()
    cfg = Config(vault_path=str(raiz), vault_folders=["Sessions", "Decisions"], bge_model=modelo,
                 embed_device=dispositivo)
    vault = VaultManager(cfg)
    for i in range(20):
        create_note(vault, "Decisions", f"Decisao {i}", f"# Decisao {i}\n\n{TEXTO[:1500]} {i}")
    conf = Path(tempfile.mkdtemp(prefix="conf-exp-"))
    cont = {"rotina": 0, "boletim": 0, "busca": 0, "erros": []}
    fim = time.monotonic() + segundos

    def rotina():
        i = 0
        while time.monotonic() < fim:
            try:
                create_note(vault, "Sessions", f"transcript parte {i:03d}", f"# Parte {i}\n\n{TEXTO} {i}")
                cont["rotina"] += 1
            except Exception as e:
                cont["erros"].append(f"rotina: {type(e).__name__}: {str(e)[:160]}")
            i += 1

    def bolet():
        # o boletim de verdade junta os fatos e grava UMA nota; aqui ele grava a
        # nota a cada volta, para a gravacao dele cruzar com a rotina e a busca
        n = 0
        while time.monotonic() < fim:
            try:
                r = boletim.gerar(vault, conf, None, horas=24)
                if not r.get("nota"):
                    create_note(vault, "Sessions", f"Boletim {n}", f"# Boletim {n}\n\n{json.dumps(r)}\n\n{TEXTO[:800]}")
                n += 1
                cont["boletim"] += 1
            except Exception as e:
                cont["erros"].append(f"boletim: {type(e).__name__}: {str(e)[:160]}")
                time.sleep(0.5)

    def busca():
        while time.monotonic() < fim:
            try:
                vault.search("orcamento da fase dois", limit=5)
                cont["busca"] += 1
            except Exception as e:
                cont["erros"].append(f"busca: {type(e).__name__}: {str(e)[:160]}")

    ts = [threading.Thread(target=f) for f in (rotina, bolet, busca)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    cont["erros"] = cont["erros"][:10]
    return cont


def filho_e3(dispositivo: str, n: int = 20, caracteres: int = 2000) -> dict:
    """Uma busca: o reordenador pontua n candidatos (padrao do daemon: 20 de 2.000 caracteres)."""
    from delegation_core.ranqueamento.rerank import CrossEncoderReordenador
    r = CrossEncoderReordenador(dispositivo=dispositivo, max_caracteres=caracteres)
    docs = [TEXTO[:caracteres] + f" variante {i}" for i in range(n)]
    t0 = time.perf_counter()
    r.pontuar("orcamento da fase dois do cliente", docs)
    carga = time.perf_counter() - t0
    tempos = []
    for _ in range(5):
        t0 = time.perf_counter()
        r.pontuar("orcamento da fase dois do cliente", docs)
        tempos.append(time.perf_counter() - t0)
    return {"primeira_com_carga_s": round(carga, 2), "mediana_s": round(statistics.median(tempos), 2),
            "tempos_s": [round(t, 2) for t in tempos]}


# ── pai ─────────────────────────────────────────────────────────────────────

def rodar_filho(args: list[str], prazo: float) -> dict:
    t0 = time.monotonic()
    # Cada filho roda com uma pasta pessoal temporaria: o vault de teste do E2
    # nunca toca a configuracao nem o indice de verdade. O cache de modelos
    # continua o real, para nao baixar 2 GB de novo.
    env = dict(os.environ)
    env.setdefault("HF_HOME", str(Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface")))
    env["HOME"] = tempfile.mkdtemp(prefix="home-exp-")
    try:
        p = subprocess.run([sys.executable, __file__, "_filho", *args], capture_output=True, text=True,
                           timeout=prazo, env=env)
        rc, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        rc, out, err = "timeout", (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), ""
    linha = next((l for l in reversed(out.splitlines()) if l.startswith("RESULTADO ")), None)
    marcas = [l for l in err.splitlines() if any(m in l for m in ("MTL", "Metal", "assert", "Assert", "mps", "MPS",
                                                                   "abort", "Abort", "Fatal", "error:"))]
    return {"args": args, "rc": rc, "duracao_s": round(time.monotonic() - t0, 1),
            "resultado": json.loads(linha[len("RESULTADO "):]) if linha else None,
            "stderr_marcas": marcas[-12:], "stderr_fim": err.strip().splitlines()[-6:] if err.strip() else []}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelo", default="BAAI/bge-m3")
    ap.add_argument("--segundos", type=float, default=60)
    ap.add_argument("--repeticoes", type=int, default=3)
    ap.add_argument("--saida", default="resultado-gpu-apple.json")
    ap.add_argument("--so", default="e1,e2,e3")
    a = ap.parse_args()
    env = ambiente()
    print("AMBIENTE", json.dumps(env), flush=True)
    gpu = "mps" if env["mps_disponivel"] else None
    res = {"ambiente": env, "e1": [], "e2": [], "e3": {}}
    so = set(a.so.split(","))
    prazo = a.segundos + 600
    if "e1" in so:
        casos = ([("mps", False), ("mps", True)] if gpu else []) + [("cpu", False)]
        for rep in range(a.repeticoes):
            for disp, trava in casos:
                r = rodar_filho(["e1", a.modelo, disp, "1" if trava else "0", str(a.segundos)], prazo)
                r.update(experimento="E1", dispositivo=disp, trava=trava, repeticao=rep)
                print("E1", json.dumps(r), flush=True)
                res["e1"].append(r)
    if "e2" in so:
        casos = ([("mps", False), ("mps", True)] if gpu else [("cpu", False)])
        for rep in range(a.repeticoes):
            for disp, trava in casos:
                r = rodar_filho(["e2", a.modelo, disp, "1" if trava else "0", str(a.segundos)], prazo)
                r.update(experimento="E2", dispositivo=disp, trava=trava, repeticao=rep)
                print("E2", json.dumps(r), flush=True)
                res["e2"].append(r)
    if "e3" in so:
        perfis = [("cpu", 20, 2000), ("cpu", 10, 1000)] + ([("mps", 20, 2000)] if gpu else [])
        for disp, n, c in perfis:
            r = rodar_filho(["e3", disp, str(n), str(c)], 900)
            chave = f"{disp} {n}x{c}"
            print("E3", chave, json.dumps(r), flush=True)
            res["e3"][chave] = r
    Path(a.saida).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print("\nRESUMO")
    for nome in ("e1", "e2"):
        for r in res[nome]:
            rr = r["resultado"] or {}
            print(f"{nome.upper()} {r['dispositivo']:>3} trava={'sim' if r['trava'] else 'nao'} rep={r['repeticao']} "
                  f"rc={r['rc']} contagens={ {k: v for k, v in rr.items() if k != 'erros'} } "
                  f"erros={len(rr.get('erros', []))} marcas={r['stderr_marcas'][-2:]}")
    for disp, r in res["e3"].items():
        print(f"E3 reordenador {disp}: rc={r['rc']} {r['resultado']}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "_filho":
        exp = sys.argv[2]
        if exp == "e1":
            out = filho_e1(sys.argv[3], sys.argv[4], sys.argv[5] == "1", float(sys.argv[6]))
        elif exp == "e2":
            out = filho_e2(sys.argv[3], sys.argv[4], sys.argv[5] == "1", float(sys.argv[6]))
        else:
            out = filho_e3(sys.argv[3], int(sys.argv[4]), int(sys.argv[5]))
        print("RESULTADO " + json.dumps(out), flush=True)
    else:
        main()
