"""Supported attachment formats and bounded validation of uploaded originals."""

from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import PureWindowsPath
import re
from unicodedata import category
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from charset_normalizer import from_bytes
from PIL import Image
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from core.exceptions import ApplicationError

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_PHOTO_PIXELS = 24_000_000
MAX_PACKAGE_BYTES = 20 * 1024 * 1024
MAX_PACKAGE_ENTRIES = 500
MAX_XML_BYTES = 10 * 1024 * 1024
_TEXT_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_BINARY_HEADERS = (b"%PDF-", b"PK\x03\x04", b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n",
                   b"GIF87a", b"GIF89a", b"II*\x00", b"MM\x00*")


@dataclass(frozen=True)
class FileFormat:
    kind: str
    media_type: str
    image_format: str = ""
    package_root: str = ""
    single_upload: bool = False


JPEG = FileFormat("image", "image/jpeg", "JPEG", single_upload=True)
HTML = FileFormat("text", "text/html")
TIFF = FileFormat("image", "image/tiff", "TIFF")
FORMATS = {
    ".jpg": JPEG,
    ".jpeg": JPEG,
    ".png": FileFormat("image", "image/png", "PNG", single_upload=True),
    ".webp": FileFormat("image", "image/webp", "WEBP"),
    ".bmp": FileFormat("image", "image/bmp", "BMP"),
    ".tif": TIFF,
    ".tiff": TIFF,
    ".gif": FileFormat("image", "image/gif", "GIF"),
    ".pdf": FileFormat("pdf", "application/pdf", single_upload=True),
    ".docx": FileFormat("document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        package_root="word/document.xml"),
    ".pptx": FileFormat("document", "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                        package_root="ppt/presentation.xml"),
    ".xlsx": FileFormat("spreadsheet", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        package_root="xl/workbook.xml"),
    ".csv": FileFormat("spreadsheet", "text/csv"),
    ".tsv": FileFormat("spreadsheet", "text/tab-separated-values"),
    ".txt": FileFormat("text", "text/plain"),
    ".md": FileFormat("text", "text/markdown"),
    ".json": FileFormat("text", "application/json"),
    ".html": HTML,
    ".htm": HTML,
    ".xml": FileFormat("text", "application/xml"),
}
UNKNOWN = FileFormat("file", "application/octet-stream")


def suffix_of(name: str) -> str:
    return PureWindowsPath(name).suffix.lower()


def file_format(name: str) -> FileFormat:
    return FORMATS.get(suffix_of(name), UNKNOWN)


def clean_name(name: str) -> str:
    # Normalize both path separators without interpreting drive letters as names.
    basename = name.replace("\\", "/").rsplit("/", 1)[-1]
    basename = "".join(char for char in basename if category(char) not in {"Cc", "Cf"}).strip()
    suffix = suffix_of(basename)
    if suffix and len(suffix) <= 10:
        return basename[:len(basename) - len(suffix)][:120 - len(suffix)] + basename[-len(suffix):]
    return basename[:120]


def decode_text(data: bytes) -> str:
    if data.startswith(_BINARY_HEADERS):
        raise ApplicationError(422, "文件内容与文本格式不符")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    elif data.startswith(b"\xef\xbb\xbf"):
        encodings = ("utf-8-sig",)
    else:
        encodings = ("utf-8", "gb18030")
    text = None
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None and len(encodings) > 1 and b"\0" not in data:
        match = from_bytes(data).best()
        text = str(match) if match else None
    if not text or not text.strip() or _TEXT_CONTROL.search(text):
        raise ApplicationError(422, "无法读取文本文件")
    return text


class _XMLTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("DTD is unsupported")


def parse_xml(data: bytes | str) -> ET.Element:
    return ET.fromstring(data, parser=ET.XMLParser(target=_XMLTree()))


@contextmanager
def office_package(data: bytes, fmt: FileFormat):
    try:
        if not data.startswith(b"PK\x03\x04"):
            raise ValueError
        with ZipFile(BytesIO(data)) as package:
            entries = package.infolist()
            names = {entry.filename for entry in entries}
            if (len(entries) > MAX_PACKAGE_ENTRIES
                    or sum(entry.file_size for entry in entries) > MAX_PACKAGE_BYTES
                    or any(entry.file_size > MAX_XML_BYTES or entry.flag_bits & 1 for entry in entries)
                    or len(names) != len(entries)
                    or not {"[Content_Types].xml", fmt.package_root}.issubset(names)):
                raise ValueError
            yield package
    except (BadZipFile, CompressionError, ET.ParseError, KeyError, OSError, RuntimeError, ValueError):
        raise ApplicationError(422, "Office 文件损坏、格式不符或超过解压限制") from None


def office_xml(package: ZipFile, name: str) -> ET.Element:
    with package.open(name) as part:
        data = part.read(MAX_XML_BYTES + 1)
    if len(data) > MAX_XML_BYTES:
        raise ValueError
    return parse_xml(data)


def pdf_document(data: bytes) -> PdfReader:
    try:
        if not data.startswith(b"%PDF-"):
            raise ValueError
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ApplicationError(422, "加密文件无法读取")
        count = len(reader.pages)
        if count > MAX_PAGES:
            raise ApplicationError(413, "PDF 超过 30 页")
        if count < 1:
            raise ValueError
        return reader
    except (PyPdfError, OSError, ValueError, TypeError, KeyError, RecursionError, IndexError, OverflowError):
        raise ApplicationError(422, "PDF 损坏或不可读") from None


@contextmanager
def open_image(data: bytes, fmt: FileFormat):
    try:
        # Passing formats prevents Pillow from trying a different decoder for a disguised upload.
        with Image.open(BytesIO(data), formats=[fmt.image_format]) as source:
            if source.width * source.height > MAX_PHOTO_PIXELS:
                raise ApplicationError(413, "图片超过 2400 万像素")
            source.load()
            yield source
    except Image.DecompressionBombError:
        raise ApplicationError(413, "图片超过 2400 万像素") from None
    except (OSError, ValueError, TypeError, SyntaxError, EOFError, IndexError, OverflowError, ZeroDivisionError):
        raise ApplicationError(422, "图片损坏或格式不符") from None


def validate_file(data: bytes, name: str, *, single: bool = False) -> int:
    if len(data) > MAX_BYTES:
        raise ApplicationError(413, "文件超过 10 MiB")
    if not name or not data:
        raise ApplicationError(422, "文件名或文件内容为空")
    fmt = file_format(name)
    if single and not fmt.single_upload:
        raise ApplicationError(415, "仅支持 PDF、JPEG 或 PNG 文件")
    if fmt is UNKNOWN:
        advice = {
            ".doc": "请另存为 DOCX 或 PDF",
            ".xls": "请另存为 XLSX 或 PDF",
            ".ppt": "请另存为 PPTX 或 PDF",
            ".dcm": "请在影像软件中导出常见图片或 PDF",
        }.get(suffix_of(name), "请选择支持的文档、表格或图片")
        raise ApplicationError(415, f"暂不支持此文件格式，{advice}")
    if fmt.kind == "pdf":
        return len(pdf_document(data).pages)
    if fmt.kind == "image":
        with open_image(data, fmt):
            return 1

    # These routines validate the document structure without collecting extracted text.
    from .extractor import validate_document

    validate_document(name, data, fmt)
    return 1
