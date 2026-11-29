"""Historial en memoria de valores para gráficas y exportación."""

from __future__ import annotations

from collections import deque


class History:
    def __init__(self, maxlen: int = 100_000):
        self.maxlen = maxlen
        self._data: dict[str, deque[tuple[float, float]]] = {}

    def add(self, key: str, t: float, value: float) -> None:
        dq = self._data.get(key)
        if dq is None:
            dq = self._data[key] = deque(maxlen=self.maxlen)
        dq.append((t, float(value)))

    def series(self, key: str, since: float | None = None) -> tuple[list[float], list[float]]:
        dq = self._data.get(key)
        if not dq:
            return [], []
        items = list(dq)
        if since is not None:
            # búsqueda binaria del primer punto >= since
            lo, hi = 0, len(items)
            while lo < hi:
                mid = (lo + hi) // 2
                if items[mid][0] < since:
                    lo = mid + 1
                else:
                    hi = mid
            items = items[lo:]
        return [p[0] for p in items], [p[1] for p in items]

    def first_time(self, key: str) -> float | None:
        dq = self._data.get(key)
        return dq[0][0] if dq else None

    def keys(self) -> list[str]:
        return list(self._data)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return sum(len(d) for d in self._data.values())
