import type {
  CadMonolithMaskElementRead as Element,
  CadMonolithSheetMasksRead,
} from '@quantor/api-client';

import { hasLocalGap } from './mask-review';
import {
  maskLayer,
  normalizeMonolithPoint,
  pageToTiltedPoint,
  pdfAxisSpans,
  viewGrids,
} from './monolith-painter';
import { reviewGroups, type ReviewPriority } from './review-groups';

const stairChecks = new Map([
  ['pitch', 'Сверьте шаг ступеней и пропуски линий'],
  ['break', 'Уточните, где разрыв нижнего марша'],
  ['count', 'Сверьте число ступеней в обоих маршах'],
  ['alignment', 'Проверьте смещение ступеней между маршами'],
  ['arrows', 'Проверьте направления стрелок подъёма'],
  ['landing', 'Уточните заднюю грань площадки'],
  ['outside', 'Сверьте площадку с краем плиты и вырезами'],
  ['overlap', 'Проверьте пересечение площадки со стенами и колоннами'],
]);

const engineReasons = new Map<string, [ReviewPriority, string]>([
  ['opening_mark', [1, 'Ниша со знаком проёма · отверстие или стена']],
  ['unhatched_gap', [1, 'Полоса без штриховки между стенами']],
  ['unhatched_strip', [1, 'Полоса без штриховки · балка или стена']],
  ['sparse_hatch', [1, 'Редкая штриховка · стена или плита']],
  ['crossed_by_leader', [1, 'Вместо штриховки выноска · стена или пустое место']],
  ['edge_cut', [1, 'Контур обрезан краем плана']],
  ['pit_or_opening', [3, 'Приямок или отверстие']],
  ['opening_unconfirmed', [3, 'Знак проёма без подтверждения · вырез не сделан']],
  ['underlay_edge', [4, 'Край плиты взят с подложки']],
  ['slab_unconfirmed', [1, 'Плита не подтверждена · в объём не вошла']],
  ['slab_edge_gap', [1, 'Просвет в крае плиты · сверьте с чертежом']],
  ['sheet_cut', [1, 'План обрезан краем листа · продолжение на соседнем']],
  ['view_skipped', [1, 'Вид не построен · причина в замечаниях листа']],
  ['upright_unmarked', [1, 'Закраска без марки · стена или парапет']],
  ['key_plan', [4, 'Контур на компоновочной схеме']],
  ['no_own_label', [2, 'Балка без своей подписи · объёма нет']],
  ['labels_conflict', [2, 'Балка: подписи противоречат']],
  ['open_end', [2, 'Балка: конец не найден']],
  ['no_slab', [2, 'Балка: рядом нет плиты']],
  ['outside_slab', [2, 'Балка вне плиты']],
  ['slab_thickness_unknown', [2, 'Балка: толщина плиты не прочитана']],
  ['slab_top_unknown', [2, 'Балка: верх плиты не прочитан']],
  ['composite_section', [2, 'Балка: составное сечение']],
  ['not_below_slab', [2, 'Балка не выступает из плиты']],
  ['no_height', [2, 'Балка: высота не прочитана']],
  ['no_label', [2, 'Участок другой толщины без марки']],
  ['open_edge', [2, 'Край участка толщины не замкнут']],
  ['no_region', [2, 'Участок другой толщины без границы']],
  ['capital_frame_not_found', [2, 'Капитель: рамка не найдена']],
  ['capital_dimension_mismatch', [2, 'Капитель: размер не сошёлся с рамкой']],
  ['capital_no_dimension', [2, 'Капитель: нет размера']],
  ['capital_double_frame', [2, 'Капитель: двойная рамка']],
  ['capital_label_conflict', [2, 'Капитель: разные подписи у одной рамки']],
  ['capital_no_units', [2, 'Капитель: в подписи нет единиц']],
  ['capital_outside_slab', [2, 'Капитель: рамка вне плиты']],
  ['capital_slab_thickness_unknown', [2, 'Капитель: толщина плиты не прочитана']],
  ['capital_geometry_error', [2, 'Капитель: негодная рамка']],
  ['capital_not_thicker', [2, 'Капитель не толще плиты']],
  ['capital_frame_overlap', [2, 'Капитель: рамки пересекаются']],
]);

function cause(el: Element): [ReviewPriority, string] {
  const d = el.details;
  const known = typeof d?.reason === 'string' && engineReasons.get(d.reason);
  if (known) return known;
  if (maskLayer(el) === 'vertical_review') return [0, 'Возможная стена или колонна за сеткой осей'];
  if (d?.reason === 'outside_grid') return [0, 'За границей сетки'];
  if (d?.dimension_conflict === true) return [2, 'Грань совпала с размерной линией'];
  if (hasLocalGap(el)) return [2, 'Зазор у капители'];
  if (d?.state === 'ambiguous_intersection') return [2, 'Пересечение зон'];
  if (el.element_class === 'unresolved_zone') return [2, 'Спорная толщина'];
  if (el.element_class === 'stair_review')
    return [3, 'Возможная лестница · ступени и знак разрыва'];
  if (el.element_class === 'shaft_review') {
    if (d?.opening_review === 'stairs') {
      const check = typeof d.stair_hold === 'string' && stairChecks.get(d.stair_hold);
      return [3, check ? `Лестница без 3D · ${check}` : 'Проверить вырез у лестницы'];
    }
    if (d?.opening_review === 'partial') return [3, 'Знак проёма с неполной рамкой'];
    return [3, 'Возможный проём'];
  }
  if (d?.reason === 'missing_opening') return [3, 'Возможный пропуск проёма'];
  if (d?.reason === 'small_ring') return [3, 'Малое внутреннее кольцо'];
  if (d?.reason === 'narrow_gap') return [3, 'Узкий вырез или разрыв'];
  if (d?.reason === 'narrow_bridge') return [3, 'Узкая перемычка'];
  if (d?.reason === 'mixed_overlay') return [3, 'Расхождение растра и вектора'];
  if (d?.reason === 'tile_seam') return [4, 'Стык растровых фрагментов'];
  if (d?.reason === 'vertical_contact') return [3, 'Примыкание к стене или колонне'];
  if (d?.outside === true) return [3, 'Вне плиты'];
  if (d?.vertical_overlap === true) return [3, 'Пересечение со стеной или колонной'];
  if (d?.reason === 'small_component') return [4, 'Малая часть контура'];
  if (el.element_class === 'perimeter_review') return [4, 'Проверить периметр'];
  if (typeof d?.reason === 'string') return [5, d.reason];
  if (['review', 'frame', 'stairs'].includes(el.element_class)) return [5, 'Проверить контур'];
  return [6, 'Выборочная сверка'];
}

function span(axes: Record<string, number> | undefined, point: number) {
  const marks = Object.entries(axes ?? {}).sort((a, b) => a[1] - b[1]);
  if (marks.some(([, v], i) => !Number.isFinite(v) || v === marks[i - 1]?.[1])) return;
  const i = marks.findIndex(([, v]) => v >= point);
  if (i < 0) return;
  if (marks[i]![1] === point) return [marks[i]![0]];
  if (i > 0) return [marks[i - 1]![0], marks[i]![0]];
}

function location(masks: CadMonolithSheetMasksRead, el: Element) {
  const view = el.details?.view;
  if (typeof view !== 'string' || !/^[1-9]\d*\.[1-9]\d*$/.test(view)) return;
  const [page, roi] = view.split('.').map(Number);
  if (page !== masks.page_index) return;
  const shown = viewGrids(masks);
  const grids = shown.filter((g) => g.roi === roi);
  const axes = shown.length ? grids.length === 1 && grids[0]?.axes : masks.axes;
  if (!axes || (axes.rotation_deg ?? 0) % 90 !== 0) return;
  let left = Infinity,
    top = Infinity,
    right = -Infinity,
    bottom = -Infinity;
  for (const polygon of el.polygons_pt) {
    for (const [x, y] of polygon[0] ?? []) {
      if (x === undefined || y === undefined || !Number.isFinite(x + y)) return;
      left = Math.min(left, x);
      right = Math.max(right, x);
      top = Math.min(top, y);
      bottom = Math.max(bottom, y);
    }
  }
  if (!(left < right && top < bottom)) return;
  const rotated = (axes.rotation_deg ?? 0) % 180 !== 0;
  const [x, y] = pageToTiltedPoint((left + right) / 2, (top + bottom) / 2, axes.tilt_deg ?? 0);
  const a = span(axes.x_pt, rotated ? y : x);
  const b = span(axes.y_pt, rotated ? x : y);
  if (!a || !b) return;
  // Сопоставляем форму в PDF, не вычисляя физические размеры.
  const shape = el.polygons_pt.map((poly) =>
    poly.map((ring) => ring.map(([u, v]) => [u! - left, v! - top])),
  );
  return { place: `${a.join('–')} / ${b.join('–')}`, key: [view, a, b, shape] };
}

function verticalPlace(
  masks: CadMonolithSheetMasksRead,
  el: Element,
  spans: ReturnType<typeof pdfAxisSpans>,
) {
  const roi = el.details?.roi;
  if (typeof roi !== 'number' || el.details?.view !== `${masks.page_index}.${roi}`) return;
  const lines = spans.get(roi);
  const region = masks.plan_regions_norm?.[roi - 1];
  if (!lines || !region || region.length !== 4) return;
  const [x0, y0, x1, y1] = region;
  const [width, height] = masks.page_size_pt;
  if (
    x0 === undefined ||
    y0 === undefined ||
    x1 === undefined ||
    y1 === undefined ||
    !(0 <= x0 && x0 < x1 && x1 <= 1 && 0 <= y0 && y0 < y1 && y1 <= 1) ||
    !width ||
    !height ||
    width <= 0 ||
    height <= 0 ||
    !Number.isFinite(width + height) ||
    masks.rotation % 90 !== 0
  )
    return;
  const labels = new Set<string>();
  for (const [shell] of el.polygons_pt) {
    if (!shell || shell.length < 3) return;
    let left = Infinity,
      top = Infinity,
      right = -Infinity,
      bottom = -Infinity;
    for (const [x, y] of shell) {
      if (x === undefined || y === undefined) return;
      const [u, v] = normalizeMonolithPoint(x, y, width, height, masks.rotation);
      if (!(x0 <= u && u <= x1 && y0 <= v && v <= y1)) return;
      left = Math.min(left, u);
      right = Math.max(right, u);
      top = Math.min(top, v);
      bottom = Math.max(bottom, v);
    }
    if (!(left < right && top < bottom)) return;
    // У каждой связной части отдельно: прямая строго внутри поперечного
    // диапазона, оба конца за контуром. Касание и короткий вынос пропускаем.
    for (const {
      label,
      bounds: [a, b, c, d],
      paired,
    } of lines.values()) {
      if (
        (a === c && left < a && a < right && b < top && bottom < d) ||
        (b === d && top < b && b < bottom && a < left && right < c)
      )
        labels.add(paired ? label : `${label} (одна марка)`);
    }
  }
  if (labels.size)
    return `${labels.size === 1 ? 'Ось' : 'Оси'} через контур: ${[...labels].join(', ')}`;
}

export function maskReviewGroups(masks: CadMonolithSheetMasksRead) {
  const spans = pdfAxisSpans(masks);
  return reviewGroups(
    masks.elements.map((el) => {
      const d = el.details;
      const [priority, reason] = cause(el);
      const loc = priority !== 6 ? location(masks, el) : undefined;
      const axes =
        maskLayer(el) === 'vertical_review' ? verticalPlace(masks, el, spans) : undefined;
      const detail = [
        typeof d?.mm === 'number' && `${d.mm} мм`,
        typeof d?.top === 'number' && `верх ${d.top}`,
        d?.outside === true && 'вне плиты',
        d?.vertical_overlap === true && 'пересечение со стеной или колонной',
        d?.opening_review === 'location_confirmed' && 'место подтверждено',
        d?.primitive_suggestion === 'possible_opening' && 'контур и подпись проёма в PDF',
      ]
        .filter(Boolean)
        .join(' · ');
      return {
        item: { el, place: axes ?? loc?.place, detail },
        priority,
        cause: reason,
        context: [
          el.element_class,
          d?.origin,
          d?.source,
          d?.reason,
          d?.state,
          d?.heights,
          axes ? el.id : (loc?.key ?? el.id),
        ],
        variant: JSON.stringify([detail, d?.opening_notes, d?.proposal, d?.support, d?.steel]),
      };
    }),
  ).sort(
    (a, b) =>
      a.sample.priority - b.sample.priority ||
      Number(b.sample.item.el.details?.primitive_suggestion === 'possible_opening') -
        Number(a.sample.item.el.details?.primitive_suggestion === 'possible_opening'),
  );
}
