"""Lee y escribe hojas sencillas de Excel (.xlsx) y CSV sin dependencias externas.

Solo se usa para importar los pagos que contabilidad digita en Excel y para descargar la
plantilla con las columnas de «Subir pagos». Se limita el tamaño del archivo, el de su
contenido descomprimido y el número de filas, y se rechazan las declaraciones DOCTYPE.
"""

from __future__ import annotations

import csv
import io
import posixpath
import re
import zipfile
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree
from xml.sax.saxutils import escape

MAX_FILE_BYTES = 2_000_000
MAX_UNZIPPED_BYTES = 40_000_000
MAX_ROWS = 2000
MAX_COLUMNS = 60
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
EXCEL_EPOCH = date(1899, 12, 30)


class ArchivoError(ValueError):
    """El archivo no se puede leer como hoja de pagos."""


def _xml(data: bytes):
    if b"<!DOCTYPE" in data[:4096].upper() or b"<!ENTITY" in data.upper():
        raise ArchivoError("El archivo de Excel no es válido")
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise ArchivoError("El archivo de Excel está dañado") from error


def _column_index(reference: str) -> int:
    letters = re.match(r"[A-Z]+", reference or "")
    if not letters:
        return -1
    index = 0
    for letter in letters.group(0):
        index = index * 26 + ord(letter) - 64
    return index - 1


def _number_text(raw: str) -> str:
    """«2000.0» → «2000» y «1E-2» → «0.01»: el valor que se ve en Excel, sin decimales de más."""
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return raw
    if value == value.to_integral_value():
        return str(value.quantize(Decimal(1)))
    return format(value.normalize(), "f")


def excel_date(raw: str) -> str | None:
    """Número de serie de Excel (sistema 1900) → AAAA-MM-DD."""
    try:
        serial = float(raw)
    except ValueError:
        return None
    if not 1 <= serial < 2_958_466:
        return None
    return (EXCEL_EPOCH + timedelta(days=int(serial))).isoformat()


def _read_xlsx(content: bytes) -> list[list[tuple[str, bool]]]:
    """Filas de la primera hoja como (texto, es_número)."""
    try:
        book = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as error:
        raise ArchivoError("El archivo no es un Excel (.xlsx) válido") from error
    with book:
        if sum(item.file_size for item in book.infolist()) > MAX_UNZIPPED_BYTES:
            raise ArchivoError("El archivo de Excel es demasiado grande")
        names = set(book.namelist())

        def read(name):
            if name not in names:
                raise ArchivoError("El archivo de Excel está incompleto")
            return book.read(name)

        workbook = _xml(read("xl/workbook.xml"))
        first = workbook.find("m:sheets/m:sheet", NS)
        if first is None:
            raise ArchivoError("El archivo de Excel no tiene hojas")
        relation = first.get(f"{{{NS['r']}}}id")
        target = "worksheets/sheet1.xml"
        if "xl/_rels/workbook.xml.rels" in names:
            for item in _xml(read("xl/_rels/workbook.xml.rels")).findall("rel:Relationship", NS):
                if item.get("Id") == relation:
                    target = item.get("Target", target)
        sheet_path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target))
        shared = []
        if "xl/sharedStrings.xml" in names:
            for item in _xml(read("xl/sharedStrings.xml")).findall("m:si", NS):
                shared.append("".join(node.text or "" for node in item.iter(f"{{{NS['m']}}}t")))
        sheet = _xml(read(sheet_path))
    rows = []
    for row in sheet.iterfind("m:sheetData/m:row", NS):
        cells: dict[int, tuple[str, bool]] = {}
        for cell in row.findall("m:c", NS):
            index = _column_index(cell.get("r", ""))
            if index < 0:
                index = len(cells)
            if index >= MAX_COLUMNS:
                continue
            kind = cell.get("t", "n")
            value = cell.find("m:v", NS)
            if kind == "inlineStr":
                text = "".join(node.text or "" for node in cell.iter(f"{{{NS['m']}}}t"))
                cells[index] = (text, False)
            elif value is None or value.text is None:
                continue
            elif kind == "s":
                position = int(value.text)
                cells[index] = (shared[position] if 0 <= position < len(shared) else "", False)
            elif kind in ("str", "e"):
                cells[index] = ("" if kind == "e" else value.text, False)
            elif kind == "b":
                cells[index] = ("VERDADERO" if value.text == "1" else "FALSO", False)
            else:
                cells[index] = (value.text, True)
        if cells:
            rows.append([cells.get(index, ("", False)) for index in range(max(cells) + 1)])
        else:
            rows.append([])
        if len(rows) > MAX_ROWS + 10:
            raise ArchivoError(f"El archivo tiene más de {MAX_ROWS} filas")
    return rows


def _read_csv(content: bytes) -> list[list[tuple[str, bool]]]:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:4096]
    delimiter = max((";", ",", "\t"), key=sample.count)
    rows = [[(value, False) for value in row[:MAX_COLUMNS]] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    if len(rows) > MAX_ROWS + 10:
        raise ArchivoError(f"El archivo tiene más de {MAX_ROWS} filas")
    return rows


def read_table(filename: str, content: bytes) -> list[list[tuple[str, bool]]]:
    """Filas del archivo (.xlsx o .csv) como listas de (texto, es_número)."""
    if not content:
        raise ArchivoError("El archivo está vacío")
    if len(content) > MAX_FILE_BYTES:
        raise ArchivoError("El archivo supera 2 MB")
    name = (filename or "").lower()
    if name.endswith(".xlsx") or content[:2] == b"PK":
        return _read_xlsx(content)
    if name.endswith((".csv", ".txt")):
        return _read_csv(content)
    raise ArchivoError("Sube un archivo de Excel (.xlsx) o CSV")


def cell_text(cell: tuple[str, bool], as_date: bool = False) -> str:
    text, numeric = cell
    if numeric:
        if as_date:
            return excel_date(text) or text
        return _number_text(text)
    return text.strip()


def _column_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def write_xlsx(headers: list[str], widths: list[int] | None = None, sheet_name: str = "Pagos") -> bytes:
    """Libro de Excel con una hoja y la fila de encabezados en negrita."""
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths or []))
    header = "".join(f'<c r="{_column_letter(i)}1" t="inlineStr" s="1"><is><t>{escape(text)}</t></is></c>'
                     for i, text in enumerate(headers))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
             + (f"<cols>{cols}</cols>" if cols else "") + f'<sheetData><row r="1">{header}</row></sheetData></worksheet>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{escape(sheet_name)}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>',
        "xl/styles.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '</styleSheet>',
        "xl/worksheets/sheet1.xml": sheet,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as book:
        for name, text in files.items():
            book.writestr(name, text)
    return buffer.getvalue()
