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


# Regex for progress counters like 0/1, 1/3, 0 / 2, O/1, 0/l
PROGRESS_RE = re.compile(r"([0-9OoIl])\s*[/\\|]\s*([0-9OoIl])")


def _fix_digit(ch: str) -> int:
    mapping = {"O": "0", "o": "0", "I": "1", "l": "1"}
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
    """Trim the left thumbnail-icon strip (~20%) of the PESANAN sticky note so OCR sees clean text."""
    w, h = note_crop.size
    if w < 60:
        return note_crop
    return note_crop.crop((int(w * 0.20), 0, w, h))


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

            m = PROGRESS_RE.fullmatch(w["text"]) or PROGRESS_RE.search(w["text"])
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

        counters.sort(key=lambda c: c["yc"])
        max_vert_dist = max(48.0, median_h * 2.6)

        # Assign each name word to its vertically closest counter
        for nw in name_words:
            # Skip tiny checkmark/symbol noise near the counter column
            if len(nw["text"]) == 1 and not nw["text"].isalnum():
                continue
            best_c = min(counters, key=lambda c: abs(nw["yc"] - c["yc"]))
            if abs(nw["yc"] - best_c["yc"]) <= max_vert_dist:
                best_c["words"].append(nw)

        orders: List[OrderItem] = []
        line_tol = max(10.0, median_h * 0.6)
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

        tokens: List[str] = []
        for ln in lines:
            ln.sort(key=lambda item: item["x"])
            tokens.extend(item["text"] for item in ln)

        # Greedy longest-window match (3 -> 2 -> 1 words) to handle wrapped multi-word names
        orders: List[OrderItem] = []
        seen_keys: set[str] = set()
        i = 0
        while i < len(tokens):
            matched_step = None
            for span in (3, 2, 1):
                if i + span > len(tokens):
                    continue
                cand = " ".join(tokens[i : i + span])
                m = self.match_item(cand)
                if m and m[1] >= max(self.threshold, 84):
                    matched_step = (span, m[0], m[1], cand)
                    break
            if matched_step:
                span, item_key, score, cand = matched_step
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
                i += span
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
