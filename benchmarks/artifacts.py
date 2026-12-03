"""Local document fixtures and artifact readers used by the benchmark."""

import re
from pathlib import PurePosixPath
from xml.etree import ElementTree
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile


SPREADSHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"


def write_pdf(path, pages):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids ["
        f"{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, text in enumerate(pages):
        contents = 5 + 2 * index
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {contents} 0 R >>".encode()
        )
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 20 Tf 55 715 Td ({escaped}) Tj ET\n".encode("ascii")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream")
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    table = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode())
    path.write_bytes(output)


def write_workbook(path, rows):
    def cell(row, column, value):
        address = f"{chr(65 + column)}{row}"
        if isinstance(value, int):
            return f'<c r="{address}"><v>{value}</v></c>'
        if isinstance(value, tuple):
            formula, cache = value
            return f'<c r="{address}"><f>{escape(formula)}</f><v>{cache}</v></c>'
        return f'<c r="{address}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'

    table = "".join(
        f'<row r="{number}">'
        + "".join(cell(number, column, value) for column, value in enumerate(row))
        + "</row>"
        for number, row in enumerate(rows, 1)
    )
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml",
                      f'<Types xmlns="{TYPES}">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/>'
                      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                      '</Types>')
        book.writestr("_rels/.rels", f'<Relationships xmlns="{PACKAGE}">'
                      f'<Relationship Id="rId1" Type="{OFFICE}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml", f'<workbook xmlns="{SPREADSHEET}" xmlns:r="{OFFICE}">'
                      '<sheets><sheet name="Costs" sheetId="1" r:id="rId1"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACKAGE}">'
                      f'<Relationship Id="rId1" Type="{OFFICE}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        book.writestr("xl/worksheets/sheet1.xml",
                      f'<worksheet xmlns="{SPREADSHEET}"><sheetData>{table}</sheetData></worksheet>')


def read_workbook(path):
    """Read the first exported sheet, including cached values and formulas."""
    def tag(name):
        return f"{{{SPREADSHEET}}}{name}"

    with ZipFile(path) as book:
        for member in book.infolist():
            if member.file_size > 16 * 1024 * 1024:
                raise ValueError("Spreadsheet entry is too large for this task")
        workbook = ElementTree.fromstring(book.read("xl/workbook.xml"))
        relations = ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        sheet = workbook.find(f"{tag('sheets')}/{tag('sheet')}")
        rel_id = sheet.attrib[f"{{{OFFICE}}}id"]
        target = next(rel.attrib["Target"] for rel in relations if rel.attrib["Id"] == rel_id)
        sheet_path = target.lstrip("/") if target.startswith("/") else str(PurePosixPath("xl") / target)
        data = ElementTree.fromstring(book.read(sheet_path))
        strings = []
        if "xl/sharedStrings.xml" in book.namelist():
            for item in ElementTree.fromstring(book.read("xl/sharedStrings.xml")):
                strings.append("".join(node.text or "" for node in item.iter(tag("t"))))
        result = {}
        for cell in data.iter(tag("c")):
            value = cell.findtext(tag("v"), "")
            if cell.attrib.get("t") == "s":
                value = strings[int(value)]
            elif cell.attrib.get("t") == "inlineStr":
                value = "".join(node.text or "" for node in cell.iter(tag("t")))
            formula = cell.findtext(tag("f"))
            result[cell.attrib["r"]] = {"value": value, "formula": formula}
        return result


def normalized(value):
    return " ".join(value.casefold().split())


def reply_has(text, facts, forbidden=()):
    text = normalized(text)
    def contains(literal):
        return re.search(r"(?<!\w)" + re.escape(normalized(literal)) + r"(?!\w)", text) is not None
    return all(contains(fact) for fact in facts) and not any(contains(fact) for fact in forbidden)
