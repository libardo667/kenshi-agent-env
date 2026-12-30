"""Draw the mock town, so there is something to look at while an agent plays."""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import cache

from PIL import Image, ImageDraw, ImageFont

from ..core.telemetry import Vec3
from .mock_town import Building, MockTown

WIDTH, HEIGHT = 1280, 720
MAP_WIDTH = 880
_SCALE = 1.72
# Where the middle of the drawn ground lies in the town's own units.
_MIDDLE_X, _MIDDLE_Z = 40.0, 48.0

_SAND = (204, 184, 145)
_SAND_DARK = (186, 164, 124)
_INK = (52, 43, 34)
_PANEL = (35, 32, 28)
_PAPER = (232, 224, 206)
_MUTED = (165, 153, 131)
_RUST = (150, 82, 50)
_LAMP = (240, 190, 95)
_WANDERER = (38, 110, 130)
_THREAT = (165, 45, 35)


@cache
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size)


def _fitting(line: str, size: int, width: int) -> str:
    """The line, cut short where it would run off the picture."""

    font = _font(size)
    if font.getlength(line) <= width:
        return line
    while line and font.getlength(line + "...") > width:
        line = line[:-1]
    return line.rstrip() + "..."


def _on_map(place: Vec3) -> tuple[float, float]:
    return (
        MAP_WIDTH / 2 + (place.x - _MIDDLE_X) * _SCALE,
        HEIGHT / 2 - (place.z - _MIDDLE_Z) * _SCALE,
    )


def _darkness(minute_of_day: int) -> float:
    """None at noon, most at midnight, with dusk and dawn in between."""

    height = -math.cos(minute_of_day / 1440 * 2 * math.pi)
    return min(1.0, max(0.0, 0.25 - height * 1.1)) * 0.55


def _centred(
    draw: ImageDraw.ImageDraw,
    at: tuple[float, float],
    text: str,
    *,
    size: int,
    fill: tuple[int, int, int],
) -> None:
    draw.text(at, text, fill=fill, font=_font(size), anchor="ma")


def _draw_ground(draw: ImageDraw.ImageDraw, town: MockTown) -> None:
    for step in range(-6, 14):
        # Low dunes, so the ground does not read as an empty page.
        y = 40 + step * 62
        draw.arc((-120, y, 520, y + 150), 200, 340, fill=_SAND_DARK, width=3)
        draw.arc((380, y + 28, 1080, y + 170), 200, 335, fill=_SAND_DARK, width=3)
    start = Vec3(x=0.0, y=0.0, z=0.0)
    for goal in (town.deposit.position, *(place.door for place in town.buildings)):
        draw.line((*_on_map(start), *_on_map(goal)), fill=(192, 170, 128), width=16)


def _draw_building(
    draw: ImageDraw.ImageDraw, building: Building, *, minute_of_day: int
) -> None:
    x, y = _on_map(building.position)
    is_open = building.is_open(minute_of_day)
    draw.rectangle((x - 72, y - 50, x + 72, y + 50), fill=_RUST, outline=_INK, width=3)
    draw.line((x - 70, y, x + 70, y), fill=(120, 62, 36), width=3)
    door = _LAMP if is_open else (62, 52, 44)
    draw.rectangle((x - 13, y + 32, x + 13, y + 55), fill=door, outline=_INK, width=2)
    _centred(draw, (x, y - 86), building.name, size=26, fill=_INK)


def _draw_deposit(draw: ImageDraw.ImageDraw, town: MockTown) -> None:
    x, y = _on_map(town.deposit.position)
    draw.polygon(
        [(x - 56, y + 28), (x - 31, y - 31), (x + 8, y - 48), (x + 48, y - 11), (x + 59, y + 28)],
        fill=(112, 96, 88),
        outline=_INK,
        width=3,
    )
    for dx, dy in ((-20, -6), (11, -22), (28, 6)):
        draw.ellipse((x + dx - 6, y + dy - 6, x + dx + 6, y + dy + 6), fill=(176, 104, 66))
    for index in range(town.deposit.stock):
        left = x - 48 + index * 21
        draw.rectangle((left, y + 52, left + 15, y + 67), fill=(176, 104, 66), outline=_INK)
    _centred(draw, (x, y - 84), "Iron", size=26, fill=_INK)


def _draw_person(
    draw: ImageDraw.ImageDraw,
    at: tuple[float, float],
    *,
    name: str,
    colour: tuple[int, int, int],
) -> None:
    x, y = at
    draw.ellipse((x - 15, y - 15, x + 15, y + 15), fill=colour, outline=_PAPER, width=3)
    _centred(draw, (x, y + 19), name, size=22, fill=_PAPER)


def draw_town(
    town: MockTown,
    *,
    title: str,
    minute_of_day: int,
    day: int,
    health: float,
    doing: str | None,
    hostile_distance: float | None,
    diary: Sequence[str],
) -> Image.Image:
    ground = Image.new("RGB", (MAP_WIDTH, HEIGHT), _SAND)
    draw = ImageDraw.Draw(ground)
    _draw_ground(draw, town)
    _draw_deposit(draw, town)
    for building in town.buildings:
        _draw_building(draw, building, minute_of_day=minute_of_day)

    image = Image.new("RGB", (WIDTH, HEIGHT), _PANEL)
    draw = ImageDraw.Draw(image)
    night = Image.new("RGB", (MAP_WIDTH, HEIGHT), (18, 24, 52))
    image.paste(Image.blend(ground, night, _darkness(minute_of_day)), (0, 0))
    for building in town.buildings:
        # Signs and lamps are the last things to go dark.
        x, y = _on_map(building.position)
        is_open = building.is_open(minute_of_day)
        draw.rounded_rectangle((x - 46, y - 18, x + 46, y + 18), 6, fill=_PANEL)
        draw.text(
            (x, y),
            "open" if is_open else "locked",
            fill=_LAMP if is_open else _MUTED,
            font=_font(22),
            anchor="mm",
        )

    where = _on_map(town.position)
    _draw_person(
        draw,
        (where[0], where[1] + (78 if town.inside is not None else 0)),
        name="Wanderer",
        colour=_WANDERER,
    )
    if hostile_distance is not None:
        _draw_person(
            draw,
            (where[0] + hostile_distance * 3, where[1] - 60),
            name="Hungry Bandit",
            colour=_THREAT,
        )

    left = MAP_WIDTH + 28
    draw.text((left, 26), title, fill=_PAPER, font=_font(34))
    draw.text(
        (left, 70),
        f"Day {day}, {minute_of_day // 60:02d}:{minute_of_day % 60:02d}",
        fill=_LAMP,
        font=_font(26),
    )
    lines = [f"{town.money} cats", f"Health {health:.0f}"]
    lines += [f"{count} x {name}" for name, count in sorted(town.carrying.items()) if count]
    for row, line in enumerate(lines):
        draw.text((left, 124 + row * 33), line, fill=_PAPER, font=_font(23))
    top = 124 + len(lines) * 33 + 20
    draw.line((left, top, WIDTH - 28, top), fill=(84, 76, 64), width=2)
    draw.text((left, top + 16), "So far", fill=_MUTED, font=_font(21))
    room = (HEIGHT - top - 116) // 31
    for row, line in enumerate(diary[-room:]):
        draw.text(
            (left, top + 50 + row * 31),
            _fitting(line, 20, WIDTH - left - 20),
            fill=_PAPER,
            font=_font(20),
        )
    if doing is not None:
        draw.text((left, HEIGHT - 48), f"Now: {doing}", fill=_LAMP, font=_font(22))
    return image
