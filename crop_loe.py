from io import BytesIO
from PIL import Image, ImageDraw
import requests

URL = "https://api.loe.lviv.ua/media/6b0bbc3c139f0_GPV.png"

resp = requests.get(URL, timeout=20)
resp.raise_for_status()

img = Image.open(BytesIO(resp.content)).convert("RGB")
w, h = img.size
print("Розмір зображення:", w, "x", h)

grid = img.copy()
draw = ImageDraw.Draw(grid)

for pct in [i / 20 for i in range(1, 20)]:
    y = int(round(h * pct))
    draw.line([(0, y), (w, y)], fill=(220, 0, 0), width=2)
    draw.text((10, max(2, y - 14)), f"{pct:.2f} (y={y})", fill=(220, 0, 0))

grid.save("debug_grid.png")
print("Збережено debug_grid.png")
