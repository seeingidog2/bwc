"""Time formatting shared by the CLI, web UI and export (no CLI imports: avoids cycles)."""


def fmt_ts(t: float | None) -> str:
    """Seconds → M:SS.s (or H:MM:SS.s)."""
    if t is None:
        return ""
    sign = "-" if t < 0 else ""
    t = abs(t)
    h, rem = divmod(t, 3600)
    m, sec = divmod(rem, 60)
    return f"{sign}{int(h)}:{int(m):02d}:{sec:04.1f}" if h else f"{sign}{int(m)}:{sec:04.1f}"
