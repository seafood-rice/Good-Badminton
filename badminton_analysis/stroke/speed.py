"""Shuttle launch speed per stroke (spec docs/superpowers/specs/2026-12-15-stroke-launch-speed-design.md).

A shuttle flies under gravity and quadratic drag. With the start (hitter) and end (receiver or
floor) points known in court metres and the flight time fixed, the launch velocity is the one that
reaches the end at that time: a three-unknown shooting problem solved by Newton's method. Pure
Python; nothing here raises for bad input.
"""
import math

G = 9.81                # m/s^2
VT = 6.7                # shuttle terminal velocity, m/s
K = G / (VT * VT)       # drag coefficient per metre: |a_drag| = K * |v|^2
STEP_S = 0.004          # integration step upper bound (RK4)
TOL_M = 0.02            # solver: endpoint error to accept
MAX_ITER = 30
FD = 0.01               # finite-difference step on v0, m/s
MAX_GUESS_MS = 200.0


def _finite(*values):
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
               for v in values)


def _acc(vx, vy, vz):
    s = K * math.sqrt(vx * vx + vy * vy + vz * vz)
    return -s * vx, -s * vy, -G - s * vz


def simulate(p0, v0, t):
    """Position after ``t`` seconds from ``p0`` at launch velocity ``v0`` (court metres, z up)."""
    n = max(10, math.ceil(t / STEP_S))
    dt = t / n
    x, y, z = (float(c) for c in p0)
    vx, vy, vz = (float(c) for c in v0)
    for _ in range(n):
        a1 = _acc(vx, vy, vz)
        b = (vx + 0.5 * dt * a1[0], vy + 0.5 * dt * a1[1], vz + 0.5 * dt * a1[2])
        a2 = _acc(*b)
        c = (vx + 0.5 * dt * a2[0], vy + 0.5 * dt * a2[1], vz + 0.5 * dt * a2[2])
        a3 = _acc(*c)
        d = (vx + dt * a3[0], vy + dt * a3[1], vz + dt * a3[2])
        a4 = _acc(*d)
        x += dt / 6 * (vx + 2 * b[0] + 2 * c[0] + d[0])
        y += dt / 6 * (vy + 2 * b[1] + 2 * c[1] + d[1])
        z += dt / 6 * (vz + 2 * b[2] + 2 * c[2] + d[2])
        vx += dt / 6 * (a1[0] + 2 * a2[0] + 2 * a3[0] + a4[0])
        vy += dt / 6 * (a1[1] + 2 * a2[1] + 2 * a3[1] + a4[1])
        vz += dt / 6 * (a1[2] + 2 * a2[2] + 2 * a3[2] + a4[2])
    return (x, y, z)


def _guess(start, end, t):
    """Horizontal speed from the no-gravity drag solution, vertical from the no-drag one."""
    dx, dy, dz = (end[i] - start[i] for i in range(3))
    d = math.hypot(dx, dy)
    if d < 1e-6:
        return [0.0, 0.0, (dz + 0.5 * G * t * t) / t]
    vh = min((math.exp(min(K * d, 50.0)) - 1.0) / (K * t), MAX_GUESS_MS)
    return [vh * dx / d, vh * dy / d, (dz + 0.5 * G * t * t) / t]


def _det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def _solve3(j, r):
    """``x`` with ``j @ x = r`` by Cramer's rule, or None when ``j`` is singular."""
    det = _det3(j)
    if abs(det) < 1e-12:
        return None
    out = []
    for col in range(3):
        m = [row[:] for row in j]
        for i in range(3):
            m[i][col] = r[i]
        out.append(_det3(m) / det)
    return out


def _err(end, p):
    return math.sqrt(sum((end[i] - p[i]) ** 2 for i in range(3)))


def fit_launch(start, end, t):
    """``(v0, iterations)``: the launch velocity reaching ``end`` from ``start`` in ``t`` s, or None."""
    try:
        start = tuple(start)
        end = tuple(end)
    except TypeError:
        return None
    if len(start) != 3 or len(end) != 3 or not _finite(*start, *end) or not _finite(t) or t <= 0:
        return None
    v = _guess(start, end, t)
    for it in range(MAX_ITER):
        p = simulate(start, v, t)
        err = _err(end, p)
        if err < TOL_M:
            return tuple(v), it
        j = [[0.0] * 3 for _ in range(3)]
        for k in range(3):
            vk = list(v)
            vk[k] += FD
            pk = simulate(start, vk, t)
            for i in range(3):
                j[i][k] = (pk[i] - p[i]) / FD
        step = _solve3(j, [end[i] - p[i] for i in range(3)])
        if step is None or not _finite(*step):
            return None
        lam = 1.0
        cand = [v[i] + step[i] for i in range(3)]
        while lam > 1 / 64 and _err(end, simulate(start, cand, t)) >= err:
            lam /= 2
            cand = [v[i] + lam * step[i] for i in range(3)]
        v = cand
    return None


def launch_kmh(v0):
    """Launch speed of velocity ``v0`` (m/s components) in whole km/h."""
    return int(round(math.sqrt(sum(c * c for c in v0)) * 3.6))
