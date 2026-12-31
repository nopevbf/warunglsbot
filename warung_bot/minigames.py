"""Mini-game automation handlers for Warung Life Simulator (e.g. Nasi Kotak)."""

from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image
from rapidfuzz import fuzz

from .ocr_worker import WinRTOcrWorker
from .win32_io import WindowRect, click_norm

QTY_RE = re.compile(r"^\s*([0-9Il|])\s*[x×]\b", re.IGNORECASE)


class NasiKotakHandler:
    """Automates the 'Siapkan Nasi Kotak Jumat Berkah' mini-game.

    Reads the target item on the left receipt slip (e.g. '1x TELUR'), scans the 4 shuffled
    right-side option buttons in a single OCR call, and clicks the matching button immediately.
    """

    CONFIG_KEY = "nasi_kotak"
    LOG_TAG = "NASI KOTAK"
    IGNORE_SUBSTRINGS = ("NASI KOTAK", "JUMAT", "BERKAH")
    PARSE_QTY = True

    DEFAULT_LEFT_RECEIPT = {"x1": 0.160, "y1": 0.460, "x2": 0.385, "y2": 0.635}
    DEFAULT_LEFT_VISIBLE = {"x1": 0.160, "y1": 0.360, "x2": 0.382, "y2": 0.740}
    DEFAULT_RIGHT_TEXT = {"x1": 0.655, "y1": 0.240, "x2": 0.945, "y2": 0.880}
    DEFAULT_ROW_CENTERS = [0.312, 0.477, 0.643, 0.808]

    def __init__(self, cfg: Dict[str, Any]) -> None:
        mg_cfg = cfg.get("minigames", {}).get(self.CONFIG_KEY, {})
        self.left_target_reg = mg_cfg.get("left_target", self.DEFAULT_LEFT_RECEIPT)
        self.left_vis_reg = mg_cfg.get("left_visible", self.DEFAULT_LEFT_VISIBLE)
        self.right_text_reg = mg_cfg.get("right_text", self.DEFAULT_RIGHT_TEXT)
        self.row_centers: List[float] = list(mg_cfg.get("row_centers", self.DEFAULT_ROW_CENTERS))
        self.click_x = float(mg_cfg.get("click_x", 0.760))
        self.loop_interval_sec = float(mg_cfg.get("loop_interval_sec", 0.06))
        self.click_delay_sec = float(mg_cfg.get("click_delay_sec", 0.04))
        self.post_click_cooldown_sec = float(mg_cfg.get("post_click_cooldown_sec", 0.18))
        self._last_unmatched_sig = ""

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
    def _white_ratio(crop: Image.Image) -> float:
        arr = np.asarray(crop, dtype=np.int16)
        if arr.size == 0:
            return 0.0
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        return float(((r >= 220) & (g >= 215) & (b >= 195)).mean())

    def is_visible(self, client_img: Image.Image) -> bool:
        """Fast check that both the left white/cream card and right 4 option cards are on screen."""
        left_r = self._white_ratio(self._crop(client_img, self.left_vis_reg))
        right_r = self._white_ratio(self._crop(client_img, self.right_text_reg))
        return left_r >= 0.55 and right_r >= 0.45

    def read_target(self, client_img: Image.Image, ocr: WinRTOcrWorker) -> Tuple[int, str]:
        """Return (quantity, target_label) from the left card (e.g. (1, 'TELUR') or (1, 'ABAH KARTA'))."""
        crop = self._crop(client_img, self.left_target_reg)
        res = ocr.recognize_image(crop, scale=1.6, deskew_deg=0.0, high_contrast=False)
        lines = [str(ln.get("text", "")).strip() for ln in res.get("lines", []) if str(ln.get("text", "")).strip()]
        if not lines:
            raw = (res.get("text") or "").strip()
            lines = [raw] if raw else []

        qty = 1
        name_parts: List[str] = []
        for ln in lines:
            up = ln.upper()
            if any(sub in up for sub in self.IGNORE_SUBSTRINGS):
                continue
            m = QTY_RE.match(ln) if self.PARSE_QTY else None
            if m:
                try:
                    raw_d = m.group(1)
                    q = 1 if raw_d in ("I", "l", "|") else int(raw_d)
                    if 1 <= q <= 9:
                        qty = q
                except ValueError:
                    pass
                rest = ln[m.end() :].strip()
                if rest:
                    name_parts.append(rest)
            else:
                # Ignore stray pure-punctuation / dash lines
                cleaned = re.sub(r"[^A-Za-z0-9 ]+", "", ln).strip()
                if cleaned:
                    name_parts.append(cleaned)

        target = " ".join(name_parts).strip()
        return qty, target

    def read_options(
        self,
        client_img: Image.Image,
        ocr: WinRTOcrWorker,
    ) -> List[Tuple[int, str, Tuple[float, float]]]:
        """Read all 4 shuffled right-side option buttons in a single OCR pass."""
        w, h = client_img.size
        reg = self.right_text_reg
        x1_px, y1_px = int(reg["x1"] * w), int(reg["y1"] * h)
        crop = self._crop(client_img, reg)
        scale = 1.6
        res = ocr.recognize_image(crop, scale=scale, deskew_deg=0.0, high_contrast=False)

        row_words: Dict[int, List[Tuple[float, str]]] = {}
        for line in res.get("lines", []):
            for wd in line.get("words", []):
                txt = str(wd.get("text", "")).strip()
                if not txt:
                    continue
                xc_norm = (x1_px + (float(wd["x"]) + float(wd["w"]) * 0.5) / scale) / w
                yc_norm = (y1_px + (float(wd["y"]) + float(wd["h"]) * 0.5) / scale) / h
                row_idx = min(
                    range(len(self.row_centers)),
                    key=lambda ri: abs(yc_norm - self.row_centers[ri]),
                )
                row_words.setdefault(row_idx, []).append((xc_norm, txt))

        options: List[Tuple[int, str, Tuple[float, float]]] = []
        for row_idx in sorted(row_words.keys()):
            wlist = row_words[row_idx]
            wlist.sort(key=lambda item: item[0])
            label = " ".join(t for _, t in wlist).strip()
            if label:
                options.append((row_idx, label, (self.click_x, self.row_centers[row_idx])))
        return options

    @staticmethod
    def match_option(
        target: str,
        options: List[Tuple[int, str, Tuple[float, float]]],
        min_score: float = 70.0,
    ) -> Optional[Tuple[int, str, Tuple[float, float], float]]:
        """Find the best matching right-side button for the left target label."""
        if not target or not options:
            return None
        t_norm = re.sub(r"\s+", " ", target).strip().lower()
        best: Optional[Tuple[int, str, Tuple[float, float], float]] = None
        for row_idx, label, pos in options:
            l_norm = re.sub(r"\s+", " ", label).strip().lower()
            if t_norm == l_norm:
                return (row_idx, label, pos, 100.0)
            score = max(float(fuzz.ratio(t_norm, l_norm)), float(fuzz.WRatio(t_norm, l_norm)))
            if best is None or score > best[3]:
                best = (row_idx, label, pos, score)
        if best and best[3] >= min_score:
            return best
        return None

    def process_frame(
        self,
        win: WindowRect,
        client_img: Image.Image,
        ocr: WinRTOcrWorker,
        dry_run: bool = False,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> bool:
        log = log_cb or print
        if not self.is_visible(client_img):
            self._last_unmatched_sig = ""
            return False

        qty, target = self.read_target(client_img, ocr)
        if not target:
            return False

        options = self.read_options(client_img, ocr)
        matched = self.match_option(target, options)
        if not matched:
            sig = f"{target}|{[o[1] for o in options]}"
            if sig != self._last_unmatched_sig:
                log(f"[{self.LOG_TAG}] Target '{target}' belum cocok dengan opsi {[o[1] for o in options]}")
                self._last_unmatched_sig = sig
            return False

        self._last_unmatched_sig = ""
        row_idx, label, pos, score = matched
        sx, sy = win.norm_to_screen(*pos)
        prefix = f"{qty}x " if self.PARSE_QTY else ""
        if dry_run:
            log(f"[{self.LOG_TAG}] [DRY-RUN] Target '{prefix}{target}' -> Baris #{row_idx + 1} '{label}' ({score:.0f}%) di ({sx}, {sy})")
            return True

        log(f"[{self.LOG_TAG}] {prefix}{target} -> Klik '{label}' (Baris #{row_idx + 1}) di ({sx}, {sy})")
        click_norm(win, pos[0], pos[1], clicks=qty, delay_sec=self.click_delay_sec)
        time.sleep(self.post_click_cooldown_sec)
        return True


class SembakoHandler(NasiKotakHandler):
    """Automates the 'Bagi Sembako Bareng Pak RT' mini-game.

    Reads the recipient name on the left 'KARTU SEMBAKO RT 05' card (e.g. 'ABAH KARTA'),
    scans the 4 shuffled right-side recipient buttons in a single OCR pass, and clicks
    the matching recipient button immediately.
    """

    CONFIG_KEY = "sembako"
    LOG_TAG = "SEMBAKO"
    IGNORE_SUBSTRINGS = ("KARTU SEMBAKO", "PENERIMA", "SEMBAKO", "RT 05", "RT05")
    PARSE_QTY = False

    DEFAULT_LEFT_VISIBLE = {"x1": 0.120, "y1": 0.360, "x2": 0.420, "y2": 0.640}
    DEFAULT_LEFT_RECEIPT = {"x1": 0.250, "y1": 0.420, "x2": 0.420, "y2": 0.560}
    DEFAULT_RIGHT_TEXT = {"x1": 0.655, "y1": 0.235, "x2": 0.945, "y2": 0.880}
    DEFAULT_ROW_CENTERS = [0.307, 0.474, 0.638, 0.806]


class PesananAsepHandler(NasiKotakHandler):
    """Turbo automation for the 'Antar Pesanan Kang Asep' mini-game.

    Left yellow 'UNTUK: <NAMA>' banner changes randomly each order, while the 4 right-side
    house/recipient buttons stay in a fixed order for the entire round. Scans the right
    buttons once per round and caches them so every subsequent click only needs 1 tiny OCR
    read on the left yellow banner.
    """

    CONFIG_KEY = "pesanan_asep"
    LOG_TAG = "PESANAN ASEP"
    IGNORE_SUBSTRINGS = ("UNTUK",)
    PARSE_QTY = False

    DEFAULT_LEFT_VISIBLE = {"x1": 0.165, "y1": 0.248, "x2": 0.380, "y2": 0.356}
    DEFAULT_LEFT_RECEIPT = {"x1": 0.165, "y1": 0.250, "x2": 0.382, "y2": 0.358}
    DEFAULT_RIGHT_TEXT = {"x1": 0.655, "y1": 0.240, "x2": 0.875, "y2": 0.885}
    DEFAULT_ROW_CENTERS = [0.312, 0.478, 0.644, 0.812]

    def __init__(self, cfg: Dict[str, Any]) -> None:
        super().__init__(cfg)
        self._cached_options: List[Tuple[int, str, Tuple[float, float]]] = []

    @staticmethod
    def _yellow_ratio(crop: Image.Image) -> float:
        arr = np.asarray(crop, dtype=np.int16)
        if arr.size == 0:
            return 0.0
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        return float(((r >= 220) & (g >= 180) & (b <= 110)).mean())

    def is_visible(self, client_img: Image.Image) -> bool:
        """Detect left yellow 'UNTUK:' banner + right 4 white recipient cards."""
        left_y = self._yellow_ratio(self._crop(client_img, self.left_vis_reg))
        right_w = self._white_ratio(self._crop(client_img, self.right_text_reg))
        return left_y >= 0.45 and right_w >= 0.45

    def process_frame(
        self,
        win: WindowRect,
        client_img: Image.Image,
        ocr: WinRTOcrWorker,
        dry_run: bool = False,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> bool:
        log = log_cb or print
        if not self.is_visible(client_img):
            if self._cached_options:
                self._cached_options = []
            self._last_unmatched_sig = ""
            return False

        # Scan the 4 fixed right-side options once per round and cache them for turbo clicks
        if len(self._cached_options) < 4:
            scanned = self.read_options(client_img, ocr)
            if len(scanned) >= len(self._cached_options):
                self._cached_options = scanned
                if len(scanned) == 4:
                    names = ", ".join(f"#{i + 1} {lbl}" for i, lbl, _ in scanned)
                    log(f"[{self.LOG_TAG}] 4 opsi kanan di-cache (urutan tetap): {names}")

        _, target = self.read_target(client_img, ocr)
        if not target:
            return False

        matched = self.match_option(target, self._cached_options)
        if not matched:
            # Refresh cache once in case the initial scan missed a row (e.g. during MULAI! overlay)
            refreshed = self.read_options(client_img, ocr)
            if refreshed:
                self._cached_options = refreshed
                matched = self.match_option(target, self._cached_options)

        if not matched:
            sig = f"{target}|{[o[1] for o in self._cached_options]}"
            if sig != self._last_unmatched_sig:
                log(f"[{self.LOG_TAG}] Target '{target}' belum cocok dengan opsi {[o[1] for o in self._cached_options]}")
                self._last_unmatched_sig = sig
            return False

        self._last_unmatched_sig = ""
        row_idx, label, pos, score = matched
        sx, sy = win.norm_to_screen(*pos)
        if dry_run:
            log(f"[{self.LOG_TAG}] [DRY-RUN] Target '{target}' -> Baris #{row_idx + 1} '{label}' ({score:.0f}%) di ({sx}, {sy})")
            return True

        log(f"[{self.LOG_TAG}] {target} -> Klik '{label}' (Baris #{row_idx + 1}) di ({sx}, {sy})")
        click_norm(win, pos[0], pos[1], clicks=1, delay_sec=self.click_delay_sec)
        time.sleep(self.post_click_cooldown_sec)
        return True


class PesananGiskaHandler(NasiKotakHandler):
    """Turbo automation for the 'Packing Pesanan Mba Giska' mini-game.

    Reads the white product name inside the left dark-navy pill (e.g. 'MINYAK GORENG'),
    maps it via the configurable cheat sheet to 'kecil' / 'sedang' / 'besar', and clicks
    the fixed right-side box button immediately (zero right-side OCR needed).
    """

    CONFIG_KEY = "pesanan_giska"
    LOG_TAG = "PESANAN GISKA"

    DEFAULT_LEFT_VISIBLE = {"x1": 0.215, "y1": 0.798, "x2": 0.325, "y2": 0.872}
    DEFAULT_LEFT_TARGET = {"x1": 0.130, "y1": 0.785, "x2": 0.410, "y2": 0.885}
    DEFAULT_RIGHT_AREA = {"x1": 0.680, "y1": 0.240, "x2": 0.940, "y2": 0.885}
    DEFAULT_BUTTONS: Dict[str, List[float]] = {
        "kecil": [0.760, 0.337],
        "sedang": [0.760, 0.562],
        "besar": [0.760, 0.786],
    }
    DEFAULT_CATEGORIES: Dict[str, List[str]] = {
        "kecil": ["kopi sachet", "rinso", "sunlight", "obat", "permen"],
        "sedang": ["minyak goreng", "sirup", "biskuit"],
        "besar": ["gas melon", "lpg", "lpg 3 kg", "galon", "beras"],
    }

    def __init__(self, cfg: Dict[str, Any]) -> None:
        super().__init__(cfg)
        mg_cfg = cfg.get("minigames", {}).get(self.CONFIG_KEY, {})
        self.left_vis_reg = mg_cfg.get("left_visible", self.DEFAULT_LEFT_VISIBLE)
        self.left_target_reg = mg_cfg.get("left_target", self.DEFAULT_LEFT_TARGET)
        self.right_text_reg = mg_cfg.get("right_text", self.DEFAULT_RIGHT_AREA)
        self.size_buttons: Dict[str, Tuple[float, float]] = {
            k: (float(v[0]), float(v[1]))
            for k, v in mg_cfg.get("buttons", self.DEFAULT_BUTTONS).items()
        }
        raw_cats = mg_cfg.get("categories", self.DEFAULT_CATEGORIES)
        self.item_to_size: List[Tuple[str, str]] = []
        for size_key, names in raw_cats.items():
            for name in names:
                cleaned = re.sub(r"\s+", " ", str(name)).strip().lower()
                if cleaned:
                    self.item_to_size.append((cleaned, size_key.lower()))

    @staticmethod
    def _dark_navy_ratio(crop: Image.Image) -> float:
        arr = np.asarray(crop, dtype=np.int16)
        if arr.size == 0:
            return 0.0
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        # Dark-navy pill backdrop OR white text sitting inside the pill
        navy_or_white = ((r <= 80) & (g <= 95) & (b <= 125)) | ((r >= 200) & (g >= 200) & (b >= 200))
        navy_only = (r <= 80) & (g <= 95) & (b <= 125)
        return float(navy_only.mean()) if float(navy_or_white.mean()) >= 0.70 else 0.0

    def is_visible(self, client_img: Image.Image) -> bool:
        """Detect left dark-navy product pill + right 3 white box buttons."""
        left_d = self._dark_navy_ratio(self._crop(client_img, self.left_vis_reg))
        right_w = self._white_ratio(self._crop(client_img, self.right_text_reg))
        return left_d >= 0.40 and right_w >= 0.55

    def read_product_name(self, client_img: Image.Image, ocr: WinRTOcrWorker) -> str:
        """Extract white uppercase product text from the left dark-navy pill."""
        crop = self._crop(client_img, self.left_target_reg)
        arr = np.asarray(crop, dtype=np.int16)
        if arr.size == 0:
            return ""
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        # Isolate pure bright white text -> black (0) on white (255); wooden table vanishes cleanly
        white_txt = (r >= 205) & (g >= 205) & (b >= 205)
        bw = Image.fromarray(np.where(white_txt, 0, 255).astype(np.uint8), mode="L")
        res = ocr.recognize_image(bw, scale=1.8, deskew_deg=0.0, high_contrast=False)
        raw = (res.get("text") or "").strip()
        return re.sub(r"[^A-Za-z0-9 ]+", " ", raw).strip()

    def classify_product(self, product_text: str, min_score: float = 72.0) -> Optional[Tuple[str, str, float]]:
        """Return (size_key, matched_item, score) for a product name using the cheat sheet."""
        if not product_text:
            return None
        norm = re.sub(r"\s+", " ", product_text).strip().lower()
        for item_name, size_key in self.item_to_size:
            if norm == item_name:
                return (size_key, item_name, 100.0)
        best: Optional[Tuple[str, str, float]] = None
        for item_name, size_key in self.item_to_size:
            score = max(float(fuzz.ratio(norm, item_name)), float(fuzz.WRatio(norm, item_name)))
            if best is None or score > best[2]:
                best = (size_key, item_name, score)
        if best and best[2] >= min_score:
            return best
        return None

    def process_frame(
        self,
        win: WindowRect,
        client_img: Image.Image,
        ocr: WinRTOcrWorker,
        dry_run: bool = False,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> bool:
        log = log_cb or print
        if not self.is_visible(client_img):
            self._last_unmatched_sig = ""
            return False

        product = self.read_product_name(client_img, ocr)
        if not product:
            return False

        classified = self.classify_product(product)
        if not classified:
            if product != self._last_unmatched_sig:
                log(f"[{self.LOG_TAG}] Produk '{product}' belum ada di cheat sheet!")
                self._last_unmatched_sig = product
            return False

        self._last_unmatched_sig = ""
        size_key, matched_name, score = classified
        pos = self.size_buttons[size_key]
        sx, sy = win.norm_to_screen(*pos)
        if dry_run:
            log(f"[{self.LOG_TAG}] [DRY-RUN] '{product}' ({matched_name}, {score:.0f}%) -> {size_key.upper()} di ({sx}, {sy})")
            return True

        log(f"[{self.LOG_TAG}] {product} -> Klik {size_key.upper()} di ({sx}, {sy})")
        click_norm(win, pos[0], pos[1], clicks=1, delay_sec=self.click_delay_sec)
        time.sleep(self.post_click_cooldown_sec)
        return True


MINIGAME_REGISTRY = {
    "nasi_kotak": NasiKotakHandler,
    "sembako": SembakoHandler,
    "pesanan_asep": PesananAsepHandler,
    "pesanan_giska": PesananGiskaHandler,
}


def create_minigame_handler(minigame_id: str, cfg: Dict[str, Any]) -> NasiKotakHandler:
    cls = MINIGAME_REGISTRY.get(minigame_id, NasiKotakHandler)
    return cls(cfg)
