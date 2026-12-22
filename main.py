#!/usr/bin/env python3
"""Corgi Astronaut Slurping Ramen in Zero Gravity.

Pure-stdlib procedural illustration: a tiny supersampling rasteriser,
hand-drawn vector-style shapes, and a minimal PNG encoder. Deterministic.
"""
import math
import os
import random
import struct
import zlib
from contextlib import contextmanager

SS = 2                      # supersampling factor (render 2048, ship 1024)
SIZE = 1024
DEV = SIZE * SS

_LUT_CACHE = {}

INK = (43, 44, 66)
CREAM = (255, 242, 218)
WHITE = (250, 251, 253)


def mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def shade(c, f):
    return tuple(max(0, min(255, int(round(v * f)))) for v in c)


class Canvas:
    def __init__(self):
        self.buf = bytearray(DEV * DEV * 3)
        self.clips = []     # ('c', cx, cy, r) | ('e', cx, cy, rx, ry, rot) | ('r', x0, y0, x1, y1) in device px

    @contextmanager
    def clipped(self, *clips):
        saved = self.clips
        self.clips = saved + [self._dev_clip(c) for c in clips]
        try:
            yield
        finally:
            self.clips = saved

    def _dev_clip(self, c):
        if c[0] == 'c':
            return ('c', c[1] * SS, c[2] * SS, c[3] * SS)
        if c[0] == 'e':
            return ('e', c[1] * SS, c[2] * SS, c[3] * SS, c[4] * SS, c[5])
        return ('r', c[1] * SS, c[2] * SS, c[3] * SS, c[4] * SS)

    def _clip_span(self, y, x0, x1):
        for c in self.clips:
            if c[0] == 'r':
                if y < c[2] or y > c[4]:
                    return None
                x0 = max(x0, c[1]); x1 = min(x1, c[3])
            elif c[0] == 'c':
                dy = y - c[2]
                if abs(dy) > c[3]:
                    return None
                dx = math.sqrt(c[3] * c[3] - dy * dy)
                x0 = max(x0, c[1] - dx); x1 = min(x1, c[1] + dx)
            else:  # rotated ellipse: solve quadratic for this row
                _, cx, cy, rx, ry, rot = c
                dy = y - cy
                co, si = math.cos(rot), math.sin(rot)
                # u = co*dx + si*dy ; v = -si*dx + co*dy ; (u/rx)^2+(v/ry)^2<=1
                A = (co / rx) ** 2 + (si / ry) ** 2
                B = 2 * dy * (co * si / (rx * rx) - si * co / (ry * ry))
                C = (si * dy / rx) ** 2 + (co * dy / ry) ** 2 - 1
                disc = B * B - 4 * A * C
                if disc < 0:
                    return None
                sq = math.sqrt(disc)
                x0 = max(x0, cx + (-B - sq) / (2 * A))
                x1 = min(x1, cx + (-B + sq) / (2 * A))
            if x1 < x0:
                return None
        return x0, x1

    def span(self, y, x0, x1, color, alpha=255):
        """Fill device row y between device x0..x1 inclusive."""
        if y < 0 or y >= DEV:
            return
        got = self._clip_span(y, x0, x1)
        if got is None:
            return
        x0 = max(0, int(math.ceil(got[0]))); x1 = min(DEV - 1, int(math.floor(got[1])))
        if x1 < x0:
            return
        base = (y * DEV + x0) * 3
        n = x1 - x0 + 1
        if alpha >= 255:
            self.buf[base:base + n * 3] = bytes(color) * n
        else:
            # per-channel lookup tables + bytes.translate: C-speed blending
            key = (color, alpha)
            luts = _LUT_CACHE.get(key)
            if luts is None:
                a = alpha / 255.0
                ia = 1.0 - a
                luts = tuple(bytes(int(v * ia + c * a) for v in range(256)) for c in color)
                _LUT_CACHE[key] = luts
            seg = bytes(self.buf[base:base + n * 3])
            self.buf[base:base + n * 3:3] = seg[0::3].translate(luts[0])
            self.buf[base + 1:base + n * 3:3] = seg[1::3].translate(luts[1])
            self.buf[base + 2:base + n * 3:3] = seg[2::3].translate(luts[2])

    # ---- shapes (all coordinates in 1024 space) ----
    def ellipse(self, cx, cy, rx, ry, color, rot=0.0, alpha=255):
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        if rot == 0.0:  # fast axis-aligned path (most stamps)
            y0 = max(0, int(cy - ry)); y1 = min(DEV - 1, int(cy + ry) + 1)
            for y in range(y0, y1 + 1):
                dy = (y - cy) / ry
                if abs(dy) > 1:
                    continue
                dx = rx * math.sqrt(1 - dy * dy)
                self.span(y, cx - dx, cx + dx, color, alpha)
            return
        reach = math.hypot(rx, ry)
        y0 = max(0, int(cy - reach)); y1 = min(DEV - 1, int(cy + reach) + 1)
        co, si = math.cos(rot), math.sin(rot)
        A = (co / rx) ** 2 + (si / ry) ** 2
        for y in range(y0, y1 + 1):
            dy = y - cy
            B = 2 * dy * (co * si / (rx * rx) - si * co / (ry * ry))
            C = (si * dy / rx) ** 2 + (co * dy / ry) ** 2 - 1
            disc = B * B - 4 * A * C
            if disc < 0:
                continue
            sq = math.sqrt(disc)
            self.span(y, cx + (-B - sq) / (2 * A), cx + (-B + sq) / (2 * A), color, alpha)

    def circle(self, cx, cy, r, color, alpha=255):
        self.ellipse(cx, cy, r, r, color, 0.0, alpha)

    def ring(self, cx, cy, r, width, color, alpha=255):
        cxd, cyd, rd, wd = cx * SS, cy * SS, r * SS, width * SS
        inner = max(0.0, rd - wd / 2); outer = rd + wd / 2
        y0 = max(0, int(cyd - outer)); y1 = min(DEV - 1, int(cyd + outer) + 1)
        for y in range(y0, y1 + 1):
            dy = y - cyd
            if abs(dy) > outer:
                continue
            dxo = math.sqrt(outer * outer - dy * dy)
            if abs(dy) < inner:
                dxi = math.sqrt(inner * inner - dy * dy)
                self.span(y, cxd - dxo, cxd - dxi, color, alpha)
                self.span(y, cxd + dxi, cxd + dxo, color, alpha)
            else:
                self.span(y, cxd - dxo, cxd + dxo, color, alpha)

    def poly(self, pts, color, alpha=255):
        p = [(x * SS, y * SS) for x, y in pts]
        ys = [q[1] for q in p]
        y0 = max(0, int(min(ys))); y1 = min(DEV - 1, int(max(ys)) + 1)
        n = len(p)
        for y in range(y0, y1 + 1):
            yy = y + 0.5
            xs = []
            for i in range(n):
                x1, yy1 = p[i]; x2, yy2 = p[(i + 1) % n]
                if (yy1 <= yy < yy2) or (yy2 <= yy < yy1):
                    xs.append(x1 + (yy - yy1) * (x2 - x1) / (yy2 - yy1))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self.span(y, xs[i], xs[i + 1], color, alpha)

    def rect(self, x, y, w, h, color, alpha=255):
        for yy in range(int(y * SS), int((y + h) * SS)):
            self.span(yy, x * SS, (x + w) * SS - 1, color, alpha)

    def stroke(self, pts, width, color, alpha=255):
        """Round-capped polyline through 1024-space points."""
        r = width / 2.0
        step = max(1.8, r * 0.8)
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]; x2, y2 = pts[i + 1]
            dist = math.hypot(x2 - x1, y2 - y1)
            steps = max(1, int(dist / step))
            for s in range(steps + 1):
                t = s / steps
                self.circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, r, color, alpha)

    def line(self, p1, p2, width, color, alpha=255):
        self.stroke([p1, p2], width, color, alpha)

    def arc(self, cx, cy, r, a0, a1, width, color, alpha=255, ry=None):
        steps = max(8, int(abs(a1 - a0) * r / 4))
        pts = []
        for i in range(steps + 1):
            a = a0 + (a1 - a0) * i / steps
            pts.append((cx + r * math.cos(a), cy + (ry or r) * math.sin(a)))
        self.stroke(pts, width, color, alpha)

    def vgrad(self, x, y, w, h, top, bottom):
        for yy in range(int(y * SS), int((y + h) * SS)):
            t = (yy / SS - y) / max(1.0, h)
            self.span(yy, x * SS, (x + w) * SS - 1, mix(top, bottom, min(1.0, max(0.0, t))))

    def vgrad_circle(self, cx, cy, r, top, bottom):
        for yy in range(int((cy - r) * SS), int((cy + r) * SS) + 1):
            t = (yy / SS - (cy - r)) / (2 * r)
            dy = yy - cy * SS
            rd = r * SS
            if abs(dy) > rd:
                continue
            dx = math.sqrt(rd * rd - dy * dy)
            self.span(yy, cx * SS - dx, cx * SS + dx, mix(top, bottom, min(1.0, max(0.0, t))))


def bez(p0, p1, p2, p3, n=48):
    pts = []
    for i in range(n + 1):
        t = i / n; u = 1 - t
        pts.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return pts


def wavy(pts, amp, waves, phase=0.0):
    out = []
    total = len(pts) - 1
    for i, (x, y) in enumerate(pts):
        j = min(i + 1, total); k = max(i - 1, 0)
        dx, dy = pts[j][0] - pts[k][0], pts[j][1] - pts[k][1]
        ln = math.hypot(dx, dy) or 1.0
        off = amp * math.sin(phase + waves * 2 * math.pi * i / total)
        out.append((x - dy / ln * off, y + dx / ln * off))
    return out


def rrect_pts(cx, cy, w, h, rad, rot=0.0):
    pts = []
    co, si = math.cos(rot), math.sin(rot)
    corners = [(w / 2 - rad, h / 2 - rad, 0), (-w / 2 + rad, h / 2 - rad, 90),
               (-w / 2 + rad, -h / 2 + rad, 180), (w / 2 - rad, -h / 2 + rad, 270)]
    for ccx, ccy, start in corners:
        for i in range(7):
            a = math.radians(start + i * 15)
            x, y = ccx + rad * math.cos(a), ccy + rad * math.sin(a)
            pts.append((cx + x * co - y * si, cy + x * si + y * co))
    return pts


def blob_pts(cx, cy, rx, ry, wobble, seed, rot=0.0):
    rng = random.Random(seed)
    bumps = [rng.uniform(-wobble, wobble) for _ in range(9)]
    pts = []
    co, si = math.cos(rot), math.sin(rot)
    for i in range(72):
        a = i / 72 * 2 * math.pi
        f = 1.0 + bumps[i % 9] * 0.4 + 0.05 * math.sin(a * 3 + seed)
        x, y = rx * f * math.cos(a), ry * f * math.sin(a)
        pts.append((cx + x * co - y * si, cy + x * si + y * co))
    return pts


FONT = {
    'R': ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    'A': [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    'M': ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    'E': ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    'N': ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    '!': ["..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."],
}


def draw_text(cv, text, cx, cy, scale, color):
    w = len(text) * 6 * scale - scale
    x = cx - w / 2
    for ch in text:
        glyph = FONT[ch]
        for row, line in enumerate(glyph):
            for col, px in enumerate(line):
                if px == '#':
                    cv.rect(x + col * scale, cy + row * scale, scale, scale, color)
        x += 6 * scale


def sparkle(cv, cx, cy, r, color, alpha=255):
    cv.poly([(cx, cy - r), (cx + r * 0.22, cy - r * 0.22), (cx + r, cy),
             (cx + r * 0.22, cy + r * 0.22), (cx, cy + r),
             (cx - r * 0.22, cy + r * 0.22), (cx - r, cy),
             (cx - r * 0.22, cy - r * 0.22)], color, alpha)


# ---------------------------------------------------------------- scene
def draw(cv):
    rng = random.Random(20261223)

    # --- cabin wall: deep teal, warm glow behind the corgi
    cv.vgrad(0, 0, SIZE, SIZE, (27, 82, 99), (12, 34, 54))
    for gr, ga in [(470, 8), (420, 9), (365, 10), (305, 11)]:     # feathered warm glow
        cv.ellipse(380, 520, gr, gr * 0.92, (255, 176, 96), alpha=ga)
    # wall panels (barely-there seams)
    for x in (64, 920):
        cv.line((x, 0), (x, SIZE), 3, (255, 255, 255), alpha=13)
    cv.line((0, 880), (SIZE, 880), 3, (255, 255, 255), alpha=11)
    for x, y in [(64, 120), (170, 120), (64, 880), (920, 880), (920, 140)]:
        cv.circle(x, y, 6, (140, 175, 190), alpha=160)
        cv.circle(x - 2, y - 2, 2.2, WHITE, alpha=180)
    # hazard stripe low-left, mostly out of the way
    with cv.clipped(('r', 0, 952, 430, 1024)):
        for i in range(-2, 12):
            x = i * 52
            cv.poly([(x, 1024), (x + 26, 952), (x + 52, 952), (x + 26, 1024)],
                    (240, 178, 60) if i % 2 else (30, 46, 66))
    # string lights, top-left
    wire = bez((-20, 60), (160, 150), (330, 30), (520, 95), 60)
    cv.stroke(wire, 3, (20, 34, 48))
    bulb_cols = [(255, 205, 92), (255, 138, 110), (140, 230, 200), (255, 205, 92), (170, 200, 255)]
    for i in range(1, 10):
        x, y = wire[i * 6]
        c = bulb_cols[i % len(bulb_cols)]
        cv.line((x, y), (x, y + 16), 3, (20, 34, 48))
        cv.circle(x, y + 26, 17, c, alpha=70)
        cv.circle(x, y + 26, 9, c)
        cv.circle(x - 3, y + 22, 3, WHITE, alpha=220)

    # --- the big round window, Earth beyond
    WX, WY, WR = 718, 392, 282
    cv.circle(WX, WY, WR + 34, (16, 30, 46))                       # drop shadow rim
    cv.circle(WX, WY, WR + 26, (148, 168, 186))                    # frame
    cv.circle(WX, WY, WR + 12, (196, 212, 226))
    cv.circle(WX, WY, WR, (86, 108, 130))
    cv.vgrad_circle(WX, WY, WR - 8, (10, 18, 52), (26, 52, 104))   # space
    with cv.clipped(('c', WX, WY, WR - 8)):
        for _ in range(150):                                       # stars
            a = rng.uniform(0, 2 * math.pi); rr = (WR - 20) * math.sqrt(rng.random())
            x, y = WX + rr * math.cos(a), WY + rr * math.sin(a)
            s = rng.choice([1.6, 1.6, 2.4, 3.2])
            cv.circle(x, y, s, WHITE, alpha=rng.choice([140, 190, 255]))
        sparkle(cv, 560, 205, 15, WHITE, 230)
        sparkle(cv, 905, 215, 11, (190, 225, 255), 220)
        cv.circle(520, 300, 17, (226, 232, 240))                   # little moon
        cv.circle(513, 294, 4.5, (188, 198, 212))
        cv.circle(528, 308, 3.4, (188, 198, 212))
        cv.circle(527, 293, 13, (18, 34, 76), alpha=120)           # crescent shade
        # Earth
        EX, EY, ER = 812, 578, 262
        cv.circle(EX, EY, ER + 10, (110, 205, 255), alpha=90)     # atmosphere glow
        cv.vgrad_circle(EX, EY, ER, (86, 176, 246), (26, 92, 196))
        with cv.clipped(('c', EX, EY, ER)):
            land = (74, 192, 118); land2 = (48, 158, 96)
            cv.poly(blob_pts(700, 470, 118, 82, 0.16, 11, -0.4), land)
            cv.poly(blob_pts(880, 640, 132, 96, 0.16, 23, 0.5), land2)
            cv.poly(blob_pts(640, 650, 76, 58, 0.18, 37, 0.3), land)
            cv.poly(blob_pts(930, 430, 70, 52, 0.15, 41, -0.2), land)
            cv.poly(blob_pts(770, 770, 96, 44, 0.14, 53, 0.1), land2)
            cv.ellipse(700, 450, 60, 26, (140, 224, 150), -0.4, alpha=120)
            cv.ellipse(885, 615, 66, 28, (140, 224, 150), 0.5, alpha=110)
            cv.poly(blob_pts(748, 552, 40, 26, 0.2, 67, 0.2), (232, 205, 140))   # arid patch
            cv.poly(blob_pts(888, 612, 44, 28, 0.2, 71, -0.3), (232, 205, 140))
            for cx, cy, s in [(660, 545, 1.0), (855, 515, 1.15), (765, 695, 1.2),
                              (925, 725, 0.85), (625, 432, 0.7), (835, 405, 0.8)]:
                for dx, dy, r in [(-52, 4, 26), (-24, -8, 34), (8, -12, 40),
                                  (40, -4, 32), (64, 6, 22), (0, 8, 36)]:
                    cv.ellipse(cx + dx * s, cy + dy * s, r * s, r * 0.52 * s,
                               WHITE, alpha=168)                     # puffy clouds
            cv.ellipse(EX + 150, EY + 130, ER * 0.95, ER * 0.95, (8, 22, 64), alpha=66)  # night side
            cv.ellipse(EX - 110, EY - 130, 150, 110, WHITE, -0.5, alpha=52)               # sunlit sheen
        cv.arc(EX, EY, ER - 3, math.radians(95), math.radians(265), 7, (150, 226, 255), alpha=200)
        # glass reflection sweep
        cv.poly([(545, 700), (705, 130), (752, 130), (600, 700)], WHITE, alpha=15)
        cv.poly([(640, 700), (785, 200), (808, 200), (672, 700)], WHITE, alpha=10)
    cv.ring(WX, WY, WR - 4, 9, (60, 82, 104))
    cv.arc(WX, WY, WR + 18, math.radians(150), math.radians(245), 7, WHITE, alpha=150)
    for i in range(16):                                            # rivets
        a = i / 16 * 2 * math.pi + 0.12
        x, y = WX + (WR + 17) * math.cos(a), WY + (WR + 17) * math.sin(a)
        cv.circle(x, y, 7.5, (104, 126, 148))
        cv.circle(x - 2.4, y - 2.4, 2.6, (232, 242, 250))

    # --- backpack (behind body): tanks + pack + hose
    pack = rrect_pts(196, 545, 168, 248, 44, math.radians(24))
    cv.poly(pack, INK)
    cv.poly(rrect_pts(196, 545, 152, 232, 38, math.radians(24)), (88, 140, 156))
    cv.poly(rrect_pts(196, 545, 152, 232, 38, math.radians(24)), (255, 255, 255), alpha=0)
    for dx, dy, col in [(-38, -58, (214, 228, 238)), (34, -40, (255, 178, 92))]:
        a = math.radians(24)
        tx, ty = 196 + dx * math.cos(a) - dy * math.sin(a), 545 + dx * math.sin(a) + dy * math.cos(a)
        cv.line((tx - 34 * math.sin(a), ty + 34 * math.cos(a)),
                (tx + 34 * math.sin(a), ty - 34 * math.cos(a)), 52, INK)
        cv.line((tx - 34 * math.sin(a), ty + 34 * math.cos(a)),
                (tx + 34 * math.sin(a), ty - 34 * math.cos(a)), 42, col)
        cv.circle(tx + 40 * math.sin(a), ty - 40 * math.cos(a), 10, (214, 70, 60))
    cv.circle(150, 640, 17, (255, 209, 92))
    cv.circle(150, 640, 17, INK, alpha=0)
    cv.ring(150, 640, 15, 5, INK)
    cv.line((178, 428), (128, 318), 7, INK)                        # antenna
    cv.line((178, 428), (128, 318), 4, (170, 190, 205))
    cv.circle(126, 312, 13, (238, 84, 72), alpha=80)
    cv.circle(126, 312, 7.5, (255, 110, 96))
    cv.circle(123, 309, 2.6, WHITE, alpha=230)
    hose = bez((248, 452), (196, 520), (238, 596), (330, 578), 40)
    cv.stroke(hose, 27, INK)
    cv.stroke(hose, 19, (150, 170, 188))
    for i in range(3, 40, 5):
        x, y = hose[i]
        cv.circle(x, y, 10.5, (104, 128, 150), alpha=160)

    SUIT = (246, 248, 251); SUIT_SH = (193, 211, 227); ORANGE = (233, 141, 63)
    ORANGE_D = (198, 102, 42); TAN = (248, 199, 140); PINK = (246, 158, 168)

    # --- hind legs paddling (behind/below body)
    def leg(p0, p1, paw, rot):
        cv.line(p0, p1, 74, INK)
        cv.line(p0, p1, 62, SUIT)
        cv.line(p0, p1, 62, SUIT_SH, alpha=0)
        mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
        cv.ellipse(paw[0], paw[1], 44, 34, INK, rot)
        cv.ellipse(paw[0], paw[1], 38, 28, TAN, rot)
        for t in (-1, 0, 1):                                       # toe beans
            bx = paw[0] + math.cos(rot) * 16 - math.sin(rot) * t * 17
            by = paw[1] + math.sin(rot) * 16 + math.cos(rot) * t * 17
            cv.ellipse(bx, by, 8.5, 6.5, PINK, rot)
        cv.ellipse(paw[0] - math.cos(rot) * 8, paw[1] - math.sin(rot) * 8, 13, 10, PINK, rot)

    leg((255, 685), (185, 782), (158, 812), math.radians(38))
    leg((360, 715), (330, 822), (322, 856), math.radians(84))
    # motion arcs by the kicking paws
    cv.arc(150, 815, 66, math.radians(105), math.radians(185), 6, (255, 220, 160), alpha=170)
    cv.arc(322, 858, 62, math.radians(35), math.radians(110), 6, (255, 220, 160), alpha=170)

    # --- suit body, tilted nose-up diagonal, a touch too small
    BODY = (322, 592); BROT = math.radians(-27)
    cv.ellipse(BODY[0], BODY[1], 204, 156, INK, BROT)
    cv.ellipse(BODY[0], BODY[1], 194, 146, SUIT, BROT)
    with cv.clipped(('e', BODY[0], BODY[1], 194, 146, BROT)):
        cv.ellipse(300, 715, 210, 100, SUIT_SH, BROT, alpha=105)   # belly shade
        cv.ellipse(400, 505, 150, 80, WHITE, BROT, alpha=150)     # top light
        # corgi rump escaping the suit hem
        cv.ellipse(162, 684, 52, 44, ORANGE, BROT)
        cv.ellipse(148, 668, 28, 21, CREAM, BROT)
    cv.arc(198, 658, 50, math.radians(60), math.radians(235), 7, INK, ry=42)
    # zipper + belt
    cv.stroke(bez((468, 522), (420, 600), (360, 665), (288, 712), 32), 6, (150, 170, 188))
    cv.stroke(bez((300, 505), (330, 610), (330, 690), (300, 745), 32), 20, (224, 84, 70))
    cv.circle(322, 628, 15, (255, 209, 92))
    cv.ring(322, 628, 13, 5, INK)
    # chest control panel
    panel = rrect_pts(372, 652, 118, 92, 20, BROT)
    cv.poly(panel, INK)
    cv.poly(rrect_pts(372, 652, 106, 80, 16, BROT), (36, 84, 102))
    scr = rrect_pts(352, 632, 52, 34, 8, BROT)
    cv.poly(scr, (140, 240, 205))
    cv.stroke(bez((332, 634), (344, 620), (356, 644), (372, 630), 24), 5, (24, 110, 88))
    for (bx, by), col in [((400, 628), (238, 84, 72)), ((416, 652), (255, 205, 92)),
                          ((398, 674), (96, 214, 140)), ((368, 678), (120, 190, 255))]:
        cv.circle(bx, by, 11, INK)
        cv.circle(bx, by, 8.5, col)
        cv.circle(bx - 3, by - 3, 2.6, WHITE, alpha=220)
    # mission patch: paw print planet
    cv.circle(252, 606, 38, INK)
    cv.circle(252, 606, 33, (34, 58, 112))
    cv.ellipse(252, 614, 14, 11, (255, 205, 92))
    for dx, dy in [(-17, -6), (-6, -15), (6, -16), (16, -7)]:
        cv.ellipse(252 + dx, 606 + dy, 6, 8, (255, 205, 92))
    sparkle(cv, 276, 584, 8, WHITE, 230)

    # --- head inside the helmet bubble
    HX, HY = 412, 378
    # ears, squished adorably against the glass
    for sgn in (-1, 1):
        base_x = HX + sgn * 78
        tip = (HX + sgn * 118, 212)
        cv.poly([(base_x - 52, 322), (base_x + 48, 300), tip], INK)
        cv.poly([(base_x - 42, 318), (base_x + 38, 298), (tip[0] - sgn * 6, tip[1] + 14)], ORANGE)
        cv.poly([(base_x - 20, 312), (base_x + 20, 298), (tip[0] - sgn * 10, tip[1] + 48)], PINK)
    cv.ellipse(HX, HY + 14, 142, 126, INK)
    cv.ellipse(HX, HY + 14, 133, 117, ORANGE)
    with cv.clipped(('e', HX, HY + 14, 133, 117, 0)):
        cv.ellipse(HX - 70, HY + 78, 96, 66, ORANGE_D, alpha=110)  # cheek shade
        cv.ellipse(HX + 30, HY - 78, 110, 62, (255, 190, 116), alpha=130)
        blaze = (bez((HX - 26, HY - 120), (HX - 44, HY - 40), (HX - 40, HY + 50), (HX - 30, HY + 120), 20) +
                 bez((HX + 24, HY + 120), (HX + 62, HY + 40), (HX + 56, HY - 50), (HX + 40, HY - 120), 20))
        cv.poly(blaze, CREAM)                                      # soft blaze
    # muzzle, pushed toward the noodles
    cv.ellipse(468, 452, 82, 58, INK)
    cv.ellipse(468, 452, 74, 50, CREAM)
    cv.ellipse(446, 430, 40, 24, WHITE, alpha=160)
    # open slurping mouth + tongue (front and centre, noodle target)
    cv.ellipse(500, 482, 36, 29, INK)
    cv.ellipse(500, 482, 31, 24, (96, 34, 44))
    cv.ellipse(500, 491, 23, 14, (150, 52, 64))
    cv.poly([(482, 496), (516, 496), (510, 532), (494, 538), (484, 526)], INK)
    cv.poly([(487, 498), (511, 498), (506, 528), (495, 532), (489, 522)], (248, 128, 148))
    cv.line((499, 504), (498, 526), 4, (216, 92, 116))
    # nose
    cv.ellipse(524, 430, 27, 20, INK, math.radians(-12))
    cv.ellipse(515, 422, 9, 6, WHITE, math.radians(-25), alpha=200)
    cv.line((512, 448), (500, 462), 5, INK)
    # eyes: big, shiny, locked onto the ramen
    for ex, ey, s in [(368, 368, 1.0), (470, 360, 0.92)]:
        cv.ellipse(ex, ey, 27 * s, 32 * s, INK)
        cv.ellipse(ex, ey, 23 * s, 28 * s, WHITE)
        cv.ellipse(ex + 8 * s, ey + 2, 15 * s, 19 * s, (104, 58, 32))
        cv.ellipse(ex + 9 * s, ey + 2, 9 * s, 12 * s, (34, 22, 26))
        cv.circle(ex + 3 * s, ey - 8 * s, 5.5 * s, WHITE)
        cv.circle(ex + 14 * s, ey + 9 * s, 3 * s, WHITE, alpha=220)
    cv.arc(366, 322, 30, math.radians(195), math.radians(330), 8, ORANGE_D, ry=18)   # brows
    cv.arc(472, 316, 27, math.radians(200), math.radians(335), 8, ORANGE_D, ry=16)
    cv.ellipse(322, 438, 30, 17, (248, 140, 140), alpha=120)       # blush
    cv.ellipse(520, 478, 20, 12, (248, 140, 140), alpha=0)
    # freckle dots on muzzle
    for dx, dy in [(-38, -6), (-26, 4), (-46, 8)]:
        cv.circle(468 + dx, 452 + dy, 3, (196, 140, 96))

    # helmet glass + rim + collar (over the head)
    cv.circle(HX, HY, 192, (168, 224, 248), alpha=34)
    cv.ring(HX, HY, 192, 17, INK)
    cv.ring(HX, HY, 192, 11, (214, 228, 240))
    cv.arc(HX, HY, 172, math.radians(150), math.radians(232), 13, WHITE, alpha=165)
    cv.arc(HX, HY, 150, math.radians(158), math.radians(205), 7, WHITE, alpha=110)
    cv.circle(HX - 150, HY - 108, 10, (238, 84, 72))               # helmet lamp
    cv.ring(HX - 150, HY - 108, 10, 4, INK)
    # neck ring hugging the helmet's lower arc
    cv.arc(HX, HY, 196, math.radians(38), math.radians(142), 40, INK)
    cv.arc(HX, HY, 196, math.radians(38), math.radians(142), 30, (178, 198, 216))
    cv.arc(HX, HY, 208, math.radians(52), math.radians(128), 11, (224, 84, 70))
    cv.circle(HX + 128, HY + 148, 12, (255, 209, 92))
    cv.ring(HX + 128, HY + 148, 11, 4, INK)
    cv.circle(HX - 140, HY + 136, 10, (46, 150, 170))
    cv.ring(HX - 140, HY + 136, 9, 4, INK)

    # --- front arm holding the cup (drawn before cup paw overlaps)
    cv.line((452, 640), (560, 632), 72, INK)
    cv.line((452, 640), (560, 632), 60, SUIT)
    cv.line((500, 622), (506, 662), 16, (224, 84, 70))

    # --- ramen cup
    CUPX, CUPY = 668, 612                      # centre of cup body
    cup_pts = [(CUPX - 104, CUPY - 86), (CUPX + 104, CUPY - 86),
               (CUPX + 80, CUPY + 96), (CUPX - 80, CUPY + 96)]
    cv.poly([(x + (8 if x > CUPX else -8), y + (8 if y > CUPY else -6)) for x, y in cup_pts], INK)
    cv.poly(cup_pts, (216, 58, 52))
    with cv.clipped(('r', CUPX - 104, CUPY - 86, CUPX + 104, CUPY + 96)):
        cv.poly([(CUPX + 30, CUPY - 86), (CUPX + 104, CUPY - 86),
                 (CUPX + 80, CUPY + 96), (CUPX + 18, CUPY + 96)], (168, 38, 42), alpha=170)
        cv.poly([(CUPX - 104, CUPY - 86), (CUPX - 62, CUPY - 86),
                 (CUPX - 52, CUPY + 96), (CUPX - 80, CUPY + 96)], WHITE, alpha=70)
        def cup_half(dy):  # half-width of the tapered cup at offset dy
            return 104 - (dy + 86) * 24 / 182
        cv.poly([(CUPX - cup_half(-30), CUPY - 30), (CUPX + cup_half(-30), CUPY - 30),
                 (CUPX + cup_half(28), CUPY + 28), (CUPX - cup_half(28), CUPY + 28)], CREAM)
        cv.poly([(CUPX - cup_half(34), CUPY + 34), (CUPX + cup_half(34), CUPY + 34),
                 (CUPX + cup_half(46), CUPY + 46), (CUPX - cup_half(46), CUPY + 46)],
                (255, 209, 92))
        for i in range(5):                                         # wavy stripe
            x = CUPX - 56 + i * 28
            cv.arc(x, CUPY + 62, 13, math.radians(0), math.radians(180), 5, CREAM, ry=9)
    draw_text(cv, "RAMEN", CUPX + 20, CUPY - 22, 5.2, (190, 44, 44))
    # noodle surface
    cv.ellipse(CUPX, CUPY - 86, 112, 34, INK)
    cv.ellipse(CUPX, CUPY - 88, 104, 28, (250, 222, 148))
    for i, (dy, amp) in enumerate([(-98, 5), (-88, 6), (-78, 5)]):
        pts = [(CUPX - 88 + j * 16, CUPY + dy) for j in range(12)]
        cv.stroke(wavy(pts, amp, 2.2, i * 1.7), 6.5, (226, 172, 78))
    cv.ellipse(CUPX - 52, CUPY - 92, 21, 13, WHITE)                # egg on top
    cv.ellipse(CUPX - 52, CUPY - 93, 10, 7, (255, 176, 56))
    for dx, dy in [(38, -96), (58, -86), (20, -80)]:               # spring onion
        cv.ring(CUPX + dx, CUPY + dy, 7, 4.5, (74, 190, 110))
    # paw gripping the cup's left side
    cv.ellipse(566, 632, 40, 32, INK, math.radians(-14))
    cv.ellipse(566, 632, 34, 26, TAN, math.radians(-14))
    for t in (-1, 0, 1):
        cv.line((584, 614 + t * 16), (598, 618 + t * 16), 5, ORANGE_D)

    # --- chopstick arm (bent at the elbow, clear of the mouth) + sticks
    cv.stroke([(468, 562), (548, 548), (564, 452)], 70, INK)
    cv.stroke([(468, 562), (548, 548), (564, 452)], 58, SUIT)
    cv.line((500, 540), (506, 578), 15, (46, 150, 170))
    NOODLE = (252, 218, 128); NOODLE_D = (214, 158, 66)
    # strands dangling from the lifted bundle into the cup
    for i, dx in enumerate((-26, -9, 8, 25)):
        pts = bez((CUPX + dx, 452), (CUPX + dx - 14, 486), (CUPX + dx + 14, 500),
                  (CUPX + dx - 4, CUPY - 92), 30)
        cv.stroke(wavy(pts, 4.5, 2.4, i * 2.1), 10, NOODLE_D)
        cv.stroke(wavy(pts, 4.5, 2.4, i * 2.1), 6, NOODLE)
    # the great slurp: mouth -> loop -> bundle
    slurp = bez((508, 486), (592, 572), (640, 392), (CUPX, 448), 64)
    cv.stroke(wavy(slurp, 5, 3.0, 0.6), 19, NOODLE_D)
    cv.stroke(wavy(slurp, 5, 3.0, 0.6), 12.5, NOODLE)
    cv.stroke(wavy(slurp, 5, 3.0, 0.6), 4.5, (255, 244, 196))
    # a second thinner strand for comedy
    slurp2 = bez((502, 498), (574, 606), (676, 470), (CUPX + 14, 460), 64)
    cv.stroke(wavy(slurp2, 6, 3.6, 2.2), 11, NOODLE_D)
    cv.stroke(wavy(slurp2, 6, 3.6, 2.2), 7, NOODLE)
    # lifted bundle blob where sticks meet noodles
    cv.ellipse(CUPX, 446, 44, 30, NOODLE_D)
    cv.ellipse(CUPX, 442, 38, 25, NOODLE)
    for i in range(3):
        pts = [(CUPX - 32 + j * 13, 434 + i * 11) for j in range(6)]
        cv.stroke(wavy(pts, 4, 1.8, i * 2.0), 5.5, NOODLE_D)
    # chopsticks (over bundle, under paw)
    for off in (0, 26):
        cv.line((528 + off, 372 - off // 2), (CUPX + 8 + off // 3, 454 + off // 2), 13, INK)
        cv.line((528 + off, 372 - off // 2), (CUPX + 8 + off // 3, 454 + off // 2), 8, (146, 94, 52))
        cv.line((528 + off, 372 - off // 2), (CUPX + 8 + off // 3, 454 + off // 2), 3, (196, 140, 84))
    # gripping paw
    cv.ellipse(566, 428, 42, 34, INK, math.radians(-32))
    cv.ellipse(566, 428, 36, 28, TAN, math.radians(-32))
    for t in (-1, 0, 1):
        cv.ellipse(566 + 22 - t * 4, 428 - 12 + t * 15, 11, 8, TAN, math.radians(-32))
        cv.line((578 - t * 4, 408 + t * 15), (592 - t * 4, 416 + t * 15), 4.5, ORANGE_D)

    # --- zero-g comedy: escaping noodle loops, droplets, floating snacks
    def noodle_loop(cx, cy, rx, ry, rot, phase):
        # an escaped noodle curling into a loose spiral, tail trailing out
        pts = []
        for i in range(65):
            t = i / 64
            a = phase + t * math.pi * 3.4
            f = 0.25 + 0.75 * t
            x, y = rx * f * math.cos(a), ry * f * math.sin(a)
            pts.append((cx + x * math.cos(rot) - y * math.sin(rot),
                        cy + x * math.sin(rot) + y * math.cos(rot)))
        tail = pts[-1]
        pts += [(tail[0] + 26 * math.cos(rot), tail[1] + 26 * math.sin(rot) + 10),
                (tail[0] + 52 * math.cos(rot), tail[1] + 52 * math.sin(rot) + 4)]
        cv.stroke(pts, 13, NOODLE_D)
        cv.stroke(pts, 8, NOODLE)
        cv.stroke(pts, 3, (255, 244, 196))

    noodle_loop(232, 258, 48, 32, math.radians(-24), 1.0)
    noodle_loop(858, 800, 50, 34, math.radians(18), 3.0)
    noodle_loop(600, 238, 34, 23, math.radians(30), 5.0)
    # narutomaki slice drifting by
    cv.circle(128, 392, 34, INK)
    cv.circle(128, 392, 29, WHITE)
    spiral = []
    for i in range(41):
        a = i / 40 * math.pi * 4.4; rr = 3 + i / 40 * 19
        spiral.append((128 + rr * math.cos(a), 392 + rr * math.sin(a)))
    cv.stroke(spiral, 7, (248, 128, 160))
    # broth droplets with highlights
    for x, y, r in [(540, 300, 11), (806, 330, 9), (300, 150, 8), (888, 668, 12),
                    (470, 760, 9), (160, 560, 8), (730, 880, 10), (612, 820, 7)]:
        cv.circle(x, y, r, (255, 178, 84), alpha=215)
        cv.circle(x - r * 0.35, y - r * 0.35, r * 0.32, WHITE, alpha=230)
    for x, y in [(430, 190), (905, 500), (210, 880), (660, 130)]:
        sparkle(cv, x, y, 13, (255, 226, 150), 220)
    # slurp motion ticks near the mouth
    for (x1, y1, x2, y2) in [(520, 596, 548, 584), (556, 616, 584, 602), (492, 572, 518, 562)]:
        cv.line((x1, y1), (x2, y2), 6, (255, 226, 150), alpha=200)
    # a runaway egg half drifting low
    cv.ellipse(712, 918, 40, 30, INK, math.radians(-18))
    cv.ellipse(712, 918, 34, 24, WHITE, math.radians(-18))
    cv.ellipse(712, 916, 17, 13, (255, 176, 56), math.radians(-18))
    cv.circle(705, 910, 4, WHITE, alpha=220)
    # floating spring-onion rings
    for x, y, r in [(352, 238, 10), (796, 452, 9), (520, 668, 9)]:
        cv.ring(x, y, r, 5, (96, 214, 130))
    # soft vignette to finish (few, faint rings: no banding)
    for i in range(5):
        cv.ring(512, 512, 728 - i * 26, 28, (6, 14, 28), alpha=6)


def downsample(buf):
    out = bytearray(SIZE * SIZE * 3)
    row = DEV * 3
    for y in range(SIZE):
        r0 = (2 * y) * row
        r1 = r0 + row
        o = y * SIZE * 3
        for x in range(SIZE):
            i = r0 + x * 6
            j = r1 + x * 6
            out[o] = (buf[i] + buf[i + 3] + buf[j] + buf[j + 3] + 2) >> 2
            out[o + 1] = (buf[i + 1] + buf[i + 4] + buf[j + 1] + buf[j + 4] + 2) >> 2
            out[o + 2] = (buf[i + 2] + buf[i + 5] + buf[j + 2] + buf[j + 5] + 2) >> 2
            o += 3
    return out


def write_png(path, rgb):
    raw = bytearray()
    stride = SIZE * 3
    for y in range(SIZE):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
           chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def main():
    cv = Canvas()
    draw(cv)
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    write_png(os.path.join(out_dir, "entry.png"), downsample(cv.buf))


if __name__ == "__main__":
    main()
