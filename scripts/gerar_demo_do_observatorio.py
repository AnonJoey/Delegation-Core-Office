#!/usr/bin/env python3
"""Gera dashboard/src/grimstone/dados/demo.json: um vault inventado para ver o Observatorio sem daemon.

So entra quando a pagina e aberta com `?demo`. Nada aqui vem de um vault de verdade: os titulos sao montados
de listas fixas e as ligacoes saem de um gerador com semente, entao o arquivo e sempre o mesmo.

Uso: python3 scripts/gerar_demo_do_observatorio.py
"""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
DESTINO = RAIZ / "dashboard" / "src" / "grimstone" / "dados" / "demo.json"

PASTAS = {
    "Decisions": (46, ["Decisao: {a} em {b}", "Por que {a} e nao {b}", "Escolha de {a} para {b}"]),
    "Fixes": (58, ["Correcao: {a} quebrava {b}", "{a} travava com {b}", "Falha de {a} depois de {b}"]),
    "Projects": (34, ["Projeto {a}", "Estado do projeto {a}", "Plano de {a} com {b}"]),
    "Procedures": (22, ["Como fazer {a}", "Passo a passo de {a}", "Rotina de {a}"]),
    "Reference": (64, ["Notas sobre {a}", "Leitura: {a} e {b}", "Comparacao entre {a} e {b}"]),
    "Sessions": (72, ["Sessao: {a}", "Resumo da sessao sobre {a}", "Sessao de {a} e {b}"]),
    "Infrastructure": (18, ["Servidor: {a}", "Rede e {a}", "Configuracao de {a}"]),
    "Tools": (16, ["Ferramenta {a}", "Uso de {a} com {b}"]),
}
TERMOS = ["indice SQLite", "embeddings", "grafo de codigo", "compressao de saida", "fila local", "reindexacao",
          "daemon", "painel", "hook de sessao", "busca hibrida", "reordenador", "backup", "instalador do Windows",
          "modelo local", "cache KV", "proxy", "politica de ferramentas", "redacao de segredo", "agenda", "alertas",
          "notas duplicadas", "frontmatter", "wikilinks", "migracao", "testes de mutacao", "oraculo", "licencas",
          "relatorio semanal", "linha do tempo", "memoria de longo prazo", "sandbox", "telemetria"]
CORPOS = [
    "## Resumo\n\nNota de demonstracao. O texto e inventado e serve so para mostrar como uma nota aparece na lente.\n\n## O que foi medido\n\n- antes: 12 de 40 casos passavam\n- depois: 40 de 40\n- limite: medido em uma maquina so\n\n## Proximo passo\n\nRepetir a medicao com dado real antes de afirmar a causa.",
    "## Decisao\n\nFicou a opcao mais simples, porque a outra pedia um servico a mais rodando.\n\n> O que nao foi medido nao entra como fato.\n\n## Como desfazer\n\n1. voltar a configuracao anterior\n2. reiniciar o daemon\n3. conferir com `delegation-core doctor`",
    "## Contexto\n\nTexto de exemplo com `codigo em linha`, **destaque** e uma lista.\n\n```\ndelegation-core status\n```\n\n## Limites\n\n- so Linux\n- amostra pequena",
]


def main() -> int:
    r = random.Random(20261128)
    inicio = date(2026, 4, 2)
    nos, vistos = [], set()
    for pasta, (quantos, moldes) in PASTAS.items():
        for _ in range(quantos):
            for _tentativa in range(40):
                a, b = r.sample(TERMOS, 2)
                titulo = r.choice(moldes).format(a=a, b=b)
                if titulo not in vistos:
                    break
            vistos.add(titulo)
            dia = inicio + timedelta(days=int(r.betavariate(2.2, 1.3) * 238))
            stem = f"{dia.isoformat()}-{titulo.replace(':', '').replace(' ', '-')}"
            nos.append({"id": stem.lower(), "title": titulo, "folder": pasta, "path": f"{pasta}/{stem}.md"})
    nos.sort(key=lambda n: n["path"].split("/")[1])
    arestas, vistas = [], set()
    grau = [1] * len(nos)
    for i, n in enumerate(nos):
        if i == 0:
            continue
        for _ in range(r.choice([0, 1, 1, 1, 2, 2, 3])):
            # Ligacao preferencial: quem ja tem muitas ligacoes ganha mais; e a mesma pasta puxa um pouco.
            pesos = [grau[j] * (2.2 if nos[j]["folder"] == n["folder"] else 1.0) for j in range(i)]
            j = r.choices(range(i), weights=pesos)[0]
            if (i, j) in vistas:
                continue
            vistas.add((i, j))
            grau[i] += 1
            grau[j] += 1
            arestas.append({"source": n["id"], "target": nos[j]["id"]})
    pastas = [{"path": p, "name": p, "depth": 0, "count": q} for p, (q, _m) in PASTAS.items()]
    dados = {
        "status": {"version": "demo", "configured": True, "vault_ok": True, "llama_state": "offline", "engine_mode": "agent",
                   "indexed_notes": len(nos), "budget_mode": "normal", "synthesis_enabled": True,
                   "vault_folders": list(PASTAS)},
        "clients": [{"client_name": "claude-code", "client_version": "demo", "tool_calls": 214, "seconds_since_active": 40, "pid": 1},
                    {"client_name": "codex", "client_version": "demo", "tool_calls": 37, "seconds_since_active": 5400, "pid": 2}],
        "directories": pastas,
        "graph": {"nodes": nos, "edges": arestas, "total_nodes": len(nos), "truncated": False, "max_nodes": 1500,
                  "generated_excluded": 0},
        "processes": [
            {"process_id": "proc_demo1", "name": "Migrar o indice para SQLite", "status": "active",
             "steps": [{"done": True}, {"done": True}, {"done": True}, {"done": False}, {"done": False}]},
            {"process_id": "proc_demo2", "name": "Medir a compressao de saida em transcricoes reais", "status": "active",
             "steps": [{"done": True}, {"done": False}, {"done": False}]},
        ],
        "vigia": {"atencao": {"itens": [{"tipo": "dead_paths", "texto": "12 caminhos citados em 7 notas nao existem mais"},
                                         {"tipo": "superseded", "texto": "Uma nota de abril foi substituida por outra de outubro"}]},
                  "alertas": {"abertos": [{"severidade": "info", "mensagem": "processo ativo sem atualizacao ha 14 dias"}],
                              "eventos": []}},
        "corpos": CORPOS,
    }
    DESTINO.write_text(json.dumps(dados, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{DESTINO.relative_to(RAIZ)}: {len(nos)} notas, {len(arestas)} ligacoes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
