"""Rule-based popup/dialog detector (e.g. 'Nanti saja', 'Kasih utang')."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageOps
from rapidfuzz import fuzz

from .ocr_worker import WinRTOcrWorker
from .win32_io import WindowRect, click_norm


@dataclass
class PopupMatch:
    rule_name: str
    matched_text: str
    click_pos: Tuple[float, float]


class PopupHandler:
    """Detects configured choice modals via fast color pre-check + OCR verification."""

    def __init__(self, cfg: Dict[str, Any]) -> None:
        self.popup_cfg = cfg.get("popups", {})
        self.enabled = bool(self.popup_cfg.get("enabled", True))
        self.rules: List[Dict[str, Any]] = list(self.popup_cfg.get("rules", []))

    @staticmethod
    def _crop(img: Image.Image, reg: Dict[str, float]) -> Image.Image:
        w, h = img.size
        return img.crop(
            (
                int(reg["x1"] * w),
                int(reg["y1"] * h),
                int(reg["x2"] * w),
                int(reg["y2"] * h),
            )
        )

    @staticmethod
    def _color_ratio(crop: Image.Image, color_name: str) -> float:
        arr = np.asarray(crop, dtype=np.int16)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        if color_name == "yellow":
            mask = (r >= 200) & (g >= 165) & (b <= 110) & ((r - b) >= 100)
            return float(mask.mean())
        if color_name == "blue":
            mask = (b >= 170) & (g >= 95) & (g <= 215) & (r <= 90) & ((b - r) >= 95)
            return float(mask.mean())
        if color_name == "slate":
            mask = (
                (r >= 25)
                & (r <= 95)
                & (g >= 35)
                & (g <= 105)
                & (b >= 50)
                & (b <= 130)
                & (b >= r)
            )
            return float(mask.mean())
        return 1.0

    def _matches_rule_colors(self, client_img: Image.Image, rule: Dict[str, Any]) -> bool:
        left_color = rule.get("left_color")
        right_color = rule.get("right_color")
        min_ratio = float(rule.get("min_color_ratio", 0.45))

        if left_color:
            lr = self._color_ratio(self._crop(client_img, rule["left_button_region"]), left_color)
            if lr < min_ratio:
                return False
        if right_color:
            rr = self._color_ratio(self._crop(client_img, rule["right_button_region"]), right_color)
            if rr < min_ratio:
                return False
        return True

    def _detect_dynamic_cicil(
        self, client_img: Image.Image, ocr: WinRTOcrWorker
    ) -> Optional[PopupMatch]:
        """Shift-proof detector for the 3-button MINTA NGUTANG modal with blue 'CICIL 0%' button.

        Modal height varies with dialogue line count, so we locate the bright blue button
        dynamically inside the lower-right modal band, verify the adjacent yellow 'Kasih utang'
        button on the same row and dark-navy modal backdrop above, then click its exact center.
        """
        w, h = client_img.size
        sx1, sy1, sx2, sy2 = int(0.52 * w), int(0.50 * h), int(0.86 * w), int(0.80 * h)
        band = np.asarray(client_img.crop((sx1, sy1, sx2, sy2)), dtype=np.int16)
        if band.size == 0:
            return None

        r, g, b = band[:, :, 0], band[:, :, 1], band[:, :, 2]
        blue_mask = (b >= 170) & (g >= 95) & (g <= 215) & (r <= 90) & ((b - r) >= 95)
        if float(blue_mask.mean()) < 0.06:
            return None

        # Noise-proof row/col projection to isolate the blue button bbox
        row_hits = np.where(blue_mask.mean(axis=1) >= 0.15)[0]
        if row_hits.size < 10:
            return None
        by1_rel, by2_rel = int(row_hits[0]), int(row_hits[-1]) + 1
        col_hits = np.where(blue_mask[by1_rel:by2_rel, :].mean(axis=0) >= 0.30)[0]
        if col_hits.size < 20:
            return None
        bx1_rel, bx2_rel = int(col_hits[0]), int(col_hits[-1]) + 1

        # Convert to normalized full-viewport coordinates
        bx1 = (sx1 + bx1_rel) / w
        bx2 = (sx1 + bx2_rel) / w
        by1 = (sy1 + by1_rel) / h
        by2 = (sy1 + by2_rel) / h
        bw, bh = bx2 - bx1, by2 - by1
        if not (0.10 <= bw <= 0.30 and 0.05 <= bh <= 0.16):
            return None

        blue_fill = float(blue_mask[by1_rel:by2_rel, bx1_rel:bx2_rel].mean())
        if blue_fill < 0.55:
            return None

        # Verify yellow 'Kasih utang' button directly to the left on the same row
        yel_reg = {
            "x1": max(0.20, bx1 - bw * 1.15),
            "y1": by1,
            "x2": max(0.22, bx1 - 0.008),
            "y2": by2,
        }
        yel_ratio = self._color_ratio(self._crop(client_img, yel_reg), "yellow")
        if yel_ratio < 0.38:
            return None

        # Verify dark-navy modal backdrop directly above the buttons
        bg_reg = {
            "x1": max(0.18, bx1 - bw),
            "y1": max(0.18, by1 - 0.13),
            "x2": min(0.86, bx2),
            "y2": max(0.20, by1 - 0.02),
        }
        bg_arr = np.asarray(self._crop(client_img, bg_reg), dtype=np.int16)
        dark_navy_ratio = 0.0
        if bg_arr.size > 0:
            br, bg_g, bb = bg_arr[:, :, 0], bg_arr[:, :, 1], bg_arr[:, :, 2]
            dark_mask = (br <= 75) & (bg_g <= 90) & (bb <= 125)
            dark_navy_ratio = float(dark_mask.mean())

        # Binarize white text on bright blue button for razor-sharp OCR
        btn_crop = self._crop(client_img, {"x1": bx1, "y1": by1, "x2": bx2, "y2": by2})
        gray = np.asarray(ImageOps.grayscale(btn_crop))
        bw_txt = Image.fromarray(np.where(gray >= 210, 0, 255).astype(np.uint8), mode="L")
        res = ocr.recognize_image(bw_txt, scale=2.0, deskew_deg=0.0, high_contrast=False)
        text = (res.get("text") or "").strip().lower()

        ocr_ok = any(
            kw in text or fuzz.partial_ratio(kw, text) >= 75
            for kw in ("cicil 0%", "cicil 0", "cicil", "0%")
        )
        visual_ok = blue_fill >= 0.65 and yel_ratio >= 0.50 and dark_navy_ratio >= 0.50

        if ocr_ok or visual_ok:
            cx = round((bx1 + bx2) * 0.5, 4)
            cy = round((by1 + by2) * 0.5, 4)
            label = text if text else f"visual_blue={blue_fill:.2f},yel={yel_ratio:.2f}"
            return PopupMatch(
                rule_name="cicil_0_persen",
                matched_text=label,
                click_pos=(cx, cy),
            )
        return None

    def detect(self, client_img: Image.Image, ocr: WinRTOcrWorker) -> Optional[PopupMatch]:
        """Return PopupMatch if any configured popup rule matches, else None."""
        if not self.enabled:
            return None

        # Shift-proof check first for 'cicil_0_persen' (modal height shifts with dialogue lines)
        if any(r.get("name") == "cicil_0_persen" for r in self.rules):
            dyn = self._detect_dynamic_cicil(client_img, ocr)
            if dyn is not None:
                return dyn

        for rule in self.rules:
            if not self._matches_rule_colors(client_img, rule):
                continue

            side = rule.get("check_side", "left")
            reg = (
                rule["right_button_region"]
                if side == "right"
                else rule["left_button_region"]
            )
            btn_crop = self._crop(client_img, reg)
            res = ocr.recognize_image(btn_crop, scale=2.5, deskew_deg=0.0, high_contrast=True)
            text = (res.get("text") or "").strip().lower()
            if not text:
                continue

            keywords = [kw.lower() for kw in rule.get("keywords", [])]
            for kw in keywords:
                if kw in text or fuzz.partial_ratio(kw, text) >= 80:
                    pos = rule["click_pos"]
                    return PopupMatch(
                        rule_name=rule.get("name", "popup"),
                        matched_text=text,
                        click_pos=(float(pos[0]), float(pos[1])),
                    )
        return None

    def handle_if_present(
        self,
        client_img: Image.Image,
        win: WindowRect,
        ocr: WinRTOcrWorker,
        dry_run: bool = False,
    ) -> bool:
        """Detect and click the configured button if a known popup is visible."""
        match = self.detect(client_img, ocr)
        if not match:
            return False

        if dry_run:
            sx, sy = win.norm_to_screen(*match.click_pos)
            print(
                f"[POPUP:{match.rule_name}] Terdeteksi '{match.matched_text}' -> "
                f"[DRY-RUN] Akan klik di ({sx}, {sy})"
            )
            return True

        print(f"[POPUP:{match.rule_name}] Terdeteksi '{match.matched_text}' -> Klik {match.rule_name}")
        click_norm(win, match.click_pos[0], match.click_pos[1], clicks=1)
        time.sleep(0.55)
        return True
