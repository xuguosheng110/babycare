"""Independent parallel candidate routing — X5 shadow pipeline (BC-X5-PARALLEL-20261009).

Pure standard-library function, Python 3.10. It consumes upstream,
already-qualified flags only: no algorithm inference, no time gating, no
identity/sucking claims, no scheduler/production claims. Audio and vision stay
independent — a visual candidate never requires a crying/audio trigger, and an
audio candidate never requires vision. Fusion is an optional later enhancement,
never a prerequisite for a visual candidate. Quiet is not absent and not safe:
missing/unstable modality evidence is surfaced as ``unknown``.
"""

from __future__ import annotations

_TRANSITIONS = ("present", "absent", "returned")


def _require_strict_bool(name: str, value: object) -> None:
    if value is not True and value is not False:
        raise TypeError(f"{name} must be bool, got {type(value).__name__}")


def route_candidates(
    *,
    audio_cry: bool = False,
    visual_motion: bool = False,
    visual_presence_transition: str | None = None,
    audio_valid: bool = True,
    visual_valid: bool = True,
    camera_stable: bool = True,
) -> dict:
    """Route independent audio/visual candidates for the shadow pipeline.

    Returns ``{"candidates": list, "unknown": list, "record_full": True,
    "delete_allowed": False}``. Visual candidates require ``visual_valid`` AND
    ``camera_stable``; audio is independent of vision. Two independent
    candidates may be kept simultaneously. ``record_full`` is always True in
    the verification phase (save ALL main video; deletion/empty/quiet
    suppression OFF), so ``delete_allowed`` is always False.
    """
    _require_strict_bool("audio_cry", audio_cry)
    _require_strict_bool("visual_motion", visual_motion)
    _require_strict_bool("audio_valid", audio_valid)
    _require_strict_bool("visual_valid", visual_valid)
    _require_strict_bool("camera_stable", camera_stable)
    if visual_presence_transition is not None and visual_presence_transition not in _TRANSITIONS:
        raise ValueError(
            "visual_presence_transition must be None or one of "
            f"{'/'.join(_TRANSITIONS)}, got {visual_presence_transition!r}"
        )

    candidates: list[str] = []
    unknown: list[str] = []

    # Audio path: fully independent of vision. Invalid audio is unknown, never "quiet".
    if audio_valid:
        if audio_cry:
            candidates.append("audio_cry")
    else:
        unknown.append("audio_unavailable")

    # Visual path: fully independent of audio; needs valid frames AND a stable camera.
    if not visual_valid:
        unknown.append("visual_unavailable")
    if not camera_stable:
        unknown.append("camera_unstable")
    if visual_valid and camera_stable:
        if visual_motion:
            candidates.append("visual_motion")
        if visual_presence_transition is not None:
            candidates.append(f"visual_{visual_presence_transition}")

    return {
        "candidates": candidates,
        "unknown": unknown,
        "record_full": True,
        "delete_allowed": False,
    }
