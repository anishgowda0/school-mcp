"""Draw assets/demo.gif for the README from made-up example data (needs Pillow, Windows fonts)."""
from PIL import Image, ImageDraw, ImageFont

W, H = 960, 560
F = "C:/Windows/Fonts/"


def reg(s):
    return ImageFont.truetype(F + "segoeui.ttf", s)


def bold(s):
    return ImageFont.truetype(F + "segoeuib.ttf", s)


BG, CARD, TXT, DIM = (24, 24, 27), (39, 39, 42), (244, 244, 245), (161, 161, 170)
GREEN, RED, AMBER = (34, 197, 94), (239, 68, 68), (245, 158, 11)
Q = "what's due this week?"
TOOL = "Used school · due_soon(days=7)"
ROWS = [  # due, course, item, platform, status
    ("Fri 11:59 PM", "CS 18000", "Project 4", "Gradescope", "done"),
    ("Fri 11:59 PM", "ENGL 10600", "Reading response #9", "Brightspace", "todo"),
    ("Sat 11:59 PM", "MA 26100", "WebAssign 14.3", "Brightspace", "check"),
    ("Sun 11:59 PM", "PHYS 17200", "Lab 11 report", "Gradescope", "done"),
    ("Mon 5:00 PM", "ENGL 10600", "Final portfolio", "Brightspace", "todo"),
]
TAG = {"done": "submitted", "todo": "not submitted", "check": "outside link: check it"}
COLOR = {"done": GREEN, "todo": RED, "check": AMBER}


def base():
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.text((24, 18), "Claude", font=bold(20), fill=TXT)
    d.text((W - 230, 22), "example data, not real grades", font=reg(14), fill=DIM)
    return im, d


def bubble(d, n=None):
    t = Q if n is None else Q[:n]
    w = d.textlength(Q, font=reg(20)) + 40
    d.rounded_rectangle([W - 24 - w, 64, W - 24, 112], radius=20, fill=CARD)
    d.text((W - 24 - w + 20, 74), t + ("|" if n is not None and n < len(Q) else ""), font=reg(20), fill=TXT)


def badge(d, x, y, kind):
    d.ellipse([x, y, x + 22, y + 22], fill=COLOR[kind])
    if kind == "done":
        d.line([(x + 6, y + 11), (x + 10, y + 15), (x + 17, y + 7)], fill="white", width=3)
    elif kind == "todo":
        d.line([(x + 7, y + 7), (x + 15, y + 15)], fill="white", width=3)
        d.line([(x + 15, y + 7), (x + 7, y + 15)], fill="white", width=3)
    else:
        d.text((x + 8, y - 1), "?", font=bold(17), fill="white")


def answer(d, nrows, summary):
    w = d.textlength(TOOL, font=reg(15)) + 24
    d.rounded_rectangle([24, 128, 24 + w, 158], radius=8, fill=CARD)
    d.text((36, 133), TOOL, font=reg(15), fill=DIM)
    y = 176
    d.text((24, y), "Here's your week on Brightspace + Gradescope:", font=reg(19), fill=TXT)
    y += 40
    for due, course, item, plat, st in ROWS[:nrows]:
        d.rounded_rectangle([24, y - 6, W - 24, y + 36], radius=10, fill=CARD)
        badge(d, 40, y + 4, st)
        d.text((78, y + 2), due, font=reg(17), fill=DIM)
        d.text((220, y + 2), course, font=bold(17), fill=TXT)
        d.text((350, y + 2), item, font=reg(17), fill=TXT)
        d.text((W - 320, y + 2), f"{plat} · {TAG[st]}", font=reg(15), fill=COLOR[st])
        y += 52
    if summary:
        d.text((24, y + 8), "You have 2 left: the reading response (tonight) and the portfolio (Monday).",
               font=bold(18), fill=TXT)


def main():
    frames, durs = [], []
    for n in range(0, len(Q) + 1, 2):
        im, d = base(); bubble(d, n); frames.append(im); durs.append(60)
    im, d = base(); bubble(d); d.text((24, 134), "● ● ●", font=bold(18), fill=DIM)
    frames.append(im); durs.append(700)
    for k in range(len(ROWS) + 1):
        im, d = base(); bubble(d); answer(d, k, False); frames.append(im); durs.append(350 if k else 300)
    im, d = base(); bubble(d); answer(d, len(ROWS), True); frames.append(im); durs.append(4000)
    frames[0].save("assets/demo.gif", save_all=True, append_images=frames[1:], duration=durs, loop=0, optimize=True)
    frames[-1].save("assets/demo-still.png")


if __name__ == "__main__":
    main()
