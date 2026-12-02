"""영수증 사진기 테스트: python3 -m unittest discover tests"""
import base64
import csv
import io
import json
import os
import shutil
import socket
import ssl
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["BOOTH_QUIET"] = "1"

from PIL import Image, ImageDraw  # noqa: E402

from booth import config, imaging, tls  # noqa: E402
from booth import printer as printers  # noqa: E402
from booth.server import Booth, BoothError, make_server  # noqa: E402
from booth.stats import Stats  # noqa: E402

ESC, GS = b"\x1b", b"\x1d"


def make_cfg(tmp, **over):
    path = Path(tmp) / "config.json"
    data = {"data_dir": str(Path(tmp) / "data")}
    data.update(over)
    path.write_text(json.dumps(data), encoding="utf-8")
    return config.load(path)


def jpeg_bytes(size=(640, 480), color=(120, 160, 200)):
    buf = io.BytesIO()
    img = Image.new("RGB", size, color)
    # 왼쪽 위에 검은 사각형 (자르기·반전 확인용 무늬)
    img.paste((0, 0, 0), (0, 0, size[0] // 4, size[1] // 4))
    img.save(buf, "JPEG")
    return buf.getvalue()


def png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def photo():
    return Image.open(io.BytesIO(jpeg_bytes()))


class RecordingPrinter:
    kind = "test"
    label = "테스트 프린터"

    def __init__(self):
        self.jobs = []

    def send(self, data):
        self.jobs.append(data)
        return True

    def status(self):
        return {"kind": self.kind, "ok": True, "label": self.label, "message": ""}


# ---------- 설정 ----------

class ConfigTest(unittest.TestCase):
    def test_defaults_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, paper_dots=580, printer={"name": "BIXOLON SRP-350III"})
            self.assertEqual(cfg["paper_dots"], 576)  # 8점 단위로 내림
            self.assertEqual(cfg["printer"]["name"], "BIXOLON SRP-350III")
            self.assertEqual(cfg["printer"]["type"], "auto")  # 안 적은 항목은 기본값
            self.assertEqual(cfg["_ratio"], (4, 3))
            self.assertEqual((cfg["_shots"], cfg["_cols"]), (1, 1))

    def test_old_format_migrated(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp, title="결혼식", message="고마워요", logo="data/logo.png", sharpen=False,
                           date_format="")
            self.assertEqual(cfg["texts"], [
                {"text": "결혼식", "position": "top", "size": "large", "align": "center"},
                {"text": "고마워요", "position": "bottom", "size": "medium", "align": "center"},
            ])
            self.assertEqual(cfg["logo_top"], "data/logo.png")
            self.assertTrue(cfg["_logo_top"].endswith("data/logo.png"))
            self.assertEqual(cfg["sharpen"], "off")
            self.assertEqual(cfg["date_position"], "off")
            self.assertNotIn("title", config.raw(cfg))

    def test_save_and_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp)
            new = config.with_changes(cfg, {"countdown": 5, "winner_numbers": "100, 50, 50",
                                            "printer": {"name": "SRP"}, "data_dir": "/etc", "_shots": 9})
            self.assertEqual(cfg["countdown"], 3)  # 원래 설정은 그대로
            config.save(new)
            again = config.load(Path(tmp) / "config.json")
            self.assertEqual(again["countdown"], 5)
            self.assertEqual(again["winner_numbers"], [50, 100])
            self.assertEqual(again["printer"]["name"], "SRP")
            self.assertEqual(again["printer"]["type"], "auto")
            self.assertEqual(again["data_dir"], cfg["data_dir"])  # 설정 화면에서는 저장 폴더를 못 바꿈
            self.assertFalse(any(k.startswith("_") for k in json.loads((Path(tmp) / "config.json").read_text())))

    def test_bad_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"countdown": 3,}', encoding="utf-8")
            with self.assertRaises(config.ConfigError):
                config.load(path)
            bad = [dict(ratio="4x3"), dict(printer={"type": "bluetooth"}), dict(layout="9"),
                   dict(dither="xx"), dict(admin_pin="12a4"), dict(winner_numbers="10, 둘"),
                   dict(texts=[{"text": "a", "position": "left"}]), dict(gamma=5),
                   dict(texts=[{"text": "a", "align": "middle"}]), dict(logo_top_align="up"), dict(date_align="x")]
            for over in bad:
                with self.assertRaises(config.ConfigError, msg=over):
                    make_cfg(tmp, **over)

    def test_relative_asset_path(self):
        self.assertEqual(config.to_config_path(config.ROOT / "data" / "assets" / "frame.png"),
                         "data/assets/frame.png")

    def test_format_date(self):
        dt = datetime(2026, 11, 26, 9, 5, 7)
        self.assertEqual(config.format_date("%Y.%m.%d %H:%M", dt), "2026.11.26 09:05")
        self.assertEqual(config.format_date("%Y년 %m월 %d일 100%%", dt), "2026년 11월 26일 100%")


# ---------- 사진 처리 ----------

class ImagingTest(unittest.TestCase):
    def test_crop_to_ratio(self):
        wide = Image.new("RGB", (1000, 500))
        self.assertEqual(imaging.crop_to_ratio(wide, (4, 3)).size, (667, 500))
        tall = Image.new("RGB", (600, 1000))
        self.assertEqual(imaging.crop_to_ratio(tall, (4, 3)).size, (600, 450))

    def test_mirror(self):
        img = Image.new("RGB", (400, 300), (255, 255, 255))
        img.paste((0, 0, 0), (0, 0, 200, 300))  # 왼쪽 절반 검정
        normal = imaging.prepare_photo(img, 64, (4, 3), mirror=False, gamma=1, sharpen="off")
        mirrored = imaging.prepare_photo(img, 64, (4, 3), mirror=True, gamma=1, sharpen="off")
        self.assertLess(normal.getpixel((5, 24)), 50)
        self.assertGreater(mirrored.getpixel((5, 24)), 200)

    def test_auto_levels_limits_flat_scenes(self):
        flat = Image.new("L", (100, 100), 120)
        flat.paste(126, (0, 0, 50, 100))  # 거의 단색 (차이 6)
        out = imaging.auto_levels(flat)
        lo, hi = out.getextrema()
        self.assertLess(hi - lo, 40)  # 잡티를 0~255로 늘리지 않음
        full = Image.linear_gradient("L").resize((64, 64))
        self.assertEqual(imaging.auto_levels(full.point(lambda v: 60 + v // 2)).getextrema(), (0, 255))

    def test_receipt_width(self):
        for dots in (512, 576):
            with tempfile.TemporaryDirectory() as tmp:
                cfg = make_cfg(tmp, paper_dots=dots,
                               texts=[{"text": "아주 긴 제목이 들어가도 용지 폭에 맞게 줄어듭니다",
                                       "position": "top", "size": "large"}])
                receipt = imaging.make_receipt(photo(), cfg, datetime(2026, 11, 26))
                self.assertEqual(receipt.mode, "1")
                self.assertEqual(receipt.width, dots)
                self.assertGreater(receipt.height, round(dots * 3 / 4))

    def test_fit_lines_shrinks_then_wraps(self):
        fonts = imaging.Fonts()
        lines = imaging.fit_lines(fonts, "가" * 80, True, 40, 20, 300)
        self.assertGreater(len(lines), 1)  # 가장 작게 해도 넘쳐서 줄을 나눔
        draw = ImageDraw.Draw(Image.new("L", (1, 1)))
        for line, font in lines:
            left, _, right, _ = draw.textbbox((0, 0), line, font=font)
            self.assertLessEqual(right - left, 300)

    def test_dither_methods(self):
        gradient = Image.linear_gradient("L").resize((120, 90))
        results = {m: imaging.dither(gradient, m) for m in config.DITHERS}
        for m, img in results.items():
            self.assertEqual((img.mode, img.size), ("1", (120, 90)), m)
        self.assertNotEqual(results["smooth"].tobytes(), results["halftone"].tobytes())
        self.assertNotEqual(results["smooth"].tobytes(), results["sharp"].tobytes())
        # 망점: 밝은 쪽일수록 흰 점이 많음
        ht = results["halftone"].convert("L")
        top = sum(ht.crop((0, 0, 120, 30)).getdata())
        bottom = sum(ht.crop((0, 60, 120, 90)).getdata())
        self.assertLess(top, bottom)

    def test_clean_removes_stray_dots(self):
        bright = Image.new("RGB", (400, 300), (236, 236, 236))  # 대부분 밝은 벽·얼굴 같은 부분
        bright.paste((0, 0, 0), (0, 0, 40, 40))           # 사진처럼 아주 어두운 곳과
        bright.paste((255, 255, 255), (360, 260, 400, 300))  # 아주 밝은 곳도 조금 있음

        def black_dots(clean):
            gray = imaging.prepare_photo(bright, 128, (4, 3), mirror=False, gamma=1, clean=clean)
            region = imaging.dither(gray, "smooth").convert("L").crop((30, 30, 100, 70))  # 밝은 부분만
            return region.histogram()[0]
        self.assertGreater(black_dots(False), 0)  # 그대로면 외딴 점이 찍힘
        self.assertEqual(black_dots(True), 0)     # 잡티 줄이기를 켜면 깨끗한 흰색

    def test_atkinson(self):
        gradient = Image.linear_gradient("L").resize((96, 64))
        dots = imaging.dither(gradient, "atkinson")
        self.assertEqual((dots.mode, dots.size), ("1", (96, 64)))
        data = dots.convert("L")
        self.assertEqual(sum(data.crop((0, 0, 96, 6)).getdata()), 0)        # 맨 위(검정)는 점 없이 검정
        self.assertEqual(min(data.crop((0, 58, 96, 64)).getdata()), 255)    # 맨 아래(흰색)는 점 없이 흰색
        mid = data.crop((0, 28, 96, 36)).histogram()
        self.assertTrue(mid[0] and mid[255])  # 중간은 점으로 회색을 표현

    def test_dot_size_makes_blocks(self):
        gray = Image.linear_gradient("L").resize((64, 48))
        dots = imaging.to_dots(gray, "smooth", 2)
        self.assertEqual(dots.size, (64, 48))
        for y in range(0, 48, 2):
            for x in range(0, 64, 2):
                v = dots.getpixel((x, y))
                self.assertEqual({v, dots.getpixel((x + 1, y)), dots.getpixel((x, y + 1)),
                                  dots.getpixel((x + 1, y + 1))}, {v})

    def test_block_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            logo = Path(tmp) / "logo.png"
            Image.new("RGB", (200, 100), (0, 0, 0)).save(logo)
            cfg = make_cfg(tmp, logo_top=str(logo), logo_bottom=str(logo), date_position="top",
                           texts=[{"text": "아래", "position": "bottom", "size": "small"},
                                  {"text": "위", "position": "top", "size": "large"},
                                  {"text": "   ", "position": "top", "size": "large"}])
            kinds = [k for k, _ in imaging.receipt_blocks([photo()], cfg)]
            self.assertEqual(kinds, ["logo_top", "text", "date", "photo", "text", "logo_bottom"])
            cfg = config.with_changes(cfg, {"date_position": "bottom", "logo_top": "", "logo_bottom": ""})
            kinds = [k for k, _ in imaging.receipt_blocks([photo()], cfg)]
            self.assertEqual(kinds, ["text", "photo", "text", "date"])

    def test_logo_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            logo = Path(tmp) / "logo.png"
            Image.new("RGBA", (400, 100), (0, 0, 0, 255)).save(logo)
            block = imaging.load_logo(str(logo), 512, 50)
            self.assertEqual(block.width, 512)
            black = [x for x in range(512) if block.getpixel((x, block.height // 2)) == 0]
            self.assertEqual(len(black), 256)  # 용지 폭의 50%

    def test_logo_align(self):
        with tempfile.TemporaryDirectory() as tmp:
            logo = Path(tmp) / "logo.png"
            Image.new("RGB", (400, 100), (0, 0, 0)).save(logo)
            margin = imaging.edge_margin(512)
            spans = {}
            for align in config.ALIGNS:
                block = imaging.load_logo(str(logo), 512, 30, align=align)
                black = [x for x in range(512) if block.getpixel((x, block.height // 2)) == 0]
                spans[align] = (black[0], black[-1])
            self.assertEqual(spans["left"][0], margin)
            self.assertEqual(spans["right"][1], 511 - margin)
            self.assertLess(abs((spans["center"][0] + spans["center"][1]) / 2 - 255.5), 2)
            full = imaging.load_logo(str(logo), 512, 100, align="left")  # 폭 100%면 여백 없이 꽉 참
            self.assertEqual(full.getpixel((0, full.height // 2)), 0)

    def test_text_align(self):
        fonts = imaging.Fonts()

        def ink(align):
            block = imaging.text_block(fonts, "왼쪽 오른쪽", "medium", 512, align)
            cols = [x for x in range(512) if any(block.getpixel((x, y)) < 128 for y in range(block.height))]
            return cols[0], cols[-1]

        left, center, right = ink("left"), ink("center"), ink("right")
        margin = imaging.edge_margin(512)
        self.assertLessEqual(abs(left[0] - margin), 3)
        self.assertLessEqual(abs(right[1] - (511 - margin)), 3)
        self.assertLess(left[0], center[0])
        self.assertLess(center[1], right[1])

    def test_aligned_blocks_in_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            logo = Path(tmp) / "logo.png"
            Image.new("RGB", (400, 100), (0, 0, 0)).save(logo)
            cfg = make_cfg(tmp, logo_bottom=str(logo), logo_bottom_size=20, logo_bottom_align="right",
                           date_align="left", texts=[{"text": "위", "position": "top", "size": "large",
                                                      "align": "right"}])
            blocks = dict((k, img) for k, img in imaging.receipt_blocks([photo()], cfg))
            date = blocks["date"]
            cols = [x for x in range(512) if any(date.getpixel((x, y)) < 128 for y in range(date.height))]
            self.assertLess(cols[0], 40)  # 날짜는 왼쪽
            bottom = blocks["logo_bottom"]
            self.assertEqual(bottom.getpixel((511 - imaging.edge_margin(512), bottom.height // 2)), 0)  # 로고는 오른쪽

    def test_winner_block_is_inverted(self):
        block = imaging.winner_block(imaging.Fonts(), "축하합니다! 50번째 당첨!", "직원에게 보여주세요", 512)
        self.assertEqual(block.getpixel((2, 2)), 0)  # 검은 띠

    def test_winner_slip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_cfg(tmp)
            slip = imaging.make_winner_slip(cfg, 50, datetime(2026, 11, 27, 15, 30), event_name="돌잔치")
            self.assertEqual((slip.mode, slip.width), ("1", 512))
            self.assertLess(slip.height, 512)  # 사진 영수증보다 짧은 한 장
            col = [slip.getpixel((256, y)) for y in range(slip.height)]
            self.assertGreater(col.count(0), 40)  # 검은 띠
            self.assertEqual(slip.getpixel((3, 3)), 0)  # 점선 테두리
            receipt = imaging.make_receipt([photo()], cfg)
            joined = imaging.join_for_preview(receipt, slip)
            self.assertGreater(joined.height, receipt.height + slip.height)  # 사이에 자르는 곳 선

    def test_layout_sizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for layout, (shots, cols) in config.LAYOUTS.items():
                cfg = make_cfg(tmp, layout=layout)
                area = imaging.compose_photos([photo()] * shots, cfg, 512)
                cell_w, cell_h, gap, height = imaging.photo_area_size(512, shots, cols, (4, 3))
                self.assertEqual(area.size, (512, height), layout)
                rows = -(-shots // cols)
                self.assertEqual(height, rows * cell_h + (rows - 1) * gap)
            self.assertEqual(imaging.photo_area_size(512, 1, 1, (4, 3))[:2], (512, 384))
            self.assertLess(imaging.photo_area_size(512, 4, 2, (4, 3))[0], 256)

    def test_frame_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = Image.new("RGBA", (400, 300), (0, 0, 0, 255))  # 검은 테두리
            frame.paste((0, 0, 0, 0), (40, 40, 360, 260))          # 가운데는 투명
            path = Path(tmp) / "frame.png"
            frame.save(path)
            white = Image.new("RGB", (640, 480), (255, 255, 255))
            cfg = make_cfg(tmp, frame=str(path), gamma=1.0, sharpen="off")
            area = imaging.compose_photos([white], cfg, 512)
            self.assertEqual(area.getpixel((3, 3)), 0)        # 테두리는 검정
            self.assertEqual(area.getpixel((256, 192)), 255)  # 가운데는 사진 (흰색)


# ---------- ESC/POS ----------

class EscPosTest(unittest.TestCase):
    def test_raster_bits(self):
        img = Image.new("1", (16, 2), 255)
        img.putpixel((0, 0), 0)    # 첫 줄 첫 점 검정
        img.putpixel((15, 1), 0)   # 둘째 줄 마지막 점 검정
        job = printers.build_job(img, cut=False, feed_lines=0)
        self.assertTrue(job.startswith(ESC + b"@"))
        self.assertEqual(job[2:10], GS + b"v0\x00" + bytes((2, 0, 2, 0)))
        self.assertEqual(job[10:], bytes((0x80, 0x00, 0x00, 0x01)))

    def test_chunks_feed_and_cut(self):
        img = Image.new("1", (512, 600), 255)
        job = printers.build_job(img, cut=True, feed_lines=4)
        rows = [job[i + 6] | job[i + 7] << 8 for i in range(len(job)) if job[i:i + 3] == GS + b"v0"]
        self.assertEqual(rows, [256, 256, 88])
        self.assertTrue(job.endswith(ESC + b"d\x04" + GS + b"V\x01"))
        self.assertNotIn(GS + b"V", printers.build_job(img, cut=False, feed_lines=4))

    def test_width_padded_to_8(self):
        img = Image.new("1", (500, 1), 0)  # 전부 검정
        job = printers.build_job(img, cut=False, feed_lines=0)
        self.assertEqual(job[6:8], bytes((63, 0)))  # 504점 = 63바이트
        data = job[10:]
        self.assertEqual(data[:62], b"\xff" * 62)
        self.assertEqual(data[62], 0xF0)  # 마지막 4점은 흰색으로 채움


# ---------- 프린터 ----------

class FakeWinSpool:
    def __init__(self, names=("Microsoft Print to PDF", "BIXOLON SRP-350III"), status=0):
        self.names = list(names)
        self.calls = []
        self._status = status

    def list_printers(self):
        return self.names

    def open(self, name):
        self.calls.append(("open", name))
        return "H"

    def start_doc(self, h, doc, datatype):
        self.calls.append(("start_doc", datatype))

    def start_page(self, h):
        self.calls.append(("start_page",))

    def write(self, h, data):
        self.calls.append(("write", data))
        return len(data)

    def end_page(self, h):
        self.calls.append(("end_page",))

    def end_doc(self, h):
        self.calls.append(("end_doc",))

    def close(self, h):
        self.calls.append(("close",))

    def status(self, name):
        return {"status": self._status, "attributes": 0, "jobs": 0}


class PrinterTest(unittest.TestCase):
    def test_windows_raw_sequence(self):
        api = FakeWinSpool()
        p = printers.WindowsPrinter("BIXOLON SRP-350III", api)
        self.assertTrue(p.send(b"\x1b@hello"))
        self.assertEqual([c[0] for c in api.calls],
                         ["open", "start_doc", "start_page", "write", "end_page", "end_doc", "close"])
        self.assertEqual(api.calls[1], ("start_doc", "RAW"))
        self.assertEqual(api.calls[3], ("write", b"\x1b@hello"))

    def test_windows_status_messages(self):
        self.assertTrue(printers.WindowsPrinter("B", FakeWinSpool()).status()["ok"])
        paper_out = printers.WindowsPrinter("B", FakeWinSpool(status=0x10)).status()
        self.assertFalse(paper_out["ok"])
        self.assertIn("용지", paper_out["message"])

    def test_choose_windows(self):
        api = FakeWinSpool()
        auto = printers.choose_printer(config.DEFAULTS["printer"], os_name="nt", winspool=api)
        self.assertEqual((auto.kind, auto.name), ("windows", "BIXOLON SRP-350III"))
        named = dict(config.DEFAULTS["printer"], name="microsoft print to pdf")
        self.assertEqual(printers.choose_printer(named, os_name="nt", winspool=api).name, "Microsoft Print to PDF")
        missing = dict(config.DEFAULTS["printer"], name="없는 프린터")
        self.assertEqual(printers.choose_printer(missing, os_name="nt", winspool=api).kind, "preview")
        none = printers.choose_printer(config.DEFAULTS["printer"], os_name="nt", winspool=FakeWinSpool(names=[]))
        self.assertEqual(none.kind, "preview")

    def test_choose_linux_usb(self):
        pcfg = config.DEFAULTS["printer"]
        found = printers.choose_printer(pcfg, os_name="posix", exists=lambda p: p == "/dev/usb/lp0",
                                        writable=lambda p: True, usb_glob=lambda _: ["/dev/usb/lp0"])
        self.assertEqual(found.kind, "usb")
        no_perm = printers.choose_printer(pcfg, os_name="posix", exists=lambda p: True,
                                          writable=lambda p: False, usb_glob=lambda _: [])
        self.assertEqual(no_perm.kind, "preview")
        self.assertIn("권한", no_perm.status()["message"])
        absent = printers.choose_printer(pcfg, os_name="posix", exists=lambda p: False, usb_glob=lambda _: [])
        self.assertEqual(absent.kind, "preview")

    def test_choose_network_and_none(self):
        net = printers.choose_printer(dict(config.DEFAULTS["printer"], host="192.168.0.50"), os_name="nt",
                                      winspool=FakeWinSpool())
        self.assertEqual(net.kind, "network")
        off = printers.choose_printer(dict(config.DEFAULTS["printer"], type="none"))
        self.assertEqual(off.kind, "preview")

    def test_network_send(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        got = []

        def accept():
            conn, _ = srv.accept()
            with conn:
                chunks = []
                while True:
                    b = conn.recv(65536)
                    if not b:
                        break
                    chunks.append(b)
                got.append(b"".join(chunks))

        t = threading.Thread(target=accept)
        t.start()
        job = printers.build_job(Image.new("1", (512, 300), 0))
        printers.NetworkPrinter("127.0.0.1", srv.getsockname()[1], timeout=5).send(job)
        t.join(5)
        srv.close()
        self.assertEqual(got, [job])

    def test_timeout(self):
        with self.assertRaises(printers.PrinterError):
            printers._with_timeout(lambda: threading.Event().wait(5), 0.2)


# ---------- 기록 ----------

class StatsTest(unittest.TestCase):
    def test_numbers_events_prints_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            stats = Stats(Path(tmp) / "booth.db", now=lambda: datetime(2026, 11, 26, 15, 0))
            try:
                first = stats.current_event()
                self.assertEqual(first["name"], "2026.11.26 행사")
                for i, layout in enumerate(("1", "4v", "4grid"), start=1):
                    eid, n = stats.next_number()
                    self.assertEqual(n, i)
                    stats.add_shot(f"s{i}", eid, n, layout, winner=(n == 2))
                stats.add_print("s1")
                stats.add_print("s1")  # 다시 출력
                stats.add_print("없는사진")
                s = stats.summary()
                self.assertEqual((s["shots"], s["prints"]), (3, 2))
                self.assertEqual([w["number"] for w in s["winners"]], [2])

                path = stats.export_csv(first["id"], Path(tmp) / "exports")
                raw = path.read_bytes()
                self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # 엑셀용 BOM
                rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
                self.assertEqual(rows[2], ["번호", "시간", "사진 번호", "구성", "출력 횟수", "당첨"])
                self.assertEqual(rows[3][3:], ["1컷", "2", ""])
                self.assertEqual(rows[4][3:], ["4컷 세로", "0", "당첨"])

                stats.new_event("두 번째 행사")
                self.assertEqual(stats.next_number()[1], 1)  # 새 행사는 1번부터
                self.assertEqual([e["name"] for e in stats.events()], ["두 번째 행사", "2026.11.26 행사"])
            finally:
                stats.close()


# ---------- 서버 API ----------

class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)
        self.printer = RecordingPrinter()
        self.booth = Booth(self.cfg, printer=self.printer)
        self.server = make_server(self.booth, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.token = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.booth.stats.close()
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            res = conn.getresponse()
            data = res.read()
            return res.status, res.getheader("Content-Type", ""), data
        finally:
            conn.close()

    def post(self, path, body, ctype="application/json", booth_header=True, admin=False):
        headers = {"Content-Type": ctype}
        if booth_header:
            headers["X-Booth"] = "1"
        if admin:
            headers["X-Admin-Token"] = self.login()
        if isinstance(body, dict):
            body = json.dumps(body)
        status, rtype, data = self.request("POST", path, body, headers)
        return status, (json.loads(data or b"{}") if "json" in rtype else data)

    def login(self):
        if self.token is None:
            status, res = self.post("/api/admin/login", {"pin": "0000"})
            self.assertEqual(status, 200)
            self.token = res["token"]
        return self.token

    def get_admin(self, path):
        status, _, data = self.request("GET", path, headers={"X-Admin-Token": self.login()})
        return status, json.loads(data)

    def shoot_json(self, n):
        return self.post("/api/shoot", {"images": [base64.b64encode(jpeg_bytes()).decode()] * n})

    # --- 촬영·출력 ---

    def test_pages(self):
        status, ctype, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("영수증 사진기".encode(), data)
        for asset in ("/static/app.js", "/static/admin.js"):
            status, ctype, _ = self.request("GET", asset)
            self.assertEqual((status, ctype.split(";")[0]), (200, "text/javascript"), asset)
        st = json.loads(self.request("GET", "/api/status")[2])
        self.assertEqual(st["screen"]["ratio"], [4, 3])
        self.assertEqual(st["screen"]["title"], "PHOTO BOOTH")
        self.assertEqual(st["screen"]["shots"], 1)
        self.assertTrue(st["printer"]["ok"])

    def test_shoot_and_print(self):
        status, shot = self.post("/api/shoot", jpeg_bytes(), "image/jpeg")
        self.assertEqual(status, 200, shot)
        self.assertEqual((shot["number"], shot["winner"]), (1, False))
        original, receipt = self.booth.files(shot["id"])
        self.assertTrue(original.is_file())
        self.assertTrue(receipt.is_file())
        status, ctype, data = self.request("GET", shot["receipt"])
        self.assertEqual((status, ctype), (200, "image/png"))
        self.assertEqual(Image.open(io.BytesIO(data)).width, 512)

        status, result = self.post("/api/print", {"id": shot["id"]})
        self.assertEqual(status, 200, result)
        self.assertTrue(result["printed"])
        self.assertTrue(self.printer.jobs[0].startswith(ESC + b"@"))
        self.post("/api/print", {"id": shot["id"]})  # 같은 사진 다시 출력
        self.assertEqual(len(self.printer.jobs), 2)
        s = self.booth.stats.summary()
        self.assertEqual((s["shots"], s["prints"]), (1, 2))  # 다시 출력은 촬영 수에 안 셈

    def test_png_upload_saved_as_jpeg(self):
        status, shot = self.post("/api/shoot", png_bytes(Image.new("RGB", (320, 240), (10, 200, 10))), "image/png")
        self.assertEqual(status, 200)
        with Image.open(self.booth.files(shot["id"])[0]) as img:
            self.assertEqual(img.format, "JPEG")

    def test_multi_shot(self):
        self.booth.save_settings({"layout": "4v"})
        self.assertEqual(self.shoot_json(3)[0], 400)  # 설정은 4컷인데 3장
        self.assertEqual(self.post("/api/shoot", jpeg_bytes(), "image/jpeg")[0], 400)
        status, shot = self.shoot_json(4)
        self.assertEqual(status, 200, shot)
        folder = self.booth.files(shot["id"])[0].parent
        self.assertEqual(sorted(p.name[-6:] for p in folder.glob(f"{shot['id']}-?.jpg")),
                         ["-1.jpg", "-2.jpg", "-3.jpg", "-4.jpg"])
        self.assertEqual(self.request("GET", f"/photos/{shot['id']}-3.jpg")[0], 200)
        self.assertEqual(self.post("/api/shoot", {"images": ["@@@"]})[0], 400)

    def test_winner(self):
        self.booth.save_settings({"winner_numbers": "2"})
        _, first = self.shoot_json(1)
        self.assertEqual((first["winner"], first["winner_slip"]), (False, ""))
        self.assertFalse(self.booth.slip_file(first["id"]).exists())
        status, shot = self.shoot_json(1)
        self.assertEqual((shot["number"], shot["winner"]), (2, True))
        self.assertEqual(shot["winner_title"], "축하합니다! 2번째 당첨!")
        self.assertTrue(self.booth.slip_file(shot["id"]).is_file())
        status, ctype, _ = self.request("GET", shot["winner_slip"])
        self.assertEqual((status, ctype), (200, "image/png"))
        self.assertFalse(self.shoot_json(1)[1]["winner"])

        _, res = self.post("/api/print", {"id": first["id"]})
        self.assertFalse(res["winner_slip"])
        self.assertEqual(self.printer.jobs[-1].count(GS + b"V"), 1)  # 당첨 아니면 한 장
        _, res = self.post("/api/print", {"id": shot["id"]})
        self.assertTrue(res["winner_slip"])
        job = self.printer.jobs[-1]
        self.assertEqual(job.count(ESC + b"@"), 2)  # 사진 영수증 + 당첨 영수증
        self.assertEqual(job.count(GS + b"V"), 2)   # 각각 자름
        _, res = self.post("/api/print", {"id": shot["id"]})  # 같은 사진 다시 출력
        self.assertFalse(res["winner_slip"])
        self.assertEqual(self.printer.jobs[-1].count(GS + b"V"), 1)  # 당첨 영수증은 두 번 안 나옴

    def test_rejects(self):
        self.assertEqual(self.post("/api/shoot", jpeg_bytes(), "image/jpeg", booth_header=False)[0], 403)
        self.assertEqual(self.post("/api/shoot", b"not an image", "image/jpeg")[0], 400)
        self.assertEqual(self.post("/api/shoot", b"", "image/jpeg")[0], 400)
        self.assertEqual(self.post("/api/print", {"id": "../../etc/passwd"})[0], 400)
        self.assertEqual(self.post("/api/print", {"id": "20260101-000000-abcd"})[0], 404)
        self.assertEqual(self.post("/api/print", b"{broken")[0], 400)
        self.assertEqual(self.post("/api/nothing", b"{}")[0], 404)

    def test_busy(self):
        self.booth.shoot_lock.acquire()
        try:
            self.assertEqual(self.post("/api/shoot", jpeg_bytes(), "image/jpeg")[0], 409)
        finally:
            self.booth.shoot_lock.release()

    def test_path_traversal_blocked(self):
        for path in ("/static/../server.py", "/static/%2e%2e/server.py", "/photos/../config.json",
                     "/photos/20260101-000000-abcd.jpg/../../x", "/static/../../run.py",
                     "/assets/../booth.db", "/assets/other.png"):
            self.assertEqual(self.request("GET", path)[0], 404, path)

    def test_too_large(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(b"POST /api/shoot HTTP/1.1\r\nHost: x\r\nX-Booth: 1\r\nContent-Length: 99999999\r\n\r\n")
            head = s.recv(1024)
        self.assertIn(b" 413 ", head)

    def test_print_error_reported(self):
        class Broken(RecordingPrinter):
            def send(self, data):
                raise printers.PrinterError("용지가 없어요")

        self.booth.printer = Broken()
        _, shot = self.post("/api/shoot", jpeg_bytes(), "image/jpeg")
        status, result = self.post("/api/print", {"id": shot["id"]})
        self.assertEqual(status, 503)
        self.assertIn("용지", result["error"])
        self.assertIn("용지", json.loads(self.request("GET", "/api/status")[2])["last_error"])
        self.assertEqual(self.booth.stats.summary()["prints"], 0)

    # --- 설정 화면 ---

    def test_admin_auth(self):
        self.assertEqual(self.post("/api/admin/login", {"pin": "1234"})[0], 401)
        self.assertEqual(self.request("GET", "/api/admin/settings")[0], 401)
        self.assertEqual(self.request("GET", "/api/admin/stats", headers={"X-Admin-Token": "nope"})[0], 401)
        self.assertEqual(self.post("/api/admin/settings", {"settings": {"countdown": 1}})[0], 401)
        status, res = self.get_admin("/api/admin/settings")
        self.assertEqual(status, 200)
        self.assertNotIn("admin_pin", res["settings"])
        self.assertIn("4grid", res["layouts"])

    def test_admin_save_applies_now(self):
        status, res = self.post("/api/admin/settings", {"settings": {
            "countdown": 5, "layout": "4grid", "texts": [{"text": "환영", "position": "top", "size": "large"}],
            "admin_pin": "4321"}}, admin=True)
        self.assertEqual(status, 200, res)
        screen = json.loads(self.request("GET", "/api/status")[2])["screen"]
        self.assertEqual((screen["countdown"], screen["shots"], screen["title"]), (5, 4, "환영"))
        on_disk = json.loads(Path(self.cfg["_path"]).read_text(encoding="utf-8"))
        self.assertEqual((on_disk["countdown"], on_disk["admin_pin"]), (5, "4321"))
        self.assertEqual(self.post("/api/admin/login", {"pin": "4321"})[0], 200)
        status, res = self.post("/api/admin/settings", {"settings": {"gamma": 9}}, admin=True)
        self.assertEqual(status, 400)
        self.assertIn("gamma", res["error"])

    def test_admin_upload(self):
        status, res = self.post("/api/admin/upload?slot=logo_top", b"not an image", "image/png", admin=True)
        self.assertEqual(status, 400)
        self.assertEqual(self.post("/api/admin/upload?slot=../x", png_bytes(Image.new("RGB", (10, 10))),
                                   "image/png", admin=True)[0], 400)
        logo = png_bytes(Image.new("RGBA", (300, 100), (0, 0, 0, 255)))
        status, res = self.post("/api/admin/upload?slot=logo_top", logo, "image/png", admin=True)
        self.assertEqual(status, 200, res)
        self.assertTrue(res["assets"]["logo_top"])
        self.assertEqual(self.request("GET", "/assets/logo_top.png")[0], 200)
        _, shot = self.post("/api/shoot", jpeg_bytes(), "image/jpeg")
        kinds = [k for k, _ in imaging.receipt_blocks([photo()], self.booth.cfg)]
        self.assertEqual(kinds[0], "logo_top")
        status, res = self.post("/api/admin/upload?slot=logo_top", b"", "image/png", admin=True)  # 지우기
        self.assertFalse(res["assets"]["logo_top"])
        self.assertEqual(self.request("GET", "/assets/logo_top.png")[0], 404)

    def test_admin_preview_and_test_print(self):
        img = base64.b64encode(jpeg_bytes()).decode()
        status, data = self.post("/api/admin/preview", {"settings": {"dither": "halftone", "layout": "4v"},
                                                        "images": [img], "winner": True}, admin=True)
        self.assertEqual(status, 200)
        receipt = Image.open(io.BytesIO(data))
        self.assertEqual(receipt.width, 512)
        self.assertEqual(self.booth.cfg["dither"], "smooth")  # 미리보기는 저장 안 함
        _, plain = self.post("/api/admin/preview", {"settings": {"dither": "halftone", "layout": "4v"},
                                                    "images": [img]}, admin=True)
        self.assertGreater(receipt.height, Image.open(io.BytesIO(plain)).height)  # 당첨이면 아래에 한 장 더
        status, res = self.post("/api/admin/preview", {"settings": {}}, admin=True)  # 사진 없으면 시험용 그림
        self.assertEqual(status, 200)
        status, res = self.post("/api/admin/test-print", {"settings": {}, "images": [img]}, admin=True)
        self.assertEqual((status, res["printed"]), (200, True))
        self.assertEqual(len(self.printer.jobs), 1)
        self.post("/api/admin/test-print", {"settings": {}, "images": [img], "winner": True}, admin=True)
        self.assertEqual(self.printer.jobs[-1].count(GS + b"V"), 2)
        s = self.booth.stats.summary()
        self.assertEqual((s["shots"], s["prints"]), (0, 0))  # 테스트 출력은 기록 안 함

    def test_admin_stats_new_event_export(self):
        self.booth.save_settings({"winner_numbers": [1]})
        self.post("/api/shoot", jpeg_bytes(), "image/jpeg")
        status, res = self.get_admin("/api/admin/stats")
        self.assertEqual((res["current"]["shots"], len(res["current"]["winners"])), (1, 1))
        status, res = self.post("/api/admin/export", {}, admin=True)
        self.assertEqual(status, 200)
        self.assertTrue(Path(res["path"]).is_file())
        status, res = self.post("/api/admin/new-event", {"name": "돌잔치"}, admin=True)
        self.assertEqual((res["current"]["name"], res["current"]["shots"]), ("돌잔치", 0))
        self.assertEqual(len(res["events"]), 2)
        self.assertEqual(self.shoot_json(1)[1]["number"], 1)
        self.assertEqual(self.post("/api/admin/export", {"event_id": 999}, admin=True)[0], 404)


@unittest.skipUnless(shutil.which("openssl"), "openssl 없음")
class TlsTest(unittest.TestCase):
    """아이패드용 https: 인증서 만들기와 https 서버."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cert_dir = Path(cls.tmp.name) / "certs"
        cls.certs = tls.ensure_certs(cls.cert_dir, ips=["192.168.0.5"])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_certs_reused_then_renewed_for_new_ip(self):
        self.assertIn("192.168.0.5", self.certs.ips)
        self.assertIn("127.0.0.1", self.certs.ips)
        self.assertIn(tls.HOTSPOT_IP, self.certs.ips)
        ca = self.certs.ca.read_bytes()
        leaf = self.certs.cert.read_bytes()
        again = tls.ensure_certs(self.cert_dir, ips=["192.168.0.5"])
        self.assertEqual(again.cert.read_bytes(), leaf)       # 같은 주소면 그대로 씀
        moved = tls.ensure_certs(self.cert_dir, ips=["172.16.3.9"])
        self.assertNotEqual(moved.cert.read_bytes(), leaf)    # 주소가 바뀌면 서버 인증서만 새로
        self.assertEqual(moved.ca.read_bytes(), ca)           # CA는 그대로 (아이패드에 다시 설치 안 해도 됨)
        self.assertIn("172.16.3.9", moved.ips)
        if os.name != "nt":
            self.assertEqual(moved.key.stat().st_mode & 0o077, 0)

    def test_https_server(self):
        certs = tls.ensure_certs(self.cert_dir, ips=["192.168.0.5"])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        booth = Booth(make_cfg(tmp.name), printer=RecordingPrinter())
        self.addCleanup(booth.stats.close)
        server = make_server(booth, "127.0.0.1", 0, tls.server_context(certs), certs.ca)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def get(path, ctx):
            conn = HTTPSConnection("127.0.0.1", port, timeout=10, context=ctx)
            try:
                conn.request("GET", path)
                res = conn.getresponse()
                return res.status, res.getheader("Content-Type", ""), res.read()
            finally:
                conn.close()

        # CA를 믿지 않는 기기 (아이패드에 아직 설치 안 한 상태): 연결이 거부돼도 서버는 계속 돎
        with self.assertRaises(ssl.SSLError):
            get("/api/status", ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))  # 믿는 CA 없음
        # 평문 http로 들어와도 끊기만 하고 서버는 멈추지 않음
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
            raw.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            try:
                raw.recv(100)
            except ConnectionError:
                pass

        trusted = ssl.create_default_context(cafile=str(certs.ca))  # IP 주소까지 확인함
        status, _, data = get("/api/status", trusted)
        self.assertEqual(status, 200)
        self.assertIn("screen", json.loads(data))
        status, ctype, data = get("/booth-ca.crt", trusted)
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "application/x-x509-ca-cert")
        self.assertEqual(data, certs.ca.read_bytes())

    def test_no_ca_route_on_plain_server(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        booth = Booth(make_cfg(tmp.name), printer=RecordingPrinter())
        self.addCleanup(booth.stats.close)
        server = make_server(booth, "127.0.0.1", 0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        conn.request("GET", "/booth-ca.crt")
        self.assertEqual(conn.getresponse().status, 404)
        conn.close()


class PreviewModeTest(unittest.TestCase):
    def test_preview_does_not_print(self):
        with tempfile.TemporaryDirectory() as tmp:
            booth = Booth(make_cfg(tmp, printer={"type": "none"}))
            try:
                shot = booth.shoot([jpeg_bytes()])
                self.assertFalse(booth.print(shot["id"])["printed"])
                self.assertEqual(booth.stats.summary()["prints"], 0)
                with self.assertRaises(BoothError):
                    booth.print("nope")
            finally:
                booth.stats.close()


if __name__ == "__main__":
    unittest.main()
