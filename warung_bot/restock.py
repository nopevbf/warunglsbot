"""Stock monitoring and automated restock via HP (Belanja Online -> Neobank)."""

from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
from rapidfuzz import fuzz

from .ocr_worker import WinRTOcrWorker
from .win32_io import WindowRect, click_norm, grab_client_image

STOK_SLASH_RE = re.compile(r"stok\s*[:\-]?\s*(\d+)\s*/\s*\d+", re.IGNORECASE)
PLAIN_SLASH_RE = re.compile(r"(\d+)\s*/\s*100")


class RestockManager:
    """Monitors low/empty stock and executes the full HP Belanja Online restock workflow."""

    def __init__(self, cfg: Dict[str, Any]) -> None:
        self.cfg = cfg
        self.restock_cfg = cfg.get("restock", {})
        self.items_cfg = cfg.get("items", {})
        self.enabled = bool(self.restock_cfg.get("enabled", True))
        self.threshold = int(self.restock_cfg.get("min_stock_threshold", 5))
        self.restock_below = int(self.restock_cfg.get("restock_below", self.threshold + 1))
        self.cooldown_sec = float(self.restock_cfg.get("cooldown_sec", 25.0))
        self.step_delay = float(self.restock_cfg.get("step_delay_sec", 1.4))
        self.delays: Dict[str, float] = self.restock_cfg.get("delays", {})
        self.buttons: Dict[str, List[float]] = self.restock_cfg.get("buttons", {})
        self.shop_cards: List[Dict[str, Any]] = self.restock_cfg.get("shop_cards", [])
        self._last_restock_ts: float = 0.0

    def _delay(self, key: str, default: float) -> float:
        return float(self.delays.get(key, default))

    def is_on_cooldown(self, override_sec: Optional[float] = None) -> bool:
        cd = self.cooldown_sec if override_sec is None else float(override_sec)
        return (time.monotonic() - self._last_restock_ts) < cd

    def find_red_badge_items(self, client_img: Image.Image) -> List[str]:
        """Ultra-fast (<2ms) detector for shelf items whose stock badge turned RED (stock < 5)."""
        red_items: List[str] = []
        dx, dy = self.restock_cfg.get("badge_offset", [0.030, -0.017])
        bw, bh = self.restock_cfg.get("badge_size", [0.026, 0.038])
        w, h = client_img.size

        for key, meta in self.items_cfg.items():
            if meta.get("category") == "konter_pulsa":
                continue
            rx, ry = meta["pos"]
            cx, cy = rx + dx, ry + dy
            box = (
                max(0, int((cx - bw / 2) * w)),
                max(0, int((cy - bh / 2) * h)),
                min(w, int((cx + bw / 2) * w)),
                min(h, int((cy + bh / 2) * h)),
            )
            arr = np.asarray(client_img.crop(box), dtype=np.int16)
            if arr.size == 0:
                continue
            r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
            red_mask = (r >= 165) & (g <= 85) & (b <= 85) & ((r - g) >= 85) & ((r - b) >= 85)
            if float(red_mask.mean()) >= 0.14:
                red_items.append(key)
        return red_items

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

    def is_calibrated(self) -> bool:
        required = [
            "stok",
            "belanja_lewat_hp",
            "checkout",
            "lanjut_pilih_kurir",
            "kurir_reguler",
            "bayar",
            "neobank",
            "tutup_hp",
        ]
        return all(k in self.buttons for k in required) and len(self.shop_cards) > 0

    def read_item_stock(
        self,
        client_img: Image.Image,
        ocr: WinRTOcrWorker,
        item_key: str,
    ) -> Optional[int]:
        """OCR the circular stock badge on a shelf item on the main warung screen."""
        meta = self.items_cfg.get(item_key)
        if not meta or meta.get("category") == "konter_pulsa":
            return None

        rx, ry = meta["pos"]
        dx, dy = self.restock_cfg.get("badge_offset", [0.030, -0.017])
        bw, bh = self.restock_cfg.get("badge_size", [0.026, 0.038])
        w, h = client_img.size

        cx = rx + dx
        cy = ry + dy
        box = (
            max(0, int((cx - bw / 2) * w)),
            max(0, int((cy - bh / 2) * h)),
            min(w, int((cx + bw / 2) * w)),
            min(h, int((cy + bh / 2) * h)),
        )
        crop = client_img.crop(box)
        # Badge is white digits on dark/red circle surrounded by a thick white circular ring.
        # Mask out everything outside the inner disc so the white border ring is never OCR'd as 'O'/'0'.
        gray = np.asarray(ImageOps.grayscale(crop))
        ch, cw = gray.shape
        yy, xx = np.ogrid[:ch, :cw]
        cy_px, cx_px = (ch - 1) / 2.0, (cw - 1) / 2.0
        inner_r = min(ch, cw) * 0.36
        inside_disc = ((yy - cy_px) ** 2 + (xx - cx_px) ** 2) <= (inner_r ** 2)
        bw_arr = np.where(inside_disc & (gray >= 175), 0, 255).astype(np.uint8)
        clean = Image.fromarray(bw_arr, mode="L")
        # Scale up and prepend 'Stok ' anchor so WinRT OCR reliably reads single-digit numbers (0-9)
        sw = max(1, int(clean.width * 3.0))
        sh = max(1, int(clean.height * 3.0))
        clean_big = clean.resize((sw, sh), Image.Resampling.NEAREST)

        def _extract_num(raw_txt: str, strip_prefix: bool = False) -> Optional[int]:
            t = raw_txt.strip()
            if strip_prefix:
                t = re.sub(r"^stok\s*[:\-]?\s*", "", t, flags=re.IGNORECASE).strip()
            if not t:
                return None
            # Fix common digit-to-letter OCR confusions on bold white badges
            # (never map O/o -> 0 to avoid circular ring false positives)
            norm = (
                t.replace("I", "1")
                .replace("l", "1")
                .replace("|", "1")
                .replace("g", "9")
                .replace("q", "9")
                .replace("S", "5")
                .replace("s", "5")
                .replace("B", "8")
            )
            found = re.findall(r"\d+", norm)
            if not found:
                return None
            try:
                val = int(found[0])
                return val if 0 <= val <= 999 else None
            except ValueError:
                return None

        # Pass 1: prepend 'Stok' anchor so WinRT OCR reliably reads single-digit badges (0-9)
        canvas = Image.new("L", (sw + 170, sh + 28), 255)
        try:
            anchor_font = ImageFont.truetype("arialbd.ttf", max(20, int(sh * 0.50)))
        except OSError:
            anchor_font = ImageFont.load_default()
        ImageDraw.Draw(canvas).text((12, max(6, int(sh * 0.24))), "Stok", fill=0, font=anchor_font)
        canvas.paste(clean_big, (140, 14))
        res1 = ocr.recognize_image(canvas, scale=1.0, deskew_deg=0.0, high_contrast=False)
        val = _extract_num(res1.get("text", ""), strip_prefix=True)
        if val is not None:
            return val

        # Pass 2 fallback: smooth LANCZOS padded badge (best for 2-digit numbers like 11, 24)
        padded = ImageOps.expand(clean.resize((sw, sh), Image.Resampling.LANCZOS), border=18, fill=255)
        res2 = ocr.recognize_image(padded, scale=1.0, deskew_deg=0.0, high_contrast=False)
        return _extract_num(res2.get("text", ""), strip_prefix=False)

    def find_low_stock_items(
        self,
        client_img: Image.Image,
        ocr: WinRTOcrWorker,
        item_keys: Optional[List[str]] = None,
    ) -> Dict[str, int]:
        """Return dict of {item_key: stock_count} for shelf items with stock < restock_below (< 6)."""
        low: Dict[str, int] = {}
        keys = item_keys or [
            k for k, v in self.items_cfg.items() if v.get("category") != "konter_pulsa"
        ]
        for key in keys:
            count = self.read_item_stock(client_img, ocr, key)
            if count is not None and count < self.restock_below:
                low[key] = count
        return low

    def parse_shop_card(self, card_img: Image.Image, ocr: WinRTOcrWorker) -> Tuple[str, Optional[int]]:
        """Read item text and current stock number (e.g. 'Stok 4/100' -> 4) from a Belanja Online card."""
        res = ocr.recognize_image(card_img, scale=2.0, deskew_deg=0.0, high_contrast=True)
        text = (res.get("text") or "").strip()
        m = STOK_SLASH_RE.search(text) or PLAIN_SLASH_RE.search(text)
        stock = int(m.group(1)) if m else None
        return text, stock

    def is_belanja_online_open(self, client_img: Image.Image) -> bool:
        """Return True if the HP 'BELANJA ONLINE' modal (dark header + yellow 'Belanja' tab) is open."""
        arr = np.asarray(client_img, dtype=np.int16)
        h, w = arr.shape[:2]
        if w < 100 or h < 100:
            return False
        hdr = arr[int(0.08 * h) : int(0.15 * h), int(0.10 * w) : int(0.90 * w)]
        dark_hdr = float(((hdr[:, :, 0] <= 35) & (hdr[:, :, 1] <= 35) & (hdr[:, :, 2] <= 35)).mean())
        tab = arr[int(0.160 * h) : int(0.230 * h), int(0.09 * w) : int(0.35 * w)]
        yel_tab = float(((tab[:, :, 0] >= 200) & (tab[:, :, 1] >= 165) & (tab[:, :, 2] <= 115)).mean())
        return dark_hdr >= 0.45 and yel_tab >= 0.35

    def is_lengkapi_stok_visible(self, client_img: Image.Image) -> bool:
        """Detect the yellow 'Lengkapi stok (min. 2 tiap barang)' banner above shop cards."""
        reg = self.restock_cfg.get(
            "lengkapi_stok_region",
            {"x1": 0.120, "y1": 0.246, "x2": 0.875, "y2": 0.289},
        )
        arr = np.asarray(self._crop(client_img, reg), dtype=np.int16)
        if arr.size == 0:
            return False
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        yel = (r >= 215) & (g >= 175) & (b <= 110)
        return float(yel.mean()) >= 0.55

    def is_instan_selected(self, client_img: Image.Image) -> bool:
        """Return True if the 'Instan' courier card has the green selected border/fill."""
        reg = self.restock_cfg.get(
            "kurir_instan_region",
            {"x1": 0.481, "y1": 0.292, "x2": 0.667, "y2": 0.815},
        )
        arr = np.asarray(self._crop(client_img, reg), dtype=np.int16)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        # Selected Instan card has dark-green tint fill + bright green border & '✓ Dipilih'
        green_mask = (g >= 55) & ((g - r) >= 12) & ((g - b) >= 12)
        return float(green_mask.mean()) >= 0.20

    def find_ya_bayar_button(
        self,
        client_img: Image.Image,
        ocr: WinRTOcrWorker,
    ) -> Tuple[float, float]:
        """Locate the 'Ya, bayar' confirmation button via OCR, falling back to configured coordinates."""
        fallback = self.buttons.get("ya_bayar_fallback", [0.592, 0.627])
        reg = self.restock_cfg.get(
            "ya_bayar_search_region",
            {"x1": 0.300, "y1": 0.500, "x2": 0.750, "y2": 0.760},
        )
        crop = self._crop(client_img, reg)
        scale = 2.0
        res = ocr.recognize_image(crop, scale=scale, deskew_deg=0.0, high_contrast=True)
        cw, ch = crop.size

        for line in res.get("lines", []):
            txt = (line.get("text") or "").strip().lower()
            if "bayar" in txt or fuzz.partial_ratio("ya, bayar", txt) >= 80:
                words = line.get("words") or []
                if words:
                    xs = [float(w["x"]) for w in words]
                    ys = [float(w["y"]) for w in words]
                    x2s = [float(w["x"]) + float(w["w"]) for w in words]
                    y2s = [float(w["y"]) + float(w["h"]) for w in words]
                    cx_crop = ((min(xs) + max(x2s)) * 0.5) / scale
                    cy_crop = ((min(ys) + max(y2s)) * 0.5) / scale
                    rx = reg["x1"] + (cx_crop / max(1, cw)) * (reg["x2"] - reg["x1"])
                    ry = reg["y1"] + (cy_crop / max(1, ch)) * (reg["y2"] - reg["y1"])
                    return round(rx, 4), round(ry, 4)

        return float(fallback[0]), float(fallback[1])

    def _matches_target(self, card_text: str, target_items: List[str]) -> bool:
        low_text = card_text.lower()
        for target in target_items:
            t_low = target.lower()
            if t_low in low_text or fuzz.partial_ratio(t_low, low_text) >= 78:
                return True
            for alias in self.items_cfg.get(target, {}).get("aliases", []):
                if alias.lower() in low_text or fuzz.partial_ratio(alias.lower(), low_text) >= 78:
                    return True
        return False

    def _click_btn(self, win: WindowRect, name: str, wait_sec: Optional[float] = None) -> None:
        pos = self.buttons[name]
        click_norm(win, pos[0], pos[1], clicks=1)
        time.sleep(self.step_delay if wait_sec is None else wait_sec)

    def run_restock(
        self,
        win: WindowRect,
        ocr: WinRTOcrWorker,
        target_items: Optional[List[str]] = None,
        dry_run: bool = False,
        reason: str = "",
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Execute: STOK -> Belanja lewat HP -> +5 low-stock items -> Checkout -> Kurir -> Bayar -> neobank -> Ya, bayar -> TUTUP HP."""
        if not self.enabled or not self.is_calibrated():
            return False

        log = log_cb or print
        targets = target_items or []
        log(f"[RESTOK] Memulai auto-restok via HP ({reason or 'stok menipis'})...")

        if dry_run:
            log(
                "  [DRY-RUN] Alur: STOK -> Belanja lewat HP -> +5 barang stok <= "
                f"{self.threshold} -> Checkout -> Lanjut: Pilih Kurir -> "
                "Reguler (atau skip jika Instan terpilih) -> Bayar -> neobank -> Ya, bayar -> TUTUP HP"
            )
            return True

        # 1. Klik STOK -> Belanja lewat HP (santai menunggu animasi jendela terbuka)
        self._click_btn(win, "stok", wait_sec=self._delay("after_stok", 1.4))
        self._click_btn(win, "belanja_lewat_hp", wait_sec=self._delay("after_belanja_hp", 2.0))

        # 2. Scan kartu di BELANJA ONLINE (sudah terurut dari stok terkecil) & klik +5 (2x = +10)
        shop_img = grab_client_image(win)
        if not self.is_belanja_online_open(shop_img):
            # Tunggu sebentar jika animasi HP masih berjalan
            time.sleep(0.9)
            shop_img = grab_client_image(win)
        if not self.is_belanja_online_open(shop_img):
            log("[RESTOK] Layar BELANJA ONLINE tidak terbuka -> batal restok (hindari salah klik).")
            self._last_restock_ts = time.monotonic()
            return False
        added_count = 0

        # Jika ada barang stok < 2, muncul banner kuning 'Lengkapi stok (min. 2 tiap barang)'
        # yang menggeser posisi kartu ke bawah; klik tombol ini terlebih dahulu sebelum +5 x2!
        if self.is_lengkapi_stok_visible(shop_img):
            lx, ly = self.buttons.get("lengkapi_stok", [0.496, 0.267])
            log(f"  -> Terdeteksi 'Lengkapi stok (min. 2 tiap barang)' -> Klik dulu di ({lx}, {ly})")
            click_norm(win, lx, ly, clicks=1)
            time.sleep(self._delay("after_lengkapi_stok", 0.8))
            added_count += 1
            shop_img = grab_client_image(win)

        # Jika banner kuning masih tampil setelah diklik, geser koordinat kartu & tombol +5 ke bawah
        y_shift = (
            float(self.restock_cfg.get("lengkapi_stok_y_shift", 0.061))
            if self.is_lengkapi_stok_visible(shop_img)
            else 0.0
        )

        plus5_clicks = max(1, int(self.restock_cfg.get("plus5_clicks", 2)))
        plus5_wait = self._delay("after_plus5", 0.55)
        for idx, card in enumerate(self.shop_cards):
            reg = card["region"]
            if y_shift > 0.0:
                reg = {
                    "x1": reg["x1"],
                    "y1": min(0.76, reg["y1"] + y_shift),
                    "x2": reg["x2"],
                    "y2": min(0.765, reg["y2"] + y_shift),
                }
            card_crop = self._crop(shop_img, reg)
            card_text, stock = self.parse_shop_card(card_crop, ocr)
            is_low = stock is not None and stock < self.restock_below
            is_target = bool(targets) and self._matches_target(card_text, targets)

            if is_low or is_target:
                px, py = card["plus5"]
                py_eff = min(0.742, py + y_shift) if y_shift > 0.0 else py
                log(f"  -> [+5 x{plus5_clicks}] Kartu #{idx + 1} (stok={stock}): {card_text[:40]}")
                click_norm(win, px, py_eff, clicks=plus5_clicks, delay_sec=0.35)
                time.sleep(plus5_wait)
                added_count += 1
            elif stock is not None and stock >= self.restock_below and not targets:
                # Belanja tab sudah terurut naik dari stok terkecil; boleh berhenti cepat
                break

        if added_count == 0:
            log("[RESTOK] Tidak ada barang yang perlu dibeli -> Tutup HP.")
            self._click_btn(win, "tutup_hp", wait_sec=self._delay("after_tutup_hp", 1.3))
            self._last_restock_ts = time.monotonic()
            return False

        # 3. Checkout -> Lanjut: Pilih Kurir
        log(f"[RESTOK] {added_count} barang ditambah (+{5 * plus5_clicks}) -> Checkout...")
        self._click_btn(win, "checkout", wait_sec=self._delay("after_checkout", 1.5))
        self._click_btn(win, "lanjut_pilih_kurir", wait_sec=self._delay("after_lanjut_kurir", 1.5))

        # 4. Pilih Kurir: default Reguler, kecuali Instan sudah terpilih (hijau)
        kurir_img = grab_client_image(win)
        if self.is_instan_selected(kurir_img):
            log("  -> Kurir Instan sudah terpilih, lanjut langsung ke Bayar.")
        else:
            log("  -> Memilih kurir Reguler...")
            self._click_btn(win, "kurir_reguler", wait_sec=self._delay("after_kurir_reguler", 0.9))

        # 5. Bayar -> pilih neobank
        self._click_btn(win, "bayar", wait_sec=self._delay("after_bayar", 1.5))
        log("  -> Memilih pembayaran neobank...")
        self._click_btn(win, "neobank", wait_sec=self._delay("after_neobank", 1.5))

        # 6. Konfirmasi 'Ya, bayar'
        confirm_img = grab_client_image(win)
        yb_x, yb_y = self.find_ya_bayar_button(confirm_img, ocr)
        log(f"  -> Klik 'Ya, bayar' di ({yb_x}, {yb_y})...")
        click_norm(win, yb_x, yb_y, clicks=1)
        time.sleep(self._delay("after_ya_bayar", 1.8))

        # 7. Tutup HP
        log("  -> Klik TUTUP HP...")
        self._click_btn(win, "tutup_hp", wait_sec=self._delay("after_tutup_hp", 1.3))
        self._last_restock_ts = time.monotonic()
        log("[RESTOK] Auto-restok via neobank selesai!")
        return True
