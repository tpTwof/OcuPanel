"""Text and raster representations for the chat attachment tools."""

import csv
import json
import posixpath
import re
from html.parser import HTMLParser
from io import BytesIO, StringIO
from itertools import islice
from xml.etree import ElementTree as ET

from PIL import Image, ImageOps
from pypdf.errors import PyPdfError

from core.exceptions import ApplicationError
from .formats import (
    MAX_BYTES, decode_text, office_package, office_xml, open_image, parse_xml, pdf_document, suffix_of,
)

MAX_EXTRACTED_CHARS = 200_000
MAX_SHEETS = 20
MAX_ROWS = 2000
MAX_COLUMNS = 50


class TextBuffer:
    def __init__(self):
        self.parts: list[str] = []
        self.remaining = MAX_EXTRACTED_CHARS
        self.truncated = False

    def append(self, text: str) -> None:
        if self.remaining and text:
            self.parts.append(text[:self.remaining])
        if len(text) > self.remaining:
            self.truncated = True
        self.remaining = max(0, self.remaining - len(text))

    def content(self) -> str:
        return "".join(self.parts).strip()


def _tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _all(element: ET.Element, tag: str):
    return (node for node in element.iter() if _tag(node) == tag)


def _children(element: ET.Element, tag: str):
    return (node for node in element if _tag(node) == tag)


def _runs(element: ET.Element) -> str:
    return "".join(node.text or "" for node in _all(element, "t"))


def _append_row(out: TextBuffer, cells) -> None:
    out.append("|")
    for cell in cells:
        prefix = cell[:out.remaining]
        out.append(" " + prefix.replace("|", r"\|").replace("\n", " ").replace("\r", " ") + " |")
        if len(prefix) < len(cell) or out.truncated:
            return
    out.append("\n")


def _package_parts(package, root, part_path: str, tag: str):
    folder, name = part_path.rsplit("/", 1)
    rels = office_xml(package, f"{folder}/_rels/{name}.rels")
    targets = {rel.get("Id"): rel.get("Target", "") for rel in rels
               if rel.get("TargetMode") != "External"}
    for element in _all(root, tag):
        identifier = next((value for key, value in element.attrib.items() if key.endswith("}id")), "")
        target = targets.get(identifier)
        if not target:
            raise ValueError
        path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else f"{folder}/{target}")
        if not path.startswith(folder + "/"):
            raise ValueError
        yield element, path


def _root(package, fmt):
    content_types = office_xml(package, "[Content_Types].xml")
    root = office_xml(package, fmt.package_root)
    expected = {"word/document.xml": "document", "ppt/presentation.xml": "presentation",
                "xl/workbook.xml": "workbook"}
    if _tag(content_types) != "Types" or _tag(root) != expected[fmt.package_root]:
        raise ValueError
    return root


def _json(data: str):
    def invalid_constant(value: str):
        raise ValueError(value)

    return json.loads(data, parse_constant=invalid_constant)


def validate_document(name: str, data: bytes, fmt) -> None:
    if fmt.package_root:
        with office_package(data, fmt) as package:
            root = _root(package, fmt)
            child_tag = {"xl/workbook.xml": "sheet", "ppt/presentation.xml": "sldId"}.get(fmt.package_root)
            if child_tag:
                for _, path in _package_parts(package, root, fmt.package_root, child_tag):
                    office_xml(package, path)
                if "xl/sharedStrings.xml" in package.namelist():
                    office_xml(package, "xl/sharedStrings.xml")
        return
    text = decode_text(data)
    try:
        if suffix_of(name) == ".json":
            _json(text)
        elif suffix_of(name) == ".xml":
            parse_xml(text)
        elif suffix_of(name) in {".csv", ".tsv"}:
            for _ in _delimited(text, suffix_of(name)):
                pass
    except (ValueError, RecursionError, ET.ParseError, csv.Error):
        raise ApplicationError(422, "文件结构无法读取") from None


def _word(root, out: TextBuffer) -> None:
    body = next(_all(root, "body"), root)
    for item in body:
        if _tag(item) == "p":
            out.append(_runs(item) + "\n")
        elif _tag(item) == "tbl":
            for row in _children(item, "tr"):
                _append_row(out, (" ".join(_runs(p) for p in _all(cell, "p"))
                                  for cell in _children(row, "tc")))
                if out.truncated:
                    return
        if out.truncated:
            return


def _presentation(package, root, path: str, out: TextBuffer) -> None:
    for number, (_, target) in enumerate(_package_parts(package, root, path, "sldId"), start=1):
        out.append(f"幻灯片 {number}\n")
        for paragraph in _all(office_xml(package, target), "p"):
            out.append(_runs(paragraph) + "\n")
            if out.truncated:
                return


def _column(cell: ET.Element, fallback: int) -> int:
    coordinate = cell.get("r", "")
    if not coordinate:
        return fallback
    match = re.fullmatch(r"([A-Z]{1,3})[1-9][0-9]{0,6}", coordinate)
    if not match:
        raise ValueError
    column = 0
    for char in match[1]:
        column = column * 26 + ord(char) - ord("A") + 1
    return column - 1


def _cell_value(cell: ET.Element, shared: list[str]) -> str:
    value = next((node.text or "" for node in _children(cell, "v")), "")
    kind = cell.get("t")
    if kind == "s" and value:
        index = int(value)
        if not 0 <= index < len(shared):
            raise ValueError
        return shared[index]
    if kind == "inlineStr":
        return _runs(cell)
    return value


def _column_label(index: int) -> str:
    prefix, letter = divmod(index, 26)
    return (chr(64 + prefix) if prefix else "") + chr(65 + letter)


def _sheet(package, path, shared, out: TextBuffer) -> bool:
    rows = list(islice(_all(office_xml(package, path), "row"), MAX_ROWS + 1))
    truncated = len(rows) > MAX_ROWS
    values_by_row = []
    width = 0
    for index, row in enumerate(rows[:MAX_ROWS], start=1):
        values: dict[int, str] = {}
        column = -1
        for cell in _children(row, "c"):
            column = _column(cell, column + 1)
            if column >= MAX_COLUMNS:
                truncated = True
                continue
            values[column] = _cell_value(cell, shared)
        width = max(width, max(values, default=-1) + 1)
        row_number = row.get("r", "")
        values_by_row.append((row_number if re.fullmatch(r"[0-9]{1,7}", row_number) else str(index), values))
    if width:
        _append_row(out, ["行", *(_column_label(column) for column in range(width))])
        _append_row(out, ["---"] * (width + 1))
    for row_number, values in values_by_row:
        _append_row(out, [row_number, *(values.get(column, "") for column in range(width))])
        if out.truncated:
            return True
    return truncated


def _workbook(package, root, path: str, out: TextBuffer) -> dict:
    sheets = list(_package_parts(package, root, path, "sheet"))
    shared = []
    if "xl/sharedStrings.xml" in package.namelist():
        shared = [_runs(item) for item in _all(office_xml(package, "xl/sharedStrings.xml"), "si")]
    names, truncated_rows = [], []
    for index, (sheet, target) in enumerate(sheets[:MAX_SHEETS], start=1):
        name = (sheet.get("name") or f"工作表 {index}")[:31]
        names.append(name)
        out.append(f"工作表：{name}\n")
        if _sheet(package, target, shared, out):
            truncated_rows.append(name)
        if out.truncated:
            break
    return {"sheets": names, "truncated_sheets": len(sheets) - len(names),
            "truncated_rows": truncated_rows}


def _delimited(text: str, suffix: str):
    return csv.reader(StringIO(text, newline=""), delimiter="\t" if suffix == ".tsv" else ",", strict=True)


class _ReadableHTML(HTMLParser):
    def __init__(self, out: TextBuffer):
        super().__init__(convert_charrefs=True)
        self.out = out
        self.hidden = ""

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden = tag
        elif not self.hidden and tag in {"p", "br", "div", "li", "tr", "h1", "h2", "h3"}:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = ""
        elif not self.hidden and tag in {"td", "th"}:
            self.out.append(" | ")

    def handle_data(self, data):
        if not self.hidden and not self.out.truncated:
            self.out.append(data)


def _pdf_text(data: bytes, page: int | None, out: TextBuffer) -> dict:
    document = pdf_document(data)
    count = len(document.pages)
    if page is not None and not 1 <= page <= count:
        raise ApplicationError(422, f"PDF 页码应在 1 至 {count} 之间")
    unreadable = []
    for number in range(1, count + 1) if page is None else (page,):
        try:
            text = (document.pages[number - 1].extract_text() or "").strip()
        except (PyPdfError, OSError, ValueError, TypeError, KeyError, IndexError, RecursionError):
            text = ""
        if len("".join(text.split())) < 15:
            unreadable.append(number)
        if text:
            if page is None:
                out.append(f"第 {number} 页\n")
            out.append(text + "\n")
        if out.truncated:
            break
    return {"page": page, "page_count": count, "needs_vision": bool(unreadable), "unreadable_pages": unreadable}


def extract(name: str, data: bytes, fmt, *, page: int | None = None) -> dict:
    if len(data) > MAX_BYTES:
        raise ApplicationError(413, "文件超过 10 MiB")
    if page is not None and fmt.kind != "pdf":
        raise ApplicationError(422, "只有 PDF 支持指定页码")
    out = TextBuffer()
    meta = {}
    if fmt.kind == "pdf":
        meta = _pdf_text(data, page, out)
    elif fmt.package_root:
        with office_package(data, fmt) as package:
            root = _root(package, fmt)
            if suffix_of(name) == ".docx":
                _word(root, out)
            elif suffix_of(name) == ".pptx":
                _presentation(package, root, fmt.package_root, out)
            else:
                meta = _workbook(package, root, fmt.package_root, out)
    else:
        suffix = suffix_of(name)
        text = decode_text(data)
        try:
            if suffix in {".csv", ".tsv"}:
                for index, row in enumerate(_delimited(text, suffix)):
                    if index >= MAX_ROWS or len(row) > MAX_COLUMNS:
                        meta["truncated_rows"] = True
                        if index >= MAX_ROWS:
                            break
                    _append_row(out, row[:MAX_COLUMNS])
                    if out.truncated:
                        break
            elif suffix == ".json":
                for chunk in json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(_json(text)):
                    out.append(chunk)
                    if out.truncated:
                        break
            elif suffix == ".xml":
                for content in parse_xml(text).itertext():
                    out.append(content + "\n")
                    if out.truncated:
                        break
            elif suffix in {".html", ".htm"}:
                parser = _ReadableHTML(out)
                parser.feed(text)
                parser.close()
            else:
                out.append(text)
        except (ET.ParseError, ValueError, RecursionError, csv.Error):
            raise ApplicationError(422, "文件结构无法读取") from None
    return {"name": name, "file_kind": fmt.kind, "content": out.content(),
            "extraction_truncated": out.truncated, **meta}


def raster_image(data: bytes, fmt, *, max_edge: int) -> tuple[bytes, int]:
    if len(data) > MAX_BYTES:
        raise ApplicationError(413, "文件超过 10 MiB")
    with open_image(data, fmt) as source:
        frame_count = source.n_frames if hasattr(source, "n_frames") else 1
        with ImageOps.exif_transpose(source) as oriented:
            oriented.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            with oriented.convert("RGBA") as frame, BytesIO() as output:
                frame.info.clear()
                frame.save(output, format="PNG")
                return output.getvalue(), frame_count
