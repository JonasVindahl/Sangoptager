"""Datoer og længder, som man siger dem på dansk."""

from __future__ import annotations

import datetime

_MONTHS = ("januar", "februar", "marts", "april", "maj", "juni", "juli",
           "august", "september", "oktober", "november", "december")


def day_text(day: datetime.date, today: datetime.date | None = None) -> str:
    """"i dag", "i går", "21. december", og med årstal, når det ikke er i år."""
    today = today or datetime.date.today()
    if day == today:
        return "i dag"
    if day == today - datetime.timedelta(days=1):
        return "i går"
    text = f"{day.day}. {_MONTHS[day.month - 1]}"
    return text if day.year == today.year else f"{text} {day.year}"


def duration_text(seconds: float) -> str:
    """"3 minutter og 34 sekunder"."""
    minutes, secs = divmod(int(seconds), 60)
    parts = []
    if minutes:
        parts.append(f"{minutes} minut" + ("ter" if minutes != 1 else ""))
    if secs or not minutes:
        parts.append(f"{secs} sekund" + ("er" if secs != 1 else ""))
    return " og ".join(parts)


def size_text(size: int) -> str:
    """"52 MB" eller "8,9 GB"."""
    mb = size / 1024 ** 2
    if mb < 1000:
        return f"{max(1, round(mb))} MB" if size else "0 MB"
    return f"{mb / 1024:.1f} GB".replace(".", ",")
