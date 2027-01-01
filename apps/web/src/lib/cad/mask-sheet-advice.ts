import type { ReviewRow } from './ifc-review-queue';

/** В сводке есть категории и рамки замечаний, но нет координат распознанных тел.
 * Точное место открываем только по номеру рамки текущей версии листа. */
export function sheetAdvice(
  { sheet, state, source }: ReviewRow,
  filter: string,
): { title: string; hint: string; frame?: number } | null {
  const count = sheet.counts;
  const frame = sheet.review_frames?.findIndex((item) => !item.resolved) ?? -1;
  if (state === 'blocked')
    return {
      title: 'Проверьте исходный PDF',
      hint:
        sheet.qa_notes[0] ||
        'Найдите план на листе и проверьте, видны ли границы конструкций и размерные линии.',
    };
  if (state === 'approved') return null;
  if (frame >= 0)
    return {
      title:
        state === 'recheck' ? 'Проверьте исправление в рамке' : 'Сверьте отмеченное место на PDF',
      hint: sheet.review_frames![frame]!.comment,
      frame,
    };
  const saved = sheet.guide_progress;
  if (saved && saved.snapshot_id === source.job_id && Object.keys(saved.answers).length)
    return {
      title: 'Продолжите проверку',
      hint: 'На листе остались сохранённые ответы. Сверьте следующий участок и отметьте расхождения.',
    };

  const hints = {
    unresolved_zone: [
      'Уточните толщину участка',
      'Найдите на PDF подпись толщины у границы зоны. Проверьте, к какой части плиты она относится.',
    ],
    shaft_review: [
      'Уточните границы проёма',
      'Найдите шахту или отверстие на плане плиты. Проверьте по PDF, нужен ли вырез в этом месте.',
    ],
    perimeter_review: [
      'Проверьте край плиты',
      'У внешней границы плиты отличите стены и колонны от линий фасада. Сравните с контурами на PDF.',
    ],
    stairs: [
      'Сверьте лестницу',
      'Проверьте у лестничного проёма границы маршей и площадок, затем отметки их примыкания.',
    ],
    side_slab: [
      'Сверьте стык плит',
      'На PDF проследите границу соседних плит. Проверьте, нет ли пропуска или наложения на стыке.',
    ],
    beam: [
      'Сверьте балку',
      'У опор балки проверьте положение её концов. Сопоставьте сечение с подписью на PDF.',
    ],
    capital: [
      'Сверьте капитель',
      'У колонны на плане проверьте границы и толщину утолщения плиты по выноске на PDF.',
    ],
    review: [
      'Проверьте спорные фрагменты',
      'Сравните выделенные фрагменты с линиями плана. Проверьте, где проходит граница конструкции и где начинается штриховка.',
    ],
    no3d: [
      'Проверьте привязку по высоте',
      'Сверьте отметку этажа в заголовке плана с отметками на разрезе. Проверьте толщину плиты или высоту опор.',
    ],
  } as const;
  const advice = (key: keyof typeof hints) => ({ title: hints[key][0], hint: hints[key][1] });
  const selected = filter === 'fragments' ? 'review' : filter === 'review' ? '' : filter;
  if (Object.hasOwn(hints, selected)) return advice(selected as keyof typeof hints);
  if (!sheet.has_axes)
    return {
      title: sheet.scale_confirmed ? 'Сверьте оси' : 'Сверьте оси и масштаб',
      hint: sheet.scale_confirmed
        ? 'Найдите две крайние оси на PDF и проверьте, совпадают ли с ними углы контура.'
        : 'Найдите крайние оси на PDF. На каждом виде проверьте подписанное расстояние между ними и положение углов контура.',
    };
  if (!sheet.scale_confirmed)
    return {
      title: 'Сверьте масштаб каждого вида',
      hint: 'На PDF выберите две оси с подписанным расстоянием. Сравните его с тем же отрезком на контуре каждого вида.',
    };
  if (!sheet.has_mask_3d) return advice('no3d');
  for (const key of [
    'unresolved_zone',
    'shaft_review',
    'perimeter_review',
    'stairs',
    'side_slab',
  ] as const) {
    if (count[key]) return advice(key);
  }
  if (sheet.qa_notes[0]) return { title: 'Сверьте замечание с PDF', hint: sheet.qa_notes[0] };
  if (count.review) return advice('review');
  if (count.beam) return advice('beam');
  if (count.capital) return advice('capital');
  if (sheet.sheet_kind === 'vertical' || count.wall || count.column || count.vertical)
    return {
      title: 'Сверьте стены и колонны',
      hint: 'На пересечениях осей проверьте положение и размеры опор. Сверьте, все ли стены обведены.',
    };
  if (count.slab || count.foundation)
    return {
      title: 'Сверьте плиту с PDF',
      hint: 'Обойдите контур по внешним углам плиты. Сравните вырезы с отверстиями и шахтами на плане.',
    };
  return {
    title: 'Сверьте контуры с PDF',
    hint: 'Сопоставьте углы плана с наложением. Проверьте, нет ли пропущенных или лишних конструкций.',
  };
}
