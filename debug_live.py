"""Inspect debug/live_vp2.png center OCR and test live unpaused capture."""
from PIL import Image
from warung_bot.ocr_worker import WinRTOcrWorker

img = Image.open("debug/live_vp2.png")
w, h = img.size
with WinRTOcrWorker() as ocr:
    r = ocr.recognize_image(img, scale=1.0, deskew_deg=0.0, high_contrast=False)
for ln in r.get("lines", []):
    ws = ln.get("words") or []
    if not ws:
        continue
    rx = ws[0]["x"] / w
    ry = ws[0]["y"] / h
    if 0.25 <= rx <= 0.75:
        print(f"({rx:.3f}, {ry:.3f}) : {ln['text']}")
