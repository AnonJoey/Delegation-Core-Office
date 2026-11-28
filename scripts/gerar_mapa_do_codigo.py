#!/usr/bin/env python3
"""Gera dashboard/src/grimstone/dados/codigo.json: o mapa do codigo que o Observatorio mostra.

O arquivo responde, com numeros lidos do proprio repositorio, a tres perguntas:

- de onde veio cada parte (as origens de `THIRD_PARTY_LICENSES/README.md` e o que e autoral);
- quanto codigo ha em cada modulo de `src/delegation_core`;
- quais ferramentas MCP existem, em que arquivo e de que classe (leitura, escrita, destrutiva).

Nada aqui importa o pacote: tudo e lido por texto e por AST, para o gerador rodar em qualquer maquina
com Python, sem instalar dependencia. Um teste falha quando o arquivo guardado deixa de bater com o que
o gerador produz.

Uso: python3 scripts/gerar_mapa_do_codigo.py [--conferir]
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PACOTE = RAIZ / "src" / "delegation_core"
DESTINO = RAIZ / "dashboard" / "src" / "grimstone" / "dados" / "codigo.json"
BIBLIOTECA = RAIZ / "dashboard" / "src" / "grimstone" / "dados" / "biblioteca.json"
TERCEIROS = RAIZ / "THIRD_PARTY_LICENSES" / "README.md"


def linhas_de_codigo(arquivo: Path) -> int:
    """Linhas nao vazias. Conta comentario e docstring: e o tamanho do que alguem precisa ler."""
    try:
        return sum(1 for linha in arquivo.read_text(encoding="utf-8", errors="replace").splitlines() if linha.strip())
    except OSError:
        return 0


def _expandir_chaves(caminho: str) -> list[str]:
    """`a/{b,c}/` vira `a/b/` e `a/c/`."""
    m = re.search(r"\{([^{}]+)\}", caminho)
    if not m:
        return [caminho]
    saida = []
    for opcao in m.group(1).split(","):
        saida += _expandir_chaves(caminho[:m.start()] + opcao.strip() + caminho[m.end():])
    return saida


def _relativo_ao_pacote(caminho: str) -> str:
    caminho = caminho.strip().removeprefix("src/delegation_core/")
    return caminho


def origens() -> list[dict]:
    """Uma origem por titulo `## Nome (`caminho`, ...)` do arquivo de terceiros."""
    if not TERCEIROS.exists():
        return []
    texto = TERCEIROS.read_text(encoding="utf-8")
    partes = re.split(r"(?m)^## ", texto)[1:]
    saida = []
    for parte in partes:
        titulo, _, corpo = parte.partition("\n")
        nome = titulo.split("(", 1)[0].strip()
        caminhos = []
        for bruto in re.findall(r"`([^`]+)`", titulo):
            caminhos += [_relativo_ao_pacote(c) for c in _expandir_chaves(bruto)]
        licencas = []
        for rotulo, padrao in (("Apache-2.0", r"Apache License,? (?:Version )?2\.0|Apache-2\.0"), ("MIT", r"\bMIT\b")):
            if re.search(padrao, corpo):
                licencas.append(rotulo)
        link = re.search(r"https://github\.com/[\w.-]+/[\w.-]+", corpo)
        modo = []
        for rotulo, padrao in (("vendorizado", r"\bvendored\b"), ("copiado", r"copied verbatim"), ("portado", r"\b[Pp]ort(?:ed|s)?\b")):
            if re.search(padrao, corpo):
                modo.append(rotulo)
        medida = re.search(r"(\d[\d,.]* of \d[\d,.]* [^.;]{0,60}identical|\d[\d,.]* (?:cases|casos)[^.;]{0,60})", corpo)
        saida.append({
            "id": re.sub(r"[^a-z0-9]+", "-", nome.lower()).strip("-"),
            "nome": nome,
            "caminhos": caminhos,
            "licencas": licencas,
            "upstream": link.group(0).rstrip(".") if link else "",
            "modo": modo,
            "paridade": " ".join(medida.group(0).split()) if medida else "",
        })
    return saida


def _dono(caminho_rel: str, origs: list[dict]) -> str:
    """Id da origem que cobre este arquivo do pacote, ou `autoral`."""
    for o in origs:
        for c in o["caminhos"]:
            if c.endswith("/"):
                if caminho_rel.startswith(c):
                    return o["id"]
            elif caminho_rel == c:
                return o["id"]
    return "autoral"


def modulos(origs: list[dict]) -> list[dict]:
    """Cada pasta do pacote e um modulo; os arquivos soltos da raiz formam o modulo `nucleo`."""
    grupos: dict[str, dict] = {}
    for arquivo in sorted(PACOTE.rglob("*")):
        if not arquivo.is_file() or "__pycache__" in arquivo.parts:
            continue
        if arquivo.suffix not in (".py", ".toml", ".rs", ".cpp", ".json", ".md"):
            continue
        rel = arquivo.relative_to(PACOTE).as_posix()
        nome = rel.split("/", 1)[0] if "/" in rel else "nucleo"
        g = grupos.setdefault(nome, {"nome": nome, "caminho": (nome + "/") if nome != "nucleo" else "",
                                     "arquivos": 0, "linhas": 0, "por_origem": {}})
        if arquivo.suffix in (".py", ".rs", ".cpp"):
            n = linhas_de_codigo(arquivo)
            g["arquivos"] += 1
            g["linhas"] += n
            dono = _dono(rel, origs)
            g["por_origem"][dono] = g["por_origem"].get(dono, 0) + n
        elif arquivo.suffix == ".toml" and _dono(rel, origs) != "autoral":
            dono = _dono(rel, origs)
            g["por_origem"].setdefault(dono, 0)
    saida = []
    for g in grupos.values():
        if not g["arquivos"]:
            continue
        g["origem"] = max(g["por_origem"], key=lambda k: g["por_origem"][k]) if g["por_origem"] else "autoral"
        g["por_origem"] = dict(sorted(g["por_origem"].items()))
        saida.append(g)
    return sorted(saida, key=lambda g: (-g["linhas"], g["nome"]))


def _conjunto_literal(arquivo: Path, nome: str) -> set[str]:
    """As strings de `NOME = frozenset({...})` ou `NOME = {...}`, lidas por AST. Vazio se nao for literal."""
    try:
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    for no in arvore.body:
        alvos = no.targets if isinstance(no, ast.Assign) else [no.target] if isinstance(no, ast.AnnAssign) else []
        if not any(isinstance(a, ast.Name) and a.id == nome for a in alvos) or no.value is None:
            continue
        return {c.value for c in ast.walk(no.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)}
    return set()


def ferramentas() -> list[dict]:
    """Toda funcao decorada com `mcp.tool`, com o arquivo, a classe e a primeira linha da docstring."""
    leitura = _conjunto_literal(PACOTE / "escopos.py", "LEITURA")
    destrutivas = _conjunto_literal(PACOTE / "governanca" / "politica.py", "DESTRUTIVAS")
    saida = []
    for arquivo in sorted(PACOTE.rglob("*.py")):
        if "__pycache__" in arquivo.parts:
            continue
        try:
            texto = arquivo.read_text(encoding="utf-8")
        except OSError:
            continue
        if "mcp.tool" not in texto:
            continue
        try:
            arvore = ast.parse(texto)
        except SyntaxError:
            continue
        for no in ast.walk(arvore):
            if not isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not any("mcp.tool" in ast.unparse(d) for d in no.decorator_list):
                continue
            doc = (ast.get_docstring(no) or "").strip().splitlines()
            classe = "destrutiva" if no.name in destrutivas else "leitura" if no.name in leitura else "escrita"
            saida.append({"nome": no.name, "arquivo": arquivo.relative_to(PACOTE).as_posix(), "classe": classe,
                          "resumo": doc[0].strip()[:160] if doc else ""})
    return sorted(saida, key=lambda f: f["nome"])


def _versao() -> str:
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', (RAIZ / "pyproject.toml").read_text(encoding="utf-8"))
    return m.group(1) if m else ""


def _testes() -> dict:
    arquivos = sorted((RAIZ / "tests").glob("test_*.py"))
    funcoes = sum(len(re.findall(r"(?m)^\s*(?:async )?def test_", a.read_text(encoding="utf-8", errors="replace")))
                  for a in arquivos)
    return {"arquivos": len(arquivos), "funcoes": funcoes}


def biblioteca(origs: list[dict]) -> list[dict]:
    """A estante de repositorios de referencia, com a marca de quais ja tem codigo neste repositorio."""
    if not BIBLIOTECA.exists():
        return []
    dados = json.loads(BIBLIOTECA.read_text(encoding="utf-8"))
    no_repo = {o["nome"].lower() for o in origs} | {o["id"] for o in origs}
    saida = []
    for cat in dados.get("categorias", []):
        repos = [{"nome": r, "aqui": r.lower() in no_repo} for r in cat.get("repos", [])]
        saida.append({"categoria": cat["categoria"], "descricao": cat.get("descricao", ""), "repos": repos})
    return saida


def montar() -> dict:
    origs = origens()
    mods = modulos(origs)
    ferrs = ferramentas()
    por_origem: dict[str, int] = {}
    for m in mods:
        for dono, n in m["por_origem"].items():
            por_origem[dono] = por_origem.get(dono, 0) + n
    for o in origs:
        o["linhas"] = por_origem.get(o["id"], 0)
        o["modulos"] = [m["nome"] for m in mods if o["id"] in m["por_origem"]]
    total = sum(m["linhas"] for m in mods)
    return {
        "versao": _versao(),
        "totais": {
            "linhas": total,
            "linhas_autorais": por_origem.get("autoral", 0),
            "modulos": len(mods),
            "arquivos": sum(m["arquivos"] for m in mods),
            "ferramentas": len(ferrs),
            "ferramentas_por_classe": {c: sum(1 for f in ferrs if f["classe"] == c)
                                       for c in ("leitura", "escrita", "destrutiva")},
            "testes": _testes(),
        },
        "origens": origs,
        "modulos": mods,
        "ferramentas": ferrs,
        "biblioteca": biblioteca(origs),
    }


def serializar(dados: dict) -> str:
    return json.dumps(dados, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main() -> int:
    novo = serializar(montar())
    if "--conferir" in sys.argv:
        atual = DESTINO.read_text(encoding="utf-8") if DESTINO.exists() else ""
        if atual != novo:
            print("codigo.json esta desatualizado: rode python3 scripts/gerar_mapa_do_codigo.py", file=sys.stderr)
            return 1
        return 0
    DESTINO.parent.mkdir(parents=True, exist_ok=True)
    DESTINO.write_text(novo, encoding="utf-8")
    d = json.loads(novo)["totais"]
    print(f"{DESTINO.relative_to(RAIZ)}: {d['modulos']} modulos, {d['linhas']} linhas, {d['ferramentas']} ferramentas")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
