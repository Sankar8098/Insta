"""Yukla Bot avatar: download arrow + video / music / photo badges.

Regenerate: pip install pillow; python scripts/make_avatar.py assets/bot_avatar.png
(writes the image and a *_circle preview with Telegram's round crop).
Uploaded to Telegram with the Bot API method setMyProfilePhoto.
"""
import sys

from PIL import Image, ImageDraw, ImageFilter

OUT = sys.argv[1] if len(sys.argv) > 1 else "bot_avatar.png"
N = 640
K = 4                      # supersampling
W = N * K


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


# --- background: diagonal gradient violet -> blue -> cyan -------------------
top, mid, bot = (124, 58, 237), (37, 99, 235), (6, 182, 212)
bg = Image.new("RGB", (W, W))
px = bg.load()
for y in range(W):
    for x in range(0, W):
        t = (x * 0.35 + y * 0.65) / W
        c = lerp(top, mid, t / 0.55) if t < 0.55 else lerp(mid, bot, (t - 0.55) / 0.45)
        px[x, y] = c
img = bg.convert("RGBA")

# soft glow behind the centre
glow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
ImageDraw.Draw(glow).ellipse((W * .22, W * .14, W * .78, W * .70), fill=(255, 255, 255, 60))
img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(W * .06)))

d = ImageDraw.Draw(img)
WHITE = (255, 255, 255, 255)
cx = W // 2

# --- download arrow into a tray ------------------------------------------------
s = W / 640
shaft_w, shaft_top, shaft_bot = 58 * s, 92 * s, 240 * s
d.rounded_rectangle((cx - shaft_w / 2, shaft_top, cx + shaft_w / 2, shaft_bot), radius=29 * s, fill=WHITE)
head_w, head_top, head_tip = 200 * s, 205 * s, 318 * s
d.polygon([(cx - head_w / 2, head_top), (cx + head_w / 2, head_top), (cx, head_tip)], fill=WHITE)
# tray
tray_y, tray_w, tray_h, lw = 300 * s, 300 * s, 72 * s, 30 * s
d.rounded_rectangle((cx - tray_w / 2, tray_y + tray_h - lw, cx + tray_w / 2, tray_y + tray_h), radius=lw / 2, fill=WHITE)
d.rounded_rectangle((cx - tray_w / 2, tray_y, cx - tray_w / 2 + lw, tray_y + tray_h), radius=lw / 2, fill=WHITE)
d.rounded_rectangle((cx + tray_w / 2 - lw, tray_y, cx + tray_w / 2, tray_y + tray_h), radius=lw / 2, fill=WHITE)


# --- three badges: video, music, photo -----------------------------------------
def badge(center, r, color):
    x, y = center
    sh = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse((x - r, y - r + 8 * s, x + r, y + r + 8 * s), fill=(0, 0, 0, 70))
    base = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(10 * s)))
    dd = ImageDraw.Draw(base)
    dd.ellipse((x - r, y - r, x + r, y + r), fill=WHITE)
    return base, dd


r = 52 * s
y_b = 478 * s
centres = [(cx - 140 * s, y_b - 14 * s), (cx, y_b + 6 * s), (cx + 140 * s, y_b - 14 * s)]
VIOLET, BLUE, CYAN = (124, 58, 237, 255), (37, 99, 235, 255), (8, 145, 178, 255)

s_icon = s * 52 / 58
# video: play triangle
img, d = badge(centres[0], r, VIOLET)
x, y = centres[0]
d.polygon([(x - 18 * s_icon, y - 26 * s_icon), (x - 18 * s_icon, y + 26 * s_icon), (x + 28 * s_icon, y)], fill=VIOLET)

# music: note
img, d = badge(centres[1], r, BLUE)
x, y = centres[1]
d.ellipse((x - 30 * s_icon, y + 4 * s_icon, x - 2 * s_icon, y + 28 * s_icon), fill=BLUE)
d.rectangle((x - 9 * s_icon, y - 32 * s_icon, x - 1 * s_icon, y + 16 * s_icon), fill=BLUE)
d.polygon([(x - 9 * s_icon, y - 32 * s_icon), (x + 26 * s_icon, y - 20 * s_icon), (x + 26 * s_icon, y - 6 * s_icon), (x - 1 * s_icon, y - 16 * s_icon)], fill=BLUE)

# photo: frame with mountain + sun
img, d = badge(centres[2], r, CYAN)
x, y = centres[2]
d.rounded_rectangle((x - 32 * s_icon, y - 24 * s_icon, x + 32 * s_icon, y + 24 * s_icon), radius=8 * s_icon, outline=CYAN, width=int(7 * s_icon))
d.polygon([(x - 24 * s_icon, y + 17 * s_icon), (x - 6 * s_icon, y - 4 * s_icon), (x + 6 * s_icon, y + 8 * s_icon), (x + 13 * s_icon, y + 1 * s_icon), (x + 25 * s_icon, y + 17 * s_icon)], fill=CYAN)
d.ellipse((x + 8 * s_icon, y - 16 * s_icon, x + 20 * s_icon, y - 4 * s_icon), fill=CYAN)

final = img.convert("RGB").resize((N, N), Image.LANCZOS)
final.save(OUT, quality=95)

# preview with Telegram's circular crop
mask = Image.new("L", (N, N), 0)
ImageDraw.Draw(mask).ellipse((0, 0, N, N), fill=255)
prev = Image.new("RGB", (N, N), (23, 33, 43))
prev.paste(final, (0, 0), mask)
prev.save(OUT.replace(".", "_circle."))
print("saved", OUT)
