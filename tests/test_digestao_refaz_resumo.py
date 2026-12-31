"""Sessao retomada depois do resumo: a transcricao muda, e o resumo tem que acompanhar.

Medido em 22/12/2026: o cliente foi reiniciado as 12:53, o que exportou tres sessoes abertas. Elas seguiram
ate 15:15 e 15:33, o gancho reescreveu as transcricoes no fim, e o resumo continuou sendo o de 12:53:
`pendentes()` tirava da fila, para sempre, toda transcricao que ja tivesse um resumo com `digere:`.
"""
from __future__ import annotations

import os
import re

import pytest

from delegation_core import digestao_vault, historico_vault
from delegation_core.config import Config
from delegation_core.digestao.resumo import REDUZIR


def transcricao(falas: list[str], exportado: str = "2026-12-22T12:53:00") -> str:
    """Como o gancho de fim de sessao escreve (hooks/session_export.py)."""
    linhas = ["---", 'title: "Raw transcript - organizar as pastas da maquina"', "date: 2026-12-22",
              f"exported_at: {exportado}", "session_id: 2e853dc9-1111-2222-3333-444444444444", "cwd: /tmp/x",
              f"messages: {len(falas)}", "type: session-transcript", "---", "", "# Session transcript: 2e853dc9",
              f"*Exported automatically at {exportado[:16].replace('T', ' ')} (session started 2026-12-22)*  ",
              "*Working directory: `/tmp/x`*", "", "> This is a verbatim raw transcript.", "", "---", ""]
    for i, fala in enumerate(falas):
        linhas += [f"### {'You' if i % 2 == 0 else 'Claude'} *(2026-12-22 12:{i:02d})*", "", fala, "", "---", ""]
    return "\n".join(linhas)


ANTES = ["organize a pasta Documents", "Movi 40 arquivos para Documents/Arquivo."]
DEPOIS = ANTES + ["agora a pasta Downloads", "Movi 12 instaladores para Downloads/Instaladores."]


def modelo(system, prompt):
    """O map conta as falas do pedaco, o reduce repete o que recebeu: o resumo diz o que foi lido."""
    if system == REDUZIR:
        return "## Resumo\n" + prompt.strip()
    return f"- DONE: {len(re.findall(r'^### ', prompt, re.M))} falas lidas"


class _Vault:
    def __init__(self, cfg):
        self.cfg = cfg
        self.indexadas = []

    def index_note(self, texto, meta):
        self.indexadas.append(meta["path"])
        return True

    def stamp_indexed(self, rel):
        pass


@pytest.fixture
def vault(tmp_path, monkeypatch):
    from delegation_core import notewriter
    monkeypatch.setattr(notewriter, "post_write_links", lambda *a, **k: None)
    monkeypatch.setattr(digestao_vault, "_CONTEUDO_VISTO", {})
    (tmp_path / "Sessions").mkdir()
    v = _Vault(Config(vault_path=str(tmp_path), vault_folders=["Sessions"], engine_mode="local"))
    yield v
    h = historico_vault.abrir(v.cfg)
    if h is not None:
        h.fechar()


def _sessoes(vault):
    return vault.cfg.vault / "Sessions"


def _bruta(vault, falas, exportado="2026-12-22T12:53:00"):
    p = _sessoes(vault) / "transcript-2e853dc9.md"
    p.write_text(transcricao(falas, exportado), encoding="utf-8")
    return p


def _resumos(vault):
    return sorted(p.name for p in _sessoes(vault).glob("*Resumo da sessao*"))


def _pendentes(vault):
    return [p.name for p in digestao_vault.pendentes(vault.cfg)]


def test_assinatura_e_do_que_a_transcricao_diz_e_nao_de_quando_foi_exportada():
    a = digestao_vault.assinatura_do_conteudo(transcricao(ANTES, "2026-12-22T12:53:00"))
    assert re.fullmatch(r"\d+:[0-9a-f]{16}", a)
    # a mesma conversa exportada de novo: muda exported_at, a linha "Exported automatically at" e mais nada
    assert digestao_vault.assinatura_do_conteudo(transcricao(ANTES, "2026-12-22T15:15:00")) == a
    assert digestao_vault.assinatura_do_conteudo(transcricao(DEPOIS, "2026-12-22T15:15:00")) != a
    assert digestao_vault.assinatura_do_conteudo(transcricao([ANTES[0], ANTES[1] + "."])) != a


def test_resumo_novo_leva_a_assinatura_do_conteudo_resumido(vault):
    bruta = _bruta(vault, ANTES)
    r = digestao_vault.digerir(vault, maximo=1, perguntar=modelo)
    texto = (vault.cfg.vault / r["feitos"][0]["resumo"]).read_text(encoding="utf-8")
    assinatura = digestao_vault.assinatura_do_conteudo(bruta.read_text(encoding="utf-8"))
    assert f"digere: transcript-2e853dc9\ndigere_assinatura: {assinatura}\n" in texto
    assert "refeito" not in r["feitos"][0]
    assert _pendentes(vault) == []


def test_sessao_retomada_refaz_o_resumo_no_mesmo_arquivo(vault):
    _bruta(vault, ANTES)
    primeiro = digestao_vault.digerir(vault, maximo=1, perguntar=modelo)["feitos"][0]["resumo"]
    assert "2 falas lidas" in (vault.cfg.vault / primeiro).read_text(encoding="utf-8")
    assert _pendentes(vault) == []

    bruta = _bruta(vault, DEPOIS, exportado="2026-12-22T15:15:00")   # o gancho reescreve a transcricao inteira
    assert _pendentes(vault) == ["transcript-2e853dc9.md"]
    r = digestao_vault.digerir(vault, maximo=1, perguntar=modelo)

    assert r["feitos"][0]["resumo"] == primeiro and r["feitos"][0]["refeito"] is True
    assert _resumos(vault) == [primeiro.split("/")[-1]], "o resumo refeito virou uma segunda nota"
    texto = (vault.cfg.vault / primeiro).read_text(encoding="utf-8")
    assert "4 falas lidas" in texto and "2 falas lidas" not in texto
    assert f"digere_assinatura: {digestao_vault.assinatura_do_conteudo(bruta.read_text(encoding='utf-8'))}\n" in texto
    assert vault.indexadas == [primeiro, primeiro]                    # o indice recebe o texto novo no mesmo caminho
    assert not list(_sessoes(vault).glob("*.tmp"))
    assert _pendentes(vault) == []


def test_versao_anterior_do_resumo_fica_no_historico_das_notas(vault):
    _bruta(vault, ANTES)
    rel = digestao_vault.digerir(vault, maximo=1, perguntar=modelo)["feitos"][0]["resumo"]
    _bruta(vault, DEPOIS, exportado="2026-12-22T15:15:00")
    digestao_vault.digerir(vault, maximo=1, perguntar=modelo)
    h = historico_vault.abrir(vault.cfg)
    versoes = h.versoes(rel)
    assert len(versoes) == 1 and versoes[0]["origem"] == "antes de refazer o resumo"
    assert "2 falas lidas" in h.texto(rel, 1)


def test_reexportar_sem_fala_nova_nao_refaz_o_resumo(vault):
    _bruta(vault, ANTES)
    digestao_vault.digerir(vault, maximo=1, perguntar=modelo)
    bruta = _bruta(vault, ANTES, exportado="2026-12-23T09:00:00")    # outra exportacao da mesma conversa
    depois = bruta.stat().st_mtime_ns + 3_600 * 10**9
    os.utime(bruta, ns=(depois, depois))
    assert _pendentes(vault) == []


def _resumo_antigo(vault, nome: str) -> "os.PathLike":
    """Um resumo de versao anterior: sem assinatura."""
    p = _sessoes(vault) / nome
    p.write_text(f"---\ngerado_por: digestao\ntype: session\ndigere: transcript-2e853dc9\n"
                 'title: "Resumo da sessao - organizar as pastas da maquina"\ndate: 2026-12-22\n---\n\n'
                 "## Resumo\nResumo antigo.\n", encoding="utf-8")
    return p


def _datar(p, segundos: int) -> None:
    t = 1_800_000_000 * 10**9 + segundos * 10**9
    os.utime(p, ns=(t, t))


def test_resumo_sem_assinatura_so_e_refeito_se_a_sessao_foi_exportada_de_novo_depois_dele(vault):
    bruta = _bruta(vault, ANTES)            # exported_at de 22/12/2026
    antigo = _resumo_antigo(vault, "2026-12-22-Resumo da sessao - organizar as pastas da maquina.md")
    _datar(bruta, 0)
    _datar(antigo, 60)                      # resumo escrito em 15/01/2027, depois da exportacao
    assert _pendentes(vault) == []
    # A data do arquivo sozinha nao decide: uma correcao em lote reescreve a transcricao sem a sessao ter
    # continuado (85 de 443 numa instalacao medida em 22/12/2026).
    _datar(bruta, 120)
    assert _pendentes(vault) == []

    _bruta(vault, DEPOIS, exportado="2027-02-01T10:00:00")   # o gancho exportou de novo depois do resumo
    assert _pendentes(vault) == ["transcript-2e853dc9.md"]
    r = digestao_vault.digerir(vault, maximo=1, perguntar=modelo)
    assert r["feitos"][0]["resumo"] == f"Sessions/{antigo.name}" and r["feitos"][0]["refeito"] is True
    texto = antigo.read_text(encoding="utf-8")
    assert "digere_assinatura: " in texto and "Resumo antigo." not in texto
    assert _resumos(vault) == [antigo.name]
    assert _pendentes(vault) == []          # dali em diante vale a assinatura, e nao a data


def test_com_dois_resumos_da_mesma_transcricao_vale_e_e_substituido_o_mais_novo(vault):
    _bruta(vault, ANTES)
    velho = _resumo_antigo(vault, "2026-12-22-Resumo da sessao - organizar as pastas da maquina.md")
    novo = _resumo_antigo(vault, "2026-12-22-Resumo da sessao - organizar as pastas da maquina-2.md")
    _datar(velho, -40 * 86_400)             # 06/12/2026, antes da exportacao: sozinho, seria refeito
    _datar(novo, 120)                       # escrito depois da exportacao
    assert _pendentes(vault) == []

    _bruta(vault, DEPOIS, exportado="2027-02-01T10:00:00")
    assert _pendentes(vault) == ["transcript-2e853dc9.md"]
    r = digestao_vault.digerir(vault, maximo=1, perguntar=modelo)
    assert r["feitos"][0]["resumo"] == f"Sessions/{novo.name}"
    assert "Resumo antigo." in velho.read_text(encoding="utf-8")
    assert _resumos(vault) == sorted([velho.name, novo.name])


LINKS = ["- [[transcript-aaaa1111]]", "- [[2026-12-20-Outra nota|Outra nota]] _(sim: 0.88)_"]


def test_ligar_a_transcricao_a_outras_notas_nao_refaz_o_resumo(vault):
    """Em 31/12/2026 um passe de ligacao deixou 12 de 64 resumos na fila sem nenhuma fala nova."""
    from delegation_core.linker import add_related_links

    bruta = _bruta(vault, ANTES)
    digestao_vault.digerir(vault, maximo=5, perguntar=modelo)
    for link in LINKS:  # um por passe: o primeiro cria a secao, o segundo entra na lista
        bruta.write_text(add_related_links(bruta.read_text(encoding="utf-8"), [link]), encoding="utf-8")
        assert link in bruta.read_text(encoding="utf-8")
        assert _pendentes(vault) == []


def test_fala_nova_numa_transcricao_ligada_refaz_o_resumo(vault):
    from delegation_core.linker import add_related_links

    bruta = _bruta(vault, ANTES)
    bruta.write_text(add_related_links(bruta.read_text(encoding="utf-8"), LINKS), encoding="utf-8")
    digestao_vault.digerir(vault, maximo=5, perguntar=modelo)
    assert _pendentes(vault) == []
    bruta.write_text(add_related_links(transcricao(DEPOIS), LINKS), encoding="utf-8")
    assert _pendentes(vault) == [bruta.name]


@pytest.mark.parametrize("dita", [
    "## Related\n- ver o contrato",                       # lista comum
    "## Related\n- ver o contrato  \n  com o anexo  ",     # espaco no fim da linha, que a ligacao corta
    "falta a secao\n\n## Related",                        # so o titulo
    "### Related\n\ntexto corrido abaixo",                # linha vazia e texto
    "## Related\n1. primeiro\n2. segundo",
    "## Related\n- [[Alfa]]",                             # wikilink dito
    "veja:\n```\n## Related\n- [[exemplo]]\n```",         # exemplo em codigo: a ligacao cria outra no fim
])
def test_ligar_a_transcricao_em_que_related_foi_dito_nao_muda_a_assinatura(dita):
    from delegation_core.linker import add_related_links

    a = digestao_vault.assinatura_do_conteudo
    for falas in (["mostre a nota", dita], ["mostre a nota", dita, "certo"]):
        crua = texto = transcricao(falas)
        for link in LINKS + ["- [[transcript-bbbb2222]] _(sim: 0.7)_"]:
            texto = add_related_links(texto, [link])
            assert link in texto and a(texto) == a(crua)
        # a conversa que segue conta, mesmo quando a fala nova e so uma lista de wikilinks
        for nova in ("mais uma pergunta", "## Related\n- [[Beta]]"):
            assert a(transcricao(falas + [nova])) != a(crua)


def test_crase_no_titulo_da_nota_nao_troca_a_secao_que_a_ligacao_usa():
    """A ligacao procura a secao na nota inteira: o bloco de codigo que o titulo abre esconde a primeira."""
    from delegation_core.linker import add_related_links

    crua = transcricao(["mostre", "## Related\n```\n## Related"]).replace("organizar as pastas da maquina", "x ```")
    ligada = add_related_links(crua, LINKS)
    assert ligada != crua
    assert digestao_vault.assinatura_do_conteudo(ligada) == digestao_vault.assinatura_do_conteudo(crua)


def test_texto_da_lista_related_que_a_ligacao_nao_escreve_segue_contando():
    a = digestao_vault.assinatura_do_conteudo
    base = transcricao(["mostre", "## Related\n- ver o contrato"])
    for outra in ("## Related\n- ver a proposta", "## Related\n- ver o contrato\n- [[Alfa]] decidida ontem",
                  "## Related\n- ver o contrato\n\n[[Alfa]]", "- ver o contrato"):
        assert a(transcricao(["mostre", outra])) != a(base), outra


def test_related_dito_na_conversa_segue_contando():
    a = digestao_vault.assinatura_do_conteudo
    base = transcricao(["mostre a nota", "## Related\nnada ligado ainda"])
    assert a(base) != a(transcricao(["mostre a nota", "## Related\noutra coisa"]))
    assert a(base) != a(transcricao(["mostre a nota", "nada ligado ainda"]))


def test_resumo_com_a_assinatura_antiga_de_transcricao_ja_ligada_nao_e_refeito(vault):
    """Resumido por versao anterior quando a lista ja estava na transcricao: a assinatura gravada a inclui."""
    import hashlib

    from delegation_core.digestao.resumo import corpo
    from delegation_core.linker import add_related_links

    bruta = _bruta(vault, ANTES)
    texto = add_related_links(bruta.read_text(encoding="utf-8"), LINKS)
    bruta.write_text(texto, encoding="utf-8")
    digestao_vault.digerir(vault, maximo=5, perguntar=modelo)
    miolo = re.sub(r"(?m)^\*Exported automatically at [^\n]*\n", "", corpo(texto), count=1)
    antiga = f"{len(miolo)}:{hashlib.sha256(miolo.encode()).hexdigest()[:16]}"
    [resumo] = [p for p in _sessoes(vault).iterdir() if p != bruta]
    resumo.write_text(re.sub(r"digere_assinatura: \S+", f"digere_assinatura: {antiga}",
                             resumo.read_text(encoding="utf-8")), encoding="utf-8")
    assert antiga != digestao_vault.assinatura_do_conteudo(texto)
    assert _pendentes(vault) == []
