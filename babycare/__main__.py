import argparse
import json
import sys

from .config import Config
from .recorder import record
from .storage import check_storage
from .motion import archive_motion, retention_plan


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "doctor":
        from .doctor import main as doctor_main
        return doctor_main(sys.argv[2:])
    if len(sys.argv) >= 2 and sys.argv[1] == "wifi":
        from .wifi_manager import main as wifi_main
        return wifi_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description="Babycare edge toolkit & M0 capture CLI")
    parser.add_argument("action", choices=["preflight", "record", "archive-motion", "retention-plan"])
    parser.add_argument("--config", required=True)
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--manifest")
    args = parser.parse_args()
    try:
        c = Config.load(args.config)
        if args.action == "archive-motion":
            if not args.manifest:
                raise ValueError("--manifest is required")
            result = archive_motion(c, args.manifest)
            print(json.dumps({"status": result["status"], "events": len(result["events"]),
                              "retention": result["retention"]}))
            return 0
        if args.action == "retention-plan":
            print(json.dumps(retention_plan(c)))
            return 0
        if args.action == "preflight":
            print(json.dumps({"storage_ready": True, "free_gib": round(check_storage(c)/1024**3, 2),
                              "source": c.source, "device_id": c.device_id}))
            return 0
        path, manifest = record(c, args.seconds)
        print(json.dumps({"manifest": str(path), "status": manifest["status"],
                          "segments": len(manifest["media"]), "health_events": manifest["health_events"]}))
        return 0 if manifest["status"] == "complete" else 2
    except (ValueError, RuntimeError, OSError) as error:
        # Config and subprocess exceptions may include credentials; print only category.
        print(json.dumps({"status": "failed", "error_type": type(error).__name__}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
