"""Self-test for window detection, WinRT OCR worker, order parsing, and popup rules."""

from __future__ import annotations

import json
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from warung_bot.ocr_worker import WinRTOcrWorker
from warung_bot.order_parser import OrderParser, is_order_note_visible
from warung_bot.popups import PopupHandler
from warung_bot.restock import RestockManager
from warung_bot.win32_io import find_game_window


def main() -> None:
    cfg = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))

    win = find_game_window(cfg["window_title_contains"])
    print("WINDOW:", win)

    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except OSError:
        font = ImageFont.load_default()

    # 1. Synthetic PESANAN sticky note
    img = Image.new("RGB", (300, 270), (255, 248, 175))
    draw = ImageDraw.Draw(img)
    draw.text((85, 16), "PESANAN", fill=(45, 28, 12), font=font)
    sample_rows = [
        ("Obat", "0/1"),
        ("Roti", "0/1"),
        ("Beras", "0/3"),
        ("Top-up DANA", "0/1"),
        ("Paket 5 GB", "0/2"),
    ]
    for i, (name, prog) in enumerate(sample_rows):
        y = 62 + i * 38
        draw.text((20, y), name, fill=(45, 28, 12), font=font)
        draw.text((235, y), prog, fill=(45, 28, 12), font=font)

    vis, ratio = is_order_note_visible(img, {"x1": 0, "y1": 0, "x2": 1, "y2": 1})
    print(f"YELLOW_DETECT: visible={vis}, ratio={ratio:.2f}")

    # 2. Synthetic modal: Nanti saja (slate left + yellow right)
    tip_modal = Image.new("RGB", (1280, 720), (20, 26, 40))
    tdraw = ImageDraw.Draw(tip_modal)
    tdraw.rectangle([int(0.323 * 1280), int(0.608 * 720), int(0.495 * 1280), int(0.695 * 720)], fill=(45, 58, 78))
    tdraw.text((int(0.365 * 1280), int(0.635 * 720)), "Nanti saja", fill=(245, 245, 245), font=font)
    tdraw.rectangle([int(0.506 * 1280), int(0.608 * 720), int(0.680 * 1280), int(0.695 * 720)], fill=(252, 211, 38))
    tdraw.text((int(0.565 * 1280), int(0.635 * 720)), "Main!", fill=(50, 35, 10), font=font)

    # 3. Synthetic modal: Minta Ngutang 2-button (yellow 'Tolak' + yellow 'Kasih utang')
    debt_modal = Image.new("RGB", (1280, 720), (20, 26, 40))
    ddraw = ImageDraw.Draw(debt_modal)
    ddraw.rectangle([int(0.321 * 1280), int(0.583 * 720), int(0.494 * 1280), int(0.671 * 720)], fill=(252, 211, 38))
    ddraw.text((int(0.380 * 1280), int(0.610 * 720)), "Tolak", fill=(50, 35, 10), font=font)
    ddraw.rectangle([int(0.505 * 1280), int(0.583 * 720), int(0.678 * 1280), int(0.671 * 720)], fill=(252, 211, 38))
    ddraw.text((int(0.545 * 1280), int(0.610 * 720)), "Kasih utang", fill=(50, 35, 10), font=font)

    # 4. Synthetic modal: Minta Ngutang 3-button (yellow 'Tolak' + yellow 'Kasih utang' + blue 'CICIL 0%')
    cicil_modal = Image.new("RGB", (1280, 720), (20, 26, 40))
    cdraw = ImageDraw.Draw(cicil_modal)
    cdraw.rectangle([int(0.232 * 1280), int(0.637 * 720), int(0.405 * 1280), int(0.724 * 720)], fill=(252, 211, 38))
    cdraw.text((int(0.290 * 1280), int(0.665 * 720)), "Tolak", fill=(50, 35, 10), font=font)
    cdraw.rectangle([int(0.415 * 1280), int(0.637 * 720), int(0.588 * 1280), int(0.724 * 720)], fill=(252, 211, 38))
    cdraw.text((int(0.455 * 1280), int(0.665 * 720)), "Kasih utang", fill=(50, 35, 10), font=font)
    cdraw.rectangle([int(0.598 * 1280), int(0.637 * 720), int(0.771 * 1280), int(0.724 * 720)], fill=(20, 145, 240))
    cdraw.text((int(0.640 * 1280), int(0.665 * 720)), "CICIL 0%", fill=(255, 255, 255), font=font)

    t_init = time.perf_counter()
    with WinRTOcrWorker(language=cfg.get("ocr_language", "en-US")) as ocr:
        t_ready = time.perf_counter()
        res = ocr.recognize_image(img, scale=2.0, deskew_deg=0.0, high_contrast=True)
        t_ocr = time.perf_counter()

        popup_handler = PopupHandler(cfg)
        m_tip = popup_handler.detect(tip_modal, ocr)
        m_debt = popup_handler.detect(debt_modal, ocr)
        m_cicil = popup_handler.detect(cicil_modal, ocr)

        # 5. Restock tests: shop card OCR, Instan courier detection, Ya bayar button detection
        restock_mgr = RestockManager(cfg)
        assert restock_mgr.is_calibrated(), "RestockManager should be calibrated"

        card_img = Image.new("RGB", (280, 175), (32, 32, 32))
        kdraw = ImageDraw.Draw(card_img)
        kdraw.text((85, 18), "LPG 3 kg", fill=(245, 245, 245), font=font)
        kdraw.text((85, 58), "Rp17.000", fill=(240, 200, 90), font=font)
        kdraw.text((85, 96), "Stok 4/100", fill=(210, 210, 210), font=font)
        card_text, card_stock = restock_mgr.parse_shop_card(card_img, ocr)

        kurir_instan_img = Image.new("RGB", (1280, 720), (30, 30, 30))
        kidraw = ImageDraw.Draw(kurir_instan_img)
        kidraw.rectangle([int(0.481 * 1280), int(0.292 * 720), int(0.667 * 1280), int(0.815 * 720)], fill=(45, 72, 42))
        instan_yes = restock_mgr.is_instan_selected(kurir_instan_img)

        kurir_default_img = Image.new("RGB", (1280, 720), (30, 30, 30))
        instan_no = restock_mgr.is_instan_selected(kurir_default_img)

        yb_img = Image.new("RGB", (1280, 720), (20, 26, 40))
        ybdraw = ImageDraw.Draw(yb_img)
        ybdraw.rectangle([int(0.510 * 1280), int(0.585 * 720), int(0.675 * 1280), int(0.670 * 720)], fill=(252, 211, 38))
        ybdraw.text((int(0.545 * 1280), int(0.615 * 720)), "Ya, bayar", fill=(50, 35, 10), font=font)
        yb_pos = restock_mgr.find_ya_bayar_button(yb_img, ocr)

        # 6. Wrapped 2-line PESANAN test (Makanan\nkucing 0/1 + Granita Teh\nTarik 0/1)
        wrap_img = Image.new("RGB", (310, 230), (255, 248, 175))
        wdraw = ImageDraw.Draw(wrap_img)
        wdraw.text((90, 14), "PESANAN", fill=(45, 28, 12), font=font)
        wdraw.text((40, 62), "Makanan", fill=(45, 28, 12), font=font)
        wdraw.text((40, 88), "kucing", fill=(45, 28, 12), font=font)
        wdraw.text((235, 75), "0/1", fill=(45, 28, 12), font=font)
        wdraw.text((40, 134), "Granita Teh", fill=(45, 28, 12), font=font)
        wdraw.text((40, 160), "Tarik", fill=(45, 28, 12), font=font)
        wdraw.text((235, 147), "0/1", fill=(45, 28, 12), font=font)
        wrap_res = ocr.recognize_image(wrap_img, scale=2.2, deskew_deg=0.0, high_contrast=True)

    print(f"OCR_INIT: {t_ready - t_init:.2f}s | OCR_INFER: {t_ocr - t_ready:.3f}s | OK={res.get('ok')}")
    parser = OrderParser(cfg["items"], threshold=int(cfg.get("fuzzy_match_threshold", 74)))
    parsed = parser.parse(res)
    wrap_parsed = parser.parse(wrap_res)
    print(f"PARSED ({len(parsed)}/{len(sample_rows)}):")
    for o in parsed:
        print(f"  - {o.item_key:22s} {o.done}/{o.total} (sisa {o.remaining}) [{o.category}] pos={o.pos} score={o.score:.0f}%")
    print(f"WRAPPED_PARSED ({len(wrap_parsed)}/2):")
    for o in wrap_parsed:
        print(f"  - {o.item_key:22s} {o.done}/{o.total} (sisa {o.remaining}) [{o.category}] pos={o.pos} score={o.score:.0f}%")

    print(f"POPUP_TIP  : {m_tip}")
    print(f"POPUP_DEBT : {m_debt}")
    print(f"POPUP_CICIL: {m_cicil}")
    print(f"RESTOK_CARD: text={card_text!r} stock={card_stock}")
    print(f"KURIR_INSTAN: selected={instan_yes}, default={instan_no}")
    print(f"YA_BAYAR_POS: {yb_pos}")

    assert len(parsed) == len(sample_rows), f"Expected {len(sample_rows)} items, got {len(parsed)}"
    wrap_keys = [o.item_key for o in wrap_parsed]
    assert wrap_keys == ["Makanan kucing", "Granita Teh Tarik"], f"Wrapped parse failed: {wrap_keys}"

    # 7. Dialogue fallback test for '2 GB' when sticky note OCR returns 'PESANAN 0/1 Mie goreng 1/1'
    partial_note = {"text": "PESANAN 0/1 Mie goreng 1/1", "lines": [{"text": "PESANAN 0/1 Mie goreng 1/1", "words": []}]}
    partial_parsed = parser.parse(partial_note)
    assert parser.has_unmatched_pending_counter(partial_note, partial_parsed), "Should detect unmatched 0/1"
    dlg_ocr = {"text": "Kang Asep: Pak, beli... Paket data 2GB 1, mie goreng 1."}
    dlg_items = parser.parse_dialogue(dlg_ocr, exclude_keys={o.item_key for o in partial_parsed})
    print("DIALOGUE_FALLBACK:", [(o.item_key, o.total, o.pos) for o in dlg_items])
    assert any(o.item_key == "2 GB" and o.total == 1 for o in dlg_items), f"2 GB fallback failed: {dlg_items}"

    # 8. Red stock badge (< 5) detector test on 'Obat'
    shelf_img = Image.new("RGB", (1280, 720), (30, 30, 30))
    sdraw = ImageDraw.Draw(shelf_img)
    obat_rx, obat_ry = cfg["items"]["Obat"]["pos"]
    dx, dy = cfg["restock"]["badge_offset"]
    bx, by = int((obat_rx + dx) * 1280), int((obat_ry + dy) * 720)
    sdraw.ellipse([bx - 12, by - 12, bx + 12, by + 12], fill=(220, 45, 45))
    red_found = restock_mgr.find_red_badge_items(shelf_img)
    print("RED_BADGES:", red_found)
    assert red_found == ["Obat"], f"Expected ['Obat'], got {red_found}"
    assert m_tip is not None and m_tip.rule_name == "nanti_saja", f"Tip popup failed: {m_tip}"
    assert m_debt is not None and m_debt.rule_name == "kasih_utang", f"Debt popup failed: {m_debt}"
    assert m_cicil is not None and m_cicil.rule_name == "cicil_0_persen", f"Cicil popup failed: {m_cicil}"
    assert card_stock == 4, f"Expected card stock 4, got {card_stock}"
    assert instan_yes is True and instan_no is False, "Instan courier detection failed"
    assert 0.50 <= yb_pos[0] <= 0.68 and 0.58 <= yb_pos[1] <= 0.68, f"Unexpected Ya, bayar pos: {yb_pos}"

    print("SELF-TEST PASSED!")


if __name__ == "__main__":
    main()
