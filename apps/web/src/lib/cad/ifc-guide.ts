import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';

import { reviewSteps } from './manual-mask-review';
import { maskReviewGroups } from './mask-review-groups';
import { maskLayer, viewGrids, type MonolithLayerKey } from './monolith-painter';

export interface IGuideStep {
  title: string;
  hint: string;
  targets: { index: number; id: string; cause: string; detail: string }[];
}

type Layers = ReadonlySet<MonolithLayerKey>;

const LAST_STEP = reviewSteps.length - 1;

/** Крайние марки по положению на листе, а не по алфавиту. */
const edgeMarks = (axes: Record<string, number> | undefined) => {
  const marks = Object.entries(axes ?? {}).sort((a, b) => a[1] - b[1]);
  const first = marks[0]?.[0];
  const last = marks.at(-1)?.[0];
  return first !== undefined && last !== undefined && first !== last ? `${first} и ${last}` : null;
};

const axesHint = (masks: CadMonolithSheetMasksRead) => {
  const grids = viewGrids(masks);
  const all = grids.length ? grids.map((grid) => grid.axes) : [masks.axes];
  const known = all.filter(
    (axes) => Object.keys(axes?.x_pt ?? {}).length + Object.keys(axes?.y_pt ?? {}).length > 0,
  );
  const parts: string[] = [];
  if (!known.length) {
    parts.push(
      'Оси на листе не распознаны. Найдите на PDF два приметных угла здания и сверьте их с 3D.',
    );
  } else {
    // У нескольких видов марки повторяются, поэтому называем их только для одного.
    const only = all.length === 1 ? known[0] : undefined;
    const marks = [edgeMarks(only?.x_pt), edgeMarks(only?.y_pt)].filter((m) => m !== null);
    parts.push(
      marks.length
        ? `Найдите на PDF крайние оси ${marks.join(', ')}. Проверьте, что элементы у этих осей стоят в 3D так же.`
        : 'Найдите на PDF крайние оси каждого вида. Проверьте, что элементы у этих осей стоят в 3D так же.',
    );
    if (known.length < all.length)
      parts.push('Не у всех видов распознаны оси: такие виды сверяйте по углам здания.');
  }
  const hasScale = [masks.mm_per_pt, ...grids.map((grid) => grid.mm_per_pt)].some(
    (scale) => typeof scale === 'number' && scale > 0,
  );
  if (!hasScale)
    parts.push('Масштаб не определён: сверяйте форму и положение, размерам в 3D не доверяйте.');
  else if (masks.scale_confirmed)
    parts.push('Масштаб подтверждён. Сверьте один размер между осями на PDF.');
  else
    parts.push(
      'Масштаб не подтверждён: сначала сравните подписанный размер каждого вида на PDF с 3D.',
    );
  return parts.join(' ');
};

const slabHint = (_: CadMonolithSheetMasksRead, layers: Layers) => {
  const parts = [
    layers.has('slab')
      ? 'Обойдите край плиты на PDF и сравните с 3D: выступы, углы, балконы.'
      : 'Контура плиты на листе нет. Проверьте по PDF, должна ли она здесь быть.',
    layers.has('slab_hole')
      ? 'Сверьте каждый вырез и найдите на PDF отверстия, которых нет в 3D.'
      : 'Вырезы не выделены. Найдите на PDF шахты и отверстия и проверьте их в 3D.',
  ];
  if (layers.has('shaft_review'))
    parts.push('Возможные проёмы из плиты не вычтены: решите по PDF, есть ли там отверстие.');
  if (layers.has('capital')) parts.push('Проверьте толщину капителей по PDF.');
  if (layers.has('zone')) parts.push('Проверьте подписи толщины у выделенных участков.');
  if (layers.has('beam')) parts.push('Сверьте положение и сечение балок с подписями на PDF.');
  return parts.join(' ');
};

const verticalHint = (_: CadMonolithSheetMasksRead, layers: Layers) => {
  const parts: string[] = [];
  if (layers.has('wall')) parts.push('Сверьте положение, толщину и концы стен на PDF и в 3D.');
  if (layers.has('column')) parts.push('Сверьте место, размер и поворот колонн на PDF и в 3D.');
  // Общий слой не говорит, стена это или колонна.
  if (layers.has('vertical'))
    parts.push('Сверьте положение и размеры стен и колонн на PDF и в 3D.');
  parts.push(
    parts.length
      ? 'Затем найдите на PDF опоры, которых нет в 3D.'
      : 'Контуров стен и колонн на листе нет. Проверьте по PDF, должны ли они здесь быть.',
  );
  if (layers.has('vertical_review'))
    parts.push('Контуры за сеткой осей проверьте отдельно: это может быть стена или колонна.');
  return parts.join(' ');
};

const disputedHint = (
  _: CadMonolithSheetMasksRead,
  layers: Layers,
  targets: IGuideStep['targets'],
  hasStairs: boolean,
) => {
  const parts = [
    hasStairs
      ? 'Сверьте на PDF марши, площадки, направление подъёма и отметки. Лестницы может не быть в 3D.'
      : 'Лестницы на листе не выделены. Если они есть на PDF, проверьте их в 3D.',
  ];
  if (layers.has('unresolved_zone'))
    parts.push('Для зон со спорной толщиной найдите подпись толщины на PDF.');
  parts.push(
    targets.length
      ? 'Дальше каждое спорное место показано отдельно. Спорного контура может не быть в 3D.'
      : 'Других спорных мест программа не отметила. Просмотрите лист целиком ещё раз.',
  );
  return parts.join(' ');
};

// Порядок совпадает с reviewSteps.
const hints: readonly (typeof disputedHint)[] = [axesHint, slabHint, verticalHint, disputedHint];

function instruction(el: CadMonolithMaskElementRead) {
  const d = el.details;
  const label = typeof d?.label === 'string' && d.label.trim() ? ' «' + d.label.trim() + '»' : '';
  switch (d?.reason) {
    case 'no_own_label':
      return label
        ? 'Проверьте, ведёт ли выноска' + label + ' именно к этой балке.'
        : 'Найдите выноску с шириной и высотой этой балки.';
    case 'labels_conflict':
      return 'Проследите обе выноски и сверьте высоту выделенного пролёта.';
    case 'opening_mark':
    case 'opening_unconfirmed':
    case 'missing_opening':
      return 'Проверьте границы сквозного проёма на чертеже.';
    case 'edge_cut':
    case 'sheet_cut':
      return 'Проверьте, продолжается ли элемент за границей плана.';
    case 'no_height':
      return 'Найдите высоту балки в подписи сечения или на разрезе.';
    case 'open_end':
      return 'Сверьте конец балки с ближайшей опорой.';
  }
  return '';
}

const isStair = (el: CadMonolithMaskElementRead) =>
  maskLayer(el) === 'stair_review' ||
  el.element_class === 'stairs' ||
  el.details?.opening_review === 'stairs';

/** Слой возможных проёмов есть в двух шагах: лестничные места идут к лестницам, прочие к плитам. */
const stepOf = (el: CadMonolithMaskElementRead) => {
  if (isStair(el)) return LAST_STEP;
  const layer = maskLayer(el);
  const index = reviewSteps.findIndex((step) => step.layers.includes(layer));
  return index < 0 ? LAST_STEP : index;
};

/** Шаги сверки PDF с 3D. Замечания людей (review_frames) сюда не входят. */
export function ifcGuide(masks: CadMonolithSheetMasksRead): IGuideStep[] {
  const targets = reviewSteps.map((): IGuideStep['targets'] => []);
  // Номер в исходном массиве стабилен внутри публикации, даже при сортировке очереди.
  const indexes = new Map(masks.elements.map((el, i) => [el, i]));
  const seen = new Set<string>();
  for (const { typical, exceptions } of maskReviewGroups(masks)) {
    for (const { item, priority, cause } of [...typical, ...exceptions]) {
      const { el, place, detail } = item;
      if (priority >= 6) continue;
      const signature = JSON.stringify(
        [el.id, el.element_class, el.polygons_pt, el.details],
        (_, v: unknown) =>
          typeof v === 'object' && v !== null && !Array.isArray(v)
            ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b)))
            : v,
      );
      if (seen.has(signature)) continue;
      seen.add(signature);
      targets[stepOf(el)]?.push({
        index: indexes.get(el)!,
        id: el.id,
        cause,
        detail:
          [instruction(el), place, detail].filter(Boolean).join(' · ') ||
          'Место по осям не определено',
      });
    }
  }
  const layers = new Set(masks.elements.map(maskLayer));
  const hasStairs = masks.elements.some(isStair);
  return reviewSteps.map((step, index) => {
    const own = targets[index] ?? [];
    return {
      title: step.title,
      hint: hints[index]?.(masks, layers, own, hasStairs) ?? step.hint,
      targets: own,
    };
  });
}
