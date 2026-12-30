"""
markitdown.py — Conversor de Documentos Multi-Formato para Markdown (Inspirado no Microsoft MarkItDown).
Execução 100% Python local utilizando pypdf, python-docx, python-pptx, openpyxl e BeautifulSoup.
Converte PDF, DOCX, XLSX, PPTX, CSV e HTML para Markdown limpo pronto para o Obsidian Vault.
"""

from __future__ import annotations

import csv
import io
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


class UnsupportedFormatError(ValueError):
    """Lançado quando a extensão do arquivo não é suportada."""
    pass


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
            return self._convert_csv(path, delimiter="\t" if ext == ".tsv" else ",")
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
        for i, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            text_clean = text.strip()
            if text_clean:
                lines.append(f"## Página {i} / {total_pages}\n")
                lines.append(text_clean)
                lines.append("")
        return "\n".join(lines)

    def _convert_docx(self, path: Path) -> str:
        try:
            import docx
        except ImportError:
            raise RuntimeError("python-docx não está instalado. Instale com: pip install python-docx")

        doc = docx.Document(str(path))
        lines = [f"# {path.stem}\n"]

        for p in doc.paragraphs:
            text = p.text.strip()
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

        for table in doc.tables:
            table_md = self._render_docx_table(table)
            if table_md:
                lines.append(table_md)
                lines.append("")

        return "\n".join(lines)

    def _render_docx_table(self, table) -> str:
        rows_data = []
        for row in table.rows:
            rows_data.append([cell.text.replace("\n", " ").strip() for cell in row.cells])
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

        for sheet_name in wb.sheetnames:
            sheet = wb[sheet_name]
            lines.append(f"## Planilha: {sheet_name}\n")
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

    def _convert_csv(self, path: Path, delimiter: str = ",") -> str:
        lines = [f"# {path.stem}\n"]
        with io.StringIO(ler_texto_de_fora(path)) as f:
            reader = csv.reader(f, delimiter=delimiter)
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
