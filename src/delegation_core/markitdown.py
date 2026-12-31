"""
markitdown.py — Conversor de Documentos Multi-Formato para Markdown (Inspirado no Microsoft MarkItDown).
Execução 100% Python local utilizando pypdf, python-docx, python-pptx, openpyxl e BeautifulSoup.
Converte PDF, DOCX, XLSX, PPTX, CSV e HTML para Markdown limpo pronto para o Obsidian Vault.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from pathlib import Path
from typing import Optional

from .notes import ler_texto_de_fora


def textos_das_formas(formas) -> list[str]:
    """O texto das formas de um slide, com o das tabelas (uma linha por linha) e o de dentro dos grupos."""
    saida = []
    for f in formas:
        if hasattr(f, "shapes"):
            saida += textos_das_formas(f.shapes)
        elif getattr(f, "has_table", False):
            linhas = [" | ".join(c.text.replace("\n", " ").strip() for c in linha.cells) for linha in f.table.rows]
            texto = "\n".join(x for x in linhas if x.strip(" |"))
            if texto:
                saida.append(texto)
        elif hasattr(f, "text") and f.text.strip():
            saida.append(f.text.strip())
    return saida


def separador_do_csv(texto: str) -> str:
    """O separador que se repete igual em mais linhas do comeco: o Excel em portugues grava `;`, e a virgula e o decimal.

    Empatados, fica a virgula, a nao ser que toda virgula esteja entre dois algarismos ou antes de espaco (`Rua X, 10`)."""
    # O campo entre aspas sai inteiro, com as quebras de linha dele.
    limpo = re.sub(r'(?:^|(?<=[,;\t]))"(?:[^"]|"")*"(?=[,;\t\r\n]|\Z)', "", texto[:200_000], flags=re.M)
    linhas = [x for x in limpo.splitlines() if x.strip()][:20]
    notas = {sep: max(Counter(n for n in (x.count(sep) for x in linhas) if n).values(), default=0) for sep in ";\t,"}
    melhor = max(";\t", key=notas.__getitem__)
    if notas[melhor] and notas[melhor] == notas[","]:
        soltas = any("," in re.sub(r"(?<=\d),(?=\d)|,(?= )", "", x) for x in linhas)
        return "," if soltas else melhor
    return melhor if notas[melhor] > notas[","] else ","


def _soltar_controles(tabela) -> None:
    """Poe no lugar a celula e a linha que estao dentro de um controle de conteudo: `row.cells` nao as via."""
    from docx.oxml.ns import qn
    for sdt in list(tabela.iter(qn("w:sdt"))):
        pai, dentro = sdt.getparent(), sdt.find(qn("w:sdtContent"))
        if dentro is None or not any(e.tag in (qn("w:tr"), qn("w:tc")) for e in dentro.iter()) or pai.tag == qn("w:tc"):
            continue
        filhos = list(dentro)
        if _vazio(sdt):
            for t in [t for f in filhos for t in f.iter(qn("w:t"))]:
                t.text = ""
        for f in filhos:
            sdt.addprevious(f)
        pai.remove(sdt)


def _vazio(sdt) -> bool:
    """O controle que mostra o texto de ajuda ("Clique para digitar"), e nao um valor."""
    from docx.oxml.ns import qn
    props = sdt.find(qn("w:sdtPr"))
    return props is not None and props.find(qn("w:showingPlcHdr")) is not None


def blocos_do_docx(doc):
    """Os paragrafos e as tabelas do corpo, na ordem do documento, com os de dentro de controle de conteudo."""
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    def anda(no):
        for e in no:
            if e.tag == qn("w:p"):
                yield Paragraph(e, doc)
            elif e.tag == qn("w:tbl"):
                _soltar_controles(e)
                yield Table(e, doc)
            elif e.tag in (qn("w:sdt"), qn("w:sdtContent"), qn("w:ins"), qn("w:customXml")):
                yield from anda(e)
    return anda(doc.element.body)


def texto_do_docx(no) -> str:
    """O texto de um paragrafo ou celula como o Word mostra: com o inserido em revisao, sem o apagado.

    O `text` do python-docx so le o que esta direto no paragrafo: "30 dias" inserido com o controle de alteracoes
    sumia da frase, sem aviso (30/12/2026)."""
    from docx.oxml.ns import qn
    fora = {qn(x) for x in ("w:pPr", "w:rPr", "w:tblPr", "w:trPr", "w:tcPr", "w:del", "w:moveFrom", "w:txbxContent", "w:rt")}
    fora.add("{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback")  # repete o Choice
    sinais = {qn("w:tab"): "\t", qn("w:ptab"): "\t", qn("w:br"): "\n", qn("w:cr"): "\n", qn("w:noBreakHyphen"): "-"}
    saida: list[str] = []

    def anda(e) -> None:
        for f in e:
            if f.tag == qn("w:t"):
                saida.append(f.text or "")
            elif f.tag in sinais:
                saida.append(sinais[f.tag])
            elif f.tag not in fora and not (f.tag == qn("w:sdt") and _vazio(f)):
                anda(f)
                if f.tag == qn("w:p"):
                    saida.append("\n")
    anda(no)
    return "".join(saida).strip()


class UnsupportedFormatError(ValueError):
    """Lançado quando a extensão do arquivo não é suportada."""
    pass


csv.field_size_limit(2**31 - 1)  # o padrao, 131.072, derruba o arquivo inteiro por uma celula maior


class MarkItDown:
    """Motor unificado de conversão de documentos para Markdown."""

    def __init__(self):
        pass

    def convert(self, file_path: str | Path, allowed_root: Optional[str | Path] = None) -> str:
        """Converte o arquivo especificado para Markdown estruturado."""
        path = Path(file_path).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"Arquivo não encontrado: {path}")
        if not path.is_file():
            raise ValueError(f"O caminho fornecido não é um arquivo regular: {path}")

        if allowed_root is not None:
            root = Path(allowed_root).expanduser().resolve()
            if root not in path.parents and path != root:
                raise PermissionError(f"Acesso negado: o arquivo '{path}' está fora do diretório permitido '{root}'.")

        ext = path.suffix.lower()
        if ext in (".md", ".markdown", ".txt"):
            return self._convert_text(path)
        elif ext == ".pdf":
            return self._convert_pdf(path)
        elif ext in (".docx", ".doc"):
            return self._convert_docx(path)
        elif ext in (".pptx", ".ppt"):
            return self._convert_pptx(path)
        elif ext in (".xlsx", ".xlsm", ".xltx"):
            return self._convert_xlsx(path)
        elif ext in (".csv", ".tsv"):
            return self._convert_csv(path, delimiter="\t" if ext == ".tsv" else "")
        elif ext in (".html", ".htm"):
            return self._convert_html(path)
        elif ext in (".json", ".yaml", ".yml", ".toml"):
            return self._convert_code_block(path, lang=ext[1:])
        else:
            raise UnsupportedFormatError(f"Formato não suportado: {ext}")

    def _convert_text(self, path: Path) -> str:
        return ler_texto_de_fora(path)

    def _convert_pdf(self, path: Path) -> str:
        try:
            import pypdf
        except ImportError:
            raise RuntimeError("pypdf não está instalado. Instale com: pip install pypdf")

        reader = pypdf.PdfReader(str(path))
        lines = [f"# {path.stem}\n"]
        total_pages = len(reader.pages)
        sem_texto = []
        for i, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            text_clean = text.strip()
            if text_clean:
                lines.append(f"## Página {i} / {total_pages}\n")
                lines.append(text_clean)
                lines.append("")
            else:
                sem_texto.append(i)
        from .paginas_sem_texto import aviso_de_paginas_sem_texto
        return "\n".join(lines) + aviso_de_paginas_sem_texto(sem_texto)

    def _convert_docx(self, path: Path) -> str:
        try:
            import docx
        except ImportError:
            raise RuntimeError("python-docx não está instalado. Instale com: pip install python-docx")

        doc = docx.Document(str(path))
        lines = [f"# {path.stem}\n"]

        for p in blocos_do_docx(doc):
            if hasattr(p, "rows"):
                table_md = self._render_docx_table(p)
                if table_md:
                    if lines[-1] and not lines[-1].endswith("\n"):
                        lines.append("")  # depois de item de lista: a tabela pede linha em branco antes
                    lines += [table_md, ""]
                continue
            text = texto_do_docx(p._p)
            if not text:
                continue
            style_name = p.style.name.lower() if p.style else ""
            if "heading 1" in style_name:
                lines.append(f"# {text}\n")
            elif "heading 2" in style_name:
                lines.append(f"## {text}\n")
            elif "heading 3" in style_name:
                lines.append(f"### {text}\n")
            elif "list" in style_name:
                lines.append(f"- {text}")
            else:
                lines.append(f"{text}\n")

        return "\n".join(lines)

    def _render_docx_table(self, table) -> str:
        rows_data = []
        for row in table.rows:
            rows_data.append([self._celula(texto_do_docx(cell._tc)) for cell in row.cells])
        if not rows_data:
            return ""

        headers = rows_data[0]
        md_lines = [
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * len(headers)) + " |"
        ]
        for row in rows_data[1:]:
            # Preencher se houver colunas faltantes
            while len(row) < len(headers):
                row.append("")
            md_lines.append("| " + " | ".join(row[:len(headers)]) + " |")
        return "\n".join(md_lines)

    def _convert_pptx(self, path: Path) -> str:
        try:
            from pptx import Presentation
        except ImportError:
            raise RuntimeError("python-pptx não está instalado. Instale com: pip install python-pptx")

        prs = Presentation(str(path))
        lines = [f"# {path.stem}\n"]

        for i, slide in enumerate(prs.slides, start=1):
            lines.append(f"## Slide {i}\n")
            for texto in textos_das_formas(slide.shapes):
                lines += [texto, ""]
        return "\n".join(lines)

    def _convert_xlsx(self, path: Path) -> str:
        try:
            import openpyxl
        except ImportError:
            raise RuntimeError("openpyxl não está instalado. Instale com: pip install openpyxl")

        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        lines = [f"# {path.stem}\n"]

        for sheet in wb.worksheets:  # `sheetnames` traz a aba de grafico, que nao tem linhas
            lines.append(f"## Planilha: {sheet.title}\n")
            rows = []
            for row in sheet.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    rows.append([self._celula(str(v)) if v is not None else "" for v in row])
            if rows:
                # A linha mais larga, como no CSV: sem a dimensao gravada na planilha, cada linha vem com o seu tamanho.
                largura = max(len(r) for r in rows)
                for i, r in enumerate(rows):
                    lines.append("| " + " | ".join(r + [""] * (largura - len(r))) + " |")
                    if i == 0:
                        lines.append("| " + " | ".join(["---"] * largura) + " |")
                lines.append("")

        wb.close()
        return "\n".join(lines)

    def _convert_csv(self, path: Path, delimiter: str = "") -> str:
        lines = [f"# {path.stem}\n"]
        texto = ler_texto_de_fora(path)
        with io.StringIO(texto) as f:
            reader = csv.reader(f, delimiter=delimiter or separador_do_csv(texto))
            rows = [r for r in reader if any(cell.strip() for cell in r)]
            if not rows:
                return f"# {path.stem}\n\n*Arquivo vazio.*"
            # A largura e a da linha mais larga, nao a da primeira: um CSV que abre com uma linha de titulo
            # ("Relatorio de vendas", uma celula so) perdia todas as outras colunas.
            largura = max(len(r) for r in rows)
            for i, r in enumerate(rows):
                clean_r = [self._celula(c) for c in r]
                clean_r += [""] * (largura - len(clean_r))
                lines.append("| " + " | ".join(clean_r) + " |")
                if i == 0:
                    lines.append("| " + " | ".join(["---"] * largura) + " |")
        return "\n".join(lines)

    @staticmethod
    def _celula(texto: str) -> str:
        """Texto de uma celula de tabela markdown: numa linha so e com a barra vertical escapada."""
        return texto.replace("\n", " ").strip().replace("|", "\\|")

    def _convert_html(self, path: Path) -> str:
        try:
            from bs4 import BeautifulSoup
        except ImportError:
            raise RuntimeError("beautifulsoup4 não está instalado.")

        soup = BeautifulSoup(ler_texto_de_fora(path), "html.parser")
        for tag in soup(["script", "style", "nav", "footer"]):
            tag.decompose()

        lines = [f"# {path.stem}\n"]
        title_tag = soup.find("title")
        if title_tag and title_tag.text.strip():
            lines.append(f"**Título**: {title_tag.text.strip()}\n")

        # Percorre a arvore na ordem do documento. A versao anterior pegava uma lista fixa de tags
        # (`find_all`): tabela e texto solto em <div> sumiam, <h4> tambem, e item de lista aninhada ou
        # com <p> dentro saia duas vezes.
        inicio = len(lines)
        try:
            self._html_blocos(soup, lines)
        except RecursionError:
            # Aninhamento fundo demais para o percurso recursivo (centenas de niveis): sai o texto
            # corrido do corpo, sem estrutura, em vez de a conversao falhar.
            del lines[inicio:]
            lines.append((soup.body or soup).get_text(separator="\n", strip=True))
        return "\n".join(lines)

    # Tags de linha: o texto delas entra no paragrafo em volta. Tag que nao esta aqui nem tem ramo
    # proprio em `_html_bloco` e tratada como recipiente (div, section, td solto), e o texto de dentro sai.
    _HTML_DE_LINHA = frozenset((
        "a", "abbr", "b", "bdi", "bdo", "big", "br", "button", "cite", "code", "data", "del", "dfn", "em",
        "font", "i", "img", "input", "ins", "kbd", "label", "mark", "q", "s", "samp", "select", "small",
        "span", "strike", "strong", "sub", "sup", "textarea", "time", "tt", "u", "var", "wbr"))
    _HTML_BLOCO_EM_ITEM = ("ul", "ol", "table", "pre")
    _HTML_COM_TEXTO = ("h1", "h2", "h3", "h4", "h5", "h6", "pre")

    def _html_blocos(self, no, lines: list) -> None:
        """Escreve os filhos de `no`. Texto solto e tags de linha em sequencia formam um paragrafo."""
        from bs4 import NavigableString, Tag
        solto: list[str] = []

        def fechar() -> None:
            texto = " ".join(" ".join(solto).split())
            solto.clear()
            if texto:
                lines.append(f"{texto}\n")

        for filho in no.children:
            if not isinstance(filho, Tag):
                if type(filho) is NavigableString:  # comentario, doctype e CDATA sao subclasses: ficam de fora
                    solto.append(str(filho))
                continue
            nome = filho.name.lower()
            if nome in ("head", "title"):
                continue
            if nome in self._HTML_DE_LINHA:
                solto.append(filho.get_text(separator=" ", strip=True))
                continue
            fechar()
            self._html_bloco(filho, nome, lines)
        fechar()

    def _html_bloco(self, el, nome: str, lines: list) -> None:
        # O texto so e extraido nos ramos que o escrevem (titulo, <pre>, paragrafo). Extrair de todo bloco,
        # recipiente inclusive, relia a subarvore inteira a cada nivel de <div>: o custo crescia com a
        # profundidade. Lista, item, tabela e recipiente sem texto ja nao escrevem nada por conta propria.
        if nome in ("ul", "ol"):
            self._html_lista(el, lines, 0)
        elif nome == "li":
            self._html_item(el, lines, 0)
        elif nome == "table":
            self._html_tabela(el, lines)
        elif nome in self._HTML_COM_TEXTO or (nome == "p" and el.find(self._HTML_BLOCO_EM_ITEM) is None):
            texto = el.get_text(separator=" ", strip=True)
            if not texto:
                return
            if nome == "pre":
                lines.append(f"```\n{texto}\n```\n")
            elif nome == "p":
                lines.append(f"{texto}\n")
            else:
                lines.append(f"{'#' * int(nome[1])} {texto}\n")
        else:
            self._html_blocos(el, lines)

    def _html_lista(self, lista, lines: list, nivel: int) -> None:
        from bs4 import NavigableString, Tag
        for filho in lista.children:
            if isinstance(filho, Tag):
                if filho.name.lower() in ("ul", "ol"):
                    self._html_lista(filho, lines, nivel + 1)
                else:
                    self._html_item(filho, lines, nivel)
            elif type(filho) is NavigableString and filho.strip():
                lines.append(f"{'  ' * nivel}- {' '.join(filho.split())}")

    def _html_item(self, item, lines: list, nivel: int) -> None:
        """Um `- texto` com o texto do item, e depois as listas, tabelas e blocos de codigo de dentro dele."""
        from bs4 import NavigableString, Tag
        partes, blocos = [], []
        for filho in item.children:
            if isinstance(filho, Tag):
                if filho.name.lower() in self._HTML_BLOCO_EM_ITEM:
                    blocos.append(filho)
                else:
                    partes.append(filho.get_text(separator=" ", strip=True))
            elif type(filho) is NavigableString:
                partes.append(str(filho))
        texto = " ".join(" ".join(partes).split())
        if texto:
            lines.append(f"{'  ' * nivel}- {texto}")
        for bloco in blocos:
            if bloco.name.lower() in ("ul", "ol"):
                self._html_lista(bloco, lines, nivel + 1)
            else:
                self._html_bloco(bloco, bloco.name.lower(), lines)

    def _html_tabela(self, tabela, lines: list) -> None:
        linhas = []
        for tr in tabela.find_all("tr"):
            if tr.find_parent("table") is not tabela:
                continue  # linha de tabela aninhada: o texto dela ja sai na celula da tabela de fora
            celulas = [self._celula(c.get_text(separator=" ", strip=True))
                       for c in tr.find_all(["th", "td"], recursive=False)]
            if any(celulas):
                linhas.append(celulas)
        if not linhas:
            self._html_blocos(tabela, lines)  # sem linha de celulas: o texto sai como paragrafo
            return
        if lines and lines[-1] and not lines[-1].endswith("\n"):
            lines.append("")  # depois de item de lista: a tabela precisa de uma linha em branco antes
        legenda = tabela.find("caption")
        if legenda is not None and legenda.get_text(strip=True):
            lines.append(f"{legenda.get_text(separator=' ', strip=True)}\n")
        largura = max(len(c) for c in linhas)
        for i, celulas in enumerate(linhas):
            lines.append("| " + " | ".join(celulas + [""] * (largura - len(celulas))) + " |")
            if i == 0:
                lines.append("| " + " | ".join(["---"] * largura) + " |")
        lines.append("")

    def _convert_code_block(self, path: Path, lang: str) -> str:
        content = ler_texto_de_fora(path)
        return f"# {path.stem}\n\n```{lang}\n{content}\n```"


_default_converter = MarkItDown()

def convert_document(file_path: str | Path, allowed_root: Optional[str | Path] = None) -> str:
    """Função utilitária direta para conversão de documento em Markdown."""
    return _default_converter.convert(file_path, allowed_root=allowed_root)
