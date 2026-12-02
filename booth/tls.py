"""아이패드 사파리용 HTTPS 인증서 (openssl 명령으로 만듦).

아이패드 사파리는 https 주소에서만 카메라를 켜 줌. 그래서 data/certs/ 에
  ca.crt, ca.key          이 사진기 전용 인증 기관(CA). 한 번 만들면 계속 씀
  server.crt, server.key  서버 인증서. 이 컴퓨터의 IP가 바뀌면 같은 CA로 다시 만듦
를 둔다. 아이패드에 ca.crt를 한 번 설치·신뢰하면 IP가 바뀌어도 경고 없이 열림.
설치하지 않아도 사파리 경고에서 '이 웹 사이트 방문'을 누르면 카메라는 켜짐.
"""
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
from collections import namedtuple
from pathlib import Path

CA_DAYS = 3650
LEAF_DAYS = 800             # iOS는 유효 기간이 825일을 넘는 서버 인증서를 거부함
RENEW_BEFORE = 30 * 86400   # 만료 30일 전이면 새로 만듦
HOTSPOT_IP = "10.42.0.1"    # nmcli 핫스팟(동글 와이파이) 기본 주소. 서버보다 나중에 켜도 되게 미리 넣음

Certs = namedtuple("Certs", "ca cert key ips")


class CertError(Exception):
    pass


def interface_ips():
    """[(인터페이스 이름, IPv4)]: 켜져 있는 인터페이스만, 루프백 제외."""
    found = []
    try:
        out = subprocess.run(["ip", "-o", "-4", "addr", "show", "up"],
                             capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            parts = line.split()  # 2: wlp0s20f3    inet 192.168.0.5/24 brd ...
            if len(parts) >= 4 and parts[2] == "inet":
                found.append((parts[1], parts[3].split("/")[0]))
    except (OSError, subprocess.SubprocessError):
        pass
    if not found:
        # ip 명령이 없으면 (윈도우 등) 기본 경로 쪽 주소 하나. 패킷은 보내지 않음
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                found.append(("", s.getsockname()[0]))
        except OSError:
            pass
    result = []
    for name, ip in found:
        try:
            if not ipaddress.ip_address(ip).is_loopback:
                result.append((name, ip))
        except ValueError:
            pass
    return result


def _hostname():
    return re.sub(r"[^a-z0-9-]", "", socket.gethostname().split(".")[0].lower())


def _openssl(*args):
    exe = shutil.which("openssl")
    if not exe:
        raise CertError("openssl 명령이 없어요. 리눅스: sudo apt install openssl")
    r = subprocess.run([exe, *map(str, args)], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise CertError(f"인증서를 만들지 못했어요: {r.stderr.strip()[-400:]}")


def _valid_for(crt, seconds):
    exe = shutil.which("openssl")
    if not exe:
        return False
    r = subprocess.run([exe, "x509", "-checkend", str(seconds), "-noout", "-in", str(crt)],
                       capture_output=True, timeout=30)
    return r.returncode == 0


def _make_ca(ca_crt, ca_key):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        cnf = tmp / "ca.cnf"
        cnf.write_text(
            "[req]\ndistinguished_name = dn\nprompt = no\nx509_extensions = ext\n"
            f"[dn]\nCN = Receipt Camera CA ({_hostname() or 'booth'})\nO = Receipt Camera\n"
            "[ext]\nbasicConstraints = critical, CA:TRUE\nkeyUsage = critical, keyCertSign, cRLSign\n"
            "subjectKeyIdentifier = hash\n", encoding="ascii")
        _openssl("req", "-x509", "-new", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", CA_DAYS,
                 "-config", cnf, "-keyout", tmp / "ca.key", "-out", tmp / "ca.crt")
        os.chmod(tmp / "ca.key", 0o600)
        shutil.move(str(tmp / "ca.key"), ca_key)
        shutil.move(str(tmp / "ca.crt"), ca_crt)


def _make_leaf(crt, key, ca_crt, ca_key, ips, names):
    alt = [f"IP.{i} = {ip}" for i, ip in enumerate(ips, 1)]
    alt += [f"DNS.{i} = {name}" for i, name in enumerate(names, 1)]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        req = tmp / "req.cnf"
        req.write_text("[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nCN = Receipt Camera\n", encoding="ascii")
        ext = tmp / "ext.cnf"
        ext.write_text(
            "[ext]\nbasicConstraints = critical, CA:FALSE\nkeyUsage = critical, digitalSignature, keyEncipherment\n"
            "extendedKeyUsage = serverAuth\nsubjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid, issuer\n"
            "subjectAltName = @alt\n[alt]\n" + "\n".join(alt) + "\n", encoding="ascii")
        _openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-config", req,
                 "-keyout", tmp / "server.key", "-out", tmp / "server.csr")
        _openssl("x509", "-req", "-in", tmp / "server.csr", "-CA", ca_crt, "-CAkey", ca_key,
                 "-set_serial", f"0x{secrets.randbits(120) | 1:x}", "-days", LEAF_DAYS, "-sha256",
                 "-extfile", ext, "-extensions", "ext", "-out", tmp / "server.crt")
        os.chmod(tmp / "server.key", 0o600)
        shutil.move(str(tmp / "server.key"), key)
        shutil.move(str(tmp / "server.crt"), crt)


def ensure_certs(cert_dir, ips=None):
    """CA와 서버 인증서를 준비함. ips를 안 주면 이 컴퓨터의 지금 IP들."""
    d = Path(cert_dir)
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    ca_crt, ca_key = d / "ca.crt", d / "ca.key"
    crt, key, meta_path = d / "server.crt", d / "server.key", d / "server.json"
    if not (ca_crt.is_file() and ca_key.is_file()):
        _make_ca(ca_crt, ca_key)

    if ips is None:
        ips = [ip for _, ip in interface_ips()]
    want_ips = sorted({"127.0.0.1", HOTSPOT_IP, *ips}, key=ipaddress.ip_address)
    host = _hostname()
    want_names = ["localhost"] + ([f"{host}.local"] if host else [])
    ca_hash = hashlib.sha256(ca_crt.read_bytes()).hexdigest()
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    fresh = (crt.is_file() and key.is_file() and meta.get("ca") == ca_hash
             and set(want_ips) <= set(meta.get("ips", []))
             and set(want_names) <= set(meta.get("names", []))
             and _valid_for(crt, RENEW_BEFORE))
    if not fresh:
        _make_leaf(crt, key, ca_crt, ca_key, want_ips, want_names)
        meta = {"ca": ca_hash, "ips": want_ips, "names": want_names}
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return Certs(ca_crt, crt, key, meta["ips"])


def server_context(certs):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certs.cert, certs.key)
    return ctx
