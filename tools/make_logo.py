"""Generate the Long Page Scanner logo (PNG + ICO) with Pillow.

Design: a tall white sheet on a dark rounded-square tile.  The sheet is
split into a top half and a tinted bottom half joined at a glowing scan
seam -- the two-halves-stitched-into-one-long-page idea the app is about.

Run:  python tools/make_logo.py
Outputs: assets/logo.png (1024x1024) and assets/logo.ico (multi-size)
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"
SIZE = 1024          # logical canvas
SS = 4               # supersample factor (draw big, downscale for smooth edges)

# palette (matches the app's dark theme accent)
NAVY_TOP = (13, 18, 32)
NAVY_BOT = (28, 52, 96)
ACCENT = (79, 140, 255)      # #4f8cff
PAGE_TOP = (248, 250, 255)
PAGE_BOT = (199, 219, 255)
INK = (120, 132, 155)        # fake text lines on the page


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make_logo():
    s = SIZE * SS

    def box(x0, y0, x1, y1):
        return [v * SS for v in (x0, y0, x1, y1)]

    # --- background tile: vertical gradient clipped to a rounded square ---
    grad = Image.new("RGB", (1, s))
    for y in range(s):
        grad.putpixel((0, y), lerp(NAVY_TOP, NAVY_BOT, y / s))
    grad = grad.resize((s, s))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box(6, 6, 1018, 1018),
                                           radius=210 * SS, fill=255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img, "RGBA")

    # subtle inner border
    d.rounded_rectangle(box(22, 22, 1002, 1002), radius=196 * SS,
                        outline=(255, 255, 255, 46), width=3 * SS)

    # --- scanner-bed corner brackets (frame the page) ---
    cx0, cy0, cx1, cy1, L, W = 238, 96, 786, 928, 92, 13
    corners = [
        ((cx0, cy0), (cx0 + L, cy0), (cx0, cy0 + L)),
        ((cx1, cy0), (cx1 - L, cy0), (cx1, cy0 + L)),
        ((cx0, cy1), (cx0 + L, cy1), (cx0, cy1 - L)),
        ((cx1, cy1), (cx1 - L, cy1), (cx1, cy1 - L)),
    ]
    for (x, y), (hx, hy), (vx, vy) in corners:
        d.line([x * SS, y * SS, hx * SS, hy * SS], fill=ACCENT + (235,),
               width=W * SS, joint="curve")
        d.line([x * SS, y * SS, vx * SS, vy * SS], fill=ACCENT + (235,),
               width=W * SS, joint="curve")

    # --- the long page: top half, bottom half, blended overlap band ---
    px0, px1, py0, py1 = 362, 662, 132, 892
    seam_y = 512
    band = 92                       # overlap blend height
    d.rounded_rectangle(box(px0, py0, px1, py1), radius=34 * SS,
                        fill=PAGE_TOP + (255,))
    # bottom half (square top edge; it gets covered by the blend band)
    d.rectangle(box(px0, seam_y - band, px1, py1 - 34), fill=PAGE_BOT + (255,))
    d.rounded_rectangle(box(px0, py1 - 80, px1, py1), radius=34 * SS,
                        fill=PAGE_BOT + (255,))
    # blend band across the seam
    for i in range(band * 2 * SS):
        t = i / (band * 2 * SS)
        y = (seam_y - band + t * band * 2) * SS
        d.line([px0 * SS, y, px1 * SS, y], fill=lerp(PAGE_TOP, PAGE_BOT, t) + (255,),
               width=1)

    # --- document text lines (aligned across the seam, like a real stitch) ---
    def text_line(x0, x1, y, wdt=17, color=INK):
        d.rounded_rectangle(box(x0, y - wdt // 2, x1, y + wdt // 2),
                            radius=wdt // 2 * SS, fill=color + (255,))

    for y, x1 in [(232, 590), (292, 612), (352, 566), (412, 606)]:
        text_line(412, x1, y)
    for y, x1 in [(628, 612), (682, 580), (736, 614)]:
        text_line(412, x1, y)
    # one heading line in each half + the line that crosses the seam
    text_line(412, 540, 182, wdt=24, color=(70, 84, 110))
    text_line(412, 540, 812, wdt=24, color=(70, 96, 140))
    text_line(462, 612, seam_y, wdt=17, color=(90, 110, 145))

    # --- scan seam: glowing line extending past the page + centre lens dot ---
    d.line([252 * SS, seam_y * SS, 772 * SS, seam_y * SS],
           fill=ACCENT + (70,), width=34 * SS)
    d.line([252 * SS, seam_y * SS, 772 * SS, seam_y * SS],
           fill=ACCENT + (255,), width=10 * SS)
    for x in (252, 772):
        d.ellipse(box(x - 17, seam_y - 17, x + 17, seam_y + 17), fill=ACCENT + (255,))
    d.ellipse(box(px0 + 118, seam_y - 27, px0 + 172, seam_y + 27), fill=(255, 255, 255, 255))
    d.ellipse(box(px0 + 130, seam_y - 15, px0 + 160, seam_y + 15), fill=ACCENT + (255,))

    return img.resize((SIZE, SIZE), Image.LANCZOS)


def main():
    OUT.mkdir(exist_ok=True)
    logo = make_logo()
    png = OUT / "logo.png"
    logo.save(png)
    ico = OUT / "logo.ico"
    logo.save(ico, format="ICO",
              sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40),
                     (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"wrote {png} ({logo.size[0]}x{logo.size[1]})")
    print(f"wrote {ico}")


if __name__ == "__main__":
    main()
