"""Interactive local credentials, never logged or embedded in tracked configs."""
import argparse
import getpass
import ipaddress
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import quote


def validate(data):
    host = data.get("host", "")
    if not isinstance(host, str) or not host:
        raise ValueError("Camera host required")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host):
            raise ValueError("Use an IP address or hostname without a URL")
    port = data.get("port", 554)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid RTSP port")
    for name in ("username", "password"):
        if not isinstance(data.get(name), str) or not data[name]:
            raise ValueError("Camera username and password required")
    return host, port


def rtsp_uri(filename, path):
    p = Path(filename)
    with p.open() as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise ValueError("Credential file must be private (chmod 600)")
        data = json.load(f)
    host, port = validate(data)
    if ":" in host:
        host = "[" + host + "]"
    return ("rtsp://" + quote(data["username"], safe="") + ":" + quote(data["password"], safe="")
            + "@" + host + ":" + str(port) + path)


def main():
    parser = argparse.ArgumentParser(description="Create a private camera credential file")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        data = {"host": input("Camera IP/hostname: ").strip(),
                "port": int(input("RTSP port [554]: ").strip() or "554"),
                "username": input("Camera username: ").strip(),
                "password": getpass.getpass("Camera password (hidden): ")}
        validate(data)
        p = Path(args.output).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        print("Credential file created. Set rtsp_credentials_file in your local config.")
        return 0
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as e:
        print("Configuration failed: " + type(e).__name__)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
