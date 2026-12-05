"""Rasterize one authorized attachment page for the chat OCR tool."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from threading import Lock

from core.exceptions import ApplicationError

from .extractor import raster_image
from .formats import MAX_BYTES, file_format
from .service import chat_attachment

_PDFIUM_LOCK = Lock()


@dataclass(frozen=True)
class OCRImage:
    name: str
    mime: str
    data: bytes
    page_count: int
    frame_count: int = 1


def image_for_ocr(user_id: str, session_id: str, attachment_id: str,
                  page: int, *, max_edge: int = 2400) -> OCRImage:
    row = chat_attachment(user_id, session_id, attachment_id)
    data = row["file_blob"]
    name = row["file_name"]
    fmt = file_format(name)
    if len(data) > MAX_BYTES:
        raise ApplicationError(413, "文件超过 10 MiB")
    if fmt.kind == "pdf":
        return OCRImage(name, "image/png", _render_pdf_page(data, page, max_edge), row["page_count"])
    if fmt.kind != "image":
        raise ApplicationError(415, "请选择图片或 PDF 附件")
    if page != 1:
        raise ApplicationError(422, "图片只有第 1 页")
    image, count = raster_image(data, fmt, max_edge=max_edge)
    return OCRImage(name, "image/png", image, 1, count)


def _render_pdf_page(data: bytes, page: int, max_edge: int) -> bytes:
    from pypdfium2 import PdfDocument, PdfiumError

    try:
        # PDFium requires serialized calls, including when documents differ.
        with _PDFIUM_LOCK, PdfDocument(data) as document:
            if not 1 <= page <= len(document):
                raise ApplicationError(422, f"PDF 页码应在 1 至 {len(document)} 之间")
            with closing(document[page - 1]) as pdf_page:
                width, height = pdf_page.get_size()
                if min(width, height) <= 0:
                    raise ApplicationError(422, "PDF 页面尺寸无效")
                with closing(pdf_page.render(scale=min(3, max_edge / max(width, height)))) as bitmap:
                    with bitmap.to_pil() as image, BytesIO() as output:
                        image.save(output, format="PNG")
                        return output.getvalue()
    except PdfiumError:
        raise ApplicationError(422, "无法读取该 PDF 页面") from None
