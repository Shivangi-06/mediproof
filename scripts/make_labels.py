"""Print-ready demo pack labels with real GS1 Digital Link QR codes (fictional brand).

    python scripts/make_labels.py            -> demo/labels.png and demo/labels.pdf

Print, cut out, and stick each label on an empty medicine box for the demo video.
"""
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFont

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.gs1 import to_digital_link  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "demo"
GTIN = "08901234567012"
LABELS = [
    ("PACK A: genuine", "OX2291", "A7K9P2M4", "270930", "09/2027", (30, 110, 60)),
    ("PACK B: copied code", "OX2291", "5H7Q88K2", "270930", "09/2027", (197, 34, 31)),
    ("PACK C: export lot", "OX2219", "B3N8Q1R6", "270731", "07/2027", (176, 90, 0)),
]


def font(size, bold=False):
    for name in (["DejaVuSans-Bold.ttf", "Arial Bold.ttf"] if bold else ["DejaVuSans.ttf", "Arial.ttf"]):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def label(title, lot, serial, exp6, exp_txt, colour):
    W, H = 1100, 520
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W - 1, H - 1], outline=(200, 200, 200), width=3)
    d.rectangle([0, 0, W, 90], fill=(139, 30, 45))
    d.text((30, 18), "ONCAVIA 100 mg", fill="white", font=font(46, True))
    d.text((30, 110), "Oncavitinib tablets IP · 10 tablets", fill=(40, 40, 40), font=font(30))
    d.text((30, 160), "Mfd. by Oncavia Pharma Ltd (FICTIONAL)", fill=(90, 90, 90), font=font(26))
    y = 220
    for k, v in (("GTIN", GTIN), ("B.No.", lot), ("SN", serial), ("EXP", exp_txt)):
        d.text((30, y), f"{k}:", fill=(90, 90, 90), font=font(30))
        d.text((150, y), v, fill=(15, 27, 61), font=font(34, True))
        y += 52
    d.text((30, H - 60), f"DEMO LABEL · {title}", fill=colour, font=font(26, True))
    link = to_digital_link(GTIN, lot, serial, exp6)
    qr = qrcode.make(link, box_size=9, border=2).convert("RGB").resize((380, 380))
    img.paste(qr, (W - 420, 110))
    return img


def main():
    OUT.mkdir(exist_ok=True)
    imgs = [label(*l) for l in LABELS]
    sheet = Image.new("RGB", (1100, 520 * len(imgs) + 40 * (len(imgs) - 1)), "white")
    for i, im in enumerate(imgs):
        sheet.paste(im, (0, i * 560))
    sheet.save(OUT / "labels.png")
    sheet.save(OUT / "labels.pdf", resolution=150)
    for (title, lot, serial, exp6, *_), im in zip(LABELS, imgs):
        print(f"{title:22s} {to_digital_link(GTIN, lot, serial, exp6)}")
    print(f"saved {OUT/'labels.png'} and {OUT/'labels.pdf'}")


if __name__ == "__main__":
    main()
