import configparser, pathlib, re
ROOT = pathlib.Path(__file__).resolve().parents[1]

def _ini(name):
    c = configparser.ConfigParser(strict=False); c.optionxform = str
    c.read(ROOT / "deploy" / name); return c

def test_timer_every_10min():
    t = _ini("babycare-pixy-tracking.timer.example")
    assert t["Timer"]["OnUnitActiveSec"] == "10min"
    assert t["Timer"]["OnBootSec"]
    assert t["Timer"]["Unit"] == "babycare-pixy-tracking.service"
    assert t["Install"]["WantedBy"] == "timers.target"

def test_service_retriggerable_oneshot():
    s = _ini("babycare-pixy-tracking.service.example")
    assert s["Service"]["Type"] == "oneshot"
    assert s["Service"].get("RemainAfterExit", "no").lower() in ("no", "false", "0")

def test_script_warns_and_skips_write_when_on():
    src = (ROOT / "deploy/bin/pixy-tracking-on").read_text()
    assert "WARNING tracking was off" in src
    assert re.search(r"if mode == 0x01 and not force:\s*\n\s*os.close\(fd\)\s*\n\s*sys.exit\(0\)", src)

def test_install_enables_timer():
    src = (ROOT / "install.sh").read_text()
    assert "enable --now babycare-pixy-tracking.timer" in src
    assert "disable --now babycare-pixy-tracking.timer" in src
