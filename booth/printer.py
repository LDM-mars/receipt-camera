"""ESC/POS 명령 만들기와 프린터로 보내기.

보내는 곳: 윈도우 프린터(드라이버, RAW 전송) / 리눅스 USB(/dev/usb/lp0) / 네트워크(IP:9100) / 미리보기(안 보냄)
"""
import glob
import os
import socket
import threading

from PIL import Image

ESC = b"\x1b"
GS = b"\x1d"
_INVERT = bytes(255 - i for i in range(256))
BIXOLON_HINTS = ("BIXOLON", "SRP")


class PrinterError(Exception):
    pass


# ---------- ESC/POS ----------

def to_print_image(img):
    """1비트로 바꾸고 폭을 8점 단위로 맞춘다 (오른쪽을 흰색으로 채움)."""
    if img.mode != "1":
        img = img.convert("1")
    pad = (-img.width) % 8
    if pad:
        canvas = Image.new("1", (img.width + pad, img.height), 255)
        canvas.paste(img, (0, 0))
        img = canvas
    return img


def build_job(img, cut=True, feed_lines=4, chunk_rows=256):
    """초기화 → 이미지(GS v 0, chunk_rows줄씩) → 종이 밀기 → 부분 컷."""
    img = to_print_image(img)
    width_bytes = img.width // 8
    data = img.tobytes().translate(_INVERT)  # Pillow는 1=흰색, 프린터는 1=검은 점
    out = bytearray(ESC + b"@")
    for y in range(0, img.height, chunk_rows):
        rows = min(chunk_rows, img.height - y)
        out += GS + b"v0\x00" + bytes((width_bytes & 0xFF, width_bytes >> 8, rows & 0xFF, rows >> 8))
        out += data[y * width_bytes:(y + rows) * width_bytes]
    if feed_lines:
        out += ESC + b"d" + bytes((feed_lines,))
    if cut:
        out += GS + b"V\x01"
    return bytes(out)


def _with_timeout(fn, timeout):
    """프린터가 멈춰도 프로그램 전체가 멈추지 않게 별도 스레드에서 보낸다."""
    result = {}

    def run():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001  (스레드 밖으로 전달)
            result["error"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise PrinterError(f"프린터가 {int(timeout)}초 동안 응답이 없어요. 용지와 전원을 확인하세요.")
    err = result.get("error")
    if isinstance(err, PrinterError):
        raise err
    if err is not None:
        raise PrinterError(f"출력하지 못했어요: {err}")


# ---------- 보내는 곳 ----------

class PreviewPrinter:
    """프린터가 없을 때. 영수증 이미지만 만들고 출력은 하지 않는다."""
    kind = "preview"

    def __init__(self, reason=""):
        self.reason = reason or "프린터가 없어서 화면에만 보여줘요"
        self.label = "미리보기 모드 (프린터 없음)"

    def send(self, data):
        return False

    def status(self):
        return {"kind": self.kind, "ok": True, "label": self.label, "message": self.reason}


class UsbPrinter:
    kind = "usb"

    def __init__(self, device, timeout=20):
        self.device = device
        self.timeout = timeout
        self.label = f"USB 프린터 ({device})"

    def send(self, data):
        def write():
            with open(self.device, "wb", buffering=0) as f:
                f.write(data)
        _with_timeout(write, self.timeout)
        return True

    def status(self):
        if not os.path.exists(self.device):
            return {"kind": self.kind, "ok": False, "label": self.label,
                    "message": "프린터 연결이 끊겼어요 (전원·케이블 확인)"}
        if not os.access(self.device, os.W_OK):
            return {"kind": self.kind, "ok": False, "label": self.label,
                    "message": f"{self.device}에 쓸 권한이 없어요"}
        return {"kind": self.kind, "ok": True, "label": self.label, "message": ""}


class NetworkPrinter:
    kind = "network"

    def __init__(self, host, port=9100, timeout=20):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.label = f"네트워크 프린터 ({host}:{port})"

    def send(self, data):
        def run():
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as s:
                s.sendall(data)
        _with_timeout(run, self.timeout + 1)
        return True

    def status(self):
        return {"kind": self.kind, "ok": True, "label": self.label, "message": ""}


# 윈도우 프린터 상태값 (PRINTER_INFO_2.Status)
_WIN_STATUS = (
    (0x00000010, "용지가 없어요"),
    (0x00000008, "용지가 걸렸어요"),
    (0x00400000, "덮개가 열려 있어요"),
    (0x00000080, "프린터가 꺼져 있거나 연결이 끊겼어요"),
    (0x00000001, "윈도우에서 인쇄가 일시 중지돼 있어요"),
    (0x00100000, "프린터를 확인해 주세요"),
    (0x00000002, "프린터 오류"),
)
_WIN_ATTR_WORK_OFFLINE = 0x00000400


def describe_windows_status(status, attributes, jobs):
    problems = [text for flag, text in _WIN_STATUS if status & flag]
    if attributes & _WIN_ATTR_WORK_OFFLINE and not problems:
        problems.append("프린터가 오프라인이에요 (전원·케이블 확인)")
    if jobs >= 3:
        problems.append(f"출력 대기 {jobs}건")
    return ", ".join(problems)


class WindowsPrinter:
    """윈도우 프린터 드라이버를 거쳐 ESC/POS 바이트를 그대로(RAW) 보낸다."""
    kind = "windows"

    def __init__(self, name, api=None, timeout=20):
        self.name = name
        self.api = api or WinSpool()
        self.timeout = timeout
        self.label = f"윈도우 프린터 ({name})"

    def send(self, data):
        _with_timeout(lambda: self._send(data), self.timeout)
        return True

    def _send(self, data):
        api = self.api
        handle = api.open(self.name)
        try:
            api.start_doc(handle, "Receipt Camera", "RAW")
            try:
                api.start_page(handle)
                written = api.write(handle, data)
                api.end_page(handle)
            finally:
                api.end_doc(handle)
        finally:
            api.close(handle)
        if written != len(data):
            raise PrinterError(f"프린터로 일부만 보냈어요 ({written}/{len(data)}바이트)")

    def status(self):
        try:
            st = self.api.status(self.name)
        except Exception as e:  # noqa: BLE001
            return {"kind": self.kind, "ok": False, "label": self.label, "message": f"프린터 상태를 읽지 못했어요: {e}"}
        message = describe_windows_status(st["status"], st["attributes"], st["jobs"])
        return {"kind": self.kind, "ok": not message, "label": self.label, "message": message}


class WinSpool:
    """winspool.drv를 ctypes로 부른다 (윈도우 전용, 추가 설치 없음)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt

        class DOC_INFO_1W(ctypes.Structure):
            _fields_ = [("pDocName", wt.LPWSTR), ("pOutputFile", wt.LPWSTR), ("pDatatype", wt.LPWSTR)]

        class PRINTER_INFO_4W(ctypes.Structure):
            _fields_ = [("pPrinterName", wt.LPWSTR), ("pServerName", wt.LPWSTR), ("Attributes", wt.DWORD)]

        class PRINTER_INFO_2W(ctypes.Structure):
            _fields_ = [
                ("pServerName", wt.LPWSTR), ("pPrinterName", wt.LPWSTR), ("pShareName", wt.LPWSTR),
                ("pPortName", wt.LPWSTR), ("pDriverName", wt.LPWSTR), ("pComment", wt.LPWSTR),
                ("pLocation", wt.LPWSTR), ("pDevMode", ctypes.c_void_p), ("pSepFile", wt.LPWSTR),
                ("pPrintProcessor", wt.LPWSTR), ("pDatatype", wt.LPWSTR), ("pParameters", wt.LPWSTR),
                ("pSecurityDescriptor", ctypes.c_void_p), ("Attributes", wt.DWORD), ("Priority", wt.DWORD),
                ("DefaultPriority", wt.DWORD), ("StartTime", wt.DWORD), ("UntilTime", wt.DWORD),
                ("Status", wt.DWORD), ("cJobs", wt.DWORD), ("AveragePPM", wt.DWORD),
            ]

        self._ct, self._wt = ctypes, wt
        self._DOC_INFO_1W, self._PI4, self._PI2 = DOC_INFO_1W, PRINTER_INFO_4W, PRINTER_INFO_2W
        dll = ctypes.WinDLL("winspool.drv", use_last_error=True)
        H, DW, P = wt.HANDLE, wt.DWORD, ctypes.POINTER

        def fn(name, argtypes, restype=wt.BOOL):
            f = getattr(dll, name)
            f.argtypes, f.restype = argtypes, restype
            return f

        self._open = fn("OpenPrinterW", [wt.LPWSTR, P(H), ctypes.c_void_p])
        self._start_doc = fn("StartDocPrinterW", [H, DW, P(DOC_INFO_1W)], DW)
        self._start_page = fn("StartPagePrinter", [H])
        self._write = fn("WritePrinter", [H, ctypes.c_void_p, DW, P(DW)])
        self._end_page = fn("EndPagePrinter", [H])
        self._end_doc = fn("EndDocPrinter", [H])
        self._close = fn("ClosePrinter", [H])
        self._enum = fn("EnumPrintersW", [DW, wt.LPWSTR, DW, ctypes.c_void_p, DW, P(DW), P(DW)])
        self._get = fn("GetPrinterW", [H, DW, ctypes.c_void_p, DW, P(DW)])

    def _fail(self, what):
        code = self._ct.get_last_error()
        if code == 1801:  # ERROR_INVALID_PRINTER_NAME
            raise PrinterError("프린터를 찾지 못했어요 (이름 확인: run.bat --list-printers)")
        raise PrinterError(f"{what} 실패 (윈도우 오류 {code}: {self._ct.FormatError(code).strip()})")

    def open(self, name):
        handle = self._wt.HANDLE()
        if not self._open(name, self._ct.byref(handle), None):
            self._fail("프린터 열기")
        return handle

    def start_doc(self, handle, doc_name, datatype):
        info = self._DOC_INFO_1W(doc_name, None, datatype)
        if not self._start_doc(handle, 1, self._ct.byref(info)):
            self._fail("인쇄 시작")

    def start_page(self, handle):
        if not self._start_page(handle):
            self._fail("페이지 시작")

    def write(self, handle, data):
        buf = self._ct.create_string_buffer(data, len(data))
        written = self._wt.DWORD(0)
        if not self._write(handle, buf, len(data), self._ct.byref(written)):
            self._fail("프린터로 보내기")
        return written.value

    def end_page(self, handle):
        self._end_page(handle)

    def end_doc(self, handle):
        self._end_doc(handle)

    def close(self, handle):
        self._close(handle)

    def list_printers(self):
        ct, DW = self._ct, self._wt.DWORD
        flags = 0x2 | 0x4  # PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
        needed, returned = DW(0), DW(0)
        self._enum(flags, None, 4, None, 0, ct.byref(needed), ct.byref(returned))
        if not needed.value:
            return []
        buf = ct.create_string_buffer(needed.value)
        if not self._enum(flags, None, 4, buf, needed, ct.byref(needed), ct.byref(returned)):
            self._fail("프린터 목록 읽기")
        items = ct.cast(buf, ct.POINTER(self._PI4))
        return [items[i].pPrinterName for i in range(returned.value)]

    def status(self, name):
        ct, DW = self._ct, self._wt.DWORD
        handle = self.open(name)
        try:
            needed = DW(0)
            self._get(handle, 2, None, 0, ct.byref(needed))
            buf = ct.create_string_buffer(max(needed.value, ct.sizeof(self._PI2)))
            if not self._get(handle, 2, buf, len(buf), ct.byref(needed)):
                self._fail("프린터 상태 읽기")
            info = ct.cast(buf, ct.POINTER(self._PI2)).contents
            return {"status": info.Status, "attributes": info.Attributes, "jobs": info.cJobs}
        finally:
            self.close(handle)


# ---------- 프린터 고르기 ----------

def list_printers(os_name=None, winspool=None):
    """윈도우는 설치된 프린터 이름, 리눅스는 USB 프린터 장치 목록."""
    if (os_name or os.name) == "nt":
        return (winspool or WinSpool()).list_printers()
    return sorted(glob.glob("/dev/usb/lp*"))


def choose_printer(pcfg, os_name=None, winspool=None,
                   exists=os.path.exists, writable=lambda p: os.access(p, os.W_OK), usb_glob=glob.glob):
    """설정(printer 항목)에 맞는 프린터를 고른다. 못 찾으면 이유를 담은 미리보기 모드."""
    os_name = os_name or os.name
    kind = pcfg.get("type", "auto")
    timeout = pcfg.get("timeout", 20)

    if kind == "none":
        return PreviewPrinter("설정에서 프린터를 껐어요 (printer.type = none)")

    # 직접 적은 설정이 먼저: 네트워크 주소
    if kind == "network" or (kind == "auto" and pcfg.get("host")):
        if not pcfg.get("host"):
            return PreviewPrinter("printer.host에 프린터 IP를 적어야 해요")
        return NetworkPrinter(pcfg["host"], pcfg.get("port", 9100), timeout)

    if kind == "windows" or (kind == "auto" and os_name == "nt"):
        if os_name != "nt":
            return PreviewPrinter("윈도우 프린터는 윈도우에서만 쓸 수 있어요")
        try:
            api = winspool or WinSpool()
            names = api.list_printers()
        except Exception as e:  # noqa: BLE001
            return PreviewPrinter(f"프린터 목록을 읽지 못했어요: {e}")
        want = pcfg.get("name", "")
        if want:
            match = next((n for n in names if n.lower() == want.lower()), None)
            if match:
                return WindowsPrinter(match, api, timeout)
            return PreviewPrinter(f"'{want}' 프린터를 찾지 못했어요 (이름 확인: run.bat --list-printers)")
        match = next((n for n in names if any(h in n.upper() for h in BIXOLON_HINTS)), None)
        if match:
            return WindowsPrinter(match, api, timeout)
        return PreviewPrinter("빅솔론 프린터가 설치돼 있지 않아요 (드라이버를 설치하면 자동으로 찾아요)")

    # 리눅스 USB
    device = pcfg.get("device") or "/dev/usb/lp0"
    candidates = [device] + ([d for d in sorted(usb_glob("/dev/usb/lp*")) if d != device] if kind == "auto" else [])
    found = [d for d in candidates if exists(d)]
    for d in found:
        if writable(d):
            return UsbPrinter(d, timeout)
    if found:
        return PreviewPrinter(f"{found[0]}에 쓸 권한이 없어요 ('sudo usermod -aG lp $USER' 후 다시 로그인)")
    return PreviewPrinter("USB 프린터가 연결돼 있지 않아요")
