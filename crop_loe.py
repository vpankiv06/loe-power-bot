from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
import requests

URL = "https://api.loe.lviv.ua/media/6b0bbc3c139f0_GPV.png"

# Підтягнуті межі без білих проміжків між картками (у частках від width та height)
GROUP_BOXES = {
    # Верхній ряд
    "1.1": (0.012, 0.205, 0.156, 0.490),
    "1.2": (0.179, 0.205, 0.323, 0.490),
    "2.1": (0.346, 0.205, 0.490, 0.490),
    "2.2": (0.513, 0.205, 0.657, 0.490),
    "3.1": (0.680, 0.205, 0.824, 0.490),
    "3.2": (0.847, 0.205, 0.991, 0.490),
    # Нижній ряд
    "4.1": (0.012, 0.550, 0.156, 0.835),
    "4.2": (0.179, 0.550, 0.323, 0.835),
    "5.1": (0.346, 0.550, 0.490, 0.835),
    "5.2": (0.513, 0.550, 0.657, 0.835),
    "6.1": (0.680, 0.550, 0.824, 0.835),
    "6.2": (0.847, 0.550, 0.991, 0.835),
}


def download_gpv_image(url: str = URL, timeout: int = 20) -> bytes:
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    return resp.content


def _load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "arialbd.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def crop_group_card(
    image_bytes: bytes,
    group: str,
    date_label: str = "",
    with_header: bool = False,
) -> bytes:
    box = GROUP_BOXES.get(group)
    if not box:
        raise ValueError(f"Невідома група: {group}")

    img = Image.open(BytesIO(image_bytes)).convert("RGB")
    w, h = img.size

    x0 = max(0, int(round(w * box[0])))
    y0 = max(0, int(round(h * box[1])))
    x1 = min(w, int(round(w * box[2])))
    y1 = min(h, int(round(h * box[3])))

    card = img.crop((x0, y0, x1, y1)).copy()

    if date_label:
        draw = ImageDraw.Draw(card)
        font_size = max(18, int(round(card.height * 0.095)))
        font = _load_font(font_size)

        # Розміщуємо дату праворуч від помаранчевого квадрата з номером групи (у верхній частині картки)
        text_x = int(round(card.width * 0.34))
        text_y = int(round(card.height * 0.085))
        draw.text((text_x, text_y), date_label.strip(), fill=(35, 35, 35), font=font)

    buf = BytesIO()
    card.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
