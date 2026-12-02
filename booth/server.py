"""촬영·출력 로직(Booth)과 표준 라이브러리 HTTP 서버."""
import base64
import binascii
import io
import json
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import time
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from PIL import Image, ImageOps

from . import config, imaging
from . import printer as printers
from .config import STATIC_DIR
from .stats import Stats

MAX_BODY = 25 * 1024 * 1024
MAX_PIXELS = 50_000_000
POST_HEADER = "X-Booth"         # 다른 웹사이트가 몰래 보내는 POST를 막는 전용 헤더
ADMIN_HEADER = "X-Admin-Token"  # 설정 화면 요청에 붙는 토큰
ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
PHOTO_RE = re.compile(r"^(\d{8})-\d{6}-[0-9a-f]{4}(?:-[1-4])?(?:\.jpg|-receipt\.png|-winner\.png)$")
ASSET_RE = re.compile(r"^(logo_top|logo_bottom|frame)\.png$")
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
}


class BoothError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def open_image(data):
    """바이트 → 이미지. 이미지가 아니거나 너무 크면 BoothError."""
    if not data:
        raise BoothError(400, "사진이 비어 있어요")
    try:
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > MAX_PIXELS:
            raise BoothError(400, "사진이 너무 커요")
        img.load()
    except BoothError:
        raise
    except Exception:  # noqa: BLE001  (이미지가 아닌 파일)
        raise BoothError(400, "사진 파일을 읽을 수 없어요")
    return img


def decode_images(items):
    """JSON의 base64 사진 목록 → 바이트 목록. 'data:image/jpeg;base64,...' 형식도 받음."""
    if not isinstance(items, list) or not 1 <= len(items) <= 4:
        raise BoothError(400, "사진은 1~4장이어야 해요")
    out = []
    for item in items:
        if not isinstance(item, str):
            raise BoothError(400, "사진 형식이 잘못됐어요")
        if item.startswith("data:"):
            item = item.split(",", 1)[-1]
        try:
            out.append(base64.b64decode(item, validate=True))
        except (binascii.Error, ValueError):
            raise BoothError(400, "사진 형식이 잘못됐어요")
    return out


class Booth:
    """사진 받기 → 원본 저장 → 번호·당첨 → 영수증 만들기 → 출력. 설정 화면의 요청도 처리함."""

    def __init__(self, cfg, printer=None, now=datetime.now):
        self.cfg = cfg  # 설정을 바꿀 때는 새 dict로 통째로 바꿈 (도중에 고치지 않음)
        self.now = now
        data_dir = Path(cfg["_data_dir"])
        self.photo_dir = data_dir / "photos"
        self.assets_dir = data_dir / "assets"
        self.exports_dir = data_dir / "exports"
        self.fonts = imaging.Fonts(cfg["_font"])
        self.stats = Stats(data_dir / "booth.db", now)
        self._fixed_printer = printer is not None
        self.printer = printer or printers.choose_printer(cfg["printer"])
        self._last_detect = time.monotonic()
        self.shoot_lock = threading.Lock()
        self.print_lock = threading.Lock()
        self.settings_lock = threading.Lock()
        self.last_error = ""
        self.last_photos = []  # 설정 화면 미리보기용 (마지막 촬영의 원본)
        self.admin_tokens = set()

    # ---------- 파일 ----------

    def files(self, pid):
        """(첫 번째 원본 jpg, 영수증 png) 경로. 날짜별 폴더에 저장."""
        folder = self.photo_dir / pid[:8]
        return folder / f"{pid}.jpg", folder / f"{pid}-receipt.png"

    def slip_file(self, pid):
        """당첨 영수증 png 경로 (당첨일 때만 생김)."""
        return self.photo_dir / pid[:8] / f"{pid}-winner.png"

    def _new_id(self, when):
        return f"{when:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"

    # ---------- 상태 ----------

    def refresh_printer(self):
        """프린터를 못 찾은 상태면 몇 초마다 다시 찾는다 (나중에 꽂은 USB 프린터, 새로 설치한 드라이버)."""
        if self._fixed_printer or self.printer.kind != "preview" or self.cfg["printer"]["type"] == "none":
            return
        if time.monotonic() - self._last_detect < 3:
            return
        self._last_detect = time.monotonic()
        self.printer = printers.choose_printer(self.cfg["printer"])

    def screen_settings(self):
        c = self.cfg
        title = next((t["text"] for t in c["texts"] if t["position"] == "top" and t["text"].strip()), "")
        return {
            "title": title,
            "ratio": list(c["_ratio"]),
            "mirror": c["mirror"],
            "countdown": c["countdown"],
            "result_seconds": c["result_seconds"],
            "camera_name": c["camera_name"],
            "keep_awake": c["keep_awake"],
            "layout": c["layout"],
            "shots": c["_shots"],
        }

    def status(self):
        self.refresh_printer()
        return {"printer": self.printer.status(), "last_error": self.last_error, "screen": self.screen_settings()}

    # ---------- 촬영 ----------

    def shoot(self, images):
        """images: 사진 바이트 목록 (설정의 컷 수만큼)."""
        if isinstance(images, (bytes, bytearray)):
            images = [bytes(images)]
        cfg = self.cfg
        if len(images) != cfg["_shots"]:
            raise BoothError(400, f"사진 수가 설정과 달라요 ({cfg['_shots']}장 필요). 화면을 새로고침하세요")
        if not self.shoot_lock.acquire(blocking=False):
            raise BoothError(409, "이미 사진을 만드는 중이에요")
        try:
            imgs = [open_image(data) for data in images]
            when = self.now()
            pid = self._new_id(when)
            event_id, number = self.stats.next_number()
            winner = number in cfg["winner_numbers"]
            first, receipt_path = self.files(pid)
            first.parent.mkdir(parents=True, exist_ok=True)
            for i, (img, data) in enumerate(zip(imgs, images)):
                path = first if len(imgs) == 1 else first.with_name(f"{pid}-{i + 1}.jpg")
                if img.format == "JPEG":
                    path.write_bytes(data)  # 다시 압축하지 않고 그대로 보관
                else:
                    img.convert("RGB").save(path, "JPEG", quality=92)
            receipt = imaging.make_receipt(imgs, cfg, when, self.fonts)
            receipt.save(receipt_path)
            slip_url = ""
            if winner:
                # 당첨 영수증은 따로 저장하고, 출력할 때 사진 영수증을 자른 뒤 이어서 뽑음
                slip_path = self.slip_file(pid)
                imaging.make_winner_slip(cfg, number, when, self.fonts,
                                         self.stats.current_event()["name"]).save(slip_path)
                slip_url = f"/photos/{slip_path.name}"
            self.stats.add_shot(pid, event_id, number, cfg["layout"], winner)
            self.last_photos = imgs
            n = str(number)
            return {"id": pid, "receipt": f"/photos/{receipt_path.name}",
                    "width": receipt.width, "height": receipt.height, "number": number, "winner": winner,
                    "winner_slip": slip_url,
                    "winner_title": cfg["winner_title"].replace("{n}", n) if winner else "",
                    "winner_message": cfg["winner_message"].replace("{n}", n) if winner else ""}
        finally:
            self.shoot_lock.release()

    # ---------- 출력 ----------

    def _send(self, job):
        """출력은 한 번에 하나씩. 앞 출력이 끝날 때까지 기다림. → 실제로 뽑았는지"""
        if not self.print_lock.acquire(timeout=self.cfg["printer"]["timeout"] + 5):
            raise BoothError(409, "프린터가 바빠요. 잠시 후 다시 눌러 주세요")
        try:
            p = self.printer
            try:
                printed = bool(p.send(job))
            except printers.PrinterError as e:
                self.last_error = str(e)
                raise BoothError(503, str(e))
            self.last_error = ""
            return printed
        finally:
            self.print_lock.release()

    def print(self, pid):
        if not isinstance(pid, str) or not ID_RE.match(pid):
            raise BoothError(400, "사진 번호가 잘못됐어요")
        _, receipt_path = self.files(pid)
        if not receipt_path.is_file():
            raise BoothError(404, "사진을 찾을 수 없어요")
        cut, feed = self.cfg["cut"], self.cfg["feed_lines"]
        with Image.open(receipt_path) as img:
            job = printers.build_job(img, cut, feed)
        # 당첨 영수증: 사진 영수증을 자른 뒤 한 장 더. 이미 뽑은 사진을 다시 뽑을 때는 빼서 쿠폰이 두 번 나오지 않게 함
        slip_path = self.slip_file(pid)
        with_slip = slip_path.is_file() and not self.stats.has_print(pid)
        if with_slip:
            with Image.open(slip_path) as img:
                job += printers.build_job(img, cut, feed)
        printed = self._send(job)
        if printed:
            self.stats.add_print(pid)
        return {"printed": printed, "winner_slip": printed and with_slip, "printer": self.printer.label}

    # ---------- 설정 화면 ----------

    def admin_login(self, pin):
        if not isinstance(pin, str) or pin != self.cfg["admin_pin"]:
            time.sleep(0.5)  # 아무 번호나 계속 눌러 보는 걸 느리게 함
            raise BoothError(401, "비밀번호가 틀렸어요")
        token = secrets.token_urlsafe(16)
        self.admin_tokens.add(token)
        return {"token": token}

    def check_admin(self, token):
        if not token or token not in self.admin_tokens:
            raise BoothError(401, "비밀번호를 다시 입력해 주세요")

    def admin_settings(self):
        try:
            names = printers.list_printers()
        except Exception:  # noqa: BLE001
            names = []
        return {
            "settings": config.public(self.cfg),
            "layouts": config.LAYOUT_NAMES,
            "printers": names,
            "printer": self.printer.status(),
            "assets": {slot: bool(self.cfg["_" + slot]) and Path(self.cfg["_" + slot]).is_file()
                       for slot in config.ASSET_SLOTS},
        }

    def _draft(self, changes):
        try:
            return config.with_changes(self.cfg, changes)
        except config.ConfigError as e:
            raise BoothError(400, str(e))

    def save_settings(self, changes):
        """검사 → config.json에 저장 → 바로 적용."""
        with self.settings_lock:
            new = self._draft(changes)
            try:
                config.save(new)
            except OSError as e:
                raise BoothError(500, f"설정 파일을 저장하지 못했어요: {e}")
            old = self.cfg
            if new["_font"] != old["_font"]:
                self.fonts = imaging.Fonts(new["_font"])
            self.cfg = new
            if not self._fixed_printer and new["printer"] != old["printer"]:
                self.printer = printers.choose_printer(new["printer"])
        return self.admin_settings()

    def _preview_receipt(self, changes, images, winner):
        """(설정, 사진 영수증, 당첨 영수증 또는 None). winner면 당첨 영수증도 만듦 (번호는 첫 당첨 번호, 없으면 50)."""
        cfg = self._draft(changes)
        imgs = [open_image(d) for d in images] or self.last_photos or [imaging.sample_photo()]
        fonts = self.fonts if cfg["_font"] == self.cfg["_font"] else imaging.Fonts(cfg["_font"])
        when = self.now()
        receipt = imaging.make_receipt(imgs, cfg, when, fonts)
        slip = None
        if winner:
            number = (cfg["winner_numbers"] or [50])[0]
            slip = imaging.make_winner_slip(cfg, number, when, fonts, self.stats.current_event()["name"])
        return cfg, receipt, slip

    def preview(self, changes, images, winner=False):
        """저장 전 설정으로 만든 영수증 PNG (기록에 안 남김). 당첨이면 '자르는 곳' 선 아래에 당첨 영수증."""
        _, receipt, slip = self._preview_receipt(changes, images, winner)
        if slip is not None:
            receipt = imaging.join_for_preview(receipt, slip, self.fonts)
        buf = io.BytesIO()
        receipt.save(buf, "PNG")
        return buf.getvalue()

    def test_print(self, changes, images, winner=False):
        """미리보기 그대로 출력 (기록에 안 남김). 당첨이면 사진 영수증을 자른 뒤 당첨 영수증도."""
        cfg, receipt, slip = self._preview_receipt(changes, images, winner)
        job = printers.build_job(receipt, cfg["cut"], cfg["feed_lines"])
        if slip is not None:
            job += printers.build_job(slip, cfg["cut"], cfg["feed_lines"])
        return {"printed": self._send(job), "printer": self.printer.label}

    def upload_asset(self, slot, data):
        """위 로고·아래 로고·프레임 이미지를 PNG로 저장하고 설정에 경로를 적음. data가 비면 지움."""
        if slot not in config.ASSET_SLOTS:
            raise BoothError(400, "올릴 수 없는 항목이에요")
        path = self.assets_dir / f"{slot}.png"
        if not data:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            return self.save_settings({slot: ""})
        img = open_image(data)
        img = ImageOps.exif_transpose(img)
        if img.width * img.height > 16_000_000:
            raise BoothError(400, "이미지가 너무 커요 (4000×4000 이하)")
        img = img.convert("RGBA") if img.mode in ("RGBA", "LA", "PA", "P") else img.convert("RGB")
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        img.save(tmp, "PNG")
        os.replace(tmp, path)
        return self.save_settings({slot: config.to_config_path(path)})

    def admin_stats(self):
        return {"current": self.stats.summary(), "events": self.stats.events(),
                "winner_numbers": self.cfg["winner_numbers"]}

    def new_event(self, name):
        with self.shoot_lock:  # 찍는 도중에 번호가 바뀌지 않게
            self.stats.new_event(name)
        return self.admin_stats()

    def export(self, event_id=None):
        try:
            eid = int(event_id) if event_id is not None else self.stats.current_event()["id"]
            path = self.stats.export_csv(eid, self.exports_dir)
        except (KeyError, TypeError, ValueError):
            raise BoothError(404, "행사를 찾을 수 없어요")
        return {"path": str(path)}


def _safe_join(base, rel):
    """base 폴더 밖으로 나가는 경로를 막는다."""
    base = Path(base).resolve()
    target = (base / rel.lstrip("/")).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


ADMIN_POST = ("/api/admin/settings", "/api/admin/preview", "/api/admin/test-print", "/api/admin/upload",
              "/api/admin/new-event", "/api/admin/export")
POST_PATHS = ("/api/shoot", "/api/print", "/api/admin/login") + ADMIN_POST


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ReceiptCamera/1.0"

    def log_request(self, code="-", size="-"):
        # 화면이 몇 초마다 보내는 상태 확인과 정적 파일은 기록하지 않음
        if self.command == "GET" and str(code) in ("200", "204"):
            return
        super().log_request(code, size)

    def log_message(self, fmt, *args):
        if os.environ.get("BOOTH_QUIET"):
            return
        sys.stderr.write("%s - %s\n" % (self.log_date_time_string(), fmt % args))

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method):
        try:
            parts = urlsplit(self.path)
            path = unquote(parts.path)
            booth = self.server.booth
            if method == "POST":
                self._handle_post(booth, path, parse_qs(parts.query))
            elif path in ("/", "/index.html"):
                self._send_file(STATIC_DIR / "index.html")
            elif path.startswith("/static/"):
                target = _safe_join(STATIC_DIR, path[len("/static/"):])
                if target is None or not target.is_file():
                    self._send_json({"error": "찾을 수 없어요"}, 404)
                else:
                    self._send_file(target)
            elif path.startswith("/photos/"):
                m = PHOTO_RE.match(path[len("/photos/"):])
                self._send_file_or_404(booth.photo_dir / m.group(1) / m.group(0) if m else None)
            elif path.startswith("/assets/"):
                m = ASSET_RE.match(path[len("/assets/"):])
                self._send_file_or_404(booth.assets_dir / m.group(0) if m else None)
            elif path == "/api/status":
                self._send_json(booth.status())
            elif path == "/booth-ca.crt" and getattr(self.server, "ca_cert", None):
                # 아이패드에 설치하면 인증서 경고가 사라짐 (사파리가 프로파일로 받음)
                self._send_bytes(Path(self.server.ca_cert).read_bytes(), "application/x-x509-ca-cert")
            elif path in ("/api/admin/settings", "/api/admin/stats"):
                def get():
                    booth.check_admin(self.headers.get(ADMIN_HEADER))
                    return booth.admin_settings() if path.endswith("settings") else booth.admin_stats()
                self._run(get)
            elif path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._send_json({"error": "찾을 수 없어요"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _run(self, fn):
        try:
            self._send_json(fn())
        except BoothError as e:
            self._send_json({"error": e.message}, e.status)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self._send_json({"error": "서버 오류가 발생했어요"}, 500)

    def _handle_post(self, booth, path, query):
        if path not in POST_PATHS:
            self._send_json({"error": "찾을 수 없어요"}, 404, close=True)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json({"error": "요청 형식이 잘못됐어요"}, 400, close=True)
            return
        if length < 0 or length > MAX_BODY:
            self._send_json({"error": "사진이 너무 커요"}, 413, close=True)
            return
        body = self.rfile.read(length) if length else b""
        if self.headers.get(POST_HEADER) != "1":
            self._send_json({"error": "허용되지 않는 요청이에요"}, 403)
            return
        is_json = (self.headers.get("Content-Type") or "").startswith("application/json")

        def data():
            try:
                value = json.loads(body or b"{}")
            except ValueError:
                raise BoothError(400, "요청 형식이 잘못됐어요")
            if not isinstance(value, dict):
                raise BoothError(400, "요청 형식이 잘못됐어요")
            return value

        try:
            if path == "/api/shoot":
                result = booth.shoot(decode_images(data().get("images")) if is_json else [body])
            elif path == "/api/print":
                result = booth.print(data().get("id"))
            elif path == "/api/admin/login":
                result = booth.admin_login(data().get("pin"))
            else:
                booth.check_admin(self.headers.get(ADMIN_HEADER))
                if path == "/api/admin/settings":
                    result = booth.save_settings(data().get("settings"))
                elif path in ("/api/admin/preview", "/api/admin/test-print"):
                    d = data()
                    images = decode_images(d["images"]) if d.get("images") else []
                    if path.endswith("preview"):
                        self._send_bytes(booth.preview(d.get("settings"), images, bool(d.get("winner"))),
                                         "image/png")
                        return
                    result = booth.test_print(d.get("settings"), images, bool(d.get("winner")))
                elif path == "/api/admin/upload":
                    result = booth.upload_asset((query.get("slot") or [""])[0], body)
                elif path == "/api/admin/new-event":
                    result = booth.new_event(data().get("name", ""))
                else:
                    result = booth.export(data().get("event_id"))
            self._send_json(result)
        except BoothError as e:
            self._send_json({"error": e.message}, e.status)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self._send_json({"error": "서버 오류가 발생했어요"}, 500)

    def _send_file_or_404(self, target):
        if target is None or not target.is_file():
            self._send_json({"error": "찾을 수 없어요"}, 404)
            return
        self._send_file(target)

    def _send_json(self, data, status=200, close=False):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path):
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # 윈도우에서 켜 두면 같은 포트로 프로그램이 두 번 켜져도 오류가 안 나서 끔
    allow_reuse_address = os.name != "nt"
    ssl_context = None
    ca_cert = None

    def finish_request(self, request, client_address):
        if self.ssl_context is None:
            super().finish_request(request, client_address)
            return
        # https: 연결마다 이 작업 쓰레드에서 암호화를 시작해서, 느린 기기가 다른 접속을 막지 않게 함
        request.settimeout(15)
        try:
            conn = self.ssl_context.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return  # 인증서를 아직 믿지 않는 기기가 끊은 경우 등 (정상)
        try:
            conn.settimeout(None)
            super().finish_request(conn, client_address)
        finally:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionError, ssl.SSLError, TimeoutError)):
            return  # 기기가 연결을 먼저 끊은 경우
        super().handle_error(request, client_address)


def make_server(booth, host="127.0.0.1", port=8100, ssl_context=None, ca_cert=None):
    server = Server((host, port), Handler)
    server.booth = booth
    server.ssl_context = ssl_context
    server.ca_cert = ca_cert
    return server
