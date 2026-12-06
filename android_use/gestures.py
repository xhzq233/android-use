"""Dependency-free single- and two-finger gesture planning and wire formatting."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from .visual_capture import normalized_to_input, screenshot_to_input

MAX_REQUEST_BYTES = 4096
AUTH_PREFIX_BYTES = 70  # "AUTH " (5) + 64-hex token + " " (1)
MAX_COMMAND_BYTES = MAX_REQUEST_BYTES - AUTH_PREFIX_BYTES

MAX_DURATION_MS = 15_000
MAX_HOLD_MS = 5_000
MAX_STEPS = 1_000
MIN_FINGER_SPAN_PX = 60.0

DEFAULT_PINCH_DURATION_S = 0.4
DEFAULT_PINCH_HOLD_S = 0.05
DEFAULT_PINCH_ANGLE_DEG = 45.0

DEFAULT_PAN_DURATION_S = 0.35
DEFAULT_PAN_HOLD_S = 0.05

DEFAULT_ROTATE_DURATION_S = 0.4
DEFAULT_ROTATE_HOLD_S = 0.05
DEFAULT_ROTATE_START_ANGLE_DEG = 0.0

DEFAULT_DRAG_DURATION_S = 0.35
DEFAULT_DRAG_START_HOLD_S = 0.0
DEFAULT_DRAG_HOLD_S = 0.1


@dataclass(frozen=True)
class GesturePlan:
    kind: str
    wire_command: str
    duration_ms: int
    steps: int
    start_hold_ms: int
    end_hold_ms: int
    logical_size: tuple[int, int]
    pointers: int
    details: dict[str, Any]

    @property
    def total_duration_s(self) -> float:
        return (self.duration_ms + self.start_hold_ms + self.end_hold_ms) / 1000.0


def parse_point(raw: str, *, label: str = "point") -> tuple[float, float]:
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"{label} must be formatted as X,Y: {raw!r}")
    try:
        x = float(parts[0])
        y = float(parts[1])
    except ValueError as exc:
        raise ValueError(f"{label} must contain numeric coordinates: {raw!r}") from exc
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"{label} coordinates must be finite: {raw!r}")
    return x, y


def _validate_logical_size(logical_size: tuple[int, int]) -> tuple[int, int]:
    width, height = logical_size
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid logical display size: {width}x{height}")
    return width, height


def _validate_in_bounds(
    x: float,
    y: float,
    logical_size: tuple[int, int],
    *,
    label: str,
) -> None:
    width, height = _validate_logical_size(logical_size)
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"{label} ({x},{y}) must be finite")
    if not (0.0 <= x < width and 0.0 <= y < height):
        raise ValueError(
            f"{label} ({x:.1f},{y:.1f}) is outside logical display {width}x{height}"
        )


def resolve_point(
    raw_point: tuple[float, float],
    logical_size: tuple[int, int],
    *,
    normalized: bool = False,
    screenshot_size: tuple[int, int] | None = None,
    label: str = "point",
) -> tuple[float, float]:
    width, height = _validate_logical_size(logical_size)
    if normalized and screenshot_size is not None:
        raise ValueError("--normalized and --from-screenshot cannot be used together")
    raw_x, raw_y = raw_point
    if not (math.isfinite(raw_x) and math.isfinite(raw_y)):
        raise ValueError(f"{label} coordinates must be finite")
    if normalized:
        mapped_x, mapped_y = normalized_to_input(raw_x, raw_y, width, height)
        return float(mapped_x), float(mapped_y)
    if screenshot_size is not None:
        mapped_x, mapped_y = screenshot_to_input(
            raw_x,
            raw_y,
            screenshot_size,
            (width, height),
        )
        return float(mapped_x), float(mapped_y)
    _validate_in_bounds(raw_x, raw_y, (width, height), label=label)
    return float(raw_x), float(raw_y)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _polar_pair(
    cx: float,
    cy: float,
    radius: float,
    deg: float,
) -> tuple[tuple[float, float], tuple[float, float]]:
    rad = math.radians(deg)
    dx = radius * math.cos(rad)
    dy = radius * math.sin(rad)
    return (cx + dx, cy + dy), (cx - dx, cy - dy)


def _arc_extrema_angles(start_deg: float, end_deg: float) -> list[float]:
    low, high = (start_deg, end_deg) if start_deg <= end_deg else (end_deg, start_deg)
    if high - low >= 360.0:
        return [0.0, 90.0, 180.0, 270.0]
    angles = [low, high]
    first_quadrant = math.floor(low / 90.0) + 1
    last_quadrant = math.ceil(high / 90.0) - 1
    for quadrant in range(first_quadrant, last_quadrant + 1):
        angles.append(quadrant * 90.0)
    return angles


def _validate_timing(
    duration_s: float,
    *,
    start_hold_s: float = 0.0,
    end_hold_s: float = 0.0,
    steps: int | None = None,
    default_steps_fn: Callable[[int], int],
) -> tuple[int, int, int, int]:
    for name, value in (
        ("duration", duration_s),
        ("start-hold", start_hold_s),
        ("hold", end_hold_s),
    ):
        if not math.isfinite(value):
            raise ValueError(f"--{name} must be finite")
    if duration_s <= 0:
        raise ValueError("--duration must be positive")
    if start_hold_s < 0:
        raise ValueError("--start-hold must be non-negative")
    if end_hold_s < 0:
        raise ValueError("--hold must be non-negative")

    duration_ms = round(duration_s * 1000)
    start_hold_ms = round(start_hold_s * 1000)
    end_hold_ms = round(end_hold_s * 1000)
    if duration_ms < 1 or duration_ms > MAX_DURATION_MS:
        raise ValueError(f"--duration must be between 1ms and {MAX_DURATION_MS}ms")
    if start_hold_ms < 0 or start_hold_ms > MAX_HOLD_MS:
        raise ValueError(f"--start-hold must be between 0ms and {MAX_HOLD_MS}ms")
    if end_hold_ms < 0 or end_hold_ms > MAX_HOLD_MS:
        raise ValueError(f"--hold must be between 0ms and {MAX_HOLD_MS}ms")

    resolved_steps = default_steps_fn(duration_ms) if steps is None else steps
    if isinstance(resolved_steps, bool) or not isinstance(resolved_steps, int):
        raise ValueError("--steps must be an integer")
    if resolved_steps < 1 or resolved_steps > MAX_STEPS:
        raise ValueError(f"--steps must be between 1 and {MAX_STEPS}")
    return duration_ms, resolved_steps, start_hold_ms, end_hold_ms


def _check_wire_length(command: str) -> str:
    encoded = command.encode("ascii")
    if len(encoded) >= MAX_COMMAND_BYTES:
        raise ValueError(
            f"gesture command length ({len(encoded)} bytes) exceeds protocol limit "
            f"({MAX_COMMAND_BYTES - 1} bytes)"
        )
    return command


def format_drag_command(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    duration_ms: int,
    steps: int,
    start_hold_ms: int,
    end_hold_ms: int,
) -> str:
    return _check_wire_length(
        f"DRAG {x1:.2f} {y1:.2f} {x2:.2f} {y2:.2f} "
        f"{duration_ms} {steps} {start_hold_ms} {end_hold_ms}"
    )


def format_gesture2_command(
    cx0: float,
    cy0: float,
    r0: float,
    deg0: float,
    cx1: float,
    cy1: float,
    r1: float,
    deg1: float,
    *,
    duration_ms: int,
    steps: int,
    start_hold_ms: int,
    end_hold_ms: int,
) -> str:
    return _check_wire_length(
        f"GESTURE2 {cx0:.2f} {cy0:.2f} {r0:.2f} {deg0:.2f} "
        f"{cx1:.2f} {cy1:.2f} {r1:.2f} {deg1:.2f} "
        f"{duration_ms} {steps} {start_hold_ms} {end_hold_ms}"
    )


def plan_pinch(
    logical_size: tuple[int, int],
    *,
    center: tuple[float, float] | None = None,
    scale: float,
    spread: float | None = None,
    angle: float = DEFAULT_PINCH_ANGLE_DEG,
    duration_s: float = DEFAULT_PINCH_DURATION_S,
    start_hold_s: float = 0.0,
    hold_s: float = DEFAULT_PINCH_HOLD_S,
    steps: int | None = None,
) -> GesturePlan:
    width, height = _validate_logical_size(logical_size)
    if not math.isfinite(scale) or scale <= 0.0 or scale == 1.0:
        raise ValueError("--scale must be finite, positive, and not equal to 1")
    if not math.isfinite(angle):
        raise ValueError("--angle must be finite")

    cx, cy = (width / 2.0, height / 2.0) if center is None else center
    _validate_in_bounds(cx, cy, (width, height), label="pinch center")

    short_side = min(width, height)
    if spread is None:
        start_span = short_side * (0.20 if scale > 1.0 else 0.50)
    else:
        if not math.isfinite(spread) or spread <= 0.0:
            raise ValueError("--spread must be finite and positive")
        start_span = float(spread)
    end_span = start_span * scale
    if start_span < MIN_FINGER_SPAN_PX or end_span < MIN_FINGER_SPAN_PX:
        raise ValueError(
            f"pinch finger span ({start_span:.1f}px -> {end_span:.1f}px) must stay "
            f">= {MIN_FINGER_SPAN_PX:.0f}px"
        )

    r0 = start_span / 2.0
    r1 = end_span / 2.0
    p0_start, p1_start = _polar_pair(cx, cy, r0, angle)
    p0_end, p1_end = _polar_pair(cx, cy, r1, angle)
    _validate_in_bounds(*p0_start, (width, height), label="pinch start finger 0")
    _validate_in_bounds(*p1_start, (width, height), label="pinch start finger 1")
    _validate_in_bounds(*p0_end, (width, height), label="pinch end finger 0")
    _validate_in_bounds(*p1_end, (width, height), label="pinch end finger 1")

    duration_ms, resolved_steps, start_hold_ms, end_hold_ms = _validate_timing(
        duration_s,
        start_hold_s=start_hold_s,
        end_hold_s=hold_s,
        steps=steps,
        default_steps_fn=lambda ms: max(12, round(ms / 16)),
    )
    wire = format_gesture2_command(
        cx,
        cy,
        r0,
        angle,
        cx,
        cy,
        r1,
        angle,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
    )
    return GesturePlan(
        kind="pinch",
        wire_command=wire,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
        logical_size=(width, height),
        pointers=2,
        details={
            "center": [round(cx, 2), round(cy, 2)],
            "scale": scale,
            "startSpread": round(start_span, 2),
            "endSpread": round(end_span, 2),
            "angle": angle,
            "pointerStarts": [
                [round(p0_start[0], 2), round(p0_start[1], 2)],
                [round(p1_start[0], 2), round(p1_start[1], 2)],
            ],
            "pointerEnds": [
                [round(p0_end[0], 2), round(p0_end[1], 2)],
                [round(p1_end[0], 2), round(p1_end[1], 2)],
            ],
        },
    )


def plan_pan(
    logical_size: tuple[int, int],
    *,
    start: tuple[float, float],
    end: tuple[float, float],
    spread: float | None = None,
    duration_s: float = DEFAULT_PAN_DURATION_S,
    start_hold_s: float = 0.0,
    hold_s: float = DEFAULT_PAN_HOLD_S,
    steps: int | None = None,
) -> GesturePlan:
    width, height = _validate_logical_size(logical_size)
    x1, y1 = start
    x2, y2 = end
    _validate_in_bounds(x1, y1, (width, height), label="pan start")
    _validate_in_bounds(x2, y2, (width, height), label="pan end")

    dx = x2 - x1
    dy = y2 - y1
    if math.hypot(dx, dy) < 1e-6:
        raise ValueError("pan requires distinct --from and --to points")

    short_side = min(width, height)
    if spread is None:
        span = _clamp(short_side * 0.15, 120.0, 240.0)
    else:
        if not math.isfinite(spread) or spread <= 0.0:
            raise ValueError("--spread must be finite and positive")
        span = float(spread)
    if span < MIN_FINGER_SPAN_PX:
        raise ValueError(
            f"pan finger spread ({span:.1f}px) must be >= {MIN_FINGER_SPAN_PX:.0f}px"
        )

    finger_deg = math.degrees(math.atan2(dy, dx)) + 90.0
    radius = span / 2.0
    p0_start, p1_start = _polar_pair(x1, y1, radius, finger_deg)
    p0_end, p1_end = _polar_pair(x2, y2, radius, finger_deg)
    _validate_in_bounds(*p0_start, (width, height), label="pan start finger 0")
    _validate_in_bounds(*p1_start, (width, height), label="pan start finger 1")
    _validate_in_bounds(*p0_end, (width, height), label="pan end finger 0")
    _validate_in_bounds(*p1_end, (width, height), label="pan end finger 1")

    duration_ms, resolved_steps, start_hold_ms, end_hold_ms = _validate_timing(
        duration_s,
        start_hold_s=start_hold_s,
        end_hold_s=hold_s,
        steps=steps,
        default_steps_fn=lambda ms: max(12, round(ms / 16)),
    )
    wire = format_gesture2_command(
        x1,
        y1,
        radius,
        finger_deg,
        x2,
        y2,
        radius,
        finger_deg,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
    )
    return GesturePlan(
        kind="pan",
        wire_command=wire,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
        logical_size=(width, height),
        pointers=2,
        details={
            "from": [round(x1, 2), round(y1, 2)],
            "to": [round(x2, 2), round(y2, 2)],
            "spread": round(span, 2),
            "fingerAxisAngle": round(finger_deg, 2),
            "pointerStarts": [
                [round(p0_start[0], 2), round(p0_start[1], 2)],
                [round(p1_start[0], 2), round(p1_start[1], 2)],
            ],
            "pointerEnds": [
                [round(p0_end[0], 2), round(p0_end[1], 2)],
                [round(p1_end[0], 2), round(p1_end[1], 2)],
            ],
        },
    )


def plan_rotate(
    logical_size: tuple[int, int],
    *,
    center: tuple[float, float] | None = None,
    angle: float,
    radius: float | None = None,
    start_angle: float = DEFAULT_ROTATE_START_ANGLE_DEG,
    duration_s: float = DEFAULT_ROTATE_DURATION_S,
    start_hold_s: float = 0.0,
    hold_s: float = DEFAULT_ROTATE_HOLD_S,
    steps: int | None = None,
) -> GesturePlan:
    width, height = _validate_logical_size(logical_size)
    if not math.isfinite(angle) or angle == 0.0:
        raise ValueError("--angle must be finite and non-zero")
    if not math.isfinite(start_angle):
        raise ValueError("--start-angle must be finite")

    cx, cy = (width / 2.0, height / 2.0) if center is None else center
    _validate_in_bounds(cx, cy, (width, height), label="rotate center")

    short_side = min(width, height)
    if radius is None:
        resolved_radius = _clamp(short_side * 0.18, 120.0, 260.0)
    else:
        if not math.isfinite(radius) or radius <= 0.0:
            raise ValueError("--radius must be finite and positive")
        resolved_radius = float(radius)
    if resolved_radius * 2.0 < MIN_FINGER_SPAN_PX:
        raise ValueError(
            f"rotate diameter ({resolved_radius * 2.0:.1f}px) must be "
            f">= {MIN_FINGER_SPAN_PX:.0f}px"
        )

    end_angle = start_angle + angle
    for finger_index, (arc_start, arc_end) in enumerate(
        ((start_angle, end_angle), (start_angle + 180.0, end_angle + 180.0))
    ):
        for test_deg in _arc_extrema_angles(arc_start, arc_end):
            rad = math.radians(test_deg)
            px = cx + resolved_radius * math.cos(rad)
            py = cy + resolved_radius * math.sin(rad)
            _validate_in_bounds(
                px,
                py,
                (width, height),
                label=f"rotate arc finger {finger_index} at {test_deg:.1f}deg",
            )

    p0_start, p1_start = _polar_pair(cx, cy, resolved_radius, start_angle)
    p0_end, p1_end = _polar_pair(cx, cy, resolved_radius, end_angle)
    duration_ms, resolved_steps, start_hold_ms, end_hold_ms = _validate_timing(
        duration_s,
        start_hold_s=start_hold_s,
        end_hold_s=hold_s,
        steps=steps,
        default_steps_fn=lambda ms: max(
            12,
            math.ceil(abs(angle) / 6.0),
            round(ms / 16),
        ),
    )
    wire = format_gesture2_command(
        cx,
        cy,
        resolved_radius,
        start_angle,
        cx,
        cy,
        resolved_radius,
        end_angle,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
    )
    return GesturePlan(
        kind="rotate",
        wire_command=wire,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
        logical_size=(width, height),
        pointers=2,
        details={
            "center": [round(cx, 2), round(cy, 2)],
            "angle": angle,
            "startAngle": start_angle,
            "endAngle": end_angle,
            "radius": round(resolved_radius, 2),
            "pointerStarts": [
                [round(p0_start[0], 2), round(p0_start[1], 2)],
                [round(p1_start[0], 2), round(p1_start[1], 2)],
            ],
            "pointerEnds": [
                [round(p0_end[0], 2), round(p0_end[1], 2)],
                [round(p1_end[0], 2), round(p1_end[1], 2)],
            ],
        },
    )


def plan_drag(
    logical_size: tuple[int, int],
    *,
    start: tuple[float, float],
    end: tuple[float, float],
    duration_s: float = DEFAULT_DRAG_DURATION_S,
    start_hold_s: float = DEFAULT_DRAG_START_HOLD_S,
    hold_s: float = DEFAULT_DRAG_HOLD_S,
    steps: int | None = None,
) -> GesturePlan:
    width, height = _validate_logical_size(logical_size)
    x1, y1 = start
    x2, y2 = end
    _validate_in_bounds(x1, y1, (width, height), label="drag start")
    _validate_in_bounds(x2, y2, (width, height), label="drag end")

    duration_ms, resolved_steps, start_hold_ms, end_hold_ms = _validate_timing(
        duration_s,
        start_hold_s=start_hold_s,
        end_hold_s=hold_s,
        steps=steps,
        default_steps_fn=lambda ms: max(12, round(ms / 16)),
    )
    wire = format_drag_command(
        x1,
        y1,
        x2,
        y2,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
    )
    return GesturePlan(
        kind="drag",
        wire_command=wire,
        duration_ms=duration_ms,
        steps=resolved_steps,
        start_hold_ms=start_hold_ms,
        end_hold_ms=end_hold_ms,
        logical_size=(width, height),
        pointers=1,
        details={
            "from": [round(x1, 2), round(y1, 2)],
            "to": [round(x2, 2), round(y2, 2)],
        },
    )
