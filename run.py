"""영수증 사진기 실행.

  python3 run.py                        서버를 켜고 브라우저로 화면을 엶
  python3 run.py --kiosk                행사용 전체화면 (윈도우는 kiosk.bat)
  python3 run.py --print-file 사진.jpg   사진 한 장으로 영수증을 만들어 바로 출력 (밝기 맞출 때)
  python3 run.py --list-printers        연결된 프린터 이름 보기
"""
import argparse
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from booth import config


def find_kiosk_browser():
    """(종류, 실행 파일). 윈도우는 엣지 → 크롬, 리눅스는 크롬·크로미움 → 파이어폭스."""
    if os.name == "nt":
        bases = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData")]
        bases = [Path(b) for b in bases if b]
        for kind, rel in (("edge", "Microsoft/Edge/Application/msedge.exe"),
                          ("chrome", "Google/Chrome/Application/chrome.exe")):
            for base in bases:
                if (base / rel).is_file():
                    return kind, str(base / rel)
        return None
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        exe = shutil.which(name)
        if exe:
            return "chrome", exe
    exe = shutil.which("firefox")
    return ("firefox", exe) if exe else None


def open_kiosk(url, profile_dir):
    """전용 프로필로 전체화면을 띄운다. 카메라 권한은 이 프로필에 기억됨."""
    found = find_kiosk_browser()
    if not found:
        print("[안내] 전체화면용 브라우저(엣지·크롬·파이어폭스)를 찾지 못해서 기본 브라우저로 엽니다.")
        webbrowser.open(url)
        return
    kind, exe = found
    profile_dir.mkdir(parents=True, exist_ok=True)
    if kind == "firefox":
        args = [exe, "--new-instance", "--profile", str(profile_dir), "--kiosk", url]
    else:
        args = [exe, "--kiosk", url, f"--user-data-dir={profile_dir}", "--no-first-run",
                "--no-default-browser-check", "--overscroll-history-navigation=0", "--disable-pinch"]
        if kind == "edge":
            args.append("--edge-kiosk-type=fullscreen")
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("  전체화면을 끄려면 Alt+F4")


def main():
    parser = argparse.ArgumentParser(description="영수증 사진기")
    parser.add_argument("--kiosk", action="store_true", help="행사용 전체화면으로 열기")
    parser.add_argument("--print-file", metavar="사진", help="사진 한 장으로 영수증을 만들어 출력하고 끝냄")
    parser.add_argument("--list-printers", action="store_true", help="연결된 프린터 이름을 보여주고 끝냄")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--config", help="설정 파일 (기본: config.json)")
    parser.add_argument("--no-browser", action="store_true", help="브라우저를 열지 않음")
    args = parser.parse_args()

    try:
        cfg = config.load(args.config)
    except config.ConfigError as e:
        print(f"[설정 오류] {e}")
        sys.exit(1)
    try:
        from booth import printer as printers
        from booth.server import Booth, BoothError, make_server
    except ImportError as e:
        print(f"[오류] 필요한 패키지가 없어요: {e}")
        print("  윈도우: run.bat으로 실행하면 자동으로 설치해요.")
        print("  리눅스: sudo apt install python3-pil")
        sys.exit(1)

    if args.list_printers:
        try:
            names = printers.list_printers()
        except printers.PrinterError as e:
            names = []
            print(f"[오류] {e}")
        print("연결된 프린터:" if names else "연결된 프린터가 없어요.")
        for name in names:
            print(f"  - {name}")
        chosen = printers.choose_printer(cfg["printer"])
        print(f"\n지금 설정으로 쓸 프린터: {chosen.label}")
        message = chosen.status().get("message")
        if message:
            print(f"  ({message})")
        return

    booth = Booth(cfg)
    if booth.fonts.warning:
        print(f"[안내] {booth.fonts.warning}")

    if args.print_file:
        try:
            data = Path(args.print_file).read_bytes()
        except OSError as e:
            print(f"[오류] 사진을 열 수 없어요: {e}")
            sys.exit(1)
        try:
            shot = booth.shoot([data] * cfg["_shots"])  # 여러 컷 설정이면 같은 사진을 칸마다 넣음
            print(f"영수증 이미지: {booth.files(shot['id'])[1]}")
            print(f"프린터: {booth.printer.label}")
            result = booth.print(shot["id"])
        except BoothError as e:
            print(f"[오류] {e.message}")
            sys.exit(1)
        print("출력했어요." if result["printed"] else "미리보기 모드라 출력하지 않았어요 (이미지만 만들었어요).")
        return

    try:
        server = make_server(booth, "127.0.0.1", args.port)
    except OSError as e:
        print(f"\n[오류] {args.port}번 포트를 쓸 수 없어요: {e}")
        print("  이미 프로그램이 켜져 있지 않은지 확인하거나, 다른 포트로 실행하세요. 예) run.bat --port 8101")
        sys.exit(1)
    url = f"http://127.0.0.1:{args.port}"
    status = booth.printer.status()
    print("=" * 60)
    print(" 영수증 사진기가 실행되었어요.")
    print(f"  화면 주소: {url}")
    print(f"  프린터:    {booth.printer.label}")
    if status.get("message"):
        print(f"             ({status['message']})")
    print(f"  사진 저장: {booth.photo_dir}")
    print("  설정 화면: 화면 왼쪽 위 구석을 3초 누르기 (또는 F2)")
    print("  끄려면 이 창에서 Ctrl+C")
    print("=" * 60)
    sys.stdout.flush()
    if args.kiosk:
        open_kiosk(url, Path(cfg["_data_dir"]) / "browser-profile")
    elif not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n종료합니다.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
