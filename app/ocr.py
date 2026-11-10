"""Receipt photo -> text, with local Tesseract (Swedish + English).

Preprocessing is tuned for phone photos of thermal-paper receipts:
EXIF rotation, grayscale, resize to a readable width, deskew, background
division (flattens shadows / uneven light), median denoise, Otsu threshold.
"""
from __future__ import annotations

import io
import os
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

try:  # iPhone HEIC uploaded from the PC (phone browsers convert to JPEG themselves)
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

OCR_LANG = os.getenv("OCR_LANG", "swe+eng")
TARGET_WIDTH = int(os.getenv("OCR_WIDTH", "1800"))
SAVE_RECEIPTS = os.getenv("SAVE_RECEIPTS", "0") == "1"
RECEIPTS_DIR = Path(os.getenv("RECEIPTS_DIR", "/data/input/receipts"))
TESS_CONFIG = "--oem 1 --psm 6 -c preserve_interword_spaces=1"


class OcrError(Exception):
    pass


def _load(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError) as e:
        raise OcrError(f"Imagem inválida: {e}")
    return img.convert("L")


def _deskew(gray: np.ndarray) -> np.ndarray:
    """Rotate so text lines are horizontal (only small angles; big ones are EXIF's job)."""
    inv = cv2.bitwise_not(gray)
    _, bw = cv2.threshold(inv, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(bw > 0))
    if len(coords) < 100:
        return gray
    angle = cv2.minAreaRect(coords.astype(np.float32))[-1]
    # OpenCV >= 4.5 returns angles in (0, 90]; map to (-45, 45]
    if angle > 45:
        angle -= 90
    if abs(angle) < 0.3 or abs(angle) > 15:
        return gray
    h, w = gray.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def preprocess(img: Image.Image) -> np.ndarray:
    img = ImageOps.autocontrast(img, cutoff=1)
    if img.width > TARGET_WIDTH or img.width < TARGET_WIDTH * 0.6:
        h = round(img.height * TARGET_WIDTH / img.width)
        img = img.resize((TARGET_WIDTH, h), Image.LANCZOS)
    gray = _deskew(np.array(img))
    # Flatten uneven lighting / shadows: divide by a blurred background estimate
    k = max(15, (gray.shape[1] // 40) | 1)
    bg = cv2.medianBlur(cv2.dilate(gray, np.ones((7, 7), np.uint8)), k)
    flat = cv2.divide(gray, bg, scale=255)
    flat = cv2.medianBlur(flat, 3)               # thermal-paper speckle
    _, bw = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    return bw


def ocr_image(data: bytes, filename: str = "") -> tuple[str, int]:
    """Return (text, mean word confidence 0-100)."""
    img = _load(data)
    bw = preprocess(img)
    try:
        d = pytesseract.image_to_data(bw, lang=OCR_LANG, config=TESS_CONFIG, output_type=pytesseract.Output.DICT)
    except pytesseract.TesseractError as e:
        raise OcrError(f"Tesseract falhou: {e}")

    # Rebuild lines from image_to_data (one pass gives both text and confidence)
    lines: dict[tuple, list[tuple[int, str]]] = {}
    confs = []
    for i, word in enumerate(d["text"]):
        if not word.strip():
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        lines.setdefault(key, []).append((d["left"][i], word))
        c = float(d["conf"][i])
        if c >= 0:
            confs.append(c)
    text = "\n".join(" ".join(w for _, w in sorted(ws)) for _, ws in sorted(lines.items()))
    conf = round(sum(confs) / len(confs)) if confs else 0

    if SAVE_RECEIPTS:
        _save(data, filename, text)
    return text, conf


def _save(data: bytes, filename: str, text: str) -> None:
    try:
        RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        ext = Path(filename).suffix.lower() or ".jpg"
        (RECEIPTS_DIR / f"{stamp}{ext}").write_bytes(data)
        (RECEIPTS_DIR / f"{stamp}.txt").write_text(text, encoding="utf-8")
    except OSError:
        pass  # saving samples is best-effort
