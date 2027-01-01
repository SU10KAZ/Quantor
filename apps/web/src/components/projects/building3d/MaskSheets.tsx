'use client';

import type { CadBuildingMasksRead } from '@quantor/api-client';
import { useState } from 'react';

import { useReturnRow } from '@/lib/overview/use-return-row';
import { reviewFocus, reviewSheets } from '@/lib/cad/ifc-review-queue';
import { Button, StatusBadge } from '@/components/ui';
import { manualMaskReview, reviewLabels } from '@/lib/cad/manual-mask-review';
import { priorities } from '@/lib/cad/review-groups';
import { sheetPriority } from '@/lib/cad/site-review-groups';

import { ReviewGroup } from '../ReviewGroup';
import { modelSelect } from './model-select';

interface Props extends Pick<CadBuildingMasksRead, 'sources' | 'preview'> {
  revision: string | null;
  initialFilter?: string;
  canWrite?: boolean;
  onOpen: (revision: string, page: number, mode: 'plan' | '3d' | 'pdf') => void;
  onStairs: (grid: string, floor: number) => void;
}

const states = ['recheck', 'open', 'returned', 'approved', 'blocked'] as const;
const tones = {
  recheck: 'warning',
  open: 'accent',
  returned: 'warning',
  approved: 'success',
  blocked: 'neutral',
} as const;

export function MaskSheets({
  sources,
  revision,
  preview,
  onOpen,
  onStairs,
  canWrite = true,
  initialFilter = '',
}: Props) {
  const [filter, setFilter] = useState(initialFilter);
  const [volume, setVolume] = useState(revision ?? '');
  const open = (revisionId: string, page: number, mode: 'plan' | '3d' | 'pdf', anchor = page) => {
    const url = new URL(location.href);
    if (volume) url.searchParams.set('revision', volume);
    else url.searchParams.delete('revision');
    if (filter) url.searchParams.set('filter', filter);
    else url.searchParams.delete('filter');
    url.hash = 'sheet-' + revisionId + '-' + anchor;
    window.history.replaceState(null, '', url);
    onOpen(revisionId, page, mode);
  };
  const exportReview = () => {
    const csv = manualMaskReview({ sources, preview }, volume);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    link.download = `review-${volume || 'all'}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  const rows = reviewSheets(
    sources.filter((s) => !volume || s.revision_id === volume),
    true,
  );
  const focus = reviewFocus(rows);
  const counts = { recheck: 0, open: 0, returned: 0, approved: 0, blocked: 0 };
  for (const { state } of rows) counts[state]++;
  const total = rows.length - counts.blocked;
  const scoped = filter === 'focus' ? focus.rows : filter === 'risks' ? focus.risks : null;
  const visible =
    scoped ??
    rows.filter(({ sheet, state: status }) => {
      if (Object.hasOwn(reviewLabels, filter)) return status === filter;
      if (filter === 'sample') return sheetPriority(sheet) === 6;
      if (filter === 'review') return sheet.mask_status !== 'approved';
      if (filter === 'fragments') return (sheet.counts.review ?? 0) > 0;
      if (filter === 'notes') return !!sheet.review_frames?.length;
      if (filter === 'axes') return !sheet.has_axes || !sheet.scale_confirmed;
      if (filter === 'missing') return !sheet.has_masks;
      if (filter === 'no3d') return !sheet.has_mask_3d;
      return !filter || (sheet.counts[filter] ?? 0) > 0;
    });
  useReturnRow(visible.length > 0);
  const next =
    visible.find(({ state }) => state === 'recheck' || state === 'open') ??
    visible.find(({ state }) => state === 'returned');
  return (
    <section className="touch-scope min-h-0 flex-1 overflow-auto p-4 md:p-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0 flex-auto">
          <h1 className="text-lg font-semibold">Приёмка контуров КР</h1>
          <p className="my-2 text-sm text-muted">
            {canWrite
              ? 'Сверьте слои с PDF. Примите лист или укажите, что исправить.'
              : 'Только просмотр. Откройте лист, чтобы сравнить PDF с моделью.'}
          </p>
          <div className="flex items-center gap-3 text-sm tabular-nums">
            <progress
              className="h-2 w-36 accent-accent"
              aria-label="Принято листов с контурами"
              value={counts.approved}
              max={total || 1}
            />
            {total
              ? `Принято ${counts.approved} из ${total} листов с контурами`
              : 'Нет готовых контуров'}
          </div>
        </div>
        {next && (
          <Button
            variant="primary"
            onClick={() => open(next.source.revision_id, next.sheet.page_index, 'plan')}
          >
            {!canWrite ? 'Открыть' : next.state === 'open' ? 'Проверить' : 'Перепроверить'} лист{' '}
            {next.sheet.page_index} →
          </Button>
        )}
      </header>
      <div className="mt-4 flex flex-wrap gap-2">
        <Button
          compact
          aria-pressed={filter === 'focus'}
          variant={filter === 'focus' ? 'primary' : 'default'}
          onClick={() => setFilter(filter === 'focus' ? '' : 'focus')}
        >
          В первую очередь · {focus.rows.length}
        </Button>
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
          className={`${modelSelect} max-w-full`}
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
          className={`${modelSelect} max-w-full`}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="">Все листы</option>
          <option value="focus">В первую очередь · {focus.rows.length}</option>
          <option value="risks">Требуют внимания · {focus.risks.length}</option>
          {Object.entries(reviewLabels).map(([key, title]) => (
            <option key={key} value={key}>
              {title}
            </option>
          ))}
          <option value="review">Не приняты</option>
          <option value="notes">С комментариями</option>
          <option value="sample">Выборочная сверка</option>
          <option value="missing">Без контуров</option>
          <option value="no3d">Без 3D</option>
          <option value="axes">Проверить оси и масштаб</option>
          <option value="fragments">Фрагменты</option>
          <option value="unresolved_zone">Спорные зоны</option>
          <option value="beam">Балки</option>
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
      {scoped && (
        <p className="mb-3 text-sm text-muted">
          Требуют внимания · {focus.risks.length} · Для выборочной сверки · {focus.examples.length}{' '}
          · Похожие листы · {focus.similar}.
          {focus.groups.size > 0 &&
            ` Групп замечаний · ${focus.groups.size} · Листов в группах · ${focus.grouped}. Группы объединяют признаки замечаний. Каждый лист требует отдельной приёмки.`}
          {focus.similar > 0 &&
            ' Состав и площади совпадают, но геометрия может отличаться. Решение по примеру действует только на этот лист.'}
        </p>
      )}
      {visible.map((row) => {
        const { source, sheet, state: status } = row;
        const reason = focus.reasons.get(row);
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
        return (
          <article
            id={'sheet-' + source.revision_id + '-' + sheet.page_index}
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
                {reason
                  ? `${reason} · `
                  : status === 'open' && `${priorities[sheetPriority(sheet)]} · `}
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
                    Плиты: {count('slab', 'foundation')} · Вырезы: {count('slab_hole')} · Стены и
                    колонны:{' '}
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
                    Зоны: {count('zone')} · Балки: {count('beam')} · Капители: {count('capital')} ·
                    Спорные:{' '}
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
              <Button compact onClick={() => open(source.revision_id, sheet.page_index, '3d')}>
                3D листа · {sheet.page_index}
              </Button>
            )}
            <Button
              compact
              onClick={() =>
                open(source.revision_id, sheet.page_index, status === 'blocked' ? 'pdf' : 'plan')
              }
            >
              {status === 'blocked'
                ? 'Открыть PDF'
                : !canWrite || status === 'approved'
                  ? 'Открыть PDF и 3D'
                  : 'Проверить лист'}{' '}
              · {sheet.page_index}
            </Button>
            {filter === 'focus' && (
              <ReviewGroup
                lead={row}
                others={focus.groups.get(row)}
                onOpen={(other) =>
                  open(other.revision_id, other.sheet.page_index, 'plan', sheet.page_index)
                }
              />
            )}
          </article>
        );
      })}
      {!visible.length && <p className="text-sm text-muted">По этому фильтру листов нет.</p>}
    </section>
  );
}
