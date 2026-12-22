"""
test_markitdown_conversores.py — Testes unitários do conversor MarkItDown em Python.
"""

import csv
import pytest
from pathlib import Path
from delegation_core.markitdown import MarkItDown, convert_document, UnsupportedFormatError


def test_convert_text(tmp_path: Path):
    txt_file = tmp_path / "exemplo.txt"
    txt_file.write_text("Linha 1\nLinha 2", encoding="utf-8")
    res = convert_document(txt_file)
    assert "Linha 1" in res
    assert "Linha 2" in res


def test_convert_csv(tmp_path: Path):
    csv_file = tmp_path / "tabela.csv"
    with open(csv_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Nome", "Idade", "Cargo"])
        writer.writerow(["Ana", "30", "Engenheira"])
        writer.writerow(["Bruno", "25", "Analista"])

    res = convert_document(csv_file)
    assert "| Nome | Idade | Cargo |" in res
    assert "| Ana | 30 | Engenheira |" in res
    assert "| Bruno | 25 | Analista |" in res


def test_csv_com_linha_de_titulo_mantem_as_colunas(tmp_path: Path):
    # A primeira linha tem uma celula so ("Relatorio de vendas"): a tabela ficava com UMA coluna e as
    # outras duas de todas as linhas sumiam.
    csv_file = tmp_path / "vendas.csv"
    csv_file.write_text("Relatorio de vendas\nProduto,Qtd,Total\nCaneta,10,25.00\nLapis,3,4.50\n", encoding="utf-8")
    res = convert_document(csv_file)
    assert "| Relatorio de vendas |  |  |" in res
    assert "| --- | --- | --- |" in res
    assert "| Produto | Qtd | Total |" in res
    assert "| Caneta | 10 | 25.00 |" in res and "| Lapis | 3 | 4.50 |" in res


def test_csv_linha_mais_larga_que_o_cabecalho_nao_perde_celula(tmp_path: Path):
    csv_file = tmp_path / "torto.csv"
    csv_file.write_text("a,b\n1,2,3\n4\n", encoding="utf-8")
    res = convert_document(csv_file)
    assert "| a | b |  |" in res and "| 1 | 2 | 3 |" in res and "| 4 |  |  |" in res


def test_csv_escapa_a_barra_vertical_da_celula(tmp_path: Path):
    csv_file = tmp_path / "barra.csv"
    csv_file.write_text("Comando,Uso\n\"a | b\",pipe\n", encoding="utf-8")
    res = convert_document(csv_file)
    assert "| a \\| b | pipe |" in res


def test_convert_html(tmp_path: Path):
    html_file = tmp_path / "pagina.html"
    html_file.write_text("""
    <html>
        <head><title>Página de Teste</title></head>
        <body>
            <h1>Título Principal</h1>
            <p>Parágrafo explicativo sobre o sistema.</p>
            <ul>
                <li>Item 1</li>
                <li>Item 2</li>
            </ul>
        </body>
    </html>
    """, encoding="utf-8")

    res = convert_document(html_file)
    assert "# Título Principal" in res
    assert "Parágrafo explicativo sobre o sistema." in res
    assert "- Item 1" in res


def _html(tmp_path: Path, corpo: str) -> str:
    arq = tmp_path / "pagina.html"
    arq.write_text(f"<html><head><title>T</title></head><body>{corpo}</body></html>", encoding="utf-8")
    return convert_document(arq)


def test_html_tabela_vira_tabela_markdown(tmp_path: Path):
    # "table" estava na lista de tags e nenhum ramo a escrevia: a tabela inteira sumia.
    res = _html(tmp_path, """<p>Antes</p>
        <table><caption>Vendas</caption>
          <thead><tr><th>Produto</th><th>Qtd</th></tr></thead>
          <tbody><tr><td>Caneta</td><td>10</td></tr><tr><td>a | b</td></tr></tbody>
        </table><p>Depois</p>""")
    linhas = res.split("\n")
    assert "| Produto | Qtd |" in linhas, res
    i = linhas.index("| Produto | Qtd |")
    assert linhas[i - 1] == "" and linhas[i + 1:i + 5] == ["| --- | --- |", "| Caneta | 10 |", "| a \\| b |  |", ""]
    assert "Vendas" in res and res.index("Antes") < res.index("Vendas") < res.index("| Produto") < res.index("Depois")


def test_html_texto_em_div_e_h4_nao_somem(tmp_path: Path):
    res = _html(tmp_path, """<div>Texto solto no div, com <b>negrito</b> e <a href="x">link</a>.</div>
        <section><div><span>Outro bloco</span></div></section><h4>Subtitulo</h4><p>Paragrafo</p>""")
    assert "Texto solto no div, com negrito e link ." in res or "Texto solto no div, com negrito e link." in res
    assert "Outro bloco" in res and "#### Subtitulo" in res and "Paragrafo" in res
    assert res.index("Texto solto") < res.index("Outro bloco") < res.index("Subtitulo") < res.index("Paragrafo")


def test_html_lista_aninhada_nao_duplica(tmp_path: Path):
    # O item de fora saia como "- Fruta Maca Pera" e os de dentro de novo, um por linha.
    res = _html(tmp_path, "<ul><li>Fruta<ul><li>Maca</li><li>Pera</li></ul></li><li>Legume</li></ul>")
    itens = [l for l in res.split("\n") if l.lstrip().startswith("- ")]
    assert itens == ["- Fruta", "  - Maca", "  - Pera", "- Legume"]
    assert res.count("Maca") == 1 and res.count("Pera") == 1


def test_html_paragrafo_dentro_de_item_e_de_celula_sai_uma_vez(tmp_path: Path):
    res = _html(tmp_path, "<ul><li><p>Item com paragrafo</p></li></ul>"
                          "<table><tr><td><p>Celula</p></td></tr></table>")
    assert res.count("Item com paragrafo") == 1 and "- Item com paragrafo" in res
    assert res.count("Celula") == 1 and "| Celula |" in res


def test_html_aninhado_demais_sai_como_texto_e_nao_quebra(tmp_path: Path):
    # O percurso da arvore e recursivo. Com 3000 <div> um dentro do outro ele estourava a pilha
    # (RecursionError) e a conversao falhava; a versao antiga, de lista fixa de tags, convertia.
    fundo = "<div>" * 3000 + "<p>texto no fundo</p><table><tr><td>celula</td></tr></table>" + "</div>" * 3000
    res = _html(tmp_path, "<h1>Topo</h1>" + fundo)
    assert "Topo" in res and "texto no fundo" in res and "celula" in res


def test_convert_code_block(tmp_path: Path):
    json_file = tmp_path / "config.json"
    json_file.write_text('{"key": "value"}', encoding="utf-8")
    res = convert_document(json_file)
    assert "```json" in res
    assert '{"key": "value"}' in res


def test_unsupported_format(tmp_path: Path):
    bin_file = tmp_path / "arquivo.desconhecido"
    bin_file.write_bytes(b"\x00\x01\x02")
    with pytest.raises(UnsupportedFormatError):
        convert_document(bin_file)
