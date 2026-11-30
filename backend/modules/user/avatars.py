"""把用户上传的头像转为固定大小范围内的 WebP。"""

from __future__ import annotations

import base64
import binascii
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from core.exceptions import ApplicationError
from modules.user.schemas import MAX_AVATAR_BYTES

MAX_AVATAR_PIXELS = 12_000_000
AVATAR_EDGE = 256


def normalize_avatar(encoded: str) -> bytes:
    try:
        source = base64.b64decode(encoded, validate=True)
        if len(source) > MAX_AVATAR_BYTES:
            raise ApplicationError(status_code=400, detail="头像文件不能超过 2 MB")
        with Image.open(BytesIO(source), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > MAX_AVATAR_PIXELS:
                raise ApplicationError(status_code=400, detail="头像图片不能超过 1200 万像素")
            frame = ImageOps.exif_transpose(image).convert("RGBA")
            frame.thumbnail((AVATAR_EDGE, AVATAR_EDGE), Image.Resampling.LANCZOS)
            output = BytesIO()
            frame.save(output, format="WEBP", quality=84)
            return output.getvalue()
    except (binascii.Error, UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise ApplicationError(status_code=400, detail="请选择有效的 JPG、PNG 或 WebP 图片") from exc
