"""The lines on the map, made from the shapes in the schedule."""

import math

from .schedule import Schedule


def thin(points: list[tuple[float, float]], slack: float) -> list[tuple[float, float]]:
    """Drop the points that don't change how a line looks (Douglas-Peucker)."""
    keep, waiting = {0, len(points) - 1}, [(0, len(points) - 1)]
    while waiting:
        first, last = waiting.pop()
        (ay, ax), (by, bx) = points[first], points[last]
        length = math.hypot(bx - ax, by - ay)
        worst, at = slack, None
        for i in range(first + 1, last):
            y, x = points[i]
            if length:
                away = abs((bx - ax) * (ay - y) - (ax - x) * (by - ay)) / length
            else:
                away = math.hypot(x - ax, y - ay)
            if away > worst:
                worst, at = away, i
        if at:
            keep.add(at)
            waiting += [(first, at), (at, last)]
    return [points[i] for i in sorted(keep)]


def lines(schedule: Schedule, slack: float = 0.00006) -> list[dict]:
    """Every route with the paths most of its trips take. Detours and branches make several."""
    used = schedule.db.execute(
        "SELECT route, shape, count(*) AS n, substr(sign, 1, 2) AS way FROM trips "
        "WHERE shape != '' GROUP BY route, shape ORDER BY n DESC"
    )
    chosen: dict[str, dict[str, list[tuple[str, int]]]] = {}
    for route, shape, count, way in used:
        shapes = chosen.setdefault(route, {}).setdefault(way, [])
        if len(shapes) < 4 and (not shapes or count >= shapes[0][1] / 6):
            shapes.append((shape, count))
    drawn = []
    for route, ways in chosen.items():
        info = schedule.routes[route]
        paths = []
        for shape, _ in [s for shapes in ways.values() for s in shapes]:
            points = schedule.db.execute(
                "SELECT lat, lon FROM shapes WHERE id = ? ORDER BY seq", (shape,)
            ).fetchall()
            if len(points) > 1:
                paths.append([[round(y, 5), round(x, 5)] for y, x in thin(points, slack)])
        drawn.append({"id": route, "name": info.name, "kind": info.kind, "paths": paths})
    return drawn
