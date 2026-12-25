# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later



















from __future__ import annotations

import heapq
import math
import random
import sys
from bisect import bisect_left, bisect_right


CHECK_EVERY = 2_000


class TooManyLinks(ValueError):


    def __init__(self, links: int, limit: int):
        super().__init__(f"{links} links over {limit}")
        self.links, self.limit = links, limit


def _check(index: int, cancelled) -> None:
    if index % CHECK_EVERY == 0 and cancelled is not None and cancelled():
        raise InterruptedError("Stopped while the statistics were computed")


def contiguity(features: list, rook: bool, tolerance: float, cancelled=None) -> list:







    owners: dict = {}
    for index, rings in enumerate(features):
        _check(index, cancelled)
        keys = set()
        for ring in rings:
            previous = None
            for x, y in ring:
                key = (round(x / tolerance), round(y / tolerance))
                if rook:
                    if previous is not None and previous != key:
                        keys.add((previous, key) if previous < key else (key, previous))
                else:
                    keys.add(key)
                previous = key
        for key in keys:
            owners.setdefault(key, []).append(index)
    found = [set() for _ in features]
    for position, members in enumerate(owners.values()):
        _check(position, cancelled)
        if len(members) > 1:
            for a in members:
                found[a].update(members)
    for index, neighbours in enumerate(found):
        neighbours.discard(index)
    return [sorted(neighbours) for neighbours in found]


_KD_LEAF = 16


def _build_kdtree(items: list[tuple[float, float, int]]):






    n = len(items)
    if n <= _KD_LEAF:
        return items
    min_x = max_x = items[0][0]
    min_y = max_y = items[0][1]
    for x, y, _ in items:
        if x < min_x:
            min_x = x
        elif x > max_x:
            max_x = x
        if y < min_y:
            min_y = y
        elif y > max_y:
            max_y = y
    axis = 0 if (max_x - min_x) >= (max_y - min_y) else 1
    items.sort(key=(lambda t: t[0]) if axis == 0 else (lambda t: t[1]))
    mid = n >> 1
    split = items[mid][axis]
    return (axis, split, _build_kdtree(items[:mid]), _build_kdtree(items[mid:]))





_SCIPY_WARM_MIN_POINTS = 256
_SCIPY_COLD_MIN_POINTS = 8_000


def _try_scipy_kdtree(n: int):

    threshold = _SCIPY_WARM_MIN_POINTS if "scipy.spatial" in sys.modules else _SCIPY_COLD_MIN_POINTS
    if n < threshold:
        return None, None
    try:
        import numpy as np
        import scipy
        from scipy.spatial import cKDTree


        if tuple(int(part) for part in scipy.__version__.split(".")[:2] if part.isdigit()) < (1, 6):
            return None, None
        return np, cKDTree
    except Exception:  # noqa: BLE001
        return None, None


def _exact_k_nearest_row(tree, coords, index: int, k: int, cutoff: float) -> tuple[list[int], list[float]]:

    x = float(coords[index, 0])
    y = float(coords[index, 1])
    radius = cutoff * (1.0 + 1e-12) if cutoff > 0.0 else 0.0
    candidates = tree.query_ball_point((x, y), r=radius)
    hypot = math.hypot
    scored = []
    for other in candidates:
        if other != index:
            scored.append((hypot(float(coords[other, 0]) - x, float(coords[other, 1]) - y), int(other)))
    if len(scored) < k:

        dists, idxs = tree.query((x, y), k=min(len(coords), max(len(candidates) + k, 2 * k + 4)))
        scored = []
        for other, _d in zip(idxs.tolist(), dists.tolist()):
            if other != index:
                scored.append((hypot(float(coords[other, 0]) - x, float(coords[other, 1]) - y), int(other)))
    scored.sort()
    kept = scored[:k]
    return sorted(other for _d, other in kept), [d for d, _other in kept]


def _k_nearest_scipy(points: list, k: int, cancelled) -> tuple[list, list] | None:
    n = len(points)
    np, cKDTree = _try_scipy_kdtree(n)
    if np is None or cKDTree is None:
        return None
    if cancelled is not None and cancelled():
        raise InterruptedError("Stopped while the statistics were computed")
    coords = np.asarray(points, dtype=np.float64)
    tree = cKDTree(coords)
    q_k = min(k + 2, n)
    chunk_size = 20_000
    neighbours: list = []
    distances: list = []
    for start in range(0, n, chunk_size):
        if cancelled is not None and cancelled():
            raise InterruptedError("Stopped while the statistics were computed")
        end = min(start + chunk_size, n)
        dists, idxs = tree.query(coords[start:end], k=q_k, workers=-1)
        row_ids = np.arange(start, end, dtype=idxs.dtype)


        if q_k == k + 1:
            unique = idxs[:, 0] == row_ids
        else:
            unique = (idxs[:, 0] == row_ids) & (dists[:, k] < dists[:, k + 1] * (1.0 - 1e-12))
        chunk_nb = np.sort(idxs[:, 1:k + 1], axis=1).tolist()
        chunk_ds = dists[:, 1:k + 1].tolist()
        if not bool(unique.all()):
            for local_i in np.flatnonzero(~unique).tolist():
                cutoff = float(dists[local_i, min(k, q_k - 1)])
                nb_row, ds_row = _exact_k_nearest_row(tree, coords, start + local_i, k, cutoff)
                chunk_nb[local_i] = nb_row
                chunk_ds[local_i] = ds_row
        neighbours.extend(chunk_nb)
        distances.extend(chunk_ds)
    return neighbours, distances


def k_nearest(points: list, k: int, cancelled=None) -> tuple:






    n = len(points)
    k = min(k, n - 1)
    if k <= 0:
        return [[] for _ in points], [[] for _ in points]
    if n >= 256:
        fast = _k_nearest_scipy(points, k, cancelled)
        if fast is not None:
            return fast
    tree = _build_kdtree([(x, y, i) for i, (x, y) in enumerate(points)])
    hypot = math.hypot
    heappush = heapq.heappush
    heapreplace = heapq.heapreplace
    neighbours: list = []
    distances: list = []
    if k == 1:
        for index, (x, y) in enumerate(points):
            _check(index, cancelled)
            best_d = math.inf
            best_i = -1
            stack = [(0.0, tree)]
            while stack:
                min_d, node = stack.pop()
                if min_d > best_d:
                    continue
                if type(node) is list:
                    for ox, oy, other in node:
                        if other == index:
                            continue
                        dx = ox - x
                        if dx > best_d or -dx > best_d:
                            continue
                        dy = oy - y
                        if dy > best_d or -dy > best_d:
                            continue
                        d = hypot(dx, dy)
                        if d < best_d or (d == best_d and other < best_i):
                            best_d = d
                            best_i = other
                    continue
                axis, split, left, right = node
                diff = (x if axis == 0 else y) - split
                if diff <= 0.0:
                    if -diff <= best_d:
                        stack.append((-diff, right))
                    stack.append((0.0, left))
                else:
                    if diff <= best_d:
                        stack.append((diff, left))
                    stack.append((0.0, right))
            neighbours.append([best_i])
            distances.append([best_d])
        return neighbours, distances
    for index, (x, y) in enumerate(points):
        _check(index, cancelled)

        heap: list[tuple[float, int]] = []
        worst = math.inf
        stack = [(0.0, tree)]
        while stack:
            min_d, node = stack.pop()
            if min_d > worst:
                continue
            if type(node) is list:
                for ox, oy, other in node:
                    if other == index:
                        continue
                    if len(heap) == k:
                        dx = ox - x
                        if dx > worst or -dx > worst:
                            continue
                        dy = oy - y
                        if dy > worst or -dy > worst:
                            continue
                        d = hypot(dx, dy)
                        entry = (-d, -other)
                        if entry > heap[0]:
                            heapreplace(heap, entry)
                            worst = -heap[0][0]
                    else:
                        d = hypot(ox - x, oy - y)
                        heappush(heap, (-d, -other))
                        if len(heap) == k:
                            worst = -heap[0][0]
                continue
            axis, split, left, right = node
            diff = (x if axis == 0 else y) - split
            if diff <= 0.0:
                if -diff <= worst:
                    stack.append((-diff, right))
                stack.append((0.0, left))
            else:
                if diff <= worst:
                    stack.append((diff, left))
                stack.append((0.0, right))
        kept = sorted((-d, -other) for d, other in heap)
        neighbours.append(sorted(other for _d, other in kept))
        distances.append([d for d, _other in kept])
    return neighbours, distances


def band_for_one_neighbour(points: list, cancelled=None) -> float:


    n = len(points)
    if n < 2:
        return 0.0
    if n >= _SCIPY_WARM_MIN_POINTS:
        np, cKDTree = _try_scipy_kdtree(n)
        if np is not None and cKDTree is not None:
            if cancelled is not None and cancelled():
                raise InterruptedError("Stopped while the statistics were computed")
            coords = np.asarray(points, dtype=np.float64)
            tree = cKDTree(coords)



            dists, _ = tree.query(coords, k=2, workers=-1)
            return float(np.max(dists[:, 1]))
    _neighbours, distances = k_nearest(points, 1, cancelled)
    return max((d[0] for d in distances if d), default=0.0)


def _distance_band_scipy(points: list, limit: float, max_links: int, cancelled) -> list | None:
    n = len(points)
    np, cKDTree = _try_scipy_kdtree(n)
    if np is None or cKDTree is None:
        return None
    if cancelled is not None and cancelled():
        raise InterruptedError("Stopped while the statistics were computed")
    coords = np.asarray(points, dtype=np.float64)
    tree = cKDTree(coords)
    neighbours: list = []
    links = 0
    chunk_size = 4_000
    for start in range(0, n, chunk_size):
        if cancelled is not None and cancelled():
            raise InterruptedError("Stopped while the statistics were computed")
        end = min(start + chunk_size, n)
        batch = coords[start:end]

        counts = tree.query_ball_point(batch, r=limit, return_length=True, workers=-1) - 1
        batch_links = int(counts.sum())
        if links + batch_links > max_links:
            cumulative = np.cumsum(counts)
            first_over = int(np.searchsorted(cumulative, max_links - links, side="right"))
            estimated = int((links + int(cumulative[first_over])) * n / (start + first_over + 1))
            raise TooManyLinks(estimated, max_links)
        links += batch_links
        chunk = tree.query_ball_point(batch, r=limit, return_sorted=True, workers=-1).tolist()
        for offset, near in enumerate(chunk):
            idx = start + offset
            pos = bisect_left(near, idx)
            if pos < len(near) and near[pos] == idx:
                del near[pos]
            neighbours.append(near)
    return neighbours


def distance_band(points: list, distance: float, max_links: int, cancelled=None) -> list:

    if not distance > 0 or len(points) < 2:
        return [[] for _ in points]


    limit = distance * (1.0 + 1e-12)
    n = len(points)
    if n >= 256:
        fast = _distance_band_scipy(points, limit, max_links, cancelled)
        if fast is not None:
            return fast
    tree = _build_kdtree([(x, y, i) for i, (x, y) in enumerate(points)])
    hypot = math.hypot
    neighbours = []
    links = 0
    for index, (x, y) in enumerate(points):
        _check(index, cancelled)
        near = []
        stack = [tree]
        while stack:
            node = stack.pop()
            if type(node) is list:
                for ox, oy, other in node:
                    if other == index:
                        continue
                    dx = ox - x
                    if dx > limit or -dx > limit:
                        continue
                    dy = oy - y
                    if dy > limit or -dy > limit:
                        continue
                    if hypot(dx, dy) <= limit:
                        near.append(other)
                continue
            axis, split, left, right = node
            coord = x if axis == 0 else y
            if coord - limit <= split:
                stack.append(left)
            if coord + limit >= split:
                stack.append(right)
        near.sort()
        links += len(near)
        if links > max_links:

            raise TooManyLinks(int(links * n / (index + 1)), max_links)
        neighbours.append(near)
    return neighbours


def gi_star(values: list, neighbours: list) -> list:






    n = len(values)
    origin = values[0]
    shifted = [value - origin for value in values]
    mean = math.fsum(shifted) / n
    centered = [value - mean for value in shifted]



    spread = math.sqrt(math.fsum(value * value for value in centered) / n)
    out: list = []
    for index, near in enumerate(neighbours):
        if not near or spread == 0:
            out.append(None)
            continue
        weight = len(near) + 1
        denominator = spread * math.sqrt(max(n * weight - weight * weight, 0) / (n - 1))
        if denominator == 0:
            out.append(None)
            continue
        total = math.fsum([centered[index]] + [centered[j] for j in near])
        out.append(total / denominator)
    return out


def two_sided_p(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2.0))


LEVELS = ((3, 0.01), (2, 0.05), (1, 0.10))


def fdr_thresholds(p_values: list) -> dict:

    ordered = sorted(p_values)
    m = len(ordered)
    out = {}
    for level, alpha in LEVELS:
        threshold = 0.0
        for rank, p in enumerate(ordered, 1):
            if p <= alpha * rank / m:
                threshold = p
        out[level] = threshold
    return out


def bh_adjusted_p(p_values: list) -> list:






    valid = [(float(p), idx) for idx, p in enumerate(p_values) if p is not None]
    m = len(valid)
    adjusted: list[float | None] = [None] * len(p_values)
    if m == 0:
        return adjusted
    valid.sort(key=lambda pair: (pair[0], pair[1]))
    running = 1.0
    for pos in range(m - 1, -1, -1):
        p, orig_idx = valid[pos]
        rank = pos + 1
        q = min(running, p * m / rank)
        running = q
        adjusted[orig_idx] = min(1.0, max(0.0, q))
    return adjusted


def gi_bin(z: float | None, p: float | None, thresholds: dict | None = None) -> int | None:

    if z is None or p is None:
        return None
    for level, alpha in LEVELS:
        limit = thresholds[level] if thresholds is not None else alpha
        significant = p <= limit if thresholds is not None else p < alpha
        if significant:
            return level if z > 0 else -level
    return 0


def standardise(values: list) -> list:
    n = len(values)
    mean = sum(values) / n
    spread = math.sqrt(sum((v - mean) ** 2 for v in values) / n)
    if spread == 0:
        return []
    return [(v - mean) / spread for v in values]


def lags(z: list, neighbours: list) -> list:

    return [sum(z[j] for j in near) / len(near) if near else None for near in neighbours]


def _global_moran_numpy(z: list, neighbours: list) -> dict | None:
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return None
    n = len(z)
    z_arr = np.asarray(z, dtype=np.float64)
    deg = np.fromiter((len(near) for near in neighbours), dtype=np.int64, count=n)
    total_edges = int(deg.sum())
    nonzero = deg > 0
    s0 = float(nonzero.sum())
    if s0 == 0.0:
        return None
    inv_k = np.zeros(n, dtype=np.float64)
    inv_k[nonzero] = 1.0 / deg[nonzero]
    u = np.repeat(np.arange(n, dtype=np.int64), deg)
    v = np.fromiter((j for near in neighbours for j in near), dtype=np.int64, count=total_edges)
    sum_z2 = float(np.dot(z_arr, z_arr))
    lag_sum = np.bincount(u, weights=z_arr[v], minlength=n)
    moran = n / s0 * float(np.dot(z_arr, lag_sum * inv_k)) / sum_z2
    expected = -1.0 / (n - 1)


    keys = u * n + v
    if total_edges > 1 and not bool(np.all(keys[1:] >= keys[:-1])):
        keys = np.sort(keys)
    rev_keys = v * n + u
    pos = np.searchsorted(keys, rev_keys)
    pos_clipped = np.minimum(pos, max(total_edges - 1, 0))
    has_rev = (pos < total_edges) & (keys[pos_clipped] == rev_keys)
    s1 = float(inv_k.sum() + np.dot(inv_k[u[has_rev]], inv_k[v[has_rev]]))
    col = np.bincount(v, weights=inv_k[u], minlength=n)
    s2 = float(np.sum((nonzero.astype(np.float64) + col) ** 2))
    var_norm = (n * n * s1 - n * s2 + 3 * s0 * s0) / ((n * n - 1) * s0 * s0) - expected ** 2
    b2 = n * float(np.sum(z_arr ** 4)) / (sum_z2 ** 2)
    var_rand = ((n * ((n * n - 3 * n + 3) * s1 - n * s2 + 3 * s0 * s0)
                 - b2 * ((n * n - n) * s1 - 2 * n * s2 + 6 * s0 * s0))
                / ((n - 1) * (n - 2) * (n - 3) * s0 * s0) - expected ** 2)
    out = {"I": moran, "expected_I": expected, "s0": s0, "s1": s1, "s2": s2}
    for name, variance in (("randomisation", var_rand), ("normality", var_norm)):
        if variance > 0:
            score = (moran - expected) / math.sqrt(variance)
            out[name] = {"variance": variance, "z": score, "p": two_sided_p(score)}
        else:
            out[name] = {"variance": variance, "z": None, "p": None}
    return out


def global_moran(z: list, neighbours: list) -> dict:


    n = len(z)
    if n >= 256:
        fast = _global_moran_numpy(z, neighbours)
        if fast is not None:
            return fast
    lag = lags(z, neighbours)
    s0 = float(sum(1 for near in neighbours if near))
    sum_z2 = sum(v * v for v in z)
    moran = n / s0 * sum(z[i] * lag[i] for i in range(n) if lag[i] is not None) / sum_z2
    expected = -1.0 / (n - 1)
    sets = [set(near) for near in neighbours]
    column = [0.0] * n
    s1 = 0.0
    for i, near in enumerate(neighbours):
        if not near:
            continue
        w_ij = 1.0 / len(near)
        for j in near:
            column[j] += w_ij
            w_ji = 1.0 / len(neighbours[j]) if i in sets[j] else 0.0
            both = (w_ij + w_ji) ** 2
            s1 += both if w_ji else 2.0 * both
    s1 *= 0.5
    s2 = sum(((1.0 if neighbours[i] else 0.0) + column[i]) ** 2 for i in range(n))
    var_norm = (n * n * s1 - n * s2 + 3 * s0 * s0) / ((n * n - 1) * s0 * s0) - expected ** 2
    b2 = n * sum(v ** 4 for v in z) / (sum_z2 ** 2)
    var_rand = ((n * ((n * n - 3 * n + 3) * s1 - n * s2 + 3 * s0 * s0)
                 - b2 * ((n * n - n) * s1 - 2 * n * s2 + 6 * s0 * s0))
                / ((n - 1) * (n - 2) * (n - 3) * s0 * s0) - expected ** 2)
    out = {"I": moran, "expected_I": expected, "s0": s0, "s1": s1, "s2": s2}
    for name, variance in (("randomisation", var_rand), ("normality", var_norm)):
        if variance > 0:
            score = (moran - expected) / math.sqrt(variance)
            out[name] = {"variance": variance, "z": score, "p": two_sided_p(score)}
        else:
            out[name] = {"variance": variance, "z": None, "p": None}
    return out


def local_moran(z: list, neighbours: list, permutations: int, seed: int, cancelled=None) -> tuple:



















    n = len(z)
    denominator = sum(v * v for v in z)
    lag = lags(z, neighbours)
    local = [None if lag[i] is None else (n - 1) * z[i] * lag[i] / denominator for i in range(n)]
    cards = sorted({len(near) for near in neighbours if near})
    p_values: list = [None] * n
    if not cards:
        return local, lag, p_values
    take = min(cards[-1] + 1, n)
    rng = random.Random(seed)  # nosec B311
    prefixes = []
    draws = []
    holders: list = [[] for _ in range(n)]
    for p in range(permutations):
        _check(p, cancelled)
        drawn = rng.sample(range(n), take)
        running, prefix = 0.0, [0.0]
        for position, index in enumerate(drawn):
            running += z[index]
            prefix.append(running)
            holders[index].append((p, position))
        prefixes.append(prefix)
        draws.append(drawn)
    simulated = {}
    for k in cards:
        simulated[k] = sorted(prefix[k] / k for prefix in prefixes)
    for i in range(n):
        _check(i, cancelled)
        k = len(neighbours[i])
        if not k:
            continue
        zi, observed = z[i], lag[i]
        if zi == 0:
            p_values[i] = 1.0
            continue
        ordered = simulated[k]


        greater = permutations - bisect_left(ordered, observed)
        lesser = bisect_right(ordered, observed)
        for p, position in holders[i]:
            if position < k and k < len(draws[p]):
                prefix = prefixes[p]
                base = prefix[k] / k
                fixed = (prefix[k] - zi + z[draws[p][k]]) / k
                greater += int(fixed >= observed) - int(base >= observed)
                lesser += int(fixed <= observed) - int(base <= observed)
        p_values[i] = min(2.0 * (min(greater, lesser) + 1) / (permutations + 1), 1.0)
    return local, lag, p_values


def quadrant(z: float, lag: float | None) -> str | None:
    if lag is None:
        return None
    if z > 0:
        return "HH" if lag > 0 else "HL"
    return "LH" if lag > 0 else "LL"


def ellipse(points: list, weights: list | None = None) -> dict | None:








    if weights is None:
        weights = [1.0] * len(points)
    total = sum(weights)
    if total <= 0 or len(points) < 3:
        return None
    mx = sum(w * x for (x, _y), w in zip(points, weights)) / total
    my = sum(w * y for (_x, y), w in zip(points, weights)) / total
    centered = [(x - mx, y - my) for x, y in points]
    sxx = math.fsum(w * x * x for (x, _y), w in zip(centered, weights)) / total
    syy = math.fsum(w * y * y for (_x, y), w in zip(centered, weights)) / total
    sxy = math.fsum(w * x * y for (x, y), w in zip(centered, weights)) / total
    angle = 0.5 * math.atan2(2.0 * sxy, sxx - syy)
    ca, sa = math.cos(angle), math.sin(angle)


    long_var = math.fsum(w * (x * ca + y * sa) ** 2 for (x, y), w in zip(centered, weights)) / total
    short_var = math.fsum(w * (-x * sa + y * ca) ** 2 for (x, y), w in zip(centered, weights)) / total
    bearing = (90.0 - math.degrees(angle)) % 180.0
    return {"mean_x": mx, "mean_y": my, "sigma_long": math.sqrt(long_var), "sigma_short": math.sqrt(short_var),
            "angle_east_rad": angle, "rotation_deg": bearing, "count": len(points), "weight_sum": total}


def ellipse_scale(std_devs: int | None, confidence: float | None) -> tuple:






    if confidence is not None:
        k = math.sqrt(-2.0 * math.log(1.0 - confidence))
    else:
        k = float(std_devs or 1) * math.sqrt(2.0)
    return k, 1.0 - math.exp(-k * k / 2.0)


def ellipse_ring(shape: dict, k: float, vertices: int = 90) -> list:

    a, b = k * shape["sigma_long"], k * shape["sigma_short"]
    ca, sa = math.cos(shape["angle_east_rad"]), math.sin(shape["angle_east_rad"])
    ring = []
    for step in range(vertices):
        t = 2.0 * math.pi * step / vertices
        u, v = a * math.cos(t), b * math.sin(t)
        ring.append((shape["mean_x"] + u * ca - v * sa, shape["mean_y"] + u * sa + v * ca))
    ring.append(ring[0])
    return ring


def share_inside(points: list, shape: dict, k: float) -> float:
    a, b = k * shape["sigma_long"], k * shape["sigma_short"]
    if a <= 0:
        return 0.0
    ca, sa = math.cos(shape["angle_east_rad"]), math.sin(shape["angle_east_rad"])
    inside = 0
    for x, y in points:
        dx, dy = x - shape["mean_x"], y - shape["mean_y"]
        u, v = dx * ca + dy * sa, -dx * sa + dy * ca
        if b <= 0:
            inside += int(abs(v) <= 1e-12 and abs(u) <= a)
        elif (u / a) ** 2 + (v / b) ** 2 <= 1.0:
            inside += 1
    return inside / len(points) if points else 0.0
