"""Order sticky-note detector and OCR parser with multi-line wrap support & RapidFuzz matching."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image
from rapidfuzz import fuzz, process


@dataclass
class OrderItem:
    item_key: str
    category: str
    pos: Tuple[float, float]
    done: int
    total: int
    raw_text: str
    score: float

    @property
    def remaining(self) -> int:
        return max(0, self.total - self.done)


# Regex for progress counters like 0/1, 1/3, 0 / 2, O/1, 0/l, 0/:
PROGRESS_RE = re.compile(r"([0-9OoIl])\s*[/\\|]\s*([0-9OoIl!:i])")
# Standalone 3-char counter when OCR reads thin '/' as '1' or 'l' (e.g. '011' -> 0/1, '111' -> 1/1)
COMPACT_PROGRESS_RE = re.compile(r"^([0-9OoIl])[1Il]([1-9])$")


def _fix_digit(ch: str) -> int:
    mapping = {"O": "0", "o": "0", "I": "1", "l": "1", "i": "1", "!": "1", ":": "1"}
    return int(mapping.get(ch, ch))


def is_order_note_visible(client_img: Image.Image, region_cfg: Dict[str, Any]) -> Tuple[bool, float]:
    """Detect whether the yellow PESANAN sticky note is currently visible on screen."""
    w, h = client_img.size
    box = (
        int(region_cfg["x1"] * w),
        int(region_cfg["y1"] * h),
        int(region_cfg["x2"] * w),
        int(region_cfg["y2"] * h),
    )
    crop = np.asarray(client_img.crop(box), dtype=np.int16)
    r, g, b = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    yellow_mask = (r >= 200) & (g >= 190) & (b <= 210) & ((r - b) >= 35) & ((g - b) >= 25)
    ratio = float(yellow_mask.mean())
    return ratio >= 0.28, ratio


def crop_region(client_img: Image.Image, region_cfg: Dict[str, Any]) -> Image.Image:
    w, h = client_img.size
    box = (
        int(region_cfg["x1"] * w),
        int(region_cfg["y1"] * h),
        int(region_cfg["x2"] * w),
        int(region_cfg["y2"] * h),
    )
    return client_img.crop(box)


def crop_dynamic_order_note(client_img: Image.Image, region_cfg: Dict[str, Any]) -> Image.Image:
    """Dynamically expand the yellow PESANAN sticky note crop downward for long orders (4-8+ items).

    Scans contiguously downward from y1 until the yellow paper ends, stopping cleanly before
    customer dialogue text or background signs below the note.
    """
    w, h = client_img.size
    x1 = int(region_cfg["x1"] * w)
    x2 = int(max(region_cfg["x2"], 0.588) * w)
    y1 = int(region_cfg["y1"] * h)
    base_y2 = float(region_cfg["y2"])
    max_y2 = float(region_cfg.get("max_y2", 0.74))
    scan_y2 = int(min(1.0, max_y2) * h)

    band = np.asarray(client_img.crop((x1, y1, x2, scan_y2)), dtype=np.int16)
    if band.size == 0:
        return crop_region(client_img, region_cfg)

    r, g, b = band[:, :, 0], band[:, :, 1], band[:, :, 2]
    ymask = (r >= 200) & (g >= 190) & (b <= 210) & ((r - b) >= 35) & ((g - b) >= 25)
    row_cov = ymask.mean(axis=1)

    last_yellow = 0
    gap = 0
    started = False
    gap_limit = max(8, int(h * 0.012))
    for i, cov in enumerate(row_cov):
        if cov >= 0.45:
            started = True
            last_yellow = i
            gap = 0
        elif started:
            gap += 1
            if gap >= gap_limit:
                break

    if started and last_yellow > 0:
        det_y2 = min(max_y2, ((y1 + last_yellow + 1) / h) + 0.012)
        final_y2 = max(base_y2, det_y2)
    else:
        final_y2 = base_y2

    return client_img.crop((x1, y1, x2, int(final_y2 * h)))


def crop_order_text(note_crop: Image.Image) -> Image.Image:
    """Trim the left thumbnail-icon strip (~16%) of the PESANAN sticky note so OCR sees clean text."""
    w, h = note_crop.size
    if w < 60:
        return note_crop
    return note_crop.crop((int(w * 0.16), 0, w, h))


def is_laris_order_visible(client_img: Image.Image, laris_cfg: Dict[str, Any]) -> Tuple[bool, float]:
    """Detect whether the Mode Laris blue 'PESANAN' pill + white order card is visible."""
    w, h = client_img.size
    pill = laris_cfg.get("order_pill", {"x1": 0.340, "y1": 0.508, "x2": 0.470, "y2": 0.560})
    pbox = (int(pill["x1"] * w), int(pill["y1"] * h), int(pill["x2"] * w), int(pill["y2"] * h))
    parr = np.asarray(client_img.crop(pbox), dtype=np.int16)
    if parr.size == 0:
        return False, 0.0
    pr, pg, pb = parr[:, :, 0], parr[:, :, 1], parr[:, :, 2]
    blue_ratio = float(((pb >= 195) & (pg >= 145) & (pr <= 125) & ((pb - pr) >= 80)).mean())

    card = laris_cfg.get("order_card", {"x1": 0.300, "y1": 0.545, "x2": 0.512, "y2": 0.635})
    cbox = (int(card["x1"] * w), int(card["y1"] * h), int(card["x2"] * w), int(card["y2"] * h))
    carr = np.asarray(client_img.crop(cbox), dtype=np.int16)
    if carr.size == 0:
        return False, 0.0
    cr, cg, cb = carr[:, :, 0], carr[:, :, 1], carr[:, :, 2]
    white_ratio = float(((cr >= 210) & (cg >= 215) & (cb >= 220)).mean())
    return (blue_ratio >= 0.22 and white_ratio >= 0.35), white_ratio


def crop_laris_order_card(client_img: Image.Image, laris_cfg: Dict[str, Any]) -> Image.Image:
    """Dynamically crop the white Mode Laris order card (trims left icon strip for fast OCR)."""
    w, h = client_img.size
    card = laris_cfg.get("order_card", {"x1": 0.300, "y1": 0.545, "x2": 0.512, "y2": 0.635, "max_y2": 0.800})
    x1 = int(card["x1"] * w)
    x2 = int(card["x2"] * w)
    y1 = int(card["y1"] * h)
    base_y2 = float(card.get("y2", 0.635))
    max_y2 = float(card.get("max_y2", 0.800))
    scan_y2 = int(min(1.0, max_y2) * h)

    band = np.asarray(client_img.crop((x1, y1, x2, scan_y2)), dtype=np.int16)
    final_y2 = base_y2
    if band.size > 0:
        r, g, b = band[:, :, 0], band[:, :, 1], band[:, :, 2]
        wmask = (r >= 205) & (g >= 210) & (b >= 215)
        row_cov = wmask.mean(axis=1)
        left_cov = wmask[:, 2:min(14, wmask.shape[1])].mean(axis=1)
        right_cov = wmask[:, max(0, wmask.shape[1] - 14) : max(1, wmask.shape[1] - 2)].mean(axis=1)
        last_white = 0
        gap = 0
        started = False
        gap_limit = max(8, int(h * 0.012))
        for i in range(len(row_cov)):
            # Use 0.25 coverage OR white left+right margins so wide rows like 'Granita Cappucino 1/1 ✓'
            # never prematurely terminate the downward scan on 5-6 item BORONGAN orders.
            is_card = (row_cov[i] >= 0.25) or (left_cov[i] >= 0.50 and right_cov[i] >= 0.50)
            if is_card:
                started = True
                last_white = i
                gap = 0
            elif started:
                gap += 1
                if gap >= gap_limit:
                    break
        if started and last_white > 0:
            det_y2 = min(max_y2, (y1 + last_white + 1) / h)
            final_y2 = max(base_y2, det_y2)

    raw_crop = client_img.crop((x1, y1, x2, int(final_y2 * h)))
    cw, ch = raw_crop.size
    if cw >= 60:
        raw_crop = raw_crop.crop((int(cw * 0.17), 0, cw, ch))

    # Erase completed green rows (e.g. 'Biskuit 1/1 ✓') so OCR ONLY sees pending dark-navy rows!
    # Measured separation: green done text has (g - r) ~ 34..71, pending navy text has (g - r) ~ 6..10.
    carr = np.asarray(raw_crop, dtype=np.int16).copy()
    if carr.size > 0:
        cr, cg, cb = carr[:, :, 0], carr[:, :, 1], carr[:, :, 2]
        green_px = ((cg - cr) >= 16) & (cg >= 75)
        # Wipe individual green pixels + any horizontal scanline belonging to a completed green row
        green_rows = green_px.sum(axis=1) >= 8
        carr[green_px] = [245, 247, 250]
        if green_rows.any():
            carr[green_rows, :, :] = [245, 247, 250]
        return Image.fromarray(carr.astype(np.uint8), mode="RGB")
    return raw_crop


# Fixed 2x5 slot geometry for Mode Laris left (DAPUR) and right (MINUMAN & JAJAN) panels
LARIS_ROW_BOUNDS: List[Tuple[float, float, float]] = [
    (0.244, 0.388, 0.315),
    (0.391, 0.534, 0.460),
    (0.538, 0.681, 0.608),
    (0.685, 0.828, 0.755),
    (0.832, 0.975, 0.903),
]
LARIS_PANELS: List[Tuple[str, Tuple[float, float], List[Tuple[float, float, float]]]] = [
    ("dapur", (0.018, 0.270), [(0.022, 0.143, 0.082), (0.146, 0.266, 0.205)]),
    ("minuman_jajan", (0.728, 0.982), [(0.733, 0.854, 0.793), (0.857, 0.977, 0.916)]),
]


def compute_laris_shelf_signature(client_img: Image.Image) -> np.ndarray:
    """Fast visual fingerprint of the 20 Mode Laris shelf slots (shape 20x48) to detect shuffles."""
    w, h = client_img.size
    samples: List[np.ndarray] = []
    for _, _, cols in LARIS_PANELS:
        for cx1, cx2, _ in cols:
            for ry1, ry2, _ in LARIS_ROW_BOUNDS:
                # Sample the upper-left thumbnail icon inside each card
                ix1 = int((cx1 + (cx2 - cx1) * 0.12) * w)
                ix2 = int((cx1 + (cx2 - cx1) * 0.55) * w)
                iy1 = int((ry1 + (ry2 - ry1) * 0.10) * h)
                iy2 = int((ry1 + (ry2 - ry1) * 0.62) * h)
                thumb = client_img.crop((ix1, iy1, ix2, iy2)).resize((4, 4), Image.Resampling.BILINEAR)
                samples.append(np.asarray(thumb, dtype=np.float32).reshape(-1))
    return np.stack(samples, axis=0)


def scan_laris_shelves(
    client_img: Image.Image,
    ocr: Any,
    laris_parser: "OrderParser",
) -> Dict[str, Tuple[float, float]]:
    """OCR both Mode Laris shelf panels (2 calls total) and map each item_key to its live slot center."""
    w, h = client_img.size
    mapped: Dict[str, Tuple[float, float]] = {}

    for _, (px1, px2), cols in LARIS_PANELS:
        py1 = LARIS_ROW_BOUNDS[0][0]
        py2 = LARIS_ROW_BOUNDS[-1][1]
        x1_px, x2_px = int(px1 * w), int(px2 * w)
        y1_px, y2_px = int(py1 * h), int(py2 * h)
        panel_arr = np.asarray(client_img.crop((x1_px, y1_px, x2_px, y2_px)), dtype=np.int16)
        ph, pw = panel_arr.shape[:2]
        if ph <= 0 or pw <= 0:
            continue

        # Keep ONLY the bottom ~32% label strip of each row (pure white text on dark blue card)
        clean = np.full((ph, pw), 255, dtype=np.uint8)
        r, g, b = panel_arr[:, :, 0], panel_arr[:, :, 1], panel_arr[:, :, 2]
        white_txt = (r >= 195) & (g >= 195) & (b >= 195)

        for ry1, ry2, _ in LARIS_ROW_BOUNDS:
            lbl_y1 = max(0, int(((ry1 + (ry2 - ry1) * 0.64) - py1) * h))
            lbl_y2 = min(ph, int(((ry2 - (ry2 - ry1) * 0.04) - py1) * h))
            if lbl_y2 > lbl_y1:
                clean[lbl_y1:lbl_y2, :] = np.where(white_txt[lbl_y1:lbl_y2, :], 0, 255)

        scale = 2.0
        res = ocr.recognize_image(
            Image.fromarray(clean, mode="L"),
            scale=scale,
            deskew_deg=0.0,
            high_contrast=False,
        )

        # Bucket OCR words into the 2x5 (col, row) slots
        slot_words: Dict[Tuple[int, int], List[Tuple[float, str]]] = {}
        mid_x_norm = (cols[0][1] + cols[1][0]) * 0.5
        for line in res.get("lines", []):
            for wd in line.get("words", []):
                txt = str(wd.get("text", "")).strip()
                if not txt:
                    continue
                xc_norm = (x1_px + (float(wd["x"]) + float(wd["w"]) * 0.5) / scale) / w
                yc_norm = (y1_px + (float(wd["y"]) + float(wd["h"]) * 0.5) / scale) / h
                col_idx = 0 if xc_norm < mid_x_norm else 1
                row_idx = min(
                    range(len(LARIS_ROW_BOUNDS)),
                    key=lambda ri: abs(yc_norm - (LARIS_ROW_BOUNDS[ri][0] + LARIS_ROW_BOUNDS[ri][1]) * 0.5),
                )
                slot_words.setdefault((col_idx, row_idx), []).append((xc_norm, txt))

        for (col_idx, row_idx), wlist in slot_words.items():
            wlist.sort(key=lambda item: item[0])
            label_txt = " ".join(t for _, t in wlist)
            m = laris_parser.match_item(label_txt)
            if m and m[1] >= 72:
                item_key = m[0]
                cx = cols[col_idx][2]
                cy = LARIS_ROW_BOUNDS[row_idx][2]
                mapped[item_key] = (cx, cy)

    return mapped


class OrderParser:
    """Matches OCR output from PESANAN sticky note (including 2-line wrapped item names)."""

    def __init__(self, items_cfg: Dict[str, Dict[str, Any]], threshold: int = 74) -> None:
        self.items_cfg = items_cfg
        self.threshold = threshold
        self._alias_to_key: Dict[str, str] = {}
        for key, meta in items_cfg.items():
            self._alias_to_key[key.lower()] = key
            for alias in meta.get("aliases", []):
                self._alias_to_key[alias.lower()] = key
        self._choices = list(self._alias_to_key.keys())

    def _collect_words(self, ocr_result: Dict[str, Any]) -> List[Dict[str, Any]]:
        words: List[Dict[str, Any]] = []
        for line in ocr_result.get("lines", []):
            for w in line.get("words", []):
                txt = str(w.get("text", "")).strip()
                if not txt:
                    continue
                x = float(w.get("x", 0.0))
                y = float(w.get("y", 0.0))
                ww = float(w.get("w", 0.0))
                hh = float(w.get("h", 0.0))
                words.append(
                    {
                        "text": txt,
                        "x": x,
                        "y": y,
                        "w": ww,
                        "h": hh,
                        "xc": x + ww * 0.5,
                        "yc": y + hh * 0.5,
                    }
                )
        return words

    def _group_words_into_rows(self, ocr_result: Dict[str, Any]) -> List[str]:
        """Group OCR words by vertical Y center (used for fallback & diagnostics)."""
        words = self._collect_words(ocr_result)
        if not words:
            return [line.get("text", "") for line in ocr_result.get("lines", []) if line.get("text")]

        words.sort(key=lambda item: item["yc"])
        heights = [w["h"] for w in words if w["h"] > 0]
        median_h = float(np.median(heights)) if heights else 20.0
        row_tol = max(12.0, median_h * 0.65)

        rows: List[List[Dict[str, Any]]] = []
        for w in words:
            if not rows:
                rows.append([w])
                continue
            avg_y = sum(item["yc"] for item in rows[-1]) / len(rows[-1])
            if abs(w["yc"] - avg_y) <= row_tol:
                rows[-1].append(w)
            else:
                rows.append([w])

        merged_lines: List[str] = []
        for row in rows:
            row.sort(key=lambda item: item["x"])
            merged_lines.append(" ".join(item["text"] for item in row).strip())
        return [ln for ln in merged_lines if ln]

    def match_item(self, raw_name: str) -> Optional[Tuple[str, float]]:
        cleaned = re.sub(r"[^a-zA-Z0-9\s\-]", " ", raw_name).strip().lower()
        cleaned = re.sub(r"\s+", " ", cleaned)
        if not cleaned or len(cleaned) < 2:
            return None
        if cleaned in self._alias_to_key:
            return self._alias_to_key[cleaned], 100.0

        res = process.extractOne(cleaned, self._choices, scorer=fuzz.WRatio)
        if res is None:
            return None
        best_alias, score, _ = res
        if score >= self.threshold:
            return self._alias_to_key[best_alias], float(score)
        return None

    def _parse_by_counter_anchors(self, words: List[Dict[str, Any]]) -> List[OrderItem]:
        """Anchor on progress counters (0/1, 0/3) and assign wrapped multi-line name words to nearest counter."""
        if not words:
            return []

        heights = [w["h"] for w in words if w["h"] > 0]
        median_h = float(np.median(heights)) if heights else 24.0

        # Find header Y cutoff if "PESANAN" is present
        header_y_max = -1.0
        for w in words:
            if "PESANAN" in w["text"].upper():
                header_y_max = max(header_y_max, w["y"] + w["h"])

        counters: List[Dict[str, Any]] = []
        name_words: List[Dict[str, Any]] = []

        # Combine split counter tokens like "0", "/", "1" on same row if needed
        used_indices: set[int] = set()
        for idx, w in enumerate(words):
            if idx in used_indices:
                continue
            if "PESANAN" in w["text"].upper():
                continue
            if header_y_max > 0 and w["yc"] <= header_y_max + 2:
                continue

            m = (
                PROGRESS_RE.fullmatch(w["text"])
                or PROGRESS_RE.search(w["text"])
                or COMPACT_PROGRESS_RE.fullmatch(w["text"])
            )
            if m:
                done = _fix_digit(m.group(1))
                total = _fix_digit(m.group(2))
                if 0 < total <= 9 and done <= total:
                    counters.append(
                        {
                            "done": done,
                            "total": total,
                            "yc": w["yc"],
                            "x": w["x"],
                            "raw": w["text"],
                            "words": [],
                        }
                    )
                    # If the word also had prefix text glued before the counter, keep prefix
                    prefix = w["text"][: m.start()].strip()
                    if prefix:
                        name_words.append({**w, "text": prefix})
                    continue
            name_words.append(w)

        if not counters:
            return []

        # Detect 2-column sticky note grid (e.g. 6-item layout where left & right columns
        # each place their counter directly BELOW the item name instead of to the right).
        all_right = max((w["x"] + w["w"] for w in words), default=0.0)
        all_left = min((w["x"] for w in words), default=0.0)
        span_w = max(1.0, all_right - all_left)
        counter_xs = [c["x"] for c in counters]
        is_two_col = (len(counters) >= 2) and ((max(counter_xs) - min(counter_xs)) >= span_w * 0.25)

        max_vert_dist = max(48.0, median_h * 2.8)
        line_tol = max(10.0, median_h * 0.6)

        if is_two_col:
            split_x = (min(counter_xs) + max(counter_xs)) * 0.5
            left_counters = sorted([c for c in counters if c["x"] < split_x], key=lambda c: c["yc"])
            right_counters = sorted([c for c in counters if c["x"] >= split_x], key=lambda c: c["yc"])
            col_mid = (max(c["x"] for c in left_counters) + min(c["x"] for c in right_counters)) * 0.5

            for nw in name_words:
                if len(nw["text"]) == 1 and not nw["text"].isalnum():
                    continue
                nw_xc = nw["x"] + nw["w"] * 0.5
                col_counters = left_counters if nw_xc < col_mid else right_counters
                if not col_counters:
                    continue
                # In 2-column grid, each item name sits ABOVE its counter (or on the same line)
                below = [c for c in col_counters if c["yc"] >= nw["yc"] - line_tol]
                if below:
                    best_c = min(below, key=lambda c: c["yc"] - nw["yc"])
                    if (best_c["yc"] - nw["yc"]) <= max_vert_dist:
                        best_c["words"].append(nw)
            counters = left_counters + right_counters
        else:
            counters.sort(key=lambda c: c["yc"])
            # Assign each name word to its vertically closest counter
            for nw in name_words:
                # Skip tiny checkmark/symbol noise near the counter column
                if len(nw["text"]) == 1 and not nw["text"].isalnum():
                    continue
                best_c = min(counters, key=lambda c: abs(nw["yc"] - c["yc"]))
                if abs(nw["yc"] - best_c["yc"]) <= max_vert_dist:
                    best_c["words"].append(nw)

        orders: List[OrderItem] = []
        for c in counters:
            if not c["words"]:
                continue
            # Sort assigned words in reading order: top line first, then left-to-right
            c_words = sorted(c["words"], key=lambda item: item["yc"])
            sub_lines: List[List[Dict[str, Any]]] = []
            for w in c_words:
                if not sub_lines:
                    sub_lines.append([w])
                else:
                    avg_y = sum(item["yc"] for item in sub_lines[-1]) / len(sub_lines[-1])
                    if abs(w["yc"] - avg_y) <= line_tol:
                        sub_lines[-1].append(w)
                    else:
                        sub_lines.append([w])
            ordered_tokens: List[str] = []
            for sl in sub_lines:
                sl.sort(key=lambda item: item["x"])
                ordered_tokens.extend(item["text"] for item in sl)

            phrase = " ".join(ordered_tokens).strip()
            matched = self.match_item(phrase)
            if not matched:
                continue

            item_key, score = matched
            meta = self.items_cfg[item_key]
            orders.append(
                OrderItem(
                    item_key=item_key,
                    category=meta["category"],
                    pos=(float(meta["pos"][0]), float(meta["pos"][1])),
                    done=c["done"],
                    total=c["total"],
                    raw_text=f"{phrase} {c['done']}/{c['total']}",
                    score=score,
                )
            )
        return orders

    def _parse_by_name_fallback(self, words: List[Dict[str, Any]]) -> List[OrderItem]:
        """Fallback when OCR reads item names clearly but drops misaligned 0/1 counters.
        Clusters name words into items and returns remaining=1 so the bot clicks safely."""
        if not words:
            return []

        header_y_max = -1.0
        for w in words:
            if "PESANAN" in w["text"].upper():
                header_y_max = max(header_y_max, w["y"] + w["h"])

        body = [
            w
            for w in words
            if "PESANAN" not in w["text"].upper()
            and not (header_y_max > 0 and w["yc"] <= header_y_max + 2)
            and not PROGRESS_RE.search(w["text"])
        ]
        if not body:
            return []

        # Build reading-order token list
        heights = [w["h"] for w in body if w["h"] > 0]
        median_h = float(np.median(heights)) if heights else 24.0
        line_tol = max(10.0, median_h * 0.6)
        body.sort(key=lambda item: item["yc"])
        lines: List[List[Dict[str, Any]]] = []
        for w in body:
            if not lines:
                lines.append([w])
            else:
                avg_y = sum(item["yc"] for item in lines[-1]) / len(lines[-1])
                if abs(w["yc"] - avg_y) <= line_tol:
                    lines[-1].append(w)
                else:
                    lines.append([w])

        line_texts: List[str] = []
        for ln in lines:
            ln.sort(key=lambda item: item["x"])
            txt = " ".join(item["text"] for item in ln).strip()
            if txt:
                line_texts.append(txt)

        # Match line-by-line first so adjacent items never swallow each other;
        # combine 2 adjacent lines only when a single line doesn't match cleanly (wrapped names).
        orders: List[OrderItem] = []
        seen_keys: set[str] = set()
        min_score = max(self.threshold, 84)
        i = 0
        while i < len(line_texts):
            cur = line_texts[i]
            m1 = self.match_item(cur)
            matched_step = None
            if m1 and m1[1] >= min_score:
                # Check if combining with next line yields an exact/better multi-line wrapped match
                if i + 1 < len(line_texts):
                    nxt_m = self.match_item(line_texts[i + 1])
                    if not (nxt_m and nxt_m[1] >= min_score):
                        comb = f"{cur} {line_texts[i + 1]}"
                        m2 = self.match_item(comb)
                        if m2 and m2[1] > m1[1]:
                            matched_step = (2, m2[0], m2[1], comb)
                if matched_step is None:
                    matched_step = (1, m1[0], m1[1], cur)
            elif i + 1 < len(line_texts):
                comb = f"{cur} {line_texts[i + 1]}"
                m2 = self.match_item(comb)
                if m2 and m2[1] >= min_score:
                    matched_step = (2, m2[0], m2[1], comb)

            if matched_step:
                step, item_key, score, cand = matched_step
                if item_key not in seen_keys:
                    seen_keys.add(item_key)
                    meta = self.items_cfg[item_key]
                    orders.append(
                        OrderItem(
                            item_key=item_key,
                            category=meta["category"],
                            pos=(float(meta["pos"][0]), float(meta["pos"][1])),
                            done=0,
                            total=1,
                            raw_text=f"{cand} (fallback 0/1)",
                            score=score,
                        )
                    )
                i += step
            else:
                i += 1
        return orders

    def parse(self, ocr_result: Dict[str, Any]) -> List[OrderItem]:
        words = self._collect_words(ocr_result)
        anchored = self._parse_by_counter_anchors(words)
        if anchored:
            return anchored

        # Fallback 1: line-by-line parser
        rows = self._group_words_into_rows(ocr_result)
        orders: List[OrderItem] = []
        for row in rows:
            upper = row.upper()
            if "PESANAN" in upper and len(upper) <= 12:
                continue
            match = PROGRESS_RE.search(row)
            if not match:
                continue
            done = _fix_digit(match.group(1))
            total = _fix_digit(match.group(2))
            if total <= 0 or total > 9 or done > total:
                continue
            name_part = row[: match.start()].strip() or row[match.end() :].strip()
            matched = self.match_item(name_part)
            if not matched:
                continue
            item_key, score = matched
            meta = self.items_cfg[item_key]
            orders.append(
                OrderItem(
                    item_key=item_key,
                    category=meta["category"],
                    pos=(float(meta["pos"][0]), float(meta["pos"][1])),
                    done=done,
                    total=total,
                    raw_text=row,
                    score=score,
                )
            )
        if orders:
            return orders

        # Fallback 2: name-only greedy match (handles wrapped 2-line names when OCR drops 0/1)
        return self._parse_by_name_fallback(words)

    def has_unmatched_pending_counter(
        self,
        ocr_result: Dict[str, Any],
        parsed_orders: List[OrderItem],
    ) -> bool:
        """Return True if sticky-note OCR saw a pending counter (done < total) that wasn't matched."""
        raw_text = ocr_result.get("text") or ""
        pending_counters = 0
        for m in PROGRESS_RE.finditer(raw_text):
            done = _fix_digit(m.group(1))
            total = _fix_digit(m.group(2))
            if 0 < total <= 9 and done < total:
                pending_counters += 1
        matched_pending = sum(1 for o in parsed_orders if o.remaining > 0)
        return pending_counters > matched_pending

    def parse_dialogue(
        self,
        dialogue_ocr: Dict[str, Any],
        exclude_keys: Optional[set[str]] = None,
    ) -> List[OrderItem]:
        """Parse items from customer dialogue (e.g. 'Paket data 2GB 1, mie goreng 1.')."""
        text = (dialogue_ocr.get("text") or "").lower()
        if not text:
            return []

        excluded = exclude_keys or set()
        found: List[OrderItem] = []
        seen: set[str] = set()

        # Sort aliases longest-first so '10 gb' matches before '2 gb' and 'mie goreng' before 'mie'
        sorted_aliases = sorted(self._alias_to_key.items(), key=lambda kv: len(kv[0]), reverse=True)
        for alias, item_key in sorted_aliases:
            if item_key in excluded or item_key in seen:
                continue
            # Match whole phrase with optional trailing quantity digit
            pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])(?:\s*(\d))?"
            m = re.search(pattern, text)
            if not m:
                continue
            qty = int(m.group(1)) if m.group(1) and 1 <= int(m.group(1)) <= 9 else 1
            seen.add(item_key)
            meta = self.items_cfg[item_key]
            found.append(
                OrderItem(
                    item_key=item_key,
                    category=meta["category"],
                    pos=(float(meta["pos"][0]), float(meta["pos"][1])),
                    done=0,
                    total=qty,
                    raw_text=f"dialogue:{m.group(0)}",
                    score=95.0,
                )
            )
        return found
