"""Rasterize one authorized attachment page for the chat OCR tool."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from threading import Lock

from core.exceptions import ApplicationError

from .service import chat_attachment, photo_mime

_PDFIUM_LOCK = Lock()


@dataclass(frozen=True)
class OCRImage:
    name: str
    mime: str
    data: bytes
    page_count: int


def image_for_ocr(user_id: str, session_id: str, attachment_id: str,
                  page: int) -> OCRImage:
    row = chat_attachment(user_id, session_id, attachment_id)
    data = row["file_blob"]
    if data.startswith(b"%PDF-"):
        return OCRImage(row["file_name"], "image/png", _render_pdf_page(data, page), row["page_count"])
    mime = photo_mime(data)
    if mime is None:
        raise ApplicationError(415, "OCR 支持 PDF、JPEG 和 PNG 附件")
    if page != 1:
        raise ApplicationError(422, "图片只有第 1 页")
    return OCRImage(row["file_name"], mime, data, 1)


def _render_pdf_page(data: bytes, page: int) -> bytes:
    from pypdfium2 import PdfDocument, PdfiumError

    try:
        # PDFium requires serialized calls, including when documents differ.
        with _PDFIUM_LOCK, PdfDocument(data) as document:
            if not 1 <= page <= len(document):
                raise ApplicationError(422, f"PDF 页码应在 1 至 {len(document)} 之间")
            pdf_page = document[page - 1]
            longest_edge = max(pdf_page.get_size())
            if longest_edge <= 0:
                raise ApplicationError(422, "PDF 页面尺寸无效")
            with closing(pdf_page.render(scale=min(3, 2400 / longest_edge))) as bitmap:
                with bitmap.to_pil() as image, BytesIO() as output:
                    image.save(output, format="PNG")
                    return output.getvalue()
    except PdfiumError:
        raise ApplicationError(422, "无法读取该 PDF 页面") from None
