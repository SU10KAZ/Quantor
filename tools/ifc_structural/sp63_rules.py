"""Проверки плиты по СП 63.13330.2018 и СП 430.1325800.2018.

Входные прочности и модули - МПа, как в реестре; усилия - кН и кН·м.
Коэффициент `gamma_b` вводится один раз внутри проверки: на вход идут табличные
значения без понижения. Только стандартная библиотека.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import cos, fsum, hypot, inf, isclose, radians, sin, sqrt
from types import MappingProxyType
from typing import Final, Literal, get_args

from .contracts import _require_finite, _require_non_negative, _require_positive

RULE_REGISTRY_VERSION: Final = "sp63.2018-sp430.2018-v1"
# Коэффициент условий работы бетона, СП 63 п. 6.1.12.
DEFAULT_GAMMA_B: Final = 0.9
INCOMPLETE_CRACKING_NOTE: Final = (
    "Проверены только Mcrc и длительное раскрытие acrc1; acrc2, acrc3, "
    "длительная ползучесть и нелинейные прогибы не проверяются."
)

ColumnPosition = Literal["interior", "edge", "corner"]

# Предельная деформация сжатого бетона, СП 63 п. 8.1.6.
_EPS_B2: Final = 0.0035
_MIN_REBAR_RATIO: Final = 0.001
_KPA_PER_MPA: Final = 1000.0
# Контур короче или с меньшим моментом инерции считается вырожденным.
_DEGENERATE: Final = 1e-12

_Segment = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class ConcreteGradeSpec:
    """Тяжёлый бетон, СП 63 табл. 6.7, 6.8, 6.11."""

    grade: str
    rb_mpa: float
    rbt_mpa: float
    eb_mpa: float
    rbn_mpa: float
    rbt_ser_mpa: float


@dataclass(frozen=True, slots=True)
class SteelGradeSpec:
    """Арматурная сталь."""

    grade: str
    rs_mpa: float
    rsc_mpa: float
    rsn_mpa: float
    es_mpa: float


CONCRETE_GRADES: Final[Mapping[str, ConcreteGradeSpec]] = MappingProxyType(
    {
        "B20": ConcreteGradeSpec("B20", 11.5, 0.90, 27500.0, 15.0, 1.35),
        "B25": ConcreteGradeSpec("B25", 14.5, 1.05, 30000.0, 18.5, 1.55),
        "B30": ConcreteGradeSpec("B30", 17.0, 1.15, 32500.0, 22.0, 1.75),
        "B35": ConcreteGradeSpec("B35", 19.5, 1.30, 34500.0, 25.5, 1.95),
        "B40": ConcreteGradeSpec("B40", 22.0, 1.40, 36000.0, 29.0, 2.10),
    }
)
STEEL_GRADES: Final[Mapping[str, SteelGradeSpec]] = MappingProxyType(
    {
        "A400": SteelGradeSpec("A400", 340.0, 340.0, 390.0, 200000.0),
        "A500": SteelGradeSpec("A500", 435.0, 400.0, 500.0, 200000.0),
        "A500C": SteelGradeSpec("A500C", 435.0, 400.0, 500.0, 200000.0),
    }
)


def get_material_specs(
    concrete_grade: str = "B30", steel_grade: str = "A500C"
) -> tuple[ConcreteGradeSpec, SteelGradeSpec]:
    """Вернуть записи реестра; неизвестный класс - ошибка, а не замена."""
    if concrete_grade not in CONCRETE_GRADES:
        raise ValueError(f"Класса бетона {concrete_grade!r} нет в реестре")
    if steel_grade not in STEEL_GRADES:
        raise ValueError(f"Класса арматуры {steel_grade!r} нет в реестре")
    return CONCRETE_GRADES[concrete_grade], STEEL_GRADES[steel_grade]


def xi_r(rs_mpa: float, es_mpa: float) -> float:
    """Граничная относительная высота сжатой зоны, СП 63 п. 8.1.6."""
    _require_positive("rs_mpa", rs_mpa)
    _require_positive("es_mpa", es_mpa)
    return 0.8 / (1.0 + rs_mpa / (es_mpa * _EPS_B2))


def alpha_r(xi_r: float) -> float:
    """Граничный относительный момент для заданного `xi_r`."""
    _require_finite("xi_r", xi_r)
    if not 0.0 < xi_r < 1.0:
        raise ValueError("xi_r: требуется 0 < xi_r < 1")
    return xi_r * (1.0 - 0.5 * xi_r)


@dataclass(frozen=True, slots=True)
class WoodArmerMoments:
    """Расчётные моменты по граням, кН·м/м; все неотрицательные."""

    mx_top: float
    my_top: float
    mx_bot: float
    my_bot: float

    def __post_init__(self) -> None:
        _require_non_negative("mx_top", self.mx_top)
        _require_non_negative("my_top", self.my_top)
        _require_non_negative("mx_bot", self.mx_bot)
        _require_non_negative("my_bot", self.my_bot)


def wood_armer_combo(mx: float, my: float, mxy: float) -> WoodArmerMoments:
    """Моменты Вуда - Армера одного сочетания; `+Mx`, `+My` растягивают низ."""
    _require_finite("mx, my, mxy", mx, my, mxy)
    t = abs(mxy)
    return WoodArmerMoments(
        mx_top=max(0.0, t - mx),
        my_top=max(0.0, t - my),
        mx_bot=max(0.0, mx + t),
        my_bot=max(0.0, my + t),
    )


def wood_armer_envelope(
    combos: Sequence[tuple[float, float, float]],
) -> WoodArmerMoments:
    """Огибающая: сначала Вуд - Армер для каждого сочетания, затем максимум."""
    if not combos:
        raise ValueError("combos: нужно хотя бы одно сочетание")
    moments = [wood_armer_combo(mx, my, mxy) for mx, my, mxy in combos]
    return WoodArmerMoments(
        mx_top=max(item.mx_top for item in moments),
        my_top=max(item.my_top for item in moments),
        mx_bot=max(item.mx_bot for item in moments),
        my_bot=max(item.my_bot for item in moments),
    )


@dataclass(frozen=True, slots=True)
class FlexureResult:
    """Требуемая арматура одной грани и направления, мм²/м.

    `None` в `as_req`, `as_governing` и `k_a` - сечение не проходит по сжатой зоне,
    требуемая растянутая арматура не определена.
    """

    alpha_m: float
    alpha_r: float
    over_reinforced_section: bool
    xi: float | None
    xi_r: float
    brittle_failure_risk: bool
    as_req_mm2_per_m: float | None
    as_min_mm2_per_m: float
    as_governing_mm2_per_m: float | None
    governed_by_min_rebar: bool
    k_a: float | None
    gamma_b_applied: float


def check_flexure_sp63(
    m_knm_per_m: float,
    h_mm: float,
    a_mm: float,
    rb_mpa: float,
    rs_mpa: float,
    xi_r_val: float,
    as_prov_mm2_per_m: float,
    *,
    gamma_b: float = DEFAULT_GAMMA_B,
    width_mm: float = 1000.0,
) -> FlexureResult:
    """Изгиб сечения с одиночной арматурой, СП 63 п. 8.1.8 - 8.1.9.

    `m_knm_per_m` - момент Вуда - Армера для проверяемой грани, неотрицательный.
    `rb_mpa` - табличное значение без `gamma_b`. `width_mm` - ширина сжатой зоны
    на 1 м плиты.
    """
    _require_non_negative("m_knm_per_m", m_knm_per_m)
    _require_positive("h_mm", h_mm)
    _require_positive("a_mm", a_mm)
    _require_positive("rb_mpa", rb_mpa)
    _require_positive("rs_mpa", rs_mpa)
    _require_positive("gamma_b", gamma_b)
    _require_positive("width_mm", width_mm)
    _require_non_negative("as_prov_mm2_per_m", as_prov_mm2_per_m)
    if h_mm <= a_mm:
        raise ValueError("h_mm: высота сечения должна быть больше a_mm")
    alpha_limit = alpha_r(xi_r_val)

    h0 = h_mm - a_mm
    rb = gamma_b * rb_mpa
    alpha_m = m_knm_per_m * 1e6 / (rb * width_mm * h0**2)
    xi = 1.0 - sqrt(1.0 - 2.0 * alpha_m) if alpha_m <= 0.5 else None
    over_reinforced = alpha_m > alpha_limit
    as_min = _MIN_REBAR_RATIO * 1000.0 * h0

    as_req: float | None = None
    as_governing: float | None = None
    k_a: float | None = None
    governed_by_min = False
    brittle = over_reinforced or xi is None or xi > xi_r_val
    if xi is not None and not brittle:
        as_req = rb * width_mm * h0 * xi / rs_mpa
        as_governing = max(as_req, as_min)
        governed_by_min = as_req < as_min
        k_a = as_prov_mm2_per_m / as_governing
    return FlexureResult(
        alpha_m=alpha_m,
        alpha_r=alpha_limit,
        over_reinforced_section=over_reinforced,
        xi=xi,
        xi_r=xi_r_val,
        brittle_failure_risk=brittle,
        as_req_mm2_per_m=as_req,
        as_min_mm2_per_m=as_min,
        as_governing_mm2_per_m=as_governing,
        governed_by_min_rebar=governed_by_min,
        k_a=k_a,
        gamma_b_applied=gamma_b,
    )


@dataclass(frozen=True, slots=True)
class PunchingResult:
    """Продавливание без поперечной арматуры.

    Индексы `x` и `y` - направление действия момента, как в СП 63: `ix` - интеграл
    `(x - xc)²` по контуру. Поля `unreduced_*` - контур без учёта проёма.
    `mx_knm`, `my_knm` - моменты, вошедшие в проверку.
    """

    h0_m: float
    ub_m: float
    unreduced_ub_m: float
    ix_m3: float
    iy_m3: float
    wbx_m2: float
    wby_m2: float
    eccentricity_x_m: float
    eccentricity_y_m: float
    unreduced_wbx_m2: float
    unreduced_wby_m2: float
    unreduced_eccentricity_x_m: float
    unreduced_eccentricity_y_m: float
    fb_ult_kn: float
    mb_x_ult_knm: float
    mb_y_ult_knm: float
    mx_knm: float
    my_knm: float
    util: float
    opening_reduction_applied: bool


@dataclass(frozen=True, slots=True)
class _Contour:
    ub: float
    xc: float
    yc: float
    ix: float
    iy: float
    wx: float
    wy: float


def _axis_inertia(
    spans: Sequence[tuple[float, float, float]], ub: float
) -> tuple[float, float, float]:
    """Центр, момент инерции и момент сопротивления по одной оси.

    `spans` - длина отрезка и координаты его концов по этой оси.
    """
    center = fsum(length * (p + q) / 2.0 for length, p, q in spans) / ub
    inertia = fsum(
        length
        * ((p - center) ** 2 + (p - center) * (q - center) + (q - center) ** 2)
        / 3.0
        for length, p, q in spans
    )
    if inertia <= _DEGENERATE:
        raise ValueError("Контур продавливания вырожден: момент инерции равен нулю")
    reach = max(max(abs(p - center), abs(q - center)) for _, p, q in spans)
    return center, inertia, inertia / reach


def _contour_properties(segments: Sequence[_Segment]) -> _Contour:
    lengths = [hypot(x1 - x0, y1 - y0) for x0, y0, x1, y1 in segments]
    ub = fsum(lengths)
    if ub <= _DEGENERATE:
        raise ValueError("Контур продавливания вырожден: длина равна нулю")
    pairs = list(zip(lengths, segments, strict=True))
    xc, ix, wx = _axis_inertia([(n, s[0], s[2]) for n, s in pairs], ub)
    yc, iy, wy = _axis_inertia([(n, s[1], s[3]) for n, s in pairs], ub)
    return _Contour(ub=ub, xc=xc, yc=yc, ix=ix, iy=iy, wx=wx, wy=wy)


def _cut_sector(
    segments: Sequence[_Segment], ux: float, uy: float, slope: float
) -> list[_Segment]:
    """Убрать части контура внутри сектора из начала координат.

    `(ux, uy)` - ось сектора, `slope` - тангенс половины его угла.
    """
    kept: list[_Segment] = []
    for x0, y0, x1, y1 in segments:
        lo, hi = 0.0, 1.0
        for side in (1.0, -1.0):
            # Точка внутри сектора, когда обе функции границ положительны.
            f0 = slope * (x0 * ux + y0 * uy) + side * (x0 * uy - y0 * ux)
            f1 = slope * (x1 * ux + y1 * uy) + side * (x1 * uy - y1 * ux)
            if f0 <= 0.0 and f1 <= 0.0:
                hi = lo
            elif f0 <= 0.0:
                lo = max(lo, f0 / (f0 - f1))
            elif f1 <= 0.0:
                hi = min(hi, f0 / (f0 - f1))
        if hi - lo <= _DEGENERATE:
            kept.append((x0, y0, x1, y1))
            continue
        dx, dy = x1 - x0, y1 - y0
        if lo > _DEGENERATE:
            kept.append((x0, y0, x0 + lo * dx, y0 + lo * dy))
        if hi < 1.0 - _DEGENERATE:
            kept.append((x0 + hi * dx, y0 + hi * dy, x1, y1))
    return kept


def _opening_segments(
    segments: Sequence[_Segment],
    *,
    load_half_x_m: float,
    load_half_y_m: float,
    h_m: float,
    opening_dist_m: float | None,
    opening_width_m: float | None,
    opening_angle_deg: float,
) -> list[_Segment]:
    """Контур без участка между касательными к проёму ближе `6h`."""
    _require_finite("opening_angle_deg", opening_angle_deg)
    if opening_dist_m is None and opening_width_m is None:
        return list(segments)
    if opening_dist_m is None or opening_width_m is None:
        raise ValueError("Для проёма нужны и opening_dist_m, и opening_width_m")
    _require_non_negative("opening_dist_m", opening_dist_m)
    _require_positive("opening_width_m", opening_width_m)
    limit = 6.0 * h_m
    if opening_dist_m >= limit or isclose(opening_dist_m, limit):
        return list(segments)
    angle = radians(opening_angle_deg)
    ux, uy = cos(angle), sin(angle)
    # Расстояние по лучу от центра площадки до её грани.
    face = min(
        load_half_x_m / abs(ux) if ux else inf,
        load_half_y_m / abs(uy) if uy else inf,
    )
    slope = opening_width_m / 2.0 / (face + opening_dist_m)
    return _cut_sector(segments, ux, uy, slope)


def _punching(
    segments: Sequence[_Segment],
    reduced_segments: Sequence[_Segment],
    *,
    force_kn: float,
    mx_sup_knm: float,
    my_sup_knm: float,
    h0_m: float,
    rbt_mpa: float,
    gamma_b: float,
) -> PunchingResult:
    full = _contour_properties(segments)
    net = _contour_properties(reduced_segments)
    force = abs(force_kn)
    # Единственное деление на два: в проверку идёт половина опорного момента.
    mx_local = abs(mx_sup_knm) / 2.0
    my_local = abs(my_sup_knm) / 2.0
    # Проём сдвигает центр тяжести контура. Знак опорного момента не известен,
    # поэтому момент от сдвига складывается в запас.
    mx = mx_local + force * abs(net.xc - full.xc)
    my = my_local + force * abs(net.yc - full.yc)

    strength = gamma_b * rbt_mpa * _KPA_PER_MPA * h0_m
    fb = strength * net.ub
    mbx = strength * net.wx
    mby = strength * net.wy
    if min(fb, mbx, mby) <= 0.0:
        raise ValueError("Предельное усилие продавливания равно нулю")
    force_ratio = force / fb
    moment_ratio = mx / mbx + my / mby
    return PunchingResult(
        h0_m=h0_m,
        ub_m=net.ub,
        unreduced_ub_m=full.ub,
        ix_m3=net.ix,
        iy_m3=net.iy,
        wbx_m2=net.wx,
        wby_m2=net.wy,
        eccentricity_x_m=mx / force if force else 0.0,
        eccentricity_y_m=my / force if force else 0.0,
        unreduced_wbx_m2=full.wx,
        unreduced_wby_m2=full.wy,
        unreduced_eccentricity_x_m=mx_local / force if force else 0.0,
        unreduced_eccentricity_y_m=my_local / force if force else 0.0,
        fb_ult_kn=fb,
        mb_x_ult_knm=mbx,
        mb_y_ult_knm=mby,
        mx_knm=mx,
        my_knm=my,
        util=force_ratio + min(moment_ratio, 0.5 * force_ratio),
        opening_reduction_applied=list(reduced_segments) != list(segments),
    )


def _validate_punching(
    *,
    force_kn: float,
    mx_sup_knm: float,
    my_sup_knm: float,
    h_m: float,
    h0_m: float,
    rbt_mpa: float,
    gamma_b: float,
) -> None:
    _require_finite("force, mx_sup, my_sup", force_kn, mx_sup_knm, my_sup_knm)
    _require_positive("h_m", h_m)
    _require_positive("h0_m", h0_m)
    _require_positive("rbt_mpa", rbt_mpa)
    _require_positive("gamma_b", gamma_b)
    if h0_m >= h_m:
        raise ValueError("h0_m: рабочая высота должна быть меньше h_m")


def check_punching_column_sp63(
    force_kn: float,
    mx_sup_knm: float,
    my_sup_knm: float,
    *,
    column_x_m: float,
    column_y_m: float,
    h_m: float,
    h0_m: float,
    rbt_mpa: float,
    gamma_b: float = DEFAULT_GAMMA_B,
    position: ColumnPosition = "interior",
    edge_dist_x_m: float = 0.0,
    edge_dist_y_m: float = 0.0,
    opening_dist_m: float | None = None,
    opening_width_m: float | None = None,
    opening_angle_deg: float = 0.0,
) -> PunchingResult:
    """Продавливание колонной, СП 63 раздел 8.1.

    Моменты - полные опорные, вдвое их делит сама проверка. `edge` - край плиты
    со стороны `-X`, `corner` - края со сторон `-X` и `-Y`; `edge_dist_*` -
    расстояние от грани колонны до края. Для них проверяется только незамкнутый
    контур, а сдвиг его центра от оси колонны вызывающий включает в моменты.

    Проём: `opening_dist_m` - от грани колонны, `opening_width_m` - размер поперёк
    луча из центра колонны, `opening_angle_deg` - угол луча от оси `+X`.
    """
    _validate_punching(
        force_kn=force_kn,
        mx_sup_knm=mx_sup_knm,
        my_sup_knm=my_sup_knm,
        h_m=h_m,
        h0_m=h0_m,
        rbt_mpa=rbt_mpa,
        gamma_b=gamma_b,
    )
    _require_positive("column_x_m", column_x_m)
    _require_positive("column_y_m", column_y_m)
    _require_non_negative("edge_dist_x_m", edge_dist_x_m)
    _require_non_negative("edge_dist_y_m", edge_dist_y_m)
    if position not in get_args(ColumnPosition):
        raise ValueError("position: допустимы interior, edge, corner")

    bx = (column_x_m + h0_m) / 2.0
    by = (column_y_m + h0_m) / 2.0
    # На свободной стороне контур доходит до края плиты.
    left = -bx if position == "interior" else -(column_x_m / 2.0 + edge_dist_x_m)
    bottom = -(column_y_m / 2.0 + edge_dist_y_m) if position == "corner" else -by
    segments: list[_Segment] = [(left, by, bx, by), (bx, by, bx, bottom)]
    if position != "corner":
        segments.append((bx, bottom, left, bottom))
    if position == "interior":
        segments.append((left, bottom, left, by))

    reduced = _opening_segments(
        segments,
        load_half_x_m=column_x_m / 2.0,
        load_half_y_m=column_y_m / 2.0,
        h_m=h_m,
        opening_dist_m=opening_dist_m,
        opening_width_m=opening_width_m,
        opening_angle_deg=opening_angle_deg,
    )
    return _punching(
        segments,
        reduced,
        force_kn=force_kn,
        mx_sup_knm=mx_sup_knm,
        my_sup_knm=my_sup_knm,
        h0_m=h0_m,
        rbt_mpa=rbt_mpa,
        gamma_b=gamma_b,
    )


def check_punching_wall_end_sp63(
    force_kn: float,
    mx_sup_knm: float,
    my_sup_knm: float,
    *,
    b1_m: float,
    length_m: float,
    h_m: float,
    h0_m: float,
    rbt_mpa: float,
    gamma_b: float = DEFAULT_GAMMA_B,
    opening_dist_m: float | None = None,
    opening_width_m: float | None = None,
    opening_angle_deg: float = 270.0,
) -> PunchingResult:
    """Продавливание торцом стены: П-образный контур.

    `b1_m` - толщина стены вдоль `X`, `length_m` - длина участка торца вдоль `Y`;
    торец обращён к `-Y`. При `b = b1 + h0`, `a = length + h0` без проёма получается
    `ub = b + 2a`, `yc = a²/ub` от торца, `wx = b²/6 + ab`,
    `wy = (2a³/3 - ub·yc²) / (a - yc)`. Проём задаётся как для колонны, луч идёт
    из центра участка; 270° - проём перед торцом.
    """
    _validate_punching(
        force_kn=force_kn,
        mx_sup_knm=mx_sup_knm,
        my_sup_knm=my_sup_knm,
        h_m=h_m,
        h0_m=h0_m,
        rbt_mpa=rbt_mpa,
        gamma_b=gamma_b,
    )
    _require_positive("b1_m", b1_m)
    _require_positive("length_m", length_m)

    x = (b1_m + h0_m) / 2.0
    y = (length_m + h0_m) / 2.0
    segments: list[_Segment] = [(-x, y, -x, -y), (-x, -y, x, -y), (x, -y, x, y)]
    reduced = _opening_segments(
        segments,
        load_half_x_m=b1_m / 2.0,
        load_half_y_m=length_m / 2.0,
        h_m=h_m,
        opening_dist_m=opening_dist_m,
        opening_width_m=opening_width_m,
        opening_angle_deg=opening_angle_deg,
    )
    return _punching(
        segments,
        reduced,
        force_kn=force_kn,
        mx_sup_knm=mx_sup_knm,
        my_sup_knm=my_sup_knm,
        h0_m=h0_m,
        rbt_mpa=rbt_mpa,
        gamma_b=gamma_b,
    )


@dataclass(frozen=True, slots=True)
class CrackingResult:
    """Момент трещинообразования и длительное раскрытие `acrc1`.

    Без трещины `xm_m` и `sigma_s_kpa` относятся к упругому сечению,
    `psi_s` равен нижнему пределу 0,2.
    """

    mcrc_knm: float
    xm_m: float
    ired_m4: float
    ls_m: float
    psi_s: float
    sigma_s_kpa: float
    acrc1_mm: float
    exceeds_limit: bool
    limit_mm: float
    incomplete_check_note: str = INCOMPLETE_CRACKING_NOTE


def _cracked_section(
    ms: float,
    n_kn: float,
    *,
    width: float,
    h0: float,
    ratio: float,
    as_m2: float,
    as_prime_m2: float,
    a_prime: float,
) -> tuple[float, float]:
    """Высота сжатой зоны и напряжение в арматуре сечения с трещиной.

    `ms` - момент относительно растянутой арматуры, `n_kn` > 0 - растяжение.
    """

    def resultants(x: float) -> tuple[float, float]:
        # Сила и момент относительно As при единичной кривизне, делённые на Eb_red.
        concrete = width * x**2 / 2.0
        opposite = ratio * as_prime_m2 * (x - a_prime)
        axial = ratio * as_m2 * (h0 - x) - concrete - opposite
        moment = concrete * (h0 - x / 3.0) + opposite * (h0 - a_prime)
        return axial, moment

    def balance(x: float) -> float:
        axial, moment = resultants(x)
        return ms * axial - n_kn * moment

    if ms <= 0.0 or balance(h0) >= 0.0:
        raise ValueError(
            "Нейтральная ось вне рабочей высоты: сечение вне области проверки"
        )
    lo, hi = 0.0, h0
    for _ in range(100):
        middle = (lo + hi) / 2.0
        if balance(middle) > 0.0:
            lo = middle
        else:
            hi = middle
    xm = (lo + hi) / 2.0
    _, resistance = resultants(xm)
    if resistance <= 0.0:
        raise ValueError("Сечение вне области проверки трещин")
    return xm, ms * ratio * (h0 - xm) / resistance


def check_cracking_sp63(
    ml_knm: float,
    *,
    h_m: float,
    h0_m: float,
    as_mm2: float,
    ds_m: float,
    eb_mpa: float,
    es_mpa: float,
    rbn_mpa: float,
    rbt_ser_mpa: float,
    n_kn: float = 0.0,
    nl_kn: float | None = None,
    as_prime_mm2: float = 0.0,
    a_prime_m: float | None = None,
    width_m: float = 1.0,
    eps_b1_red: float = 0.0015,
    limit_mm: float = 0.3,
) -> CrackingResult:
    """Трещины от длительного момента, СП 63 п. 8.2.

    Усилия и площади арматуры относятся к полосе шириной `width_m`. Для Mcrc
    используется полная сила N (растяжение положительно), для acrc1 только
    длительное сочетание Ml, Nl (по умолчанию Nl = N). Второй слой задаётся
    площадью As' и расстоянием a' от сжатой грани.
    """
    _require_non_negative("ml_knm", ml_knm)
    if nl_kn is None:
        nl_kn = n_kn
    _require_finite("n_kn, nl_kn", n_kn, nl_kn)
    _require_non_negative("as_prime_mm2", as_prime_mm2)
    if as_prime_mm2 and a_prime_m is None:
        raise ValueError("Для второго слоя арматуры требуется a_prime_m")
    if a_prime_m is not None and not 0.0 < a_prime_m < h0_m:
        raise ValueError("a_prime_m: требуется 0 < a_prime_m < h0_m")
    a_prime = a_prime_m or 0.0
    for name, value in (
        ("h_m", h_m),
        ("h0_m", h0_m),
        ("as_mm2", as_mm2),
        ("ds_m", ds_m),
        ("eb_mpa", eb_mpa),
        ("es_mpa", es_mpa),
        ("rbn_mpa", rbn_mpa),
        ("rbt_ser_mpa", rbt_ser_mpa),
        ("width_m", width_m),
        ("eps_b1_red", eps_b1_red),
        ("limit_mm", limit_mm),
    ):
        _require_positive(name, value)
    if h0_m >= h_m:
        raise ValueError("h0_m: рабочая высота должна быть меньше h_m")

    as_m2 = as_mm2 * 1e-6
    as_prime_m2 = as_prime_mm2 * 1e-6
    es_kpa = es_mpa * _KPA_PER_MPA
    alpha = es_mpa / eb_mpa
    concrete = width_m * h_m
    steel = alpha * as_m2
    steel_prime = alpha * as_prime_m2
    area = concrete + steel + steel_prime
    # yc - от сжатой грани.
    yc = (concrete * h_m / 2.0 + steel * h0_m + steel_prime * a_prime) / area
    inertia = (
        width_m * h_m**3 / 12.0
        + concrete * (yc - h_m / 2.0) ** 2
        + steel * (h0_m - yc) ** 2
        + steel_prime * (yc - a_prime) ** 2
    )
    wred = inertia / (h_m - yc)
    mcrc = 1.3 * wred * rbt_ser_mpa * _KPA_PER_MPA - n_kn * wred / area
    if mcrc <= 0.0:
        raise ValueError("Трещина от одной продольной силы: вне области проверки")

    # Высота растянутой зоны - упругая, в пределах 2a ... 0,5h, СП 63 п. 8.2.17.
    tension_height = min(max(h_m - yc, 2.0 * (h_m - h0_m)), 0.5 * h_m)
    abt = width_m * tension_height
    ls = min(40.0 * ds_m, 0.4, max(10.0 * ds_m, 0.1, 0.5 * abt * ds_m / as_m2))

    if ml_knm <= mcrc:
        xm = yc
        sigma = alpha * (ml_knm * (h0_m - yc) / inertia + nl_kn / area)
        psi = 0.2
        acrc1 = 0.0
    else:
        xm, sigma = _cracked_section(
            ml_knm - nl_kn * (h0_m - yc),
            nl_kn,
            width=width_m,
            h0=h0_m,
            ratio=es_mpa * eps_b1_red / rbn_mpa,
            as_m2=as_m2,
            as_prime_m2=as_prime_m2,
            a_prime=a_prime,
        )
        psi = min(1.0, max(0.2, 1.0 - 0.8 * mcrc / ml_knm))
        # Для рассматриваемого изгиба с продольной силой принято phi_3 = 1,0.
        acrc1 = 1000.0 * 1.4 * 0.5 * psi * sigma / es_kpa * ls
    return CrackingResult(
        mcrc_knm=mcrc,
        xm_m=xm,
        ired_m4=inertia,
        ls_m=ls,
        psi_s=psi,
        sigma_s_kpa=sigma,
        acrc1_mm=acrc1,
        exceeds_limit=acrc1 > limit_mm,
        limit_mm=limit_mm,
    )
