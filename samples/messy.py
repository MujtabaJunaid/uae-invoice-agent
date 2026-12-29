"""
Turns the clean samples into messy photos: crooked, creased, in shadow, slightly wavy and badly compressed.
All of it is generated, so the right answer for every photo is known.

    python samples/messy.py            check the reader on 48 messy photos and print the result
    python samples/messy.py --samples  write 10-messy-scan.pdf and 11-creased-photo-wrong-vat.jpg again
"""

import io
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pdfplumber
from PIL import Image

HERE = Path(__file__).parent
CLEAN = ["01-complete", "02-missing-trn-and-due-date", "03-name-only-customer", "05-wrong-vat", "06-export-usd", "07-credit-note",
         "08-supplier-bill-no-trn", "09-other-layout"]
TABLES = [(116, 92, 70), (60, 66, 74), (150, 110, 80), (90, 98, 90)]


def messy_photo(name: str, seed: int) -> bytes:
    """The same seed always gives the same photo."""
    rng = np.random.default_rng(seed)
    page = np.array(pdfplumber.open(HERE / f"{name}.pdf").pages[0].to_image(resolution=170).original.convert("RGB"))
    page = page[: int(page.shape[0] * 0.62)]
    h, w = page.shape[:2]
    height, width = h + 300, w + 300

    # Lay the page on a table, a little crooked.
    grain = rng.normal(0, 6, (height // 6 + 1, width // 6 + 1, 1)).repeat(6, 0).repeat(6, 1)[:height, :width]
    table = np.ones((height, width, 3)) * np.array(TABLES[rng.integers(4)], float) + grain
    corners = np.float32([[150, 150], [150 + w, 150], [150 + w, 150 + h], [150, 150 + h]])
    moved = corners + rng.uniform(-0.045 * width, 0.045 * width, (4, 2)).astype(np.float32)
    view = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), moved)
    photo = cv2.warpPerspective(page, view, (width, height), flags=cv2.INTER_CUBIC).astype(float)
    paper = cv2.warpPerspective(np.ones((h, w), np.float32), view, (width, height))[..., None]
    photo = photo * paper + table * (1 - paper)

    # Bad light, the shadow of a hand, and paper that does not lie flat.
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    strength, turn = rng.uniform(0.7, 1.15), rng.uniform(0, 2 * np.pi)
    slope = (xs / width - 0.5) * np.cos(turn) + (ys / height - 0.5) * np.sin(turn)
    light = 1 - 0.38 * strength * np.clip(slope + 0.25, 0, 1)
    hand = ((xs - width * rng.uniform(0.3, 0.8)) / (width * 0.28)) ** 2 + ((ys - height * rng.uniform(0.3, 0.8)) / (height * 0.3)) ** 2
    light *= 1 - 0.38 * cv2.GaussianBlur((hand < 1).astype(np.float32), (0, 0), 14)
    wave = 5 * np.sin(xs / width * 2 * np.pi * rng.uniform(0.6, 1.4) + rng.uniform(0, 6))
    photo = cv2.remap(photo.astype(np.float32), xs, ys + wave, cv2.INTER_CUBIC)

    for _ in range(rng.integers(4, 9)):  # creases
        turn = rng.uniform(0, np.pi)
        middle = rng.uniform(0.2, 0.8) * width * np.cos(turn) + rng.uniform(0.2, 0.8) * height * np.sin(turn)
        away = xs * np.cos(turn) + ys * np.sin(turn) - middle
        light += 0.12 * strength * np.sign(away) * np.exp(-np.abs(away) / rng.uniform(12, 30))

    photo = photo * light[..., None] * np.array([1, 0.97, 0.89]) + rng.normal(0, 6 * strength, photo.shape)
    photo = cv2.GaussianBlur(np.clip(photo, 0, 255).astype(np.float32), (0, 0), rng.uniform(0.5, 1.0))
    out = io.BytesIO()
    Image.fromarray(photo.astype(np.uint8)).save(out, "JPEG", quality=int(rng.integers(55, 82)))
    return out.getvalue()


def as_scan(photo: bytes) -> bytes:
    out = io.BytesIO()
    Image.open(io.BytesIO(photo)).save(out, "PDF", resolution=170, quality=75)
    return out.getvalue()


def check() -> None:
    sys.path.insert(0, str(HERE.parent))
    from app.reader import LocalReader

    reader, amounts_right, all_right, count, started = LocalReader(), 0, 0, 0, time.time()
    for name in CLEAN:
        clean, _ = reader.read((HERE / f"{name}.pdf").read_bytes(), ".pdf")
        for seed in range(100, 106):
            read, _ = reader.read(messy_photo(name, seed), ".jpg")
            facts = lambda i: (i.subtotal, i.tax_total, i.total, [(x.quantity, x.unit_price, x.net) for x in i.lines])  # noqa: E731
            wrong = [f"{key}: {getattr(read, key)}" for key in ("number", "issue_date", "due_date", "currency", "subtotal", "tax_total", "total")
                     if getattr(read, key) != getattr(clean, key)]
            wrong += [f"{side} {key}: {getattr(getattr(read, side), key)}" for side in ("seller", "buyer") for key in ("name", "trn", "address")
                      if getattr(getattr(read, side), key) != getattr(getattr(clean, side), key)]
            good = facts(read) == facts(clean)
            count, amounts_right, all_right = count + 1, amounts_right + good, all_right + (good and not wrong)
            if wrong or not good:
                print(f"{name}, photo {seed}: {'; '.join(wrong) or 'lines differ'}")
    print(f"\n{count} messy photos")
    print(f"All amounts and lines right: {amounts_right} of {count}")
    print(f"Everything right, also names, dates, TRNs and addresses: {all_right} of {count}")
    print(f"About {(time.time() - started) / count:.0f} seconds per photo")


if __name__ == "__main__":
    if "--samples" in sys.argv:
        (HERE / "10-messy-scan.pdf").write_bytes(as_scan(messy_photo("02-missing-trn-and-due-date", 5022)))
        (HERE / "11-creased-photo-wrong-vat.jpg").write_bytes(messy_photo("05-wrong-vat", int(sys.argv[2]) if len(sys.argv) > 2 else 7))
    else:
        check()
