'use client';

import type { CadBuildingMasksRead } from '@quantor/api-client';
import { useState } from 'react';

import { Button, StatusBadge } from '@/components/ui';
import {
  manualMaskReview,
  reviewLabels,
  reviewOrder,
  reviewState,
} from '@/lib/cad/manual-mask-review';
import { priorities } from '@/lib/cad/review-groups';
import { sheetPriority } from '@/lib/cad/site-review-groups';

interface Props extends Pick<CadBuildingMasksRead, 'sources' | 'preview'> {
  revision: string | null;
  onOpen: (revision: string, page: number, mode: 'plan' | '3d') => void;
  onStairs: (grid: string, floor: number) => void;
}

const states = ['open', 'returned', 'approved', 'blocked'] as const;
const tones = {
  open: 'accent',
  returned: 'warning',
  approved: 'success',
  blocked: 'neutral',
} as const;

export function MaskSheets({ sources, revision, preview, onOpen, onStairs }: Props) {
  const [filter, setFilter] = useState('');
  const [volume, setVolume] = useState(revision ?? '');
  const exportReview = () => {
    const csv = manualMaskReview({ sources, preview }, volume);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    link.download = `review-${volume || 'all'}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  const rows = sources
    .filter((s) => !volume || s.revision_id === volume)
    .flatMap((source) => source.sheets.map((sheet) => ({ sheet, source })));
  const counts = { open: 0, returned: 0, approved: 0, blocked: 0 };
  for (const { sheet } of rows) counts[reviewState(sheet)]++;
  const total = rows.length - counts.blocked;
  const visible = rows
    .filter(({ sheet }) => {
      if (Object.hasOwn(reviewLabels, filter)) return reviewState(sheet) === filter;
      if (filter === 'sample') return sheetPriority(sheet) === 6;
      if (filter === 'review') return sheet.mask_status !== 'approved';
      if (filter === 'fragments') return (sheet.counts.review ?? 0) > 0;
      if (filter === 'notes') return !!sheet.review_frames?.length;
      if (filter === 'axes') return !sheet.has_axes || !sheet.scale_confirmed;
      if (filter === 'missing') return !sheet.has_masks;
      if (filter === 'no3d') return !sheet.has_mask_3d;
      return !filter || (sheet.counts[filter] ?? 0) > 0;
    })
    .sort(
      (a, b) =>
        states.indexOf(reviewState(a.sheet)) - states.indexOf(reviewState(b.sheet)) ||
        reviewOrder(a.sheet, b.sheet),
    );
  const next =
    visible.find(({ sheet }) => reviewState(sheet) === 'open') ??
    visible.find(({ sheet }) => reviewState(sheet) === 'returned');
  return (
    <section className="min-h-0 flex-1 overflow-auto p-4 md:p-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0 flex-auto">
          <h1 className="text-lg font-semibold">Приёмка обводок КР</h1>
          <p className="my-2 text-sm text-muted">
            Сверьте слои с PDF. Примите лист или укажите, что исправить.
          </p>
          <div className="flex items-center gap-3 text-sm tabular-nums">
            <progress
              className="h-2 w-36 accent-accent"
              aria-label="Принято листов с масками"
              value={counts.approved}
              max={total || 1}
            />
            {total
              ? `Принято ${counts.approved} из ${total} листов с масками`
              : 'Нет готовых масок'}
          </div>
        </div>
        {next && (
          <Button
            variant="primary"
            onClick={() => onOpen(next.source.revision_id, next.sheet.page_index, 'plan')}
          >
            {reviewState(next.sheet) === 'returned' ? 'Перепроверить' : 'Проверить'} лист{' '}
            {next.sheet.page_index} →
          </Button>
        )}
      </header>
      <div className="mt-4 flex flex-wrap gap-2">
        {states.map((key) => (
          <Button
            compact
            key={key}
            aria-pressed={key === filter}
            variant={key === filter ? 'primary' : 'default'}
            onClick={() => setFilter(key === filter ? '' : key)}
          >
            {reviewLabels[key]} · {counts[key]}
          </Button>
        ))}
      </div>
      <div className="my-4 flex flex-wrap items-center gap-3 text-sm">
        <select
          aria-label="Том КР"
          className="max-w-full rounded border border-border bg-surface p-2 text-text"
          value={volume}
          onChange={(e) => setVolume(e.target.value)}
        >
          <option value="">Все тома ({sources.length})</option>
          {sources.map((s) => (
            <option key={s.revision_id} value={s.revision_id}>
              {s.filename}
            </option>
          ))}
        </select>
        <select
          aria-label="Очередь проверки"
          className="max-w-full rounded border border-border bg-surface p-2 text-text"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="">Все листы</option>
          {Object.entries(reviewLabels).map(([key, title]) => (
            <option key={key} value={key}>
              {title}
            </option>
          ))}
          <option value="review">Не приняты</option>
          <option value="notes">С комментариями</option>
          <option value="sample">Выборочная сверка</option>
          <option value="missing">Без масок</option>
          <option value="no3d">Без 3D</option>
          <option value="axes">Проверить оси и масштаб</option>
          <option value="fragments">Фрагменты</option>
          <option value="unresolved_zone">Спорные зоны</option>
          <option value="capital">Капители</option>
          <option value="shaft_review">Возможные проёмы</option>
          <option value="side_slab">Соседние части плит</option>
          <option value="stairs">Лестницы</option>
        </select>
        <span>
          Показано: {visible.length} из {rows.length}
        </span>
        <Button compact variant="ghost" disabled={!rows.length} onClick={exportReview}>
          Скачать решения CSV · все листы ({rows.length})
        </Button>
      </div>
      {visible.map(({ source, sheet }) => {
        const count = (...keys: string[]) =>
          keys.reduce((sum, key) => sum + (sheet.counts[key] ?? 0), 0);
        const floors =
          preview?.revision_id === source.revision_id
            ? preview.floors.filter((f) => f.view.startsWith(`${sheet.page_index}.`))
            : [];
        const flights =
          preview?.stairs?.filter((s) =>
            floors.some((f) => f.floor === s.floor && f.view === s.view && f.grid === s.grid),
          ) ?? [];
        const stair = flights[0];
        const status = reviewState(sheet);
        return (
          <article
            key={sheet.id}
            className="flex flex-wrap items-center gap-3 border-t border-border py-3 text-sm"
          >
            <div className="min-w-0 flex-[2_1_320px]">
              <div className="truncate text-xs text-muted" title={source.filename}>
                {source.filename}
              </div>
              <h2 className="my-1 flex flex-wrap items-center gap-2 font-medium">
                <StatusBadge tone={tones[status]}>{reviewLabels[status]}</StatusBadge>
                Лист {sheet.page_index} · {sheet.title || 'План'}
              </h2>
              <p className="text-xs">
                {status === 'open' && `${priorities[sheetPriority(sheet)]} · `}
                {sheet.building_keys.length
                  ? `Корпус ${sheet.building_keys.join(', ')}`
                  : 'Корпус не указан'}
                {sheet.elevation_m != null && ` · ${sheet.elevation_m} м`}
              </p>
              <div className="text-xs text-muted">
                {sheet.has_axes ? 'Оси найдены' : 'Проверить оси'} ·{' '}
                {sheet.scale_confirmed ? 'Единый масштаб' : 'Проверить масштаб по видам'}
                {floors.length > 0 && ` · 3D: этажи ${floors.map((f) => f.floor).join(', ')}`}
                {count('stairs') > 0 &&
                  !stair &&
                  ' · Лестницы: сверить по PDF, нет перехода в пробе'}
              </div>
              {sheet.review_frames?.map((frame, i) => (
                <p key={i} className="text-xs [overflow-wrap:anywhere]">
                  №{i + 1}
                  {frame.resolved ? ' ✓' : ''} · {frame.comment}
                </p>
              ))}
              {status === 'blocked' &&
                sheet.qa_notes.map((note, i) => (
                  <p key={i} className="text-xs text-warning">
                    {note}
                  </p>
                ))}
            </div>
            <div className="flex-[1_1_290px] text-xs tabular">
              {status === 'blocked' ? (
                <p className="text-muted">Сверьте исходный PDF и причину отказа.</p>
              ) : (
                <>
                  <p>
                    Плиты: {count('slab', 'foundation')} · Вырезы: {count('slab_hole')} · Вертикали:{' '}
                    {count(
                      'vertical',
                      'column',
                      'wall',
                      'core',
                      'core_candidate',
                      'pillar',
                      'perimeter_review',
                    )}
                  </p>
                  <p>
                    {count('shaft_review') > 0 && `Возможные проёмы: ${count('shaft_review')} · `}
                    {count('side_slab') > 0 && `Соседние части плит: ${count('side_slab')} · `}
                    Зоны: {count('zone')} · Капители: {count('capital')} · Спорные:{' '}
                    {count('review', 'unresolved_zone', 'stairs', 'frame', 'perimeter_review')}
                  </p>
                </>
              )}
            </div>
            {stair && (
              <Button compact onClick={() => onStairs(stair.grid, stair.floor)}>
                Лестницы в 3D · {flights.length}
              </Button>
            )}
            {sheet.has_mask_3d && (
              <Button compact onClick={() => onOpen(source.revision_id, sheet.page_index, '3d')}>
                3D листа · {sheet.page_index}
              </Button>
            )}
            <Button compact onClick={() => onOpen(source.revision_id, sheet.page_index, 'plan')}>
              Открыть PDF · {sheet.page_index}
            </Button>
          </article>
        );
      })}
      {!visible.length && <p className="text-sm text-muted">По этому фильтру листов нет.</p>}
    </section>
  );
}
