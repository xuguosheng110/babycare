"""Download pinned public experiment assets to a verified data volume."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--storage-uuid", required=True)
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("assets.json"),
                        help="Pinned public asset list (defaults to baseline assets)")
    parser.add_argument("--include-research-audio", action="store_true",
                        help="Include ESC-50 CC BY-NC research samples; not for product training")
    args = parser.parse_args()
    root = args.output.resolve()
    existing = root
    while not existing.exists():
        existing = existing.parent
    uuid = subprocess.check_output(["findmnt", "-n", "-o", "UUID", "-T", str(existing)], text=True).strip()
    if uuid != args.storage_uuid:
        parser.error("Data volume UUID mismatch; refusing system-disk fallback")
    assets = json.loads(args.manifest.read_text())
    root.mkdir(parents=True, exist_ok=True)
    for item in assets:
        if item["group"] == "research_audio" and not args.include_research_audio:
            continue
        if Path(item["file"]).name != item["file"]:
            raise ValueError("Invalid asset basename")
        target = root / item["file"]
        if target.exists():
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if digest != item["sha256"]:
                raise ValueError("Existing asset hash mismatch; refusing overwrite")
            continue
        with urllib.request.urlopen(item["url"], timeout=60) as response:
            data = response.read(100_000_001)
        if len(data) > 100_000_000 or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("Downloaded asset hash/size mismatch")
        # Recheck before each write. Never overwrite an existing file.
        current = subprocess.check_output(["findmnt", "-n", "-o", "UUID", "-T", str(root)], text=True).strip()
        if current != args.storage_uuid:
            raise ValueError("Data volume changed")
        with target.open("xb") as f:
            f.write(data)
        print(item["file"])


if __name__ == "__main__":
    main()
