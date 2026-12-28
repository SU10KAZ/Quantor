import type { CadBuildingMasksRead, CadMonolithSheetRead } from '@quantor/api-client';

import type { MonolithLayerKey } from './monolith-painter';
import { sheetPriority } from './site-review-groups';

export const reviewLabels = {
  recheck: 'Повторная сверка',
  open: 'К проверке',
  returned: 'На доработке',
  approved: 'Принято',
  blocked: 'Нет готовых контуров',
};

export function reviewState(
  sheet: CadMonolithSheetRead,
  publication?: string | null,
): keyof typeof reviewLabels {
  if (!sheet.has_masks || sheet.mask_status === 'failed' || sheet.mask_status === 'pending')
    return 'blocked';
  if (sheet.mask_status === 'approved') return 'approved';
  const pending = sheet.review_frames?.filter((frame) => !frame.resolved);
  if (!pending?.length) return 'open';
  // Новое замечание оставляет лист на доработке. Без привязки смена публикации не доказана.
  return publication && pending.every((f) => f.snapshot_id && f.snapshot_id !== publication)
    ? 'recheck'
    : 'returned';
}

export const reviewOrder = (a: CadMonolithSheetRead, b: CadMonolithSheetRead) =>
  sheetPriority(a) - sheetPriority(b) || a.page_index - b.page_index;

export const reviewSteps: readonly {
  title: string;
  hint: string;
  layers: readonly MonolithLayerKey[];
}[] = [
  {
    title: 'Оси и масштаб',
    hint: 'Сверьте крайние оси и контрольный размер каждого вида.',
    layers: ['axes', 'plan_roi'],
  },
  {
    title: 'Плиты и вырезы',
    hint: 'Обойдите края плит. Найдите на PDF отверстия, которые остались без контура.',
    layers: ['slab', 'slab_hole', 'shaft_review', 'zone', 'capital', 'beam', 'depth_label'],
  },
  {
    title: 'Стены и колонны',
    hint: 'Проверьте положение, толщину и пропущенные опоры.',
    layers: ['wall', 'column', 'vertical', 'vertical_review'],
  },
  {
    title: 'Лестницы и спорные места',
    hint: 'Сверьте марши, площадки и отметки. Зона поиска ещё не вычтена из плиты.',
    layers: ['review', 'shaft_review', 'stair_review', 'unresolved_zone', 'other'],
  },
];

const cell = (value: string | number) => {
  const text = String(value).replace(/[\r\n]+/g, ' ');
  const safe = /^\s*[=+@-]/.test(text) ? `'${text}` : text;
  return `"${safe.replaceAll('"', '""')}"`;
};

/** Все листы выбранного тома, включая отказы. Пустая оценка не означает ноль ошибок. */
export const manualMaskReview = (
  { sources, preview }: Pick<CadBuildingMasksRead, 'sources' | 'preview'>,
  revision: string,
) => {
  const header = [
    'Том',
    'Страница PDF',
    'Название',
    'Есть контуры',
    'Вырезы в контурах',
    'Зоны проверки проёмов',
    'Переходы лестниц в пробе',
    'Статус',
    'Комментарии к рамкам PDF',
    'Диагностика',
    'Обновлено',
    'Версия файла',
    'Публикация',
    'SHA-256 контуров',
  ];
  const lines = [header.map(cell).join(';')];
  for (const source of sources) {
    if (revision && revision !== source.revision_id) continue;
    for (const sheet of source.sheets) {
      const flights =
        preview?.revision_id === source.revision_id
          ? preview.stairs
              ?.filter((s) => s.view.startsWith(`${sheet.page_index}.`))
              .map((s) => `${s.grid}: ${s.floor} → ${s.floor + 1}`)
              .join(', ')
          : undefined;
      lines.push(
        [
          source.filename,
          sheet.page_index,
          sheet.title ?? '',
          sheet.has_masks ? 'Да' : 'Нет',
          sheet.has_masks ? (sheet.counts.slab_hole ?? 0) : '',
          sheet.has_masks ? (sheet.counts.shaft_review ?? 0) : '',
          flights ?? '',
          reviewLabels[reviewState(sheet, source.job_id)],
          sheet.review_frames
            ?.map(
              (frame, i) =>
                `№${i + 1}${frame.resolved ? ' ✓' : ''} [${frame.bbox_norm.join(', ')}] ${frame.comment}`,
            )
            .join(' | ') ?? '',
          sheet.qa_notes.join(' | '),
          sheet.updated_at,
          source.revision_id,
          source.job_id,
          source.sha256,
        ]
          .map(cell)
          .join(';'),
      );
    }
  }
  return '\ufeff' + lines.join('\r\n');
};
