from io import BytesIO
from PIL import Image
import requests

URL = "https://api.loe.lviv.ua/media/6b0bbc3c139f0_GPV.png"

# Шапка з заголовком і датою
HEADER_BOX = (0.0, 0.04, 1.0, 0.20)

# Координати (x0, y0, x1, y1) у частках від (width, height) для кожної з 12 груп
GROUP_BOXES = {
    # Верхній ряд
    "1.1": (0.00, 0.21, 0.165, 0.50),
    "1.2": (0.168, 0.21, 0.332, 0.50),
    "2.1": (0.335, 0.21, 0.499, 0.50),
    "2.2": (0.502, 0.21, 0.666, 0.50),
    "3.1": (0.669, 0.21, 0.833, 0.50),
    "3.2": (0.835, 0.21, 1.000, 0.50),
    # Нижній ряд
    "4.1": (0.00, 0.54, 0.165, 0.83),
    "4.2": (0.168, 0.54, 0.332, 0.83),
    "5.1": (0.335, 0.54, 0.499, 0.83),
    "5.2": (0.502, 0.54, 0.666, 0.83),
    "6.1": (0.669, 0.54, 0.833, 0.83),
    "6.2": (0.835, 0.54, 1.000, 0.83),
}


def download_gpv_image(url: str = URL, timeout: int = 20) -> bytes:
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def crop_group_card(image_bytes: bytes, group: str, with_header: bool = True) -> bytes:
    box = GROUP_BOXES.get(group)
    if not box:
        raise ValueError(f"Невідома група: {group}")

    img = Image.open(BytesIO(image_bytes)).convert("RGB")
    w, h = img.size

    def to_px(b):
        return (int(w * b[0]), int(h * b[1]), int(w * b[2]), int(h * b[3]))

    card = img.crop(to_px(box))

    if with_header:
        header = img.crop(to_px(HEADER_BOX))
        # Масштабуємо шапку під ширину картки, щоб виглядало акуратно
        new_h = max(1, int(round(header.height * (card.width / max(1, header.width)))))
        header_resized = header.resize((card.width, new_h), Image.Resampling.LANCZOS)

        out = Image.new("RGB", (card.width, header_resized.height + card.height), (255, 255, 255))
        out.paste(header_resized, (0, 0))
        out.paste(card, (0, header_resized.height))
    else:
        out = card

    buf = BytesIO()
    out.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


if __name__ == "__main__":
    raw = download_gpv_image()
    for grp in ("3.1", "3.2", "5.2"):
        cropped = crop_group_card(raw, grp, with_header=True)
        fname = f"group_{grp.replace('.', '_')}.png"
        with open(fname, "wb") as f:
            f.write(cropped)
        print(f"Збережено {fname}")
