"""Turtle with a flaming hockey puck for a shell. Keeps the turtle from the CBB logo and
replaces the basketball with an original drawing."""
import math
import sys

import cairocffi as cairo
import numpy as np
from PIL import Image
from scipy import ndimage as ndi

SRC = sys.argv[1] if len(sys.argv) > 1 else "/home/claude/cbbdashboard/logo.png"
OUT = sys.argv[2] if len(sys.argv) > 2 else "/home/claude/logo/logo.png"
S = 1024
K = S / 256.0

# ---------- 1. lift the turtle (head, eyes, legs, belly) off the old logo ----------
src = Image.open(SRC).convert("RGBA").resize((S, S), Image.LANCZOS)
a = np.asarray(src).astype(int)
r, g, b, al = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
solid = al > 128
green = solid & (g > r + 40) & (g > b + 40)
white = solid & (r > 200) & (g > 200) & (b > 200)
core = green | white
core = ndi.binary_opening(core, iterations=2)                 # drop specks
body = ndi.binary_closing(core, structure=np.ones((3, 3)), iterations=int(4.5 * K))   # bridges the inner black lines
body = ndi.binary_fill_holes(body)                            # pupils and eye rings
lab, n = ndi.label(body)
if n > 1:                                                      # keep the big piece only
    sizes = ndi.sum(body, lab, range(1, n + 1))
    body = lab == (1 + int(np.argmax(sizes)))
OUTLINE = int(round(4.6 * K))
ring = ndi.binary_dilation(body, iterations=OUTLINE) & ~body

turtle = np.zeros((S, S, 4), dtype=np.uint8)
turtle[body] = np.asarray(src)[body]
turtle[body, 3] = 255
# inside the body, anything that was orange (ball showing through the closing) becomes outline black
orange_in = body & (r > 180) & (g < 170) & (b < 90) & ~green
turtle[orange_in] = (0, 0, 0, 255)
turtle[ring] = (0, 0, 0, 255)
turtle_img = Image.fromarray(turtle, "RGBA").filter(__import__("PIL.ImageFilter", fromlist=["x"]).GaussianBlur(0.6))

# ---------- 2. draw the flaming puck ----------
surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, S, S)
c = cairo.Context(surf)
c.set_line_join(cairo.LINE_JOIN_ROUND)
c.set_line_cap(cairo.LINE_CAP_ROUND)
LW = 4.6 * K * 1.05
BLACK = (0.04, 0.04, 0.04)


def quad(ctx, p0, ctrl, p2):
    ctx.curve_to(p0[0] + 2 / 3 * (ctrl[0] - p0[0]), p0[1] + 2 / 3 * (ctrl[1] - p0[1]),
                 p2[0] + 2 / 3 * (ctrl[0] - p2[0]), p2[1] + 2 / 3 * (ctrl[1] - p2[1]), p2[0], p2[1])


# One flame shape streaming up and back (to the right) from the puck, as the turtle heads left.
# It is a row of licks: out to a tip with a full, rounded edge, then back in to a valley with a hollow edge.
START = (285, 470)
LICKS = [   # (tip, valley after it)
    ((395, 205), (505, 350)),
    ((600, 60), (700, 300)),
    ((845, 95), (850, 335)),
    ((975, 240), (915, 455)),
    ((990, 475), (935, 625)),
    ((965, 700), (880, 770)),
]
ORIGIN = (690, 560)


def flame_path(scale):
    def sc(pt):
        return (ORIGIN[0] + (pt[0] - ORIGIN[0]) * scale, ORIGIN[1] + (pt[1] - ORIGIN[1]) * scale)
    cur = sc(START)
    c.move_to(*cur)
    for tip, valley in LICKS:
        tip, valley = sc(tip), sc(valley)
        for a, b, k in ((cur, tip, 0.34), (tip, valley, -0.20)):
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            dx, dy = b[0] - a[0], b[1] - a[1]
            quad(c, a, (mx + dy * k, my - dx * k), b)      # bulge to the left of travel = outward on the way up
        cur = valley
    c.line_to(*sc((600, 640)))
    c.close_path()


def flames(scale, colour, outline):
    flame_path(scale)
    if outline:
        c.set_source_rgb(*BLACK)
        c.set_line_width(LW * 2)
        c.stroke_preserve()
    c.set_source_rgb(*colour)
    c.fill()


flames(1.00, (0.93, 0.20, 0.08), True)      # red outer
flames(0.80, (1.00, 0.52, 0.04), False)     # orange
flames(0.60, (1.00, 0.84, 0.18), False)     # yellow core

# The puck: a thick disc seen a little from above, tipped slightly forward.
c.save()
c.translate(600, 600)
c.rotate(math.radians(-7))
RX, RY, TH = 345, 128, 215


def ellipse(cx, cy, rx, ry):
    c.save()
    c.translate(cx, cy)
    c.scale(rx, ry)
    c.arc(0, 0, 1, 0, 2 * math.pi)
    c.restore()


def side_path():
    c.save(); c.translate(0, -TH / 2); c.scale(RX, RY); c.arc(0, 0, 1, math.pi, 0); c.restore()          # (unused top arc keeps the path closed)
    c.line_to(RX, TH / 2)
    c.save(); c.translate(0, TH / 2); c.scale(RX, RY); c.arc(0, 0, 1, 0, math.pi); c.restore()
    c.line_to(-RX, -TH / 2)
    c.close_path()


# side wall
side_path()
c.set_source_rgb(*BLACK); c.set_line_width(LW * 2); c.stroke_preserve()
c.set_source_rgb(0.13, 0.13, 0.14); c.fill()
# lighter band and edge shine on the wall
c.save()
side_path(); c.clip()
c.save(); c.translate(0, TH / 2 - 40); c.scale(RX, RY); c.arc(0, 0, 1, 0.12 * math.pi, 0.88 * math.pi); c.restore()
c.set_source_rgb(0.34, 0.34, 0.36); c.set_line_width(13); c.stroke()
c.save(); c.translate(0, -TH / 2 + 62); c.scale(RX, RY); c.arc(0, 0, 1, 0.58 * math.pi, 0.86 * math.pi); c.restore()
c.set_source_rgb(0.62, 0.62, 0.64); c.set_line_width(16); c.stroke()
c.restore()
# top face
ellipse(0, -TH / 2, RX, RY)
c.set_source_rgb(*BLACK); c.set_line_width(LW * 2); c.stroke_preserve()
c.set_source_rgb(0.25, 0.25, 0.27); c.fill()
ellipse(0, -TH / 2, RX - 46, RY - 26)
c.set_source_rgb(0.38, 0.38, 0.41); c.set_line_width(10); c.stroke()
c.save(); c.translate(0, -TH / 2); c.scale(RX - 84, RY - 46); c.arc(0, 0, 1, 1.08 * math.pi, 1.42 * math.pi); c.restore()
c.set_source_rgb(0.70, 0.70, 0.72); c.set_line_width(15); c.stroke()
c.restore()

buf = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(S, S, 4).copy()
alpha = buf[..., 3:4].astype(float)
rgb = np.where(alpha > 0, buf[..., [2, 1, 0]].astype(float) * 255.0 / np.maximum(alpha, 1), 0)      # un-premultiply, BGRA -> RGB
shell = Image.fromarray(np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), buf[..., 3]]), "RGBA")

# ---------- 3. put the turtle back on top ----------
out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
out.alpha_composite(shell)
out.alpha_composite(turtle_img)
box = out.getbbox()
pad = 14
side = max(box[2] - box[0], box[3] - box[1]) + 2 * pad
sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
sq.alpha_composite(out.crop(box), ((side - (box[2] - box[0])) // 2, (side - (box[3] - box[1])) // 2))
sq.resize((512, 512), Image.LANCZOS).save(OUT)
for name, bgc in (("preview_light.png", (255, 255, 255, 255)), ("preview_dark.png", (14, 17, 23, 255))):
    bg = Image.new("RGBA", (512, 512), bgc)
    bg.alpha_composite(Image.open(OUT))
    bg.convert("RGB").save("/home/claude/logo/" + name)
print("saved", OUT, Image.open(OUT).size)
