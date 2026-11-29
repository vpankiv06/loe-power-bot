from io import BytesIO
from PIL import Image
import requests

URL = "https://api.loe.lviv.ua/media/6b0bbc3c139f0_GPV.png"

HEADER_BOX = (0.0, 0.04, 1.0, 0.19)

GROUP_BOXES = {
    # Верхній ряд (y: 0.20 .. 0.49)
    "1.1": (0.008, 0.20, 0.160, 0.49),
    "1.2": (0.175, 0.20, 0.327, 0.49),
    "2.1": (0.342, 0.20, 0.494, 0.49),
    "2.2": (0.509, 0.20, 0.661, 0.49),
    "3.1": (0.676, 0.20, 0.828, 0.49),
    "3.2": (0.843, 0.20, 0.995, 0.49),
    # Нижній ряд (y: 0.55 .. 0.84)
    "4.1": (0.008, 0.55, 0.160, 0.84),
    "4.2": (0.175, 0.55, 0.327, 0.84),
    "5.1": (0.342, 0.55, 0.494, 0.84),
    "5.2": (0.509, 0.55, 0.661, 0.84),
    "6.1": (0.676, 0.55, 0.828, 0.84),
    "6.2": (0.843, 0.55, 0.995, 0.84),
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
