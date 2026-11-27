"""사진 → 흑백 점 → 영수증 한 장."""
import math
import os
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .config import format_date

_NOTO_DIRS = (
    "/usr/share/fonts/opentype/noto/",
    "/usr/share/fonts/noto-cjk/",
    "/usr/share/fonts/google-noto-cjk/",
)
_NANUM = "/usr/share/fonts/truetype/nanum/"

# 글자 크기: (가장 클 때, 가장 작을 때) 용지 폭 대비 비율, 굵게
TEXT_STYLE = {
    "large": (0.085, 0.045, True),
    "medium": (0.055, 0.035, False),
    "small": (0.04, 0.03, False),
}
SHARPEN = {
    "off": None,
    "weak": dict(radius=1.2, percent=60, threshold=2),
    "strong": dict(radius=1.5, percent=130, threshold=1),
}


def _font_candidates(bold):
    """(경로, ttc 안의 번호) 목록. 나눔고딕 → Noto Sans CJK(1번 = 한국어) → 맑은 고딕 순."""
    win = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    weight = "Bold" if bold else "Regular"
    out = [(_NANUM + ("NanumGothicBold.ttf" if bold else "NanumGothic.ttf"), 0)]
    out += [(d + f"NotoSansCJK-{weight}.ttc", 1) for d in _NOTO_DIRS]
    if bold:
        out.append((str(win / "malgunbd.ttf"), 0))
    out.append((str(win / "malgun.ttf"), 0))
    out.append(("/System/Library/Fonts/AppleSDGothicNeo.ttc", 0))
    return out


class Fonts:
    """한글 글꼴을 찾아서 크기별로 보관."""

    def __init__(self, custom=""):
        self.custom = custom
        self.warning = ""
        if custom and not Path(custom).is_file():
            self.warning = f"설정한 글꼴 파일이 없어서 자동으로 찾아요: {custom}"
            custom = ""
        self.bold = self._find(custom, True)
        self.regular = self._find(custom, False)
        if self.regular is None:
            self.warning = "한글 글꼴을 찾지 못했어요. 글자가 깨질 수 있어요 (config.json의 font에 글꼴 파일 경로를 적으세요)."
        self._cache = {}

    @staticmethod
    def _find(custom, bold):
        if custom:
            return (custom, 0)
        for path, index in _font_candidates(bold):
            if Path(path).is_file():
                return (path, index)
        return None

    def get(self, bold, size):
        spec = self.bold if bold else self.regular
        key = (spec, size)
        if key not in self._cache:
            if spec is None:
                self._cache[key] = ImageFont.load_default()
            else:
                self._cache[key] = ImageFont.truetype(spec[0], size, index=spec[1])
        return self._cache[key]


# ---------- 사진 ----------

def crop_to_ratio(img, ratio):
    """가운데를 기준으로 가로:세로 비율에 맞게 자른다. 화면 미리보기(object-fit: cover)와 같은 방식."""
    rw, rh = ratio
    w, h = img.size
    if w * rh > h * rw:  # 너무 넓음 → 양옆을 자름
        nw = round(h * rw / rh)
        left = (w - nw) // 2
        return img.crop((left, 0, left + nw, h))
    nh = round(w * rh / rw)
    top = (h - nh) // 2
    return img.crop((0, top, w, top + nh))


def auto_levels(gray, cutoff=1, min_range=96):
    """밝기 범위를 0~255로 넓힌다. 거의 단색인 장면에서 잡티까지 크게 늘리지 않게 한도를 둠."""
    hist = gray.histogram()
    cut = sum(hist) * cutoff / 100
    acc, lo = 0, 0
    for i, c in enumerate(hist):
        acc += c
        if acc > cut:
            lo = i
            break
    acc, hi = 0, 255
    for i in range(255, -1, -1):
        acc += hist[i]
        if acc > cut:
            hi = i
            break
    if hi - lo < min_range:
        lo = min(max(0, (hi + lo) / 2 - min_range / 2), 255 - min_range)
        hi = lo + min_range
    scale = 255 / (hi - lo)
    return gray.point([min(255, max(0, round((i - lo) * scale))) for i in range(256)])


def clean_up(gray, black=28, white=228):
    """잡티 줄이기: 살짝 뭉개서 카메라 잡티를 없애고, 아주 밝은 곳은 흰색·아주 어두운 곳은 검정으로 정리.
    밝은 얼굴·배경에 외딴 점이 찍히지 않게 함."""
    gray = gray.filter(ImageFilter.GaussianBlur(0.7))
    span = white - black
    return gray.point([0 if v <= black else 255 if v >= white else round((v - black) * 255 / span)
                       for v in range(256)])


def prepare_photo(img, width, ratio, mirror=True, gamma=0.8, contrast=1.0, sharpen="off", clean=True):
    """자르기 → 좌우 반전 → 폭에 맞게 줄이기 → 흑백 → 대비·밝기 → 잡티 줄이기 → 선명도. 결과는 회색조(L)."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    img = crop_to_ratio(img, ratio)
    if mirror:
        img = ImageOps.mirror(img)
    height = max(1, round(width * ratio[1] / ratio[0]))
    img = img.resize((width, height), Image.LANCZOS)
    gray = auto_levels(ImageOps.grayscale(img))
    if contrast != 1:
        gray = ImageEnhance.Contrast(gray).enhance(contrast)
    if gamma != 1:
        gray = gray.point([round(255 * (i / 255) ** gamma) for i in range(256)])
    if clean:
        gray = clean_up(gray)
    if sharpen is True:
        sharpen = "weak"
    params = SHARPEN.get(sharpen) if sharpen else None
    if params:
        gray = gray.filter(ImageFilter.UnsharpMask(**params))
    return gray


def _halftone_tile(size=6):
    """망점 무늬: 칸 가운데부터 검은 점이 커지는 기준값 표."""
    c = (size - 1) / 2
    cells = sorted(((x - c) ** 2 + (y - c) ** 2, y, x) for y in range(size) for x in range(size))
    tile = Image.new("L", (size, size))
    n = size * size
    for rank, (_, y, x) in enumerate(cells):
        tile.putpixel((x, y), round(255 * (1 - (rank + 0.5) / n)))
    return tile


_HALFTONE = _halftone_tile()


def _tiled(tile, size):
    w, h = size
    row = Image.new("L", (w, tile.height))
    for x in range(0, w, tile.width):
        row.paste(tile, (x, 0))
    out = Image.new("L", size)
    for y in range(0, h, tile.height):
        out.paste(row, (0, y))
    return out


def atkinson(gray):
    """앳킨슨 디더링: 오차의 6/8만 옆으로 넘겨서 밝은 곳은 깨끗하고 또렷함 (어두운 곳은 진해짐).
    Pillow에 없어서 직접 계산함 (용지 폭 사진 한 장에 0.2~0.3초)."""
    w, h = gray.size
    px = [float(v) for v in gray.getdata()]
    out = bytearray(w * h)
    for y in range(h):
        row = y * w
        has_next_row = y + 1 < h
        has_row_after = y + 2 < h
        for x in range(w):
            i = row + x
            old = px[i]
            if old >= 128:
                out[i] = 255
                e = (old - 255) / 8
            else:
                e = old / 8
            if not e:
                continue
            if x + 1 < w:
                px[i + 1] += e
                if x + 2 < w:
                    px[i + 2] += e
            if has_next_row:
                j = i + w
                if x > 0:
                    px[j - 1] += e
                px[j] += e
                if x + 1 < w:
                    px[j + 1] += e
                if has_row_after:
                    px[j + w] += e
    return Image.frombytes("L", (w, h), bytes(out)).convert("1", dither=Image.NONE)


def dither(gray, method="smooth"):
    """회색조 → 흑/백 점 (1비트).
    smooth: Floyd–Steinberg (부드러움) / atkinson: 앳킨슨 (깔끔함) / halftone: 망점 (신문 인쇄 느낌)
    / sharp: 흑백으로만 나눔
    """
    if method == "atkinson":
        return atkinson(gray)
    if method == "sharp":
        return gray.convert("1", dither=Image.NONE)
    if method == "halftone":
        # 기준값보다 밝으면 흰색: (회색 - 기준값 + 128)이 128 이상인지로 판단
        diff = ImageChops.subtract(gray, _tiled(_HALFTONE, gray.size), 1.0, 128)
        return diff.point(lambda v: 255 if v >= 128 else 0).convert("1", dither=Image.NONE)
    return gray.convert("1")


def to_dots(gray, method="smooth", dot_size=1):
    """점 크기가 2·3이면 작게 줄여서 점으로 바꾼 뒤 다시 키움 (레트로 느낌)."""
    if dot_size <= 1:
        return dither(gray, method)
    w, h = gray.size
    small = gray.resize((math.ceil(w / dot_size), math.ceil(h / dot_size)), Image.BOX)
    dots = dither(small, method)
    return dots.resize((small.width * dot_size, small.height * dot_size), Image.NEAREST).crop((0, 0, w, h))


# ---------- 프레임 ----------

_frame_cache = {}


def load_frame(path, size, method="smooth"):
    """투명 배경 PNG를 칸 크기로 늘려서 (흑백 점, 겹칠 영역)으로 만든다."""
    key = (path, os.path.getmtime(path), size, method)
    if key not in _frame_cache:
        img = Image.open(path).convert("RGBA").resize(size, Image.LANCZOS)
        alpha = img.getchannel("A")
        white = Image.new("RGBA", size, (255, 255, 255, 255))
        white.alpha_composite(img)
        dots = dither(white.convert("L"), method)
        mask = alpha.point(lambda v: 255 if v >= 128 else 0)
        _frame_cache.clear()  # 프레임은 한 가지만 쓰므로 하나만 보관
        _frame_cache[key] = (dots, mask)
    return _frame_cache[key]


def apply_frame(dots, frame):
    frame_dots, mask = frame
    out = dots.copy()
    out.paste(frame_dots, (0, 0), mask)
    return out


# ---------- 여러 컷 배치 ----------

def photo_area_size(width, layout_shots, cols, ratio):
    """(칸 폭, 칸 높이, 간격, 전체 높이)"""
    gap = max(4, width // 64) if layout_shots > 1 else 0
    cell_w = (width - gap * (cols - 1)) // cols
    cell_h = max(1, round(cell_w * ratio[1] / ratio[0]))
    rows = math.ceil(layout_shots / cols)
    return cell_w, cell_h, gap, rows * cell_h + gap * (rows - 1)


def compose_photos(photos, cfg, width):
    """사진들을 칸에 맞춰 흑백 점으로 바꿔 배치한 회색조(L, 0/255) 이미지."""
    shots, cols = cfg["_shots"], cfg["_cols"]
    cell_w, cell_h, gap, height = photo_area_size(width, shots, cols, cfg["_ratio"])
    left = (width - (cell_w * cols + gap * (cols - 1))) // 2
    frame = None
    if cfg.get("_frame") and Path(cfg["_frame"]).is_file():
        try:
            frame = load_frame(cfg["_frame"], (cell_w, cell_h), cfg.get("dither", "smooth"))
        except (OSError, ValueError):
            frame = None  # 프레임을 열 수 없으면 빼고 출력함
    area = Image.new("L", (width, height), 255)
    for i in range(shots):
        photo = photos[i % len(photos)]
        gray = prepare_photo(photo, cell_w, cfg["_ratio"], cfg.get("mirror", True),
                             cfg.get("gamma", 0.8), cfg.get("contrast", 1.0), cfg.get("sharpen", "off"),
                             cfg.get("clean", True))
        dots = to_dots(gray, cfg.get("dither", "smooth"), cfg.get("dot_size", 1))
        if dots.size != (cell_w, cell_h):
            dots = dots.resize((cell_w, cell_h), Image.NEAREST)
        if frame:
            dots = apply_frame(dots, frame)
        x = left + (i % cols) * (cell_w + gap)
        y = (i // cols) * (cell_h + gap)
        area.paste(dots.convert("L"), (x, y))
    return area


# ---------- 글자 ----------

def _text_width(draw, text, font):
    left, _, right, _ = draw.textbbox((0, 0), text, font=font)
    return right - left


def _wrap(draw, line, font, max_width):
    """단어 단위로 줄을 나누고, 한 단어가 너무 길면 글자 단위로 나눈다."""
    parts, cur = [], ""
    for word in line.split(" "):
        cand = f"{cur} {word}" if cur else word
        if _text_width(draw, cand, font) <= max_width:
            cur = cand
            continue
        if cur:
            parts.append(cur)
            cur = ""
        for ch in word:
            if not cur or _text_width(draw, cur + ch, font) <= max_width:
                cur += ch
            else:
                parts.append(cur)
                cur = ch
    if cur:
        parts.append(cur)
    return parts


def fit_lines(fonts, text, bold, max_size, min_size, max_width):
    """줄마다 폭에 맞을 때까지 글자를 줄이고, 가장 작게 해도 넘치면 줄을 나눈다. → [(줄, 글꼴)]"""
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    out = []
    for raw in str(text).split("\n"):
        line = raw.strip()
        if not line:
            continue
        size = max_size
        font = fonts.get(bold, size)
        while size > min_size and _text_width(draw, line, font) > max_width:
            size = max(min_size, size - 2)
            font = fonts.get(bold, size)
        if _text_width(draw, line, font) <= max_width:
            out.append((line, font))
        else:
            out.extend((part, font) for part in _wrap(draw, line, font, max_width))
    return out


def edge_margin(width):
    """왼쪽·오른쪽 정렬일 때 용지 끝에서 띄우는 거리 (감열지 가장자리는 잘 안 찍히는 편)."""
    return max(8, width // 32)


def aligned_x(width, item_width, align, margin):
    if align == "left":
        return margin
    if align == "right":
        return width - margin - item_width
    return (width - item_width) // 2


def render_lines(lines, width, spacing, align="center", margin=0):
    """글자 덩어리 (줄마다 왼쪽·가운데·오른쪽 정렬). 회색조(L), 흰 바탕."""
    heights = [sum(font.getmetrics()) for _, font in lines]
    img = Image.new("L", (width, sum(heights) + spacing * (len(lines) - 1)), 255)
    draw = ImageDraw.Draw(img)
    y = 0
    for (line, font), h in zip(lines, heights):
        left, _, right, _ = draw.textbbox((0, 0), line, font=font)
        draw.text((aligned_x(width, right - left, align, margin) - left, y), line, font=font, fill=0)
        y += h + spacing
    return img


def text_block(fonts, text, size, width, align="center"):
    max_r, min_r, bold = TEXT_STYLE[size]
    margin = edge_margin(width)
    lines = fit_lines(fonts, text, bold, round(width * max_r), round(width * min_r), width - 2 * margin)
    return render_lines(lines, width, round(width * 0.012), align, margin) if lines else None


def winner_block(fonts, title, message, width):
    """검은 띠 + 흰 글씨 (당첨)."""
    margin = max(8, width // 32)
    pad = round(width * 0.03)
    parts = []
    for text, max_r, min_r, bold in ((title, 0.065, 0.04, True), (message, 0.042, 0.03, False)):
        lines = fit_lines(fonts, text, bold, round(width * max_r), round(width * min_r), width - 4 * margin)
        if lines:
            parts.append(render_lines(lines, width, round(width * 0.01)))
    inner = sum(p.height for p in parts) + pad * (len(parts) - 1)
    block = Image.new("L", (width, inner + 2 * pad), 255)
    y = pad
    for p in parts:
        block.paste(p, (0, y))
        y += p.height + pad
    return ImageOps.invert(block)


# ---------- 로고 ----------

def load_logo(path, width, size_pct=60, method="smooth", align="center"):
    """투명 배경은 흰색으로 채우고, 용지 폭의 size_pct% 안으로 줄여서 흑백 점으로. 왼쪽·가운데·오른쪽에 놓음."""
    img = ImageOps.exif_transpose(Image.open(path))
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.alpha_composite(img)
        img = bg
    gray = img.convert("L")
    scale = min(width * size_pct / 100 / gray.width, width * 0.6 / gray.height)
    gray = gray.resize((max(1, round(gray.width * scale)), max(1, round(gray.height * scale))), Image.LANCZOS)
    block = Image.new("L", (width, gray.height), 255)
    margin = min(edge_margin(width), (width - gray.width) // 2)  # 폭 100%면 여백 없이
    block.paste(dither(gray, method).convert("L"), (aligned_x(width, gray.width, align, margin), 0))
    return block


# ---------- 영수증 ----------

def sample_photo(size=(1200, 900)):
    """미리보기에 쓸 사진이 없을 때 쓰는 시험용 그림 (밝기 단계 + 동그라미)."""
    w, h = size
    img = Image.new("RGB", size)
    draw = ImageDraw.Draw(img)
    for x in range(w):
        v = round(255 * x / (w - 1))
        draw.line([(x, 0), (x, h)], fill=(v, v, v))
    draw.ellipse((w * 0.3, h * 0.2, w * 0.7, h * 0.8), fill=(230, 190, 160), outline=(40, 40, 40), width=12)
    draw.ellipse((w * 0.41, h * 0.4, w * 0.46, h * 0.47), fill=(30, 30, 30))
    draw.ellipse((w * 0.54, h * 0.4, w * 0.59, h * 0.47), fill=(30, 30, 30))
    draw.arc((w * 0.42, h * 0.5, w * 0.58, h * 0.68), 20, 160, fill=(30, 30, 30), width=10)
    return img


def receipt_blocks(photos, cfg, when=None, fonts=None):
    """영수증을 이루는 덩어리를 위에서부터 [(종류, 회색조 이미지)]로.
    [위 로고] → [사진 위 문구] → [날짜(위)] → 사진 → [사진 아래 문구] → [날짜(아래)] → [아래 로고]
    """
    if isinstance(photos, Image.Image):
        photos = [photos]
    width = cfg["paper_dots"]
    when = when or datetime.now()
    fonts = fonts or Fonts(cfg.get("_font", ""))
    method = cfg.get("dither", "smooth")
    blocks = []

    def logo(kind):
        path = cfg.get("_" + kind)
        if path and Path(path).is_file():
            try:
                blocks.append((kind, load_logo(path, width, cfg.get(kind + "_size", 60), method,
                                               cfg.get(kind + "_align", "center"))))
            except (OSError, ValueError):
                pass  # 로고를 열 수 없으면 빼고 출력함

    def texts(position):
        for t in cfg.get("texts", []):
            if t["position"] == position and t["text"].strip():
                block = text_block(fonts, t["text"], t["size"], width, t.get("align", "center"))
                if block:
                    blocks.append(("text", block))

    def date(position):
        if cfg.get("date_position") == position and cfg.get("date_format"):
            block = text_block(fonts, format_date(cfg["date_format"], when), "small", width,
                               cfg.get("date_align", "center"))
            if block:
                blocks.append(("date", block))

    logo("logo_top")
    texts("top")
    date("top")
    blocks.append(("photo", compose_photos(photos, cfg, width)))
    texts("bottom")
    date("bottom")
    logo("logo_bottom")
    return blocks


def _stack(blocks, width, top, gap):
    """덩어리를 위에서부터 쌓은 회색조 이미지. 가운데 정렬."""
    canvas = Image.new("L", (width, top + sum(b.height for b in blocks) + gap * (len(blocks) - 1)), 255)
    y = top
    for block in blocks:
        canvas.paste(block, ((width - block.width) // 2, y))
        y += block.height + gap
    return canvas


def make_receipt(photos, cfg, when=None, fonts=None):
    """덩어리를 쌓은 1비트 영수증 이미지 (폭 = paper_dots)."""
    width = cfg["paper_dots"]
    blocks = [img for _, img in receipt_blocks(photos, cfg, when, fonts)]
    canvas = _stack(blocks, width, round(width * 0.02), round(width * 0.04))
    # 사진은 이미 흑/백 점이고, 글자는 회색 테두리를 잘라내서 선명하게 함
    return canvas.convert("1", dither=Image.NONE)


def _dashed_rect(draw, box, dash, width):
    x0, y0, x1, y1 = box
    for x in range(x0, x1, dash * 2):
        draw.line([(x, y0), (min(x + dash, x1), y0)], fill=0, width=width)
        draw.line([(x, y1), (min(x + dash, x1), y1)], fill=0, width=width)
    for y in range(y0, y1, dash * 2):
        draw.line([(x0, y), (x0, min(y + dash, y1))], fill=0, width=width)
        draw.line([(x1, y), (x1, min(y + dash, y1))], fill=0, width=width)


def make_winner_slip(cfg, number, when=None, fonts=None, event_name=""):
    """사진 영수증을 자른 뒤 따로 한 장 더 나오는 당첨 영수증 (점선 테두리 쿠폰 모양).
    ★ 당첨 ★ → 검은 띠(당첨 제목 + 안내 문구) → 행사 이름 → 번호·시간
    """
    width = cfg["paper_dots"]
    when = when or datetime.now()
    fonts = fonts or Fonts(cfg.get("_font", ""))
    n = str(number)
    pad = max(12, width // 20)
    inner = width - 2 * pad
    blocks = [b for b in (
        text_block(fonts, "★ 당첨 ★", "large", inner),
        winner_block(fonts, cfg["winner_title"].replace("{n}", n), cfg["winner_message"].replace("{n}", n), inner),
        text_block(fonts, event_name, "medium", inner) if event_name.strip() else None,
        text_block(fonts, f"{n}번째 손님 · {format_date('%Y.%m.%d %H:%M', when)}", "small", inner),
    ) if b is not None]
    body = _stack(blocks, inner, 0, round(width * 0.035))
    slip = Image.new("L", (width, body.height + 2 * pad), 255)
    slip.paste(body, (pad, pad))
    border = max(2, width // 170)
    _dashed_rect(ImageDraw.Draw(slip), (border, border, width - 1 - border, slip.height - 1 - border),
                 max(6, width // 50), border)
    return slip.convert("1", dither=Image.NONE)


def join_for_preview(receipt, slip, fonts=None):
    """설정 화면 미리보기용: 사진 영수증과 당첨 영수증 사이에 '자르는 곳' 선을 넣어 한 장으로."""
    fonts = fonts or Fonts()
    width = receipt.width
    sep_h = round(width * 0.1)
    sep = Image.new("L", (width, sep_h), 255)
    draw = ImageDraw.Draw(sep)
    y = sep_h // 2
    for x in range(0, width, 16):
        draw.line([(x, y), (x + 8, y)], fill=0, width=2)
    label = fit_lines(fonts, "자르는 곳", False, round(width * 0.035), round(width * 0.03), width)
    if label:
        text = render_lines(label, width // 3, 0)
        sep.paste(text, ((width - text.width) // 2, y - text.height // 2))
    out = Image.new("L", (width, receipt.height + sep_h + slip.height), 255)
    out.paste(receipt.convert("L"), (0, 0))
    out.paste(sep, (0, receipt.height))
    out.paste(slip.convert("L"), (0, receipt.height + sep_h))
    return out.convert("1", dither=Image.NONE)
