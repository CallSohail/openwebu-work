"""Read the Pronote "application mobile" QR code from a screenshot or a photo."""

from __future__ import annotations

import io
import json

import zxingcpp
from PIL import Image, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 40_000_000  # refuse decompression bombs


class QRDecodeError(Exception):
    pass


def decode_qr(data: bytes) -> dict:
    try:
        image = Image.open(io.BytesIO(data))
        image = ImageOps.exif_transpose(image).convert("L")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise QRDecodeError("Cette image n'a pas pu être lue. Envoyez une capture d'écran PNG ou JPEG.") from exc

    candidates = [image]
    if max(image.size) > 2000:  # large photos: a smaller copy often reads better
        small = image.copy()
        small.thumbnail((1600, 1600))
        candidates.append(small)
    for candidate in candidates:
        for result in zxingcpp.read_barcodes(candidate, formats=zxingcpp.BarcodeFormat.QRCode):
            try:
                payload = json.loads(result.text)
            except ValueError:
                continue
            if isinstance(payload, dict) and {"url", "login", "jeton"} <= payload.keys():
                return payload
    raise QRDecodeError(
        "Aucun QR code Pronote trouvé dans l'image. Faites une capture où le QR code est entier et net."
    )
