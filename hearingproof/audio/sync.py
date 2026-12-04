"""Align the transcript timeline to the original recording with verified sync points.

Recognition and editorial times live on the transcript timeline. When the
recording drifts from that timeline, the editor verifies correspondences by
listening and records them as sync points. Each save creates an immutable
calibration version. Quote anchors resolve through the current version, and a
committed edition keeps the anchors of the version it was published with, so
recalibrating never moves an old citation.
"""

from datetime import datetime, timezone

from ..review.editorial import responsibility
from ..storage.ledger import RuleError, allocate


MAX_POINTS = 200


def current(state):
    ident = state.get("calibration_current")
    return state.get("calibrations", {}).get(ident) if ident else None


def current_id(state):
    version = current(state)
    return version["id"] if version else None


def points_for(state, channel):
    version = current(state)
    return version["points"].get(channel, []) if version else []


def map_moment(points, moment):
    """Map one transcript timestamp to recording time through a channel's points.

    The offset interpolates linearly between adjacent points, ramps from zero
    at the recording start before the first point, and holds the latest
    verified offset beyond the last point.
    """
    anchors = [(point["transcript_ms"], point["recording_ms"]) for point in points]
    if not anchors:
        return moment
    if anchors[0][0] > 0:
        anchors.insert(0, (0, 0))
    if moment <= anchors[0][0]:
        return anchors[0][1]
    for (start_t, start_r), (end_t, end_r) in zip(anchors, anchors[1:]):
        if moment <= end_t:
            return start_r + round((moment - start_t) * (end_r - start_r) / (end_t - start_t))
    last_t, last_r = anchors[-1]
    return moment + last_r - last_t


def resolve_span(state, recording, channel, start, end):
    """Fall back to the original audio: map each endpoint in its own segment."""
    points = points_for(state, channel)
    first, last = map_moment(points, start), map_moment(points, end)
    try:
        return recording.span(first, last, channel)
    except RuleError as error:
        raise RuleError(
            "Calibration maps this excerpt outside the recording; add a sync point to cover it") from error


def validate_points(recording, entries):
    if not isinstance(entries, list) or len(entries) > MAX_POINTS:
        raise RuleError(f"A channel carries at most {MAX_POINTS} sync points")
    points = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"transcript_ms", "recording_ms"}:
            raise RuleError("Each sync point needs transcript_ms and recording_ms")
        transcript, original = entry["transcript_ms"], entry["recording_ms"]
        if (type(transcript) is not int or type(original) is not int
                or not 0 <= transcript <= recording.duration or not 0 <= original <= recording.duration):
            raise RuleError("Sync points are integer milliseconds within the recording")
        points.append({"transcript_ms": transcript, "recording_ms": original})
    points.sort(key=lambda point: point["transcript_ms"])
    anchors = [(point["transcript_ms"], point["recording_ms"]) for point in points]
    if anchors and anchors[0][0] > 0:
        anchors.insert(0, (0, 0))
    for (prev_t, prev_r), (next_t, next_r) in zip(anchors, anchors[1:]):
        if next_t <= prev_t:
            raise RuleError("Sync points need distinct increasing transcript times")
        if next_r <= prev_r:
            raise RuleError("Sync points must keep recording time moving forward")
    return points


def record(state, recording, body):
    author = responsibility(body)
    raw = body.get("points")
    if not isinstance(raw, dict):
        raise RuleError("Group sync points per channel")
    points = {}
    for channel, entries in raw.items():
        if channel not in recording.channels:
            raise RuleError(f"Unknown channel for sync points: {channel}")
        checked = validate_points(recording, entries)
        if checked:
            points[channel] = checked
    version = {"id": allocate(state, "cal"),
               "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "points": points, **author}
    state.setdefault("calibrations", {})[version["id"]] = version
    state["calibration_current"] = version["id"]
    return version


def describe(state):
    return {"current": state.get("calibration_current"),
            "versions": list(state.get("calibrations", {}).values())}
