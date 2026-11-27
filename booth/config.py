"""설정: 기본값 위에 config.json을 덮어씀. 설정 화면에서 저장하면 config.json에 다시 씀.

메모리 안의 설정에는 계산해 둔 값이 '_'로 시작하는 이름으로 같이 들어 있음 (_ratio, _data_dir 등).
이 값들은 파일에 쓰지 않음.
"""
import copy
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_CONFIG = ROOT / "config.json"

# 사진 구성: 이름 → (컷 수, 열 수)
LAYOUTS = {"1": (1, 1), "2v": (2, 1), "4v": (4, 1), "4grid": (4, 2)}
LAYOUT_NAMES = {"1": "1컷", "2v": "2컷 세로", "4v": "4컷 세로", "4grid": "4컷 2×2"}
TEXT_POSITIONS = ("top", "bottom")
TEXT_SIZES = ("large", "medium", "small")
ALIGNS = ("left", "center", "right")
DATE_POSITIONS = ("off", "top", "bottom")
SHARPEN_LEVELS = ("off", "weak", "strong")
DITHERS = ("smooth", "atkinson", "halftone", "sharp")
PRINTER_TYPES = ("auto", "windows", "usb", "network", "none")
ASSET_SLOTS = ("logo_top", "logo_bottom", "frame")

DEFAULTS = {
    # 영수증
    "texts": [
        {"text": "PHOTO BOOTH", "position": "top", "size": "large", "align": "center"},
        {"text": "와 주셔서 감사합니다", "position": "bottom", "size": "medium", "align": "center"},
    ],
    "date_position": "bottom",
    "date_align": "center",
    "date_format": "%Y.%m.%d %H:%M",
    "logo_top": "",
    "logo_top_size": 60,
    "logo_top_align": "center",
    "logo_bottom": "",
    "logo_bottom_size": 60,
    "logo_bottom_align": "center",
    "frame": "",
    "font": "",
    # 촬영
    "layout": "1",
    "ratio": "4:3",
    "mirror": True,
    "countdown": 3,
    "result_seconds": 10,
    "camera_name": "",
    "keep_awake": True,
    # 화질
    "gamma": 0.8,
    "contrast": 1.0,
    "clean": True,
    "sharpen": "off",
    "dither": "smooth",
    "dot_size": 1,
    # 프린터
    "paper_dots": 512,
    "cut": True,
    "feed_lines": 4,
    "printer": {
        "type": "auto",
        "name": "",
        "device": "/dev/usb/lp0",
        "host": "",
        "port": 9100,
        "timeout": 20,
    },
    # 이벤트 당첨
    "winner_numbers": [],
    "winner_title": "축하합니다! {n}번째 당첨!",
    "winner_message": "이 영수증을 직원에게 보여주세요",
    # 관리
    "admin_pin": "0000",
    "data_dir": "data",
}


class ConfigError(Exception):
    pass


def _merge(base, override):
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def _migrate(user):
    """예전 형식(title, message, logo, sharpen: true)을 새 형식으로 바꾼다."""
    user = dict(user)
    if "texts" not in user and ("title" in user or "message" in user):
        texts = []
        if user.get("title"):
            texts.append({"text": str(user["title"]), "position": "top", "size": "large"})
        if user.get("message"):
            texts.append({"text": str(user["message"]), "position": "bottom", "size": "medium"})
        user["texts"] = texts
    user.pop("title", None)
    user.pop("message", None)
    if "logo" in user:
        logo = user.pop("logo")
        user.setdefault("logo_top", logo)
    if isinstance(user.get("sharpen"), bool):
        user["sharpen"] = "weak" if user["sharpen"] else "off"
    if user.get("date_format") == "" and "date_position" not in user:
        user["date_position"] = "off"
        user.pop("date_format")
    return user


def parse_ratio(text):
    """'4:3' → (4, 3)"""
    try:
        w, h = (int(x) for x in str(text).split(":"))
    except ValueError:
        raise ConfigError(f"ratio는 '4:3'처럼 적어야 해요: {text!r}")
    if w <= 0 or h <= 0 or w > 100 or h > 100:
        raise ConfigError(f"ratio 값이 잘못됐어요: {text!r}")
    return w, h


def parse_numbers(value):
    """'50, 100' 또는 [50, 100] → [50, 100] (중복 제거, 작은 순)"""
    if isinstance(value, str):
        parts = [p for p in re.split(r"[\s,]+", value) if p]
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        raise ConfigError("당첨 번호는 '50, 100'처럼 적어야 해요")
    numbers = set()
    for p in parts:
        try:
            n = int(p)
        except (TypeError, ValueError):
            raise ConfigError(f"당첨 번호는 숫자만 적을 수 있어요: {p!r}")
        if not 1 <= n <= 1_000_000:
            raise ConfigError(f"당첨 번호는 1 이상이어야 해요: {n}")
        numbers.add(n)
    if len(numbers) > 100:
        raise ConfigError("당첨 번호는 100개까지 넣을 수 있어요")
    return sorted(numbers)


def resolve_path(value):
    """설정에 적힌 경로 → 절대 경로 (상대 경로는 프로젝트 폴더 기준). 빈 값은 빈 문자열."""
    if not value:
        return ""
    p = Path(value).expanduser()
    return str(p if p.is_absolute() else ROOT / p)


def to_config_path(path):
    """파일 경로 → 설정에 적을 경로. 프로젝트 폴더 안이면 상대 경로로 적어서 폴더째 옮겨도 그대로 쓸 수 있게 함."""
    p = Path(path).resolve()
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def _num(cfg, key, kind, lo, hi):
    try:
        value = kind(cfg[key])
    except (TypeError, ValueError):
        raise ConfigError(f"{key} 값은 숫자여야 해요: {cfg[key]!r}")
    if not lo <= value <= hi:
        raise ConfigError(f"{key} 값은 {lo}~{hi} 사이여야 해요: {value}")
    cfg[key] = value


def _choice(cfg, key, choices):
    if cfg[key] not in choices:
        raise ConfigError(f"{key} 값은 {', '.join(choices)} 중 하나여야 해요: {cfg[key]!r}")


def validate(cfg, path=None):
    """값을 검사·정리하고 계산용 값(_로 시작)을 붙인다. cfg를 고쳐서 돌려줌."""
    # 문구
    texts = cfg.get("texts")
    if not isinstance(texts, list):
        raise ConfigError("texts는 목록이어야 해요")
    if len(texts) > 12:
        raise ConfigError("문구는 12개까지 넣을 수 있어요")
    clean = []
    for item in texts:
        if not isinstance(item, dict):
            raise ConfigError("문구 형식이 잘못됐어요")
        t = {"text": str(item.get("text", ""))[:200],
             "position": item.get("position", "top"),
             "size": item.get("size", "medium"),
             "align": item.get("align", "center")}
        if t["position"] not in TEXT_POSITIONS or t["size"] not in TEXT_SIZES or t["align"] not in ALIGNS:
            raise ConfigError("문구 위치·크기·정렬이 잘못됐어요")
        clean.append(t)
    cfg["texts"] = clean

    _choice(cfg, "date_position", DATE_POSITIONS)
    for key in ("date_align", "logo_top_align", "logo_bottom_align"):
        _choice(cfg, key, ALIGNS)
    cfg["date_format"] = str(cfg["date_format"])[:40]
    _choice(cfg, "layout", tuple(LAYOUTS))
    _choice(cfg, "sharpen", SHARPEN_LEVELS)
    _choice(cfg, "dither", DITHERS)
    _num(cfg, "logo_top_size", int, 10, 100)
    _num(cfg, "logo_bottom_size", int, 10, 100)
    _num(cfg, "countdown", int, 0, 10)
    _num(cfg, "result_seconds", int, 3, 120)
    _num(cfg, "gamma", float, 0.3, 2.0)
    _num(cfg, "contrast", float, 0.5, 2.0)
    _num(cfg, "dot_size", int, 1, 3)
    _num(cfg, "paper_dots", int, 128, 1024)
    cfg["paper_dots"] -= cfg["paper_dots"] % 8  # 프린터는 8점 단위로 받음
    _num(cfg, "feed_lines", int, 0, 20)
    for key in ("mirror", "keep_awake", "cut", "clean"):
        cfg[key] = bool(cfg[key])
    for key in ("camera_name", "winner_title", "winner_message"):
        cfg[key] = str(cfg[key])[:100]
    cfg["winner_numbers"] = parse_numbers(cfg["winner_numbers"])

    pin = cfg["admin_pin"]
    if isinstance(pin, int) and 0 <= pin <= 9999:
        pin = f"{pin:04d}"
    if not isinstance(pin, str) or not re.fullmatch(r"\d{4}", pin):
        raise ConfigError("비밀번호는 숫자 4자리여야 해요")
    cfg["admin_pin"] = pin

    p = cfg["printer"]
    if not isinstance(p, dict):
        raise ConfigError("printer 형식이 잘못됐어요")
    if p.get("type") not in PRINTER_TYPES:
        raise ConfigError(f"printer.type은 {', '.join(PRINTER_TYPES)} 중 하나여야 해요")
    try:
        p["port"] = int(p["port"])
        p["timeout"] = float(p["timeout"])
    except (TypeError, ValueError):
        raise ConfigError("printer.port, printer.timeout은 숫자여야 해요")
    for key in ("name", "device", "host"):
        p[key] = str(p.get(key, ""))

    # 계산용 값
    cfg["_ratio"] = parse_ratio(cfg["ratio"])
    cfg["_shots"], cfg["_cols"] = LAYOUTS[cfg["layout"]]
    for key in ("logo_top", "logo_bottom", "frame", "font", "data_dir"):
        cfg[key] = str(cfg[key] or "")
        cfg["_" + key] = resolve_path(cfg[key])
    cfg["_path"] = str(path) if path else str(DEFAULT_CONFIG)
    return cfg


def load(path=None):
    """config.json을 읽어 기본값과 합친다. path가 없으면 프로젝트 폴더의 config.json."""
    cfg = copy.deepcopy(DEFAULTS)
    path = Path(path) if path else DEFAULT_CONFIG
    if path.exists():
        try:
            with open(path, encoding="utf-8-sig") as f:
                user = json.load(f)
        except json.JSONDecodeError as e:
            raise ConfigError(f"{path.name} {e.lineno}번째 줄 {e.colno}번째 글자 근처가 잘못됐어요: {e.msg}")
        if not isinstance(user, dict):
            raise ConfigError(f"{path.name}은 {{ }}로 감싼 형식이어야 해요")
        _merge(cfg, _migrate(user))
    elif path != DEFAULT_CONFIG:
        raise ConfigError(f"설정 파일이 없어요: {path}")
    return validate(cfg, path)


def raw(cfg):
    """파일에 쓸 값만 (계산용 값 제외), 기본값 순서대로."""
    return {key: copy.deepcopy(cfg[key]) for key in DEFAULTS}


def public(cfg):
    """설정 화면에 보낼 값 (비밀번호 제외)."""
    out = raw(cfg)
    out.pop("admin_pin")
    return out


def with_changes(cfg, changes):
    """지금 설정에 바뀐 값을 합쳐 검사한 새 설정. 원래 설정은 그대로 둠."""
    draft = raw(cfg)
    changes = {k: v for k, v in (changes or {}).items() if k in DEFAULTS and k != "data_dir"}
    if isinstance(changes.get("printer"), dict):
        draft["printer"].update({k: v for k, v in changes.pop("printer").items() if k in DEFAULTS["printer"]})
    draft.update(changes)
    return validate(draft, cfg.get("_path"))


def save(cfg):
    """설정 파일에 쓴다. 임시 파일에 먼저 쓰고 바꿔치기해서, 저장 중에 꺼져도 파일이 깨지지 않게 함."""
    path = Path(cfg["_path"])
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(raw(cfg), f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def format_date(fmt, dt):
    """strftime 대신 쓰는 날짜 형식. 윈도우에서 한글이 섞인 형식도 안전하게 처리함."""
    table = {
        "Y": f"{dt.year:04d}", "y": f"{dt.year % 100:02d}",
        "m": f"{dt.month:02d}", "d": f"{dt.day:02d}",
        "H": f"{dt.hour:02d}", "M": f"{dt.minute:02d}", "S": f"{dt.second:02d}",
        "%": "%",
    }
    out = []
    i = 0
    while i < len(fmt):
        ch = fmt[i]
        if ch == "%" and i + 1 < len(fmt) and fmt[i + 1] in table:
            out.append(table[fmt[i + 1]])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)
