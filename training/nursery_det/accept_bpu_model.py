"""Automated Product-Grade RDK X5 BPU Model Acceptance Harness (`Babycare-Eval-V1`).

Runs directly on D-Robotics RDK X5 (`hobot_dnn.pyeasy_dnn` + `hrt_model_exec perf`)
to objectively grade ANY candidate BPU `.bin` model (Champion V3, ChatGPT Challenger,
or future V4/V5 models) across 8 hard product gates on a 100% zero-overlap OOD suite:

  Gate 1: Native BPU hardware latency (`hrt_model_exec perf` <= 25ms avg, E2E <= 35ms)
  Gate 2: Daylight OOD Core Nursery Recall (unseen Chinese brands & confinement-center scenes)
  Gate 3: Night-IR + IPC Low-Res (`640x360 JPEG Q55`) Stress Recall
  Gate 4: Capped Wide-Neck Bottles & User's Unseen TP-LINK Room Frame (Stage-1/2 ROI)
  Gate 5: Hard-Negative Distractor FPR (coffee cups, thermoses, mineral water, towels, chairs)
  Gate 6: Everyday Household Retention (OpenImages V7 test bed/chair/wardrobe/pillow/towel/teddy)
  Gate 7: 5/5 Babycare Prop Group Coverage + V4 New-Category Expansion Scorecard
  Gate 8: Stability (0 runtime errors across full OOD sweep)

Usage on RDK X5:
  PYTHONPATH=/opt/babycare/app /opt/babycare/venv/bin/python3 \
    training/nursery_det/accept_bpu_model.py \
    --model /opt/babycare/models/nursery/babycare_nursery_v3_yolo11s_bayese_640x640_nv12.bin \
    --vocab /opt/babycare/models/nursery/nursery_v3_vocab.json \
    --eval-dir /tmp/eval_v1_ood \
    --name "V3-Champion-YOLO11s-28cls" \
    --out /tmp/v3_acceptance_report.json
"""
import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np

from babycare.plugins.dosod import (
    DosodBpuDetector,
    PROP_GROUPS,
    YoloBpu6HeadDetector,
    classify_prop,
)

# Canonical synonym map so Challenger models (e.g. ChatGPT V4) with slightly
# different label spellings still map fairly during OOD acceptance grading!
BUCKET_EXPECTATIONS = {
    # Core nursery daylight OOD buckets
    "ood_baby_bottle_real": ("core_nursery", {"baby bottle", "feeding bottle", "milk bottle"}),
    "ood_baby_bottle_capped": ("capped_bottle", {"baby bottle", "feeding bottle", "milk bottle"}),
    "ood_diaper_real": ("core_nursery", {"diaper", "nappy", "baby diaper"}),
    "ood_wet_wipes_real": ("core_nursery", {"wet wipes", "baby wipes", "wipes"}),
    "ood_pacifier_real": ("core_nursery", {"pacifier", "dummy", "soother"}),
    "ood_formula_real": ("core_nursery", {"formula can", "milk can", "formula", "milk powder"}),
    "ood_warmer_real": ("core_nursery", {"bottle warmer", "warmer", "sterilizer"}),
    "ood_bib_real": ("core_nursery", {"bib", "baby bib"}),
    "ood_crib_cctv": ("core_nursery", {"crib", "cradle", "bassinet", "infant bed"}),
    "ood_blanket_pillow": ("sleep_safety", {"blanket", "quilt", "sleeping bag", "baby sleeping bag", "pillow"}),
    # OpenImages V7 test split everyday household retention
    "pillow": ("household", {"pillow", "bed", "blanket"}),
    "towel": ("household", {"towel", "bath towel", "hand towel"}),
    "teddy bear": ("household", {"teddy bear", "plush toy", "stuffed animal"}),
    "wardrobe": ("household", {"wardrobe", "closet", "cabinet"}),
    "household_bed": ("household", {"bed", "couch", "chair", "pillow", "blanket", "person"}),
    # Hard negative distractor traps (must NOT trigger feeding/diaper/soothe nursery alerts!)
    "cup_trap": ("fp_trap", {"feeding_prop", "diaper_prop", "soothe_prop"}),
    "chair_trap": ("fp_trap", {"feeding_prop", "diaper_prop", "soothe_prop"}),
    "ood_distractor_cup_thermos": ("fp_trap", {"feeding_prop", "diaper_prop", "soothe_prop"}),
    "ood_distractor_towel_tissue": ("fp_trap", {"feeding_prop", "soothe_prop"}),  # note: towel is valid diaper_prop; check no bottle/pacifier FP!
    # V4 new-category expansion scorecard (bonus / challenger readiness)
    "v4_cand_breast_pump": ("v4_expansion", {"breast pump", "milk pump"}),
    "v4_cand_changing_pad": ("v4_expansion", {"changing pad", "changing mat", "diaper pad"}),
    "v4_cand_high_chair": ("v4_expansion", {"high chair", "baby chair", "feeding chair"}),
    "v4_cand_thermometer": ("v4_expansion", {"thermometer", "ear thermometer"}),
}


def degrade_night_ir_ipc(img_bgr, rng):
    """Simulate realistic TP-LINK IPC sub-stream Night-IR (640x360 grayscale + ISO grain + JPEG Q55)."""
    h, w = img_bgr.shape[:2]
    sc = min(640.0 / max(1, w), 360.0 / max(1, h), 1.0)
    small = cv2.resize(img_bgr, (max(64, int(w * sc)), max(64, int(h * sc))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
    dark = gray * (38.0 / max(1.0, float(gray.mean())))
    noisy = np.clip(dark + rng.normal(0.0, 8.5, dark.shape), 0, 255).astype(np.uint8)
    bgr_ir = cv2.cvtColor(noisy, cv2.COLOR_GRAY2BGR)
    ok, enc = cv2.imencode(".jpg", bgr_ir, [cv2.IMWRITE_JPEG_QUALITY, 55])
    return cv2.imdecode(enc, cv2.IMREAD_COLOR) if ok else bgr_ir


def run_hrt_perf(model_path):
    """Measure pure hardware BPU latency via official `hrt_model_exec perf`."""
    try:
        r = subprocess.run(
            ["hrt_model_exec", "perf", "--model_file", str(model_path), "--thread_num", "1", "--frame_count", "100"],
            capture_output=True, text=True, timeout=60,
        )
        txt = (r.stdout or "") + "\n" + (r.stderr or "")
        avg_m = re.search(r"Average\s+latency\s+is:\s*([0-9.]+)\s*ms", txt)
        fps_m = re.search(r"Frame\s+rate\s+is:\s*([0-9.]+)\s*FPS", txt)
        min_m = re.search(r"thread min latency:\s*([0-9.]+)\s*ms", txt)
        return {
            "ok": r.returncode == 0 and bool(avg_m),
            "avg_ms": round(float(avg_m.group(1)), 2) if avg_m else None,
            "min_ms": round(float(min_m.group(1)), 2) if min_m else None,
            "fps": round(float(fps_m.group(1)), 1) if fps_m else None,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def load_bpu_detector(model_path, vocab_path, score_thr, nursery_only):
    from hobot_dnn import pyeasy_dnn as dnn
    m = dnn.load(str(model_path))[0]
    if len(m.outputs) == 6:
        return YoloBpu6HeadDetector(model_path, vocab_path=vocab_path, score_threshold=score_thr, nursery_only=nursery_only)
    return DosodBpuDetector(model_path, vocab_path=vocab_path, score_threshold=score_thr, nursery_only=nursery_only)


def eval_acceptance(model_path, vocab_path, eval_dir, name, score_thr=0.28, user_bottle_img=None, manifest_path=None):
    manifest_p = manifest_path or os.path.join(eval_dir, "eval_v1_manifest.json")
    manifest = json.load(open(manifest_p, encoding="utf-8"))
    items = manifest["items"]

    perf = run_hrt_perf(model_path)
    det_nursery = load_bpu_detector(model_path, vocab_path, score_thr, nursery_only=True)
    det_all = load_bpu_detector(model_path, vocab_path, score_thr, nursery_only=False)

    # Check 5/5 Babycare prop group coverage
    covered = set()
    for lbl in det_all.class_names:
        p = classify_prop(lbl)
        if p and lbl.lower() not in ("cup", "bottle"):
            covered.add(p["group"])
    supported_groups = [g for g in PROP_GROUPS if g in covered]
    unsupported_groups = [g for g in PROP_GROUPS if g not in covered]

    # Warmup BPU
    dummy = np.zeros((360, 640, 3), dtype=np.uint8)
    for _ in range(5):
        det_all.detect(dummy)

    by_bucket = {}
    for it in items:
        by_bucket.setdefault(it["bucket"], []).append(it)

    e2e_times = []
    bpu_times = []
    errors = 0
    bucket_scores = {}

    def run_bucket(bname, rows, kind, targets, night_ir=False):
        nonlocal errors
        rng = np.random.default_rng(12345)
        hits = 0
        total = 0
        det_sample = []
        for it in rows:
            fp = it["file"]
            if not os.path.isfile(fp):
                # Remap WSL path to local eval_dir basename if copied to RDK X5
                sub = "oi_test" if it.get("source") == "openimages_test" else "cn_ood"
                fp = os.path.join(eval_dir, sub, os.path.basename(it["file"]))
            im = cv2.imread(fp)
            if im is None:
                continue
            if night_ir:
                im = degrade_night_ir_ipc(im, rng)
            total += 1
            try:
                t0 = time.monotonic()
                det = det_nursery if kind == "fp_trap" else det_all
                ds = det.detect(im)
                e2e_times.append((time.monotonic() - t0) * 1000.0)
                if det.last_infer_ms is not None:
                    bpu_times.append(det.last_infer_ms)
            except Exception:
                errors += 1
                continue
            if kind == "fp_trap":
                matched = [d for d in ds if d.group in targets]
            else:
                matched = [d for d in ds if d.label.strip().lower() in targets]
            if matched:
                hits += 1
                if len(det_sample) < 4:
                    det_sample.append((os.path.basename(fp)[:28], [(d.label, d.score) for d in matched[:2]]))
        rate = round(100.0 * hits / total, 1) if total else 0.0
        return {"kind": kind, "hits": hits, "total": total, "rate_pct": rate, "examples": det_sample}

    for bname, (kind, targets) in BUCKET_EXPECTATIONS.items():
        rows = by_bucket.get(bname, [])
        if not rows:
            continue
        bucket_scores[bname] = run_bucket(bname, rows, kind, targets, night_ir=False)

    # Gate 3: Night-IR + IPC Low-Res (640x360 Q55) stress test on unseen bottle, diaper & crib OOD photos!
    night_scores = {}
    for bname in ("ood_baby_bottle_real", "ood_baby_bottle_capped", "ood_diaper_real", "ood_crib_cctv"):
        rows = by_bucket.get(bname, [])
        if rows:
            kind, targets = BUCKET_EXPECTATIONS[bname]
            night_scores[f"{bname}_night_ir_ipc"] = run_bucket(bname, rows, kind, targets, night_ir=True)

    # Gate 4: User's own unseen TP-LINK IPC handheld capped baby bottle photo (Stage-1 & Stage-2 Person ROI)
    user_bottle_res = {"tested": False}
    if user_bottle_img and os.path.isfile(user_bottle_img):
        u_im = cv2.imread(user_bottle_img)
        if u_im is not None:
            uh, uw = u_im.shape[:2]
            stream = u_im[int(uh * 0.16):int(uh * 0.69), int(uw * 0.07):int(uw * 0.92)]
            sh, sw = stream.shape[:2]
            person_roi = stream[int(sh * 0.05):int(sh * 0.92), int(sw * 0.24):int(sw * 0.65)]
            s1 = [(d.label, d.score) for d in det_nursery.detect(stream, score_threshold=0.22)]
            s2 = [(d.label, d.score) for d in det_nursery.detect(person_roi, score_threshold=0.20)]
            s1_all = [(d.label, d.score) for d in det_all.detect(stream, score_threshold=0.22)]
            caught = any(lbl in ("baby bottle", "feeding bottle") for lbl, _ in (s1 + s2))
            user_bottle_res = {"tested": True, "caught_baby_bottle": caught, "stage1_nursery": s1, "stage2_person_roi": s2, "stage1_all": s1_all}

    # Aggregate 8 Hard Acceptance Gates
    e2e_p50 = round(float(np.median(e2e_times)), 1) if e2e_times else 999.0
    bpu_p50 = round(float(np.median(bpu_times)), 1) if bpu_times else 999.0
    bottle_day = bucket_scores.get("ood_baby_bottle_real", {}).get("rate_pct", 0.0)
    diaper_day = bucket_scores.get("ood_diaper_real", {}).get("rate_pct", 0.0)
    wipes_day = bucket_scores.get("ood_wet_wipes_real", {}).get("rate_pct", 0.0)
    pacifier_day = bucket_scores.get("ood_pacifier_real", {}).get("rate_pct", 0.0)
    bottle_ir = night_scores.get("ood_baby_bottle_real_night_ir_ipc", {}).get("rate_pct", 0.0)
    diaper_ir = night_scores.get("ood_diaper_real_night_ir_ipc", {}).get("rate_pct", 0.0)

    cup_fp_hits = sum(bucket_scores.get(k, {}).get("hits", 0) for k in ("cup_trap", "ood_distractor_cup_thermos"))
    cup_fp_tot = sum(bucket_scores.get(k, {}).get("total", 0) for k in ("cup_trap", "ood_distractor_cup_thermos"))
    cup_fpr = round(100.0 * cup_fp_hits / cup_fp_tot, 1) if cup_fp_tot else 100.0
    chair_tot = bucket_scores.get("chair_trap", {}).get("total", 0)
    chair_fpr = bucket_scores.get("chair_trap", {}).get("rate_pct", 100.0) if chair_tot else 100.0

    hh_hits = sum(v["hits"] for v in bucket_scores.values() if v["kind"] == "household")
    hh_tot = sum(v["total"] for v in bucket_scores.values() if v["kind"] == "household")
    hh_ret = round(100.0 * hh_hits / hh_tot, 1) if hh_tot else 0.0

    g2_nonempty = all(
        bucket_scores.get(k, {}).get("total", 0) > 0
        for k in ("ood_baby_bottle_real", "ood_diaper_real", "ood_wet_wipes_real", "ood_pacifier_real")
    )
    g3_nonempty = all(
        night_scores.get(k, {}).get("total", 0) > 0
        for k in ("ood_baby_bottle_real_night_ir_ipc", "ood_diaper_real_night_ir_ipc")
    )
    capped_tot = bucket_scores.get("ood_baby_bottle_capped", {}).get("total", 0)
    # Fail closed if user_bottle_img is missing or unreadable (never silently default to True!)
    user_ipc_pass = bool(user_bottle_res.get("tested") and user_bottle_res.get("caught_baby_bottle"))

    gates = {
        "G1_bpu_speed": {
            "pass": bool(perf.get("ok") and (perf.get("avg_ms") or 999) <= 25.0 and e2e_p50 <= 35.0),
            "target": "hrt_avg <= 25ms & E2E p50 <= 35ms",
            "actual": f"hrt_avg={perf.get('avg_ms')}ms ({perf.get('fps')} FPS), bpu_p50={bpu_p50}ms, e2e_p50={e2e_p50}ms",
        },
        "G2_ood_daylight_nursery": {
            "pass": g2_nonempty and bottle_day >= 80.0 and diaper_day >= 65.0 and wipes_day >= 75.0 and pacifier_day >= 60.0,
            "target": "bottle>=80%, diaper>=65%, wipes>=75%, pacifier>=60% (non-empty)",
            "actual": f"bottle={bottle_day}%, diaper={diaper_day}%, wipes={wipes_day}%, pacifier={pacifier_day}%",
        },
        "G3_night_ir_ipc_stress": {
            "pass": g3_nonempty and bottle_ir >= 70.0 and diaper_ir >= 50.0,
            "target": "bottle_IR_Q55>=70%, diaper_IR_Q55>=50% (non-empty)",
            "actual": f"bottle_IR={bottle_ir}%, diaper_IR={diaper_ir}%",
        },
        "G4_capped_and_user_bottle": {
            "pass": capped_tot > 0 and bucket_scores.get("ood_baby_bottle_capped", {}).get("rate_pct", 0.0) >= 65.0 and user_ipc_pass,
            "target": "capped_bottle>=65% & user_real_IPC_bottle=True (tested)",
            "actual": f"capped={bucket_scores.get('ood_baby_bottle_capped', {}).get('rate_pct')}% (n={capped_tot}), user_IPC={user_bottle_res.get('caught_baby_bottle') if user_bottle_res.get('tested') else 'UNTESTED'}",
        },
        "G5_hard_negative_fpr": {
            "pass": cup_fp_tot > 0 and chair_tot > 0 and cup_fpr <= 10.0 and chair_fpr <= 2.5,
            "target": "cup+thermos_FPR<=10%, chair_FPR<=2.5% (non-empty)",
            "actual": f"cup+thermos_FPR={cup_fpr}% ({cup_fp_hits}/{cup_fp_tot}), chair_FPR={chair_fpr}% (n={chair_tot})",
        },
        "G6_household_retention": {
            "pass": hh_tot > 0 and hh_ret >= 65.0,
            "target": "unseen OpenImages household>=65% (non-empty)",
            "actual": f"{hh_ret}% ({hh_hits}/{hh_tot})",
        },
        "G7_prop_group_coverage": {
            "pass": len(unsupported_groups) == 0,
            "target": "5/5 Babycare prop groups supported",
            "actual": f"{len(supported_groups)}/5 supported, missing={unsupported_groups}",
        },
        "G8_stability": {
            "pass": errors == 0 and len(e2e_times) > 0,
            "target": "0 runtime errors & >0 inferences",
            "actual": f"errors={errors}, total_inferences={len(e2e_times)}",
        },
    }
    passed = sum(1 for g in gates.values() if g["pass"])
    verdict = "APPROVED" if passed == len(gates) else ("CONDITIONAL" if passed >= 6 else "REJECTED")

    return {
        "candidate_name": name,
        "model_path": str(model_path),
        "model_size_mb": round(os.path.getsize(model_path) / 1048576.0, 2),
        "num_classes": len(det_all.class_names),
        "classes": list(det_all.class_names),
        "eval_suite": manifest.get("suite"),
        "zero_overlap_hashes": manifest.get("zero_overlap_against_hashes"),
        "hrt_perf": perf,
        "bpu_p50_ms": bpu_p50,
        "e2e_p50_ms": e2e_p50,
        "gates_passed": f"{passed}/{len(gates)}",
        "verdict": verdict,
        "gates": gates,
        "buckets_daylight": bucket_scores,
        "buckets_night_ir_ipc": night_scores,
        "user_real_ipc_bottle": user_bottle_res,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--vocab", required=True)
    ap.add_argument("--eval-dir", required=True)
    ap.add_argument("--manifest", default="", help="Optional custom manifest JSON (e.g. eval_screened.json)")
    ap.add_argument("--name", default="candidate")
    ap.add_argument("--score-thr", type=float, default=0.28)
    ap.add_argument("--user-bottle-img", default="")
    ap.add_argument("--out", default="/tmp/acceptance_report.json")
    args = ap.parse_args()

    res = eval_acceptance(
        args.model, args.vocab, args.eval_dir, args.name,
        args.score_thr, args.user_bottle_img or None,
        manifest_path=args.manifest or None,
    )
    Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n================ BABYCARE RDK X5 BPU ACCEPTANCE REPORT ================")
    print(f"Candidate : {res['candidate_name']} ({res['num_classes']} classes, {res['model_size_mb']} MB)")
    print(f"Verdict   : {res['verdict']} ({res['gates_passed']} hard gates passed)")
    print("-----------------------------------------------------------------------")
    for gk, gv in res["gates"].items():
        mark = "PASS" if gv["pass"] else "FAIL"
        print(f"  [{mark}] {gk:<26} | {gv['actual']}  (target: {gv['target']})")
    print("-----------------------------------------------------------------------")
    print("Daylight OOD Buckets:")
    for bk, bv in res["buckets_daylight"].items():
        print(f"  {bk:<30} [{bv['kind']:<12}]: {bv['hits']:3d}/{bv['total']:3d} ({bv['rate_pct']:5.1f}%)")
    print("Night-IR + IPC Q55 Stress Buckets:")
    for bk, bv in res["buckets_night_ir_ipc"].items():
        print(f"  {bk:<34}: {bv['hits']:3d}/{bv['total']:3d} ({bv['rate_pct']:5.1f}%)")
    if res["user_real_ipc_bottle"].get("tested"):
        print("User Real TP-LINK IPC Bottle:", res["user_real_ipc_bottle"])


if __name__ == "__main__":
    main()
