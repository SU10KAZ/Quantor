"""Статический изгиб плиты Миндлина — Рейсснера, элементы MITC4.

В узле три степени свободы (w, rx, ry). Положительные w и нагрузка направлены
вниз, повороты ориентированы как производные w по x и y. Реакции знаковые.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from math import fsum, isfinite, sqrt
from time import perf_counter
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from .mesher import QuadMesh

FloatArray = NDArray[np.float64]
IndexArray = NDArray[np.intp]

if TYPE_CHECKING:
    # Узкий интерфейс двух операций SciPy, поставляемых без аннотаций.
    from typing import Protocol

    class _CSR(Protocol):
        def __getitem__(
            self, key: tuple[NDArray[np.bool_], slice] | tuple[slice, NDArray[np.bool_]]
        ) -> "_CSR": ...

    def csr_matrix(
        data: tuple[FloatArray, tuple[IndexArray, IndexArray]], shape: tuple[int, int]
    ) -> _CSR: ...
    def spsolve(matrix: _CSR, rhs: FloatArray, *, use_umfpack: bool) -> FloatArray: ...
else:
    from scipy.sparse import csr_matrix
    from scipy.sparse.linalg import spsolve


@dataclass(frozen=True)
class Mitc4Input:
    mesh: QuadMesh
    thickness_m: float
    e_modulus_kpa: float
    nu: float
    load_q_kpa: float
    fixed_w_nodes: Sequence[int]
    fixed_rx_nodes: Sequence[int] = ()
    fixed_ry_nodes: Sequence[int] = ()
    winkler_k_kpa_m: float = 0.0
    point_loads: Sequence[tuple[int, float]] = ()


@dataclass(frozen=True)
class Mitc4Output:
    deflections_m: tuple[float, ...]
    max_deflection_m: float
    element_moments_knm_m: tuple[tuple[float, float, float], ...]
    max_abs_mx: float
    max_abs_my: float
    max_abs_mxy: float
    reaction_force_kn: float
    applied_force_kn: float
    equilibrium_imbalance: float
    solve_time_s: float
    moment_imbalance: float


_R = np.array([-1.0, 1.0, 1.0, -1.0])
_S = np.array([-1.0, -1.0, 1.0, 1.0])
_GAUSS = (-1 / sqrt(3), 1 / sqrt(3))


class InsufficientSupportsError(ValueError):
    """Закрепления допускают жёсткое движение части плиты."""


def _shape(r: float, s: float) -> tuple[FloatArray, FloatArray]:
    a, b = 1 + r * _R, 1 + s * _S
    return a * b / 4, np.stack((_R * b, _S * a)) / 4


def _bending(
    xy: FloatArray, r: float, s: float
) -> tuple[FloatArray, FloatArray, FloatArray]:
    _, grad = _shape(r, s)
    jac = grad @ xy
    det = np.linalg.det(jac)
    if not np.all(det > 0):
        raise ValueError("Неположительный якобиан элемента")
    inv = np.linalg.inv(jac)
    derivatives = inv @ grad
    gx, gy = derivatives[:, 0], derivatives[:, 1]
    b = np.zeros((len(xy), 3, 12))
    b[:, 0, 1::3], b[:, 1, 2::3] = gx, gy
    b[:, 2, 1::3], b[:, 2, 2::3] = gy, gx
    return b, inv, det


def _edge_shear(xy: FloatArray, axis: int, side: float) -> FloatArray:
    """Ковариантный сдвиг вдоль ребра в его середине."""
    shape, grad = _shape(0, side) if axis == 0 else _shape(side, 0)
    tangent = grad[axis] @ xy
    row = np.empty((len(xy), 12))
    row[:, ::3] = grad[axis]
    row[:, 1::3] = -tangent[:, 0, None] * shape
    row[:, 2::3] = -tangent[:, 1, None] * shape
    return row


def _elements(
    xy: FloatArray, data: Mitc4Input
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Пакетная сборка матриц элементов, операторов моментов и узловых площадей."""
    xy = xy - xy[:, :1]
    # Для билинейной геометрии достаточно проверить знак якобиана в углах.
    for corner_r, corner_s in zip(_R, _S, strict=True):
        _, grad = _shape(corner_r, corner_s)
        if not np.all(np.linalg.det(grad @ xy) > 0):
            raise ValueError("Вырожденный или неверно ориентированный элемент")
    h, e, nu = data.thickness_m, data.e_modulus_kpa, data.nu
    rigidity = e * h**3 / (12 * (1 - nu**2))
    db = rigidity * np.array([[1, nu, 0], [nu, 1, 0], [0, 0, (1 - nu) / 2]])
    ds = (5 / 6) * e * h / (2 * (1 + nu))
    bottom, top = _edge_shear(xy, 0, -1), _edge_shear(xy, 0, 1)
    left, right = _edge_shear(xy, 1, -1), _edge_shear(xy, 1, 1)
    k = np.zeros((len(xy), 12, 12))
    areas = np.zeros((len(xy), 4))
    for r in _GAUSS:
        for s in _GAUSS:
            b, inv, det = _bending(xy, r, s)
            # MITC4 интерполирует сдвиги в естественных координатах до
            # перехода к физическим осям, в том числе на косых элементах.
            gr = ((1 - s) * bottom + (1 + s) * top) / 2
            gs = ((1 - r) * left + (1 + r) * right) / 2
            g = inv @ np.stack((gr, gs), axis=1)
            stiffness = b.swapaxes(1, 2) @ db @ b + ds * (g.swapaxes(1, 2) @ g)
            k += stiffness * det[:, None, None]
            shape, _ = _shape(r, s)
            areas += det[:, None] * shape
    center, _, _ = _bending(xy, 0, 0)
    return k, -db @ center, areas


def _check_stability(
    xy: FloatArray, cells: IndexArray, fixed: NDArray[np.bool_]
) -> None:
    """Исключаем свободные движения w = a + bx + cy в каждой связной части."""
    neighbors: list[set[int]] = [set() for _ in xy]
    for cell in cells.tolist():
        for i in cell:
            neighbors[i].update(cell)
    seen: set[int] = set()
    for start in range(len(xy)):
        if start in seen:
            continue
        stack = [start]
        rows: list[tuple[float, float, float]] = []
        while stack:
            i = stack.pop()
            if i in seen:
                continue
            seen.add(i)
            stack.extend(neighbors[i] - seen)
            if fixed[3 * i]:
                x, y = xy[i] - xy[start]
                rows.append((1, x, y))
            if fixed[3 * i + 1]:
                rows.append((0, 1, 0))
            if fixed[3 * i + 2]:
                rows.append((0, 0, 1))
        if len(rows) < 3 or np.linalg.matrix_rank(rows) < 3:
            raise InsufficientSupportsError("Недостаточно закреплений плиты")


def _balance(
    xy: FloatArray, loads: FloatArray, reactions: FloatArray
) -> tuple[float, float]:
    """Проверяем сумму сил и работу на двух независимых жёстких поворотах."""
    total = fsum(loads)
    scale = max(fsum(abs(loads)), 1e-12)
    imbalance = abs(fsum(reactions[::3]) + total) / scale
    moment = 0.0
    for axis in range(2):
        arm = xy[:, axis] - xy[:, axis].min()
        residual = fsum((reactions[::3] + loads) * arm) + fsum(reactions[axis + 1 :: 3])
        moment = max(moment, abs(residual) / max(scale * float(arm.max()), 1e-12))
    if not (imbalance <= 1e-6 and moment <= 1e-6):
        raise ValueError("Нарушено равновесие сил или моментов")
    return imbalance, moment


def solve_mitc4(data: Mitc4Input) -> Mitc4Output:
    """Решает линейную задачу с нулевыми закреплениями и узловыми пружинами."""
    start = perf_counter()
    h, e, nu = data.thickness_m, data.e_modulus_kpa, data.nu
    q, k = data.load_q_kpa, data.winkler_k_kpa_m
    if not all(map(isfinite, (h, e, nu, q, k))) or not (
        h > 0 and e > 0 and -1 < nu < 0.5 and k >= 0
    ):
        raise ValueError("Некорректные параметры плиты, основания или нагрузки")
    xy = np.asarray(data.mesh.nodes_xy_m, dtype=float)
    n = len(xy)
    cells = np.asarray(data.mesh.quads)
    if (
        xy.shape != (n, 2)
        or not np.isfinite(xy).all()
        or cells.ndim != 2
        or cells.shape[1] != 4
        or cells.dtype.kind not in "iu"
        or not np.array_equal(np.unique(cells), np.arange(n))
    ):
        raise ValueError("Некорректная сетка или неиспользуемые узлы")
    fixed = np.zeros(3 * n, dtype=bool)
    for axis, indices in enumerate(
        (data.fixed_w_nodes, data.fixed_rx_nodes, data.fixed_ry_nodes)
    ):
        for i in indices:
            if not isinstance(i, (int, np.integer)) or not 0 <= i < n:
                raise ValueError("Индекс опоры вне сетки")
            fixed[3 * i + axis] = True
    if not k:
        _check_stability(xy, cells, fixed)

    local, moments, areas = _elements(xy[cells], data)
    weights = np.bincount(cells.ravel(), weights=areas.ravel())
    force = np.zeros(3 * n)
    force[::3] = q * weights
    for i, value in data.point_loads:
        if (
            not isinstance(i, (int, np.integer))
            or not 0 <= i < n
            or not isfinite(value)
        ):
            raise ValueError("Некорректная узловая нагрузка")
        force[3 * i] += value

    dofs = (3 * cells[:, :, None] + np.arange(3)).reshape(-1, 12)
    rows = np.repeat(dofs, 12, axis=1).ravel()
    cols = np.tile(dofs, (1, 12)).ravel()
    values = local.ravel()
    springs = np.zeros(3 * n)
    if k:
        springs[::3] = k * weights
        w = np.arange(0, 3 * n, 3)
        rows, cols = np.concatenate((rows, w)), np.concatenate((cols, w))
        values = np.concatenate((values, springs[::3]))
    # Симметричное масштабирование до единичной диагонали уравнивает
    # порядки жёсткостей по перемещениям и поворотам.
    diagonal = np.bincount(dofs.ravel(), local.diagonal(axis1=1, axis2=2).ravel())
    scale = 1 / np.sqrt(diagonal + springs)
    scaled = values * (scale[rows] * scale[cols])
    matrix = csr_matrix((scaled, (rows, cols)), shape=(3 * n, 3 * n))
    free = ~fixed
    u = np.zeros(3 * n)

    def residual() -> FloatArray:
        # Вычитаем жёсткое движение относительно первого угла. При тонкой
        # плите это снижает потерю точности в разности больших сдвиговых сил.
        corner = u[dofs[:, :3]]
        relative = u[dofs].reshape(-1, 4, 3) - corner[:, None, :]
        delta = xy[cells] - xy[cells[:, :1]]
        relative[:, :, 0] -= (delta @ corner[:, 1:, None])[:, :, 0]
        internal = local @ relative.reshape(-1, 12, 1)
        return np.bincount(dofs.ravel(), internal.ravel()) + springs * u - force

    if free.any():
        reduced = matrix[free, :][:, free]
        factors = scale[free]
        u[free] = factors * spsolve(reduced, factors * force[free], use_umfpack=False)
        correction = spsolve(reduced, factors * residual()[free], use_umfpack=False)
        u[free] -= factors * correction
    if not all(map(isfinite, u)):
        raise ValueError("Неконечные перемещения или повороты")
    m = (moments @ u[dofs, None])[:, :, 0]
    if not all(map(isfinite, m.ravel())):
        raise ValueError("Неконечные моменты")

    reactions = residual()
    reactions[free] = 0
    reactions -= springs * u
    imbalance, moment = _balance(xy, force[::3], reactions)
    mx, my, mxy = np.abs(m).max(axis=0)
    return Mitc4Output(
        deflections_m=tuple(map(float, u[::3])),
        max_deflection_m=float(np.abs(u[::3]).max()),
        element_moments_knm_m=tuple((float(x), float(y), float(t)) for x, y, t in m),
        max_abs_mx=float(mx),
        max_abs_my=float(my),
        max_abs_mxy=float(mxy),
        reaction_force_kn=fsum(reactions[::3]),
        applied_force_kn=fsum(force[::3]),
        equilibrium_imbalance=imbalance,
        solve_time_s=perf_counter() - start,
        moment_imbalance=moment,
    )
