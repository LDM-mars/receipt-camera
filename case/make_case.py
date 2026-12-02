#!/usr/bin/env python3
"""영수증 사진기 케이스 도면 만들기 (15T 합판, 앞판만 CNC, 나머지는 직선 재단).

실행:  python3 case/make_case.py
결과:  case/out/tall/ (3안), case/out/wide/ (4안)

단위는 모두 mm. 아래 치수만 고치고 다시 실행하면 도면이 새로 나온다.
좌표: x = 가로(왼→오), y = 높이(바닥판 윗면이 0), z = 깊이(앞판 앞면이 0, 뒤로 갈수록 +).

짜임 (두 안 같음): 바닥판과 윗판 사이에 옆판 2장을 세우고, 그 앞을 모서리가 둥근 앞판 한 장으로 덮는다.
본드 + 안쪽에서 비스듬히 박는 나사(포켓홀)라 겉에는 나사 자국 없이 합판 단면 줄무늬만 보인다.
CNC는 앞판(화면 창, 용지 구멍, 뒷면 아이패드 포켓, 목심 구멍)과 회전 고정쇠 4개뿐이고,
나머지는 직사각형이라 목재소에서 직선으로 자른다. 뒷판은 옆벽 안쪽 받침 막대에 자석 캐치로 붙고,
위 10mm 틈에 손가락을 넣어 당겨 연다.
  tall/  3안: 아이패드 위, 프린터 아래 (용지는 화면 아래 가운데). 높고 좁음.
  wide/  4안: 아이패드 왼쪽, 프린터 오른쪽 (용지는 화면 오른쪽). 낮고 넓음.
"""
import csv
import math
import os

# ------------------------------------------------------------------ 재료·가공
TB = 15.0          # 합판 두께 (모든 부품)
ROUTER_BIT = 6.0   # CNC 날 지름. 각진 안쪽 모서리에 이 지름의 도그본을 넣음

# ------------------------------------------------------------------ 아이패드 프로 9.7 (실측 확인 필요)
IPAD_W, IPAD_H, IPAD_T = 169.5, 240.0, 6.1
IPAD_R = 13.0                       # 아이패드 모서리 둥글기
IPAD_SCREEN = (147.8, 197.1)        # 화면 크기 (미리보기용)
CAM_FROM_EDGE = 10.7                # 위쪽 끝 ~ 앞 카메라 중심
HOME_FROM_EDGE = 10.7               # 아래쪽 끝 ~ 홈 버튼 중심
POCKET_CLEAR = 0.3                  # 앞판 뒷면 포켓이 아이패드보다 큰 정도 (한쪽)
POCKET_DEPTH = IPAD_T + 0.1         # 포켓 깊이 = 아이패드 두께 (아이패드 뒷면이 앞판 뒷면과 같은 높이)
LIP = 3.0                           # 앞쪽 창이 아이패드 가장자리를 덮는 폭
WINDOW_R = 10.0                     # 앞쪽 창 둥근 모서리
CABLE_POCKET = (22.0, 30.0)         # 아이패드 아래 라이트닝 플러그 자리 (폭, 길이)
IPAD_Z = TB - POCKET_DEPTH          # 아이패드 앞면 (포켓 바닥)
WIN_W, WIN_H = IPAD_W - 2 * LIP, IPAD_H - 2 * LIP

# ------------------------------------------------------------------ 프린터 (빅솔론 80mm 가정, 모델 정해지면 수정)
PRINTER_W, PRINTER_D, PRINTER_H = 145.0, 195.0, 145.0
PRINTER_FRONT_GAP = 5.0             # 앞판과 프린터 사이
CABLE_GAP = 45.0                    # 프린터 뒤 케이블 자리
EXIT_CY = 125.0                     # 용지 출구 중심 높이 (프린터 출구 높이에 맞춤)
EXIT_SLOT_W, EXIT_SLOT_H = 90.0, 12.0   # 앞판의 둥근 용지 구멍
PRN_Z0 = TB + PRINTER_FRONT_GAP

# ------------------------------------------------------------------ 몸통 (두 안 같음)
D = TB + PRINTER_FRONT_GAP + PRINTER_D + CABLE_GAP + TB   # 깊이 (앞판 앞면 ~ 뒷판 뒷면)
FRONT_R = 15.0                      # 앞판 네 모서리 둥글기
BACK_GAP = 10.0                     # 뒷판 위 틈: 손가락 넣어 당기기, 전원선, 환기
BACK_CLEAR = 0.5                    # 뒷판 양옆 틈
STOP = 15.0                         # 뒷판 받침 막대 단면 (15T를 15mm 폭으로 자름)

# ------------------------------------------------------------------ 회전 고정쇠 (15T) + 목심 축
DOWEL_D = 8.0                       # 목심 지름 (시중 8mm 나무못)
DOWEL_HOLE_DEPTH = 8.0              # 앞판 뒷면 목심 구멍 깊이 (관통 아님)
DOWEL_LEN = DOWEL_HOLE_DEPTH + TB + 2.0         # 목심 길이 (자르거나 25mm짜리 사용)
BUTTON_HOLE = DOWEL_D + 0.3         # 고정쇠가 목심에 끼워져 도는 구멍 (빡빡하게)
BUTTON_L, BUTTON_W, BUTTON_PIVOT = 36.0, 18.0, 9.0   # 날개 길이·폭, 끝 ~ 축 중심
BUTTON_FROM_EDGE = 11.0             # 아이패드 위·아래 끝 ~ 목심 중심
BUTTON_DX = 50.0                    # 아이패드 가운데 ~ 고정쇠 가로 거리

# ------------------------------------------------------------------ 안에 넣는 기기 (자리 잡기용)
C4 = (85.0, 56.0, 25.0)             # 오드로이드 C4 (길이, 폭, 높이, 방열판 포함). 와이파이는 USB 동글
POWER_STRIP = (220.0, 45.0, 40.0)   # 3구 멀티탭 (길이, 폭, 높이). 길이 220 이하

SHEET_W = 900.0                     # CNC 도면 배치 폭


# ================================================================== 안 (3안 tall, 4안 wide)
class Box:
    """기기 자리. (x0, y0, z0)에서 (dx, dy, dz)."""
    def __init__(self, name, label, x0, y0, z0, dx, dy, dz, color):
        self.name, self.label, self.color = name, label, color
        self.x0, self.y0, self.z0, self.dx, self.dy, self.dz = x0, y0, z0, dx, dy, dz


class Stop:
    """뒷판 받침 막대 (옆벽 안쪽, 뒷판 바로 앞). x0 = 왼쪽 면, y0 = 아래 끝."""
    def __init__(self, x0, y0):
        self.x0, self.y0 = x0, y0


class Variant:
    def __init__(self, key, title, shape, W, ipad_cx, ipad_bottom, top_gap, prn_x0, stops, devices,
                 sections, cam_text, notes):
        self.key, self.title, self.shape, self.W = key, title, shape, W
        self.HC = ipad_bottom + IPAD_H + top_gap          # 바닥판 윗면 ~ 윗판 아랫면
        self.Y0, self.Y1 = -TB, self.HC + TB              # 탁자 ~ 윗판 윗면
        self.H = self.Y1 - self.Y0
        self.IPAD_CX, self.IPAD_BOTTOM = ipad_cx, ipad_bottom
        self.IPAD_TOP = ipad_bottom + IPAD_H
        self.IPAD_CY = ipad_bottom + IPAD_H / 2
        self.CAM_Y = self.IPAD_TOP - CAM_FROM_EDGE
        self.PRN_X0 = prn_x0
        self.EXIT_CX, self.EXIT_CY = prn_x0 + PRINTER_W / 2, EXIT_CY
        self.BACK_W = W - 2 * TB - 2 * BACK_CLEAR
        self.BACK_H = self.HC - BACK_GAP
        self.stops, self.devices, self.sections = stops, devices, sections
        self.cam_text, self.notes = cam_text, notes

    def buttons(self):
        """회전 고정쇠 목심 (x, y, 닫혔을 때 날개 방향). 위 2개는 아래로, 아래 2개는 위로."""
        top = self.IPAD_TOP + BUTTON_FROM_EDGE
        bottom = self.IPAD_BOTTOM - BUTTON_FROM_EDGE
        return [(self.IPAD_CX + sx * BUTTON_DX, y, d) for y, d in ((top, -1), (bottom, 1)) for sx in (-1, 1)]


def tall():
    W = 260.0                                         # 프린터(145) 양옆에 멀티탭·C4 자리
    devices = [
        Box("strip", "멀티탭\n(눕혀서)", TB + 1, 0, PRN_Z0 + 5, POWER_STRIP[2], POWER_STRIP[1], POWER_STRIP[0],
            "#7d3c98"),
        Box("c4", "C4\n(세워서)", W - TB - 1 - C4[2], 0, PRN_Z0 + 60, C4[2], C4[1], C4[0], "#1e8449"),
    ]
    return Variant(
        "tall", "3안 (tall)", "아이패드 위, 프린터 아래. 용지는 화면 아래 가운데", W,
        ipad_cx=W / 2,
        ipad_bottom=PRINTER_H + CABLE_POCKET[1] + 10.0,   # 프린터 위 + 아이패드 케이블 자리
        top_gap=25.0,
        prn_x0=(W - PRINTER_W) / 2,
        stops=[Stop(TB, 0.0), Stop(W - TB - STOP, 0.0)],
        devices=devices,
        sections=[(W / 2, "옆에서 자른 모습 (가운데, 앞 = 왼쪽)", [])],
        cam_text=(W + 6, 25.0),
        notes=["프린터: 바닥 가운데",
               "멀티탭(눕혀서)·C4(세워서): 프린터 양옆 바닥",
               "   (아이패드보다 낮아서 아이패드를 뒤로 뺄 때 안 걸림)",
               "아이패드 케이블은 프린터 위로"])


def wide():
    ipad_sec = IPAD_W + 35.5                          # 아이패드 칸 205: 아이패드가 왼쪽 받침 막대를 비껴 빠짐
    prn_sec = PRINTER_W + 15.0                        # 프린터 칸 160 (칸막이 없음)
    W = TB + ipad_sec + prn_sec + TB
    devices = [
        Box("strip", "멀티탭", TB + 25, 0, 35.0, POWER_STRIP[1], POWER_STRIP[2], POWER_STRIP[0], "#7d3c98"),
        Box("c4", "C4", TB + 95, 0, 140.0, C4[0], C4[2], C4[1], "#1e8449"),
    ]
    ipad_cx = TB + ipad_sec / 2
    prn_x0 = TB + ipad_sec + (prn_sec - PRINTER_W) / 2
    return Variant(
        "wide", "4안 (wide)", "아이패드 왼쪽, 프린터 오른쪽. 용지는 화면 오른쪽", W,
        ipad_cx=ipad_cx,
        ipad_bottom=POWER_STRIP[2] + 8.0,             # 아이패드 밑 바닥에 멀티탭(높이 40)·C4
        top_gap=22.0,
        prn_x0=prn_x0,
        stops=[Stop(TB, 0.0), Stop(W - TB - STOP, PRINTER_H + 15.0)],   # 오른쪽은 프린터 위부터
        devices=devices,
        sections=[(ipad_cx, "옆에서 자른 모습 A: 아이패드 쪽 (앞 = 왼쪽)", ["strip", "c4"]),
                  (prn_x0 + PRINTER_W / 2, "옆에서 자른 모습 B: 프린터 쪽", [])],
        cam_text=(ipad_cx + 110, -6.0),
        notes=["프린터: 오른쪽 칸 바닥 (칸막이 없음)",
               "멀티탭·C4: 아이패드 밑 바닥에 눕혀서",
               "   (아이패드보다 낮아서 아이패드를 뒤로 뺄 때 안 걸림)",
               "오른쪽 받침 막대는 프린터 위부터",
               "   (프린터가 막대 밑으로 빠짐)"])


VARIANTS = [tall(), wide()]


# ================================================================== 도형
class Poly:
    """닫힌 폴리라인. pts = [(x, y, bulge)], bulge는 다음 점까지 호."""
    def __init__(self, pts):
        self.pts = [(p[0], p[1], p[2] if len(p) > 2 else 0.0) for p in pts]

    def moved(self, dx, dy):
        return Poly([(x + dx, y + dy, b) for x, y, b in self.pts])

    def mirrored(self):
        """x 좌우 반전 (호 방향도 반대)."""
        return Poly([(-x, y, -b) for x, y, b in self.pts])

    def bbox(self):
        xs = [p[0] for p in self.pts]
        ys = [p[1] for p in self.pts]
        return min(xs), min(ys), max(xs), max(ys)


class Circle:
    def __init__(self, cx, cy, d):
        self.cx, self.cy, self.r = cx, cy, d / 2

    def moved(self, dx, dy):
        return Circle(self.cx + dx, self.cy + dy, self.r * 2)

    def mirrored(self):
        return Circle(-self.cx, self.cy, self.r * 2)

    def bbox(self):
        return self.cx - self.r, self.cy - self.r, self.cx + self.r, self.cy + self.r


def rect(cx, cy, w, h):
    return Poly([(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
                 (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)])


def rrect(cx, cy, w, h, r, bottom_notch=None):
    """둥근 사각형. bottom_notch=(폭, 깊이)면 아래 가운데에 홈을 붙임 (포켓용)."""
    if r <= 0:
        return rect(cx, cy, w, h)
    b = math.tan(math.pi / 8)
    x0, y0, x1, y1 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
    pts = [(x0 + r, y0, 0)]
    if bottom_notch:
        nw, nd = bottom_notch
        pts += [(cx - nw / 2, y0, 0), (cx - nw / 2, y0 - nd, 0), (cx + nw / 2, y0 - nd, 0), (cx + nw / 2, y0, 0)]
    pts += [(x1 - r, y0, b), (x1, y0 + r, 0), (x1, y1 - r, b),
            (x1 - r, y1, 0), (x0 + r, y1, b), (x0, y1 - r, 0), (x0, y0 + r, b)]
    return Poly(pts)


def dogbone(poly, hole, r=ROUTER_BIT / 2):
    """라우터 날이 못 깎는 안쪽 모서리에 둥근 여유를 낸다.

    재료 쪽에서 봐서 안으로 꺾인 모서리(외곽선의 오목한 모서리, 구멍의 모든 각진 모서리)를
    날 반지름 r의 원이 모서리 점을 지나가도록 파 준다. 호가 붙은 모서리는 그대로 둔다.
    """
    pts = poly.pts
    n = len(pts)
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    sign = 1 if area > 0 else -1
    out = []
    for i, (x, y, b) in enumerate(pts):
        px, py, pb = pts[i - 1]
        nx, ny, _ = pts[(i + 1) % n]
        if pb or b:
            out.append((x, y, b))
            continue
        l1, l2 = math.hypot(x - px, y - py), math.hypot(nx - x, ny - y)
        if l1 < 1e-9 or l2 < 1e-9:
            out.append((x, y, b))
            continue
        d1 = ((x - px) / l1, (y - py) / l1)
        d2 = ((nx - x) / l2, (ny - y) / l2)
        cross = d1[0] * d2[1] - d1[1] * d2[0]
        inner = cross * sign > 0 if hole else cross * sign < 0
        if abs(cross) < 1e-9 or not inner:
            out.append((x, y, b))
            continue
        ux, uy = d2[0] - d1[0], d2[1] - d1[1]
        ul = math.hypot(ux, uy)
        cx, cy = x + r * ux / ul, y + r * uy / ul           # 날 중심 (빈 쪽으로 r)
        ta = 2 * (d1[0] * (cx - x) + d1[1] * (cy - y))       # 들어오는 변과 원의 다른 교점
        tb = 2 * (d2[0] * (cx - x) + d2[1] * (cy - y))       # 나가는 변과 원의 다른 교점
        if -ta >= l1 / 2 or tb >= l2 / 2:                    # 변이 너무 짧으면 그대로
            out.append((x, y, b))
            continue
        ax, ay = x + ta * d1[0], y + ta * d1[1]
        bx, by = x + tb * d2[0], y + tb * d2[1]
        ang = lambda qx, qy: math.atan2(qy - cy, qx - cx)
        a_a, a_p, a_b = ang(ax, ay), ang(x, y), ang(bx, by)
        sweep = (a_b - a_a) % (2 * math.pi)
        through_p = (a_p - a_a) % (2 * math.pi) < sweep
        theta = sweep if through_p else -(2 * math.pi - sweep)
        out.append((ax, ay, math.tan(theta / 4)))
        out.append((bx, by, 0.0))
    return Poly(out)


class Part:
    """CNC 부품 하나. pockets = [(도형, 레이어)]: 관통이 아닌 깊이 가공 (뒷면)."""
    def __init__(self, name, outline, holes=(), pockets=(), qty=1, note="", back_view=False):
        self.name, self.qty, self.note, self.back_view = name, qty, note, back_view
        self.outline = dogbone(outline, hole=False)
        self.holes = [dogbone(h, hole=True) if isinstance(h, Poly) else h for h in holes]
        self.pockets = list(pockets)

    def bbox(self):
        return self.outline.bbox()

    def shop(self):
        """업체에 보내는 모양 (뒤에서 보는 부품은 좌우 반전)."""
        if not self.back_view:
            return self.outline, self.holes, self.pockets
        return (self.outline.mirrored(), [h.mirrored() for h in self.holes],
                [(s.mirrored(), l) for s, l in self.pockets])


# ================================================================== 부품
LAYER_POCKET = "POCKET_6_2MM_BACK"      # 아이패드 자리 (뒷면에서 6.2mm)
LAYER_DOWEL = "HOLE_D8_DEPTH8_BACK"     # 목심 구멍 (뒷면에서 지름 8, 깊이 8)


def front_outline(v):
    return rrect(v.W / 2, (v.Y0 + v.Y1) / 2, v.W, v.H, FRONT_R)


def window(v):
    return rrect(v.IPAD_CX, v.IPAD_CY, WIN_W, WIN_H, WINDOW_R)


def exit_slot(v):
    return rrect(v.EXIT_CX, v.EXIT_CY, EXIT_SLOT_W, EXIT_SLOT_H, EXIT_SLOT_H / 2)


def front_panel(v):
    pockets = [(rrect(v.IPAD_CX, v.IPAD_CY, IPAD_W + 2 * POCKET_CLEAR, IPAD_H + 2 * POCKET_CLEAR, IPAD_R,
                      bottom_notch=CABLE_POCKET), LAYER_POCKET)]
    pockets += [(Circle(x, y, DOWEL_D), LAYER_DOWEL) for x, y, _ in v.buttons()]
    return Part("FRONT_back_view", front_outline(v), [window(v), exit_slot(v)], pockets, back_view=True,
                note="앞판. 뒤에서 본 모습(좌우 반전). 아이패드 포켓·목심 구멍은 뒷면 가공.")


def button():
    """회전 고정쇠 (목심 중심이 원점, +x 쪽으로 뻗음)."""
    body = rrect(-BUTTON_PIVOT + BUTTON_L / 2, 0, BUTTON_L, BUTTON_W, BUTTON_W / 2)
    return Part("BUTTON", body, [Circle(0, 0, BUTTON_HOLE)], qty=4,
                note="아이패드 회전 고정쇠. 앞판 뒷면 목심에 끼워 돌림.")


def cnc_parts(v):
    return [front_panel(v), button()]


def cut_list(v):
    """목재소 직선 재단 (부품, 수량, 가로, 세로, 메모)."""
    rows = [("옆판", 2, D - TB, v.HC, "깊이 × 높이. 바닥판과 윗판 사이에 세움"),
            ("윗판·바닥판", 2, v.W, D - TB, "가로 × 깊이. 옆판 위아래를 덮음"),
            ("뒷판", 1, v.BACK_W, v.BACK_H, f"가로 × 높이. 위에 {BACK_GAP:g}mm 틈")]
    lengths = {}
    for s in v.stops:
        lengths[v.BACK_H - s.y0] = lengths.get(v.BACK_H - s.y0, 0) + 1
    for length, n in sorted(lengths.items(), reverse=True):
        rows.append(("받침 막대", n, STOP, length, "15T를 15mm 폭으로. 옆벽 안쪽 뒤끝 (뒷판이 닿는 곳)"))
    return rows


def cut_length(parts):
    """관통 가공 길이 합 (m). 견적 비교용."""
    total = 0.0
    for p in parts:
        for s in [p.outline] + p.holes:
            xs, ys = xy(s)
            total += p.qty * sum(math.hypot(xs[i + 1] - xs[i], ys[i + 1] - ys[i]) for i in range(len(xs) - 1))
    return total / 1000


# ================================================================== 배치·DXF
def layout(parts, gap=15.0, label_h=8.0):
    """선반 쌓기 방식으로 부품을 판 위에 늘어놓는다. [(part, dx, dy)]"""
    items = []
    for p in parts:
        items += [p] * p.qty
    items.sort(key=lambda p: -(p.bbox()[3] - p.bbox()[1]))
    placed, x, y, row_h = [], 0.0, 0.0, 0.0
    for p in items:
        x0, y0, x1, y1 = p.shop()[0].bbox()
        w, h = max(x1 - x0, len(p.name) * 4.6), y1 - y0 + label_h   # 이름표가 겹치지 않게
        if x > 0 and x + w > SHEET_W:
            x, y, row_h = 0.0, y - row_h - gap, 0.0
        placed.append((p, x - x0, y - h - y0))
        x += w + gap
        row_h = max(row_h, h)
    return placed


LAYERS = {"CUT": 1, LAYER_POCKET: 4, LAYER_DOWEL: 6, "LABEL": 3}


def write_dxf(path, placed):
    """DXF R12 (어떤 CAD에서도 열리게)."""
    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "0", "ENDSEC",
           "0", "SECTION", "2", "TABLES",
           "0", "TABLE", "2", "LTYPE", "70", "1",
           "0", "LTYPE", "2", "CONTINUOUS", "70", "0", "3", "Solid line", "72", "65", "73", "0", "40", "0.0",
           "0", "ENDTAB",
           "0", "TABLE", "2", "LAYER", "70", str(len(LAYERS))]
    for name, color in LAYERS.items():
        out += ["0", "LAYER", "2", name, "70", "0", "62", str(color), "6", "CONTINUOUS"]
    out += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]

    def f(v):
        return f"{v:.4f}"

    def shape(s, layer):
        if isinstance(s, Circle):
            out.extend(["0", "CIRCLE", "8", layer, "10", f(s.cx), "20", f(s.cy), "30", "0", "40", f(s.r)])
            return
        out.extend(["0", "POLYLINE", "8", layer, "66", "1", "70", "1", "10", "0", "20", "0", "30", "0"])
        for x, y, b in s.pts:
            out.extend(["0", "VERTEX", "8", layer, "10", f(x), "20", f(y), "30", "0"])
            if b:
                out.extend(["42", f"{b:.8f}"])
        out.extend(["0", "SEQEND", "8", layer])

    for p, dx, dy in placed:
        o, holes, pockets = p.shop()
        shape(o.moved(dx, dy), "CUT")
        for h in holes:
            shape(h.moved(dx, dy), "CUT")
        for s, layer in pockets:
            shape(s.moved(dx, dy), layer)
        x0, _, _, y1 = o.bbox()
        out.extend(["0", "TEXT", "8", "LABEL", "10", f(x0 + dx), "20", f(y1 + dy + 2), "30", "0",
                    "40", "5", "1", p.name])
    out += ["0", "ENDSEC", "0", "EOF"]
    with open(path, "w", encoding="ascii") as fh:
        fh.write("\n".join(out) + "\n")


def write_cut_list(path, v):
    """엑셀에서 바로 열리게 UTF-8 BOM으로 쓴다."""
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["부품", "수량", "가로(mm)", "세로(mm)", "두께(mm)", "메모"])
        for name, qty, a, b, note in cut_list(v):
            w.writerow([name, qty, f"{a:g}", f"{b:g}", f"{TB:g}", note])


# ================================================================== 미리보기 공통
WOOD_FACE, WOOD_SIDE, WOOD_TOP = "#ecdcbd", "#d8c19a", "#e9d8b6"
EDGE, STRIPE, LINE = "#dcc394", "#b8975f", "#a0825a"
WOOD = dict(fc="#e2cfa8", ec="#8d6e4a", lw=0.8)
IPAD_FACE, SCREEN, SLOT_DARK = "#f7f5f2", "#4d6577", "#3b3d40"


def arc_points(p, q, b, n=12):
    if not b:
        return [p]
    (x0, y0), (x1, y1) = p, q
    theta = 4 * math.atan(b)
    c = math.hypot(x1 - x0, y1 - y0)
    if c < 1e-9:
        return [p]
    r = c / (2 * math.sin(theta / 2))
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    d = r * math.cos(theta / 2)
    ux, uy = (x1 - x0) / c, (y1 - y0) / c
    cx, cy = mx - uy * d, my + ux * d
    a0 = math.atan2(y0 - cy, x0 - cx)
    return [(cx + abs(r) * math.cos(a0 + theta * i / n), cy + abs(r) * math.sin(a0 + theta * i / n))
            for i in range(n)]


def xy(s):
    if isinstance(s, Circle):
        t = [2 * math.pi * i / 48 for i in range(49)]
        return [s.cx + s.r * math.cos(a) for a in t], [s.cy + s.r * math.sin(a) for a in t]
    pts = []
    for i, (x, y, b) in enumerate(s.pts):
        nx, ny, _ = s.pts[(i + 1) % len(s.pts)]
        pts += arc_points((x, y), (nx, ny), b)
    pts.append(pts[0])
    return [p[0] for p in pts], [p[1] for p in pts]


def pts2(s):
    xs, ys = xy(s)
    return list(zip(xs, ys))[:-1]


def draw(ax, s, **kw):
    ax.plot(*xy(s), **kw)


def fill(ax, s, **kw):
    ax.fill(*xy(s), **kw)


def korean_font(plt):
    from matplotlib import font_manager
    names = sorted({f.name for f in font_manager.fontManager.ttflist})
    for key in ("Malgun", "Apple SD Gothic", "Nanum", "CJK KR", "CJK"):
        hit = [n for n in names if key in n and "Serif" not in n]
        if hit:
            plt.rcParams["font.family"] = hit[0]
            return


def pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    korean_font(plt)
    return plt


def write_sheet_png(path, placed, title):
    plt = pyplot()
    fig, ax = plt.subplots(figsize=(10, 9))
    for p, dx, dy in placed:
        o, holes, pockets = p.shop()
        draw(ax, o.moved(dx, dy), color="#c0392b", lw=0.8)
        for h in holes:
            draw(ax, h.moved(dx, dy), color="#c0392b", lw=0.6)
        for s, layer in pockets:
            draw(ax, s.moved(dx, dy), color="#0aa5a5" if layer == LAYER_POCKET else "#b03ab0", lw=0.8, ls="--")
        x0, _, _, y1 = o.bbox()
        ax.text(x0 + dx, y1 + dy + 2, p.name, fontsize=6, color="#1e8449")
    ax.set_aspect("equal")
    ax.set_title(title + "\n빨강 = 관통, 청록 점선 = 뒷면 포켓 6.2mm, 보라 점선 = 뒷면 목심 구멍(지름 8, 깊이 8)",
                 fontsize=9)
    ax.grid(True, lw=0.2)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


# ================================================================== 겉모습 (3D) + 앞모습 비교
class Scene:
    """그리는 순서대로 앞에 오게 함 (뒤 → 앞). 점은 (x 가로, y 높이, z 깊이)."""

    def __init__(self, ax):
        self.ax, self.k = ax, 0

    def _p(self, pts):
        return [(x, z, y) for x, y, z in pts]

    def poly(self, pts, fc, ec="none", lw=0.0):
        from mpl_toolkits.mplot3d.art3d import Poly3DCollection
        c = Poly3DCollection([self._p(pts)], facecolor=fc, edgecolor=ec, linewidths=lw)
        self.k += 1
        c.set_zorder(self.k)
        self.ax.add_collection3d(c)

    def line(self, pts, color, lw=0.6):
        xs, ys, zs = zip(*self._p(pts))
        self.k += 1
        self.ax.plot(xs, ys, zs, color=color, lw=lw, zorder=self.k)


def face_with_holes(outer, holes):
    """아래 변에서 각 구멍 아래 가운데까지 세로선으로 이어, 구멍 뚫린 면을 다각형 하나로 만든다."""
    y0 = outer[0][1]
    path = [outer[0]]
    for h in sorted(holes, key=lambda h: (min(p[0] for p in h) + max(p[0] for p in h)) / 2):
        xs = [p[0] for p in h]
        hx, hy = (min(xs) + max(xs)) / 2, h[0][1]
        path += [(hx, y0), (hx, hy), h[0]] + h[:0:-1] + [(hx, hy), (hx, y0)]
    return path + outer[1:] + [outer[0]]


def render3d(ax, v):
    """앞 오른쪽 위에서 본 모습. 앞판은 몸통을 덮고, 윗판·바닥판 단면 줄무늬가 옆에 보인다."""
    ax.computed_zorder = False
    s = Scene(ax)
    W, Y0, Y1, HC = v.W, v.Y0, v.Y1, v.HC
    s.poly([(-90, Y0, -110), (W + 90, Y0, -110), (W + 90, Y0, D + 60), (-90, Y0, D + 60)], "#f3f1ed")
    s.poly([(-4, Y0, 2), (W + 14, Y0, 2), (W + 14, Y0, D + 16), (-4, Y0, D + 16)], "#e2ddd4")
    s.poly([(0, Y1, TB), (W, Y1, TB), (W, Y1, D), (0, Y1, D)], WOOD_TOP)
    s.poly([(W, Y0, TB), (W, Y0, D), (W, Y1, D), (W, Y1, TB)], WOOD_SIDE)
    for y0 in (Y0, HC):
        s.poly([(W, y0, TB), (W, y0, D), (W, y0 + TB, D), (W, y0 + TB, TB)], EDGE)
        for k in range(1, 7):
            s.line([(W, y0 + TB * k / 7, TB), (W, y0 + TB * k / 7, D)], STRIPE, 0.35)
    s.line([(W, Y0, D), (W, Y1, D), (0, Y1, D)], LINE, 0.6)
    s.line([(W, Y1, TB), (W, Y1, D)], LINE, 0.5)
    s.poly([(0, Y0, TB), (W, Y0, TB), (W, Y1, TB), (0, Y1, TB)], EDGE)   # 둥근 모서리 뒤로 보이는 몸통 앞끝

    outer = pts2(front_outline(v))
    for i in range(len(outer)):
        (x0, y0), (x1, y1) = outer[i], outer[(i + 1) % len(outer)]
        s.poly([(x0, y0, 0), (x1, y1, 0), (x1, y1, TB), (x0, y0, TB)], EDGE)
    for k in range(1, 7):
        s.line([(x, y, TB * k / 7) for x, y in outer + outer[:1]], STRIPE, 0.35)

    # 용지 구멍 뒤 프린터, 포켓 속 아이패드
    ey = v.EXIT_CY
    s.poly([(v.PRN_X0, ey - 25, PRN_Z0), (v.PRN_X0 + PRINTER_W, ey - 25, PRN_Z0),
            (v.PRN_X0 + PRINTER_W, ey + 25, PRN_Z0), (v.PRN_X0, ey + 25, PRN_Z0)], SLOT_DARK)
    s.poly([(x, y, IPAD_Z) for x, y in pts2(rrect(v.IPAD_CX, v.IPAD_CY, IPAD_W, IPAD_H, IPAD_R))], IPAD_FACE)
    sw, sh = IPAD_SCREEN
    cx, cy, z = v.IPAD_CX, v.IPAD_CY, IPAD_Z - 0.01
    s.poly([(cx - sw / 2, cy - sh / 2, z), (cx + sw / 2, cy - sh / 2, z), (cx + sw / 2, cy + sh / 2, z),
            (cx - sw / 2, cy + sh / 2, z)], SCREEN)
    t = [2 * math.pi * i / 40 for i in range(41)]
    s.poly([(cx + 2 * math.cos(a), v.CAM_Y + 2 * math.sin(a), z - 0.01) for a in t], "#2a2a2a")
    s.line([(cx + 5.5 * math.cos(a), v.IPAD_BOTTOM + HOME_FROM_EDGE + 5.5 * math.sin(a), z - 0.01) for a in t],
           "#b9b4ad", 0.6)

    win, sl = pts2(window(v)), pts2(exit_slot(v))
    for hole, depth in ((win, IPAD_Z), (sl, TB)):
        for i in range(len(hole)):
            (x0, y0), (x1, y1) = hole[i], hole[(i + 1) % len(hole)]
            s.poly([(x0, y0, 0), (x1, y1, 0), (x1, y1, depth), (x0, y0, depth)], "#cfb183")
    s.poly([(x, y, 0) for x, y in face_with_holes(outer, [sl, win])], WOOD_FACE)
    for shape in (outer, win, sl):
        s.line([(x, y, 0) for x, y in shape + shape[:1]], LINE, 0.6)
    ex = v.EXIT_CX
    s.poly([(ex - 40, ey - 1, 1), (ex + 40, ey - 1, 1), (ex + 40, ey - 9, -38), (ex - 40, ey - 9, -38)],
           "#fdfdfb", "#c9c6bf", 0.4)

    lo, hi = (-90, -110, Y0), (W + 90, D + 60, Y1 + 20)
    ax.set_xlim(lo[0], hi[0])
    ax.set_ylim(lo[1], hi[1])
    ax.set_zlim(lo[2], hi[2])
    ax.set_box_aspect([h - l for l, h in zip(lo, hi)])
    ax.view_init(elev=14, azim=-58)
    ax.set_proj_type("persp")
    ax.set_axis_off()


def front_2d(ax, v, ox, bold):
    from matplotlib.patches import Rectangle
    fill(ax, front_outline(v).moved(ox, 0), fc=WOOD_FACE, ec=LINE, lw=0.8)
    fill(ax, window(v).moved(ox, 0), fc=IPAD_FACE, ec=LINE, lw=0.8)
    sw, sh = IPAD_SCREEN
    ax.add_patch(Rectangle((ox + v.IPAD_CX - sw / 2, v.IPAD_CY - sh / 2), sw, sh, fc=SCREEN, ec="none"))
    fill(ax, exit_slot(v).moved(ox, 0), fc=SLOT_DARK, ec=LINE, lw=0.8)
    ax.plot([ox - 10, ox + v.W + 10], [v.CAM_Y, v.CAM_Y], color="#c0392b", lw=0.8, ls="--")
    ax.text(ox + v.W / 2, v.CAM_Y + 8, f"카메라 {(v.CAM_Y + TB) / 10:.0f}cm", ha="center", color="#c0392b",
            fontsize=10)
    ax.text(ox + v.W / 2, v.Y0 - 30, f"{v.title}\n{v.W:g} × {v.H:g}, 깊이 {D:g}", ha="center", va="top",
            fontsize=12, fontweight="bold" if bold else "normal", color="#000" if bold else "#666")


def write_look(path, v):
    plt = pyplot()
    fig = plt.figure(figsize=(18, 10))
    ax = fig.add_axes([0.0, 0.02, 0.55, 0.88], projection="3d")
    render3d(ax, v)
    fig.text(0.03, 0.95, f"{v.title}: {v.shape}", fontsize=19, fontweight="bold")
    fig.text(0.03, 0.915, f"가로 {v.W:g} × 깊이 {D:g} × 높이 {v.H:g} mm,  카메라 탁자에서 {(v.CAM_Y + TB) / 10:.0f}cm,"
             f"  15T 합판 (앞판만 CNC)", fontsize=12)
    a2 = fig.add_axes([0.57, 0.1, 0.41, 0.75])
    ox, top = 0.0, 0.0
    for other in VARIANTS:
        front_2d(a2, other, ox, other.key == v.key)
        ox += other.W + 80
        top = max(top, other.Y1)
    a2.axhline(-TB, color="#999", lw=0.8)
    a2.set_aspect("equal")
    a2.set_xlim(-30, ox - 50)
    a2.set_ylim(-TB - 90, top + 30)
    a2.axis("off")
    a2.set_title("앞모습 비교 (같은 비율)", fontsize=13)
    fig.savefig(path, dpi=110)
    plt.close(fig)


# ================================================================== 도면 (앞, 옆 단면, 바닥 배치, 부품표)
def write_plan(path, v):
    plt = pyplot()
    from matplotlib.patches import Rectangle
    two = len(v.sections) > 1
    fig = plt.figure(figsize=(21, 13))
    gs = fig.add_gridspec(2, 3, width_ratios=[v.W + 130, D + 190, 430], height_ratios=[v.H + 110, D + 90],
                          left=0.02, right=0.99, top=0.91, bottom=0.02, wspace=0.08, hspace=0.12)
    a_front = fig.add_subplot(gs[0, 0])
    a_secs = [fig.add_subplot(gs[0, 1])] + ([fig.add_subplot(gs[1, 1])] if two else [])
    a_floor = fig.add_subplot(gs[1, 0] if two else gs[1, :2])
    a_txt = fig.add_subplot(gs[:, 2])
    F = front_panel(v)
    W, HC, Y0, Y1 = v.W, v.HC, v.Y0, v.Y1

    # 앞 (안쪽은 점선)
    a = a_front
    fill(a, F.outline, fc=WOOD_FACE, ec=LINE, lw=1)
    fill(a, rrect(v.IPAD_CX, v.IPAD_CY, IPAD_W, IPAD_H, IPAD_R), fc=IPAD_FACE, ec="none")
    sw, sh = IPAD_SCREEN
    a.add_patch(Rectangle((v.IPAD_CX - sw / 2, v.IPAD_CY - sh / 2), sw, sh, fc=SCREEN, ec="none"))
    draw(a, F.pockets[0][0], color="#0aa5a5", lw=0.7, ls="--")
    for shp, _ in F.pockets[1:]:
        draw(a, shp, color="#b03ab0", lw=0.7, ls="--")
    draw(a, F.holes[0], color=LINE, lw=1.4)
    fill(a, F.holes[1], fc=SLOT_DARK, ec=LINE, lw=1.2)
    a.add_patch(Rectangle((v.PRN_X0, 0), PRINTER_W, PRINTER_H, fill=False, ec="#c0392b", ls=":"))
    a.text(v.EXIT_CX, 40, "프린터 (안쪽)", ha="center", fontsize=9, color="#c0392b")
    for b in v.devices:
        a.add_patch(Rectangle((b.x0, b.y0), b.dx, b.dy, fill=False, ec=b.color, ls=":"))
    a.annotate("", (0, Y1 + 14), (W, Y1 + 14), arrowprops=dict(arrowstyle="<->", lw=0.7))
    a.text(W / 2, Y1 + 18, f"{W:g}", ha="center", fontsize=10)
    a.annotate("", (-14, Y0), (-14, Y1), arrowprops=dict(arrowstyle="<->", lw=0.7))
    a.text(-20, (Y0 + Y1) / 2, f"{v.H:g}", rotation=90, ha="right", va="center", fontsize=10)
    tx, tdy = v.cam_text
    a.annotate(f"카메라 (탁자에서 {(v.CAM_Y + TB) / 10:.0f}cm)", (v.IPAD_CX, v.CAM_Y), (tx, v.CAM_Y + tdy),
               arrowprops=dict(arrowstyle="->"), fontsize=9)
    a.annotate("용지", (v.EXIT_CX + EXIT_SLOT_W / 2 - 10, v.EXIT_CY), (W + 8, v.EXIT_CY + 30),
               arrowprops=dict(arrowstyle="->"), fontsize=9)
    a.text(W / 2, Y0 - 14, "점선: 안쪽 바닥의 프린터(빨강)·멀티탭(보라)·C4(초록)", ha="center", fontsize=8, color="#555")
    a.set_title("앞  (청록 점선 = 뒷면 아이패드 포켓, 보라 = 목심 구멍)", fontsize=11)
    a.set_aspect("equal")
    a.set_xlim(-50, W + 60)
    a.set_ylim(Y0 - 30, Y1 + 35)
    a.axis("off")

    # 옆에서 자른 모습
    def box(ax, z0, y0, dz, dy, label="", fs=8, **kw):
        kw.setdefault("fill", "fc" in kw)
        ax.add_patch(Rectangle((z0, y0), dz, dy, **kw))
        if label:
            ax.text(z0 + dz / 2, y0 + dy / 2, label, ha="center", va="center", fontsize=fs)

    for a, (x, title, show) in zip(a_secs, v.sections):
        box(a, TB, Y0, D - TB, TB, **WOOD)
        box(a, TB, HC, D - TB, TB, **WOOD)
        box(a, D - TB, 0, TB, v.BACK_H, **WOOD)
        gaps = []
        if abs(x - v.IPAD_CX) < WIN_W / 2:
            gaps.append((v.IPAD_CY - WIN_H / 2, v.IPAD_CY + WIN_H / 2))
        if abs(x - v.EXIT_CX) < EXIT_SLOT_W / 2:
            gaps.append((v.EXIT_CY - EXIT_SLOT_H / 2, v.EXIT_CY + EXIT_SLOT_H / 2))
        ys = [Y0] + [y for g in sorted(gaps) for y in g] + [Y1]
        for i in range(0, len(ys), 2):
            box(a, 0, ys[i], TB, ys[i + 1] - ys[i], **WOOD)
        if abs(x - v.IPAD_CX) < IPAD_W / 2:
            box(a, IPAD_Z, v.IPAD_BOTTOM - CABLE_POCKET[1], TB - IPAD_Z, IPAD_H + CABLE_POCKET[1] + POCKET_CLEAR,
                fc="white", ec="none")
            box(a, IPAD_Z, v.IPAD_BOTTOM, IPAD_T, IPAD_H, fc="#7f97a8", ec="#40505c", lw=0.6)
            for bx, by, d in v.buttons()[::2]:
                y0 = by - BUTTON_PIVOT if d > 0 else by - (BUTTON_L - BUTTON_PIVOT)
                box(a, TB, y0, TB, BUTTON_L, **WOOD)
                box(a, TB - DOWEL_HOLE_DEPTH, by - DOWEL_D / 2, DOWEL_LEN, DOWEL_D, fc="#8d6e4a", ec="none")
            a.annotate("아이패드 (앞판 뒷면 포켓)", (IPAD_Z + 3, v.IPAD_CY + 40), (60, v.IPAD_CY + 70),
                       arrowprops=dict(arrowstyle="->"), fontsize=8)
            a.annotate("회전 고정쇠 + 목심", (TB * 1.5, v.IPAD_TOP + 4), (60, v.IPAD_TOP - 30),
                       arrowprops=dict(arrowstyle="->"), fontsize=8)
        if v.PRN_X0 <= x <= v.PRN_X0 + PRINTER_W:
            box(a, PRN_Z0, 0, PRINTER_D, PRINTER_H, "프린터\n(뒤로 빼서 용지 교체)", fs=9, ec="#c0392b", ls=":")
        for b in v.devices:
            if b.name in show:
                box(a, b.z0, b.y0, b.dz, b.dy, ec=b.color, ls=":")
                a.text(b.z0 + 6, b.y0 + b.dy - 4, b.label.split("\n")[0], fontsize=8, color=b.color, va="top")
        if show:
            a.annotate("바닥에 눕힘\n(아이패드보다 낮아서 아이패드 뺄 때 안 걸림)", (150, 30), (85, 110),
                       arrowprops=dict(arrowstyle="->"), fontsize=8)
        if gaps and abs(x - v.EXIT_CX) < EXIT_SLOT_W / 2:
            a.annotate("용지", (0, v.EXIT_CY), (-60, v.EXIT_CY + 40), arrowprops=dict(arrowstyle="->"), fontsize=9)
        stop = min(v.stops, key=lambda st: abs(st.x0 + STOP / 2 - x))
        box(a, D - TB - STOP, stop.y0, STOP, v.BACK_H - stop.y0, ec="#8d6e4a", ls="--", lw=0.8)
        my = (stop.y0 + v.BACK_H) / 2
        box(a, D - TB - 7, my - 14, 7, 28, fc="#555", ec="none")
        a.annotate("자석 캐치", (D - TB - 4, my), (D - 100, my + 30), arrowprops=dict(arrowstyle="->"), fontsize=8)
        stop_note = "받침 막대 15×15 (옆벽 안쪽)"
        if stop.y0 > 0:
            stop_note += "\n프린터 위부터: 프린터가 막대 밑으로 빠짐"
        if stop.y0 > 0:
            a.annotate(stop_note, (D - TB - STOP / 2, stop.y0 + 12), (D - 190, stop.y0 + 30),
                       arrowprops=dict(arrowstyle="->"), fontsize=8)
        else:
            a.annotate(stop_note.replace(" (", "\n("), (D - TB - STOP / 2, 25), (D + 8, 45),
                       arrowprops=dict(arrowstyle="->"), fontsize=8)
        a.annotate(f"뒷판 위 틈 {BACK_GAP:g}mm\n(당겨 열기·전원선·환기)", (D - TB / 2, HC - BACK_GAP / 2),
                   (D + 8, HC - 70), arrowprops=dict(arrowstyle="->"), fontsize=8)
        a.annotate("", (0, Y0 - 16), (D, Y0 - 16), arrowprops=dict(arrowstyle="<->", lw=0.7))
        a.text(D / 2, Y0 - 32, f"깊이 {D:g}", ha="center", fontsize=10)
        a.set_title(title, fontsize=11)
        a.set_aspect("equal")
        a.set_xlim(-70, D + 120)
        a.set_ylim(Y0 - 40, Y1 + 25)
        a.axis("off")

    # 바닥 배치 (위에서, 앞 = 위)
    a = a_floor

    def r(x0, z0, dx, dz, label="", fs=8, **kw):
        kw.setdefault("fill", "fc" in kw)
        a.add_patch(Rectangle((x0, -z0 - dz), dx, dz, **kw))
        if label:
            a.text(x0 + dx / 2, -z0 - dz / 2, label, ha="center", va="center", fontsize=fs)

    r(0, 0, W, TB, **WOOD)
    r(0, TB, TB, D - TB, **WOOD)
    r(W - TB, TB, TB, D - TB, **WOOD)
    r(TB + BACK_CLEAR, D - TB, v.BACK_W, TB, **WOOD)
    for st in v.stops:
        r(st.x0, D - TB - STOP, STOP, STOP, fc="#c8ad7f", ec="#8d6e4a", lw=0.6, ls="--" if st.y0 else "-")
    r(v.IPAD_CX - IPAD_W / 2, IPAD_Z, IPAD_W, IPAD_T, fc="#7f97a8", ec="#40505c", lw=0.5)
    r(v.PRN_X0, PRN_Z0, PRINTER_W, PRINTER_D, "프린터", fs=10, ec="#c0392b", ls=":")
    for b in v.devices:
        r(b.x0, b.z0, b.dx, b.dz, b.label, fs=8, ec=b.color, ls=":")
    a.plot([v.EXIT_CX - EXIT_SLOT_W / 2, v.EXIT_CX + EXIT_SLOT_W / 2], [-TB / 2, -TB / 2], color=SLOT_DARK, lw=3)
    a.text(W / 2, 12, "앞판", ha="center", fontsize=9)
    a.text(W / 2, -D - 16, "뒷판", ha="center", fontsize=9)
    a.text(v.IPAD_CX, -TB - 18, "아이패드", ha="center", fontsize=8, color="#40505c")
    a.set_title("바닥 배치 (위에서 본 모습, 앞 = 위)", fontsize=11)
    a.set_aspect("equal")
    a.set_xlim(-20, W + 20)
    a.set_ylim(-D - 30, 30)
    a.axis("off")

    # 부품표
    a = a_txt
    a.axis("off")
    cnc = cut_length(cnc_parts(v))
    lines = ["CNC 업체 (15T)",
             f"·앞판 1장 {W:g}×{v.H:g}: 화면 창, 용지 구멍,",
             "   둥근 모서리, 뒷면 아이패드 포켓 6.2mm,",
             "   목심 구멍 4개",
             "·회전 고정쇠 4개 (작은 조각)",
             f"·관통 가공 길이 약 {cnc:.1f}m",
             "",
             "목재소 직선 재단 (15T)"]
    for name, qty, w_, h_, _ in cut_list(v):
        lines.append(f"·{name} {qty}개 {w_:g}×{h_:g}")
    lines += ["", "사는 것",
              "·목공 본드, 목심 지름 8mm 4개",
              "·포켓홀 나사 25mm 약 16개",
              "·자석 캐치 2개 (뒷판)",
              "", "기기 자리"] + ["·" + n if not n.startswith(" ") else n for n in v.notes] + [
              "", "조립",
              "·바닥판 위에 옆판 2장, 그 위에 윗판",
              "·앞판을 덮어 붙임 (나사는 안쪽에서 비스듬히)",
              "·겉에는 나사 자국 없음",
              "·직각은 손으로 맞춤 (클램프·직각자)"]
    a.text(0.02, 0.98, "\n".join(lines), va="top", fontsize=12, linespacing=1.55, transform=a.transAxes)
    fig.suptitle(f"{v.title}: {v.shape}  (가로 {W:g} × 깊이 {D:g} × 높이 {v.H:g} mm)", fontsize=17,
                 fontweight="bold", x=0.02, y=0.985, ha="left")
    fig.savefig(path, dpi=100)
    plt.close(fig)


# ================================================================== 실행
OUT_FILES = ("front_15T_cnc.dxf", "front_15T_cnc.png", "cut_list.csv", "look.png", "plan.png")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    for v in VARIANTS:
        out = os.path.join(here, "out", v.key)
        os.makedirs(out, exist_ok=True)
        parts = cnc_parts(v)
        placed = layout(parts)
        write_dxf(os.path.join(out, OUT_FILES[0]), placed)
        write_sheet_png(os.path.join(out, OUT_FILES[1]), placed, f"{v.title}: CNC 15T (mm)")
        write_cut_list(os.path.join(out, OUT_FILES[2]), v)
        write_look(os.path.join(out, OUT_FILES[3]), v)
        write_plan(os.path.join(out, OUT_FILES[4]), v)
        print(f"[{v.key}] {v.title}: {v.W:g} W x {D:g} D x {v.H:g} H mm, "
              f"camera {v.CAM_Y + TB:.0f} mm above table, CNC cut length {cut_length(parts):.2f} m")
        for name, qty, w, h, _ in cut_list(v):
            print(f"  cut: {name} x{qty} {w:g} x {h:g}")
    print(f"dowel: 4 x D{DOWEL_D:g} x {DOWEL_LEN:g} mm")


if __name__ == "__main__":
    main()
