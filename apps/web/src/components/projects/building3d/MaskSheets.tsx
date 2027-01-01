'use client';

import type { CadBuildingMasksRead } from '@quantor/api-client';
import { useState } from 'react';

import { useReturnRow } from '@/lib/overview/use-return-row';
import {
  maskQueueRows,
  reviewFocus,
  reviewSheets,
  type ReviewRow,
} from '@/lib/cad/ifc-review-queue';
import { Button, StatusBadge } from '@/components/ui';
import { manualMaskReview, reviewLabels } from '@/lib/cad/manual-mask-review';
import { sheetAdvice } from '@/lib/cad/mask-sheet-advice';
import type { IWorkspaceCadTarget } from '@/lib/cad/workspace-url';

import { ReviewGroup } from '../ReviewGroup';
import { modelSelect } from './model-select';

interface Props extends Pick<CadBuildingMasksRead, 'sources' | 'preview'> {
  revision: string | null;
  initialFilter?: string;
  canWrite?: boolean;
  onOpen: (
    revision: string,
    page: number,
    mode: 'plan' | '3d' | 'pdf',
    frame?: IWorkspaceCadTarget['guideFrame'],
  ) => void;
  onStairs: (grid: string, floor: number) => void;
}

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
  const open = (
    row: ReviewRow,
    mode: 'plan' | '3d' | 'pdf',
    frame?: number,
    anchor = row.sheet.page_index,
  ) => {
    const { revision_id: revisionId, sheet } = row;
    const url = new URL(location.href);
    if (volume) url.searchParams.set('revision', volume);
    else url.searchParams.delete('revision');
    // Пустой фильтр — «Все листы». Без параметра открывается первый проход.
    url.searchParams.set('filter', filter);
    url.hash = 'sheet-' + revisionId + '-' + anchor;
    window.history.replaceState(null, '', url);
    if (frame !== undefined && sheet.updated_at)
      onOpen(revisionId, sheet.page_index, mode, { index: frame, version: sheet.updated_at });
    else onOpen(revisionId, sheet.page_index, mode);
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
  const visible = maskQueueRows(rows, filter, focus);
  useReturnRow(visible.length > 0);
  const next =
    visible.find(({ state }) => state === 'recheck' || state === 'open') ??
    visible.find(({ state }) => state === 'returned');
  return (
    <section className="touch-scope min-h-0 min-w-0 flex-1 overflow-auto bg-bg text-text">
      <div className="mx-auto max-w-[1080px] px-4 py-3 pb-8 md:px-6 md:py-5">
        <header className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
          <h1 className="text-lg font-semibold">Приёмка контуров КР</h1>
          <div className="flex items-center gap-2 text-sm text-muted tabular-nums">
            {total > 0 && (
              <progress
                className="hidden h-1.5 w-20 accent-accent sm:block md:w-32"
                aria-label="Принято листов с контурами"
                value={counts.approved}
                max={total}
              />
            )}
            {total ? `Принято ${counts.approved} из ${total}` : 'Нет готовых контуров'}
          </div>
        </header>
        {!canWrite && <p className="text-sm text-muted">Только просмотр</p>}
        <div className="mt-3 flex items-end gap-2 text-xs text-muted md:gap-4">
          <label className="grid min-w-0 flex-[1_1_58%] gap-1 md:flex-none">
            Очередь проверки
            <select
              aria-label="Очередь проверки"
              className={`${modelSelect} w-full text-base lg:text-sm`}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">Все листы</option>
              <option value="focus">В первую очередь</option>
              <option value="risks">Требуют внимания</option>
              {Object.entries(reviewLabels).map(([key, title]) => (
                <option key={key} value={key}>
                  {title} · {counts[key as keyof typeof counts]}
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
          </label>
          {(sources.length > 1 || (volume && !sources.some((s) => s.revision_id === volume))) && (
            <label className="grid min-w-0 flex-[1_1_42%] gap-1 md:max-w-[45%]">
              Том КР
              <select
                aria-label="Том КР"
                className={`${modelSelect} w-full text-base lg:text-sm`}
                value={volume}
                onChange={(e) => setVolume(e.target.value)}
              >
                <option value="">Все тома</option>
                {sources.map((s) => (
                  <option key={s.revision_id} value={s.revision_id}>
                    {s.filename}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        <details className="mb-1 text-sm text-muted">
          <summary className="min-h-11 cursor-pointer content-center py-2 text-accent">
            Сводка и выгрузка
          </summary>
          <div className="grid gap-2 pb-3">
            <p>
              Показано: {visible.length} из {rows.length}
            </p>
            {filter === 'focus' && (
              <p>
                Сначала идут замечания, затем примеры похожих листов. Каждый лист принимают
                отдельно.
              </p>
            )}
            {focus.groups.size > 0 && (
              <p>
                Групп замечаний · {focus.groups.size}. Листов в группах · {focus.grouped}.
              </p>
            )}
            {focus.similar > 0 && (
              <p>Похожих листов вне выборки · {focus.similar}. Их можно открыть в «Не приняты».</p>
            )}
            <Button className="w-fit min-h-11" disabled={!rows.length} onClick={exportReview}>
              Скачать решения CSV · все листы
            </Button>
          </div>
        </details>
        <div className="space-y-3">
          {visible.map((row) => {
            const { source, sheet, state: status } = row;
            const advice = sheetAdvice(row, filter);
            const first = row === next;
            const page = sheet.page_index;
            const titleId = 'title-' + sheet.id;
            const count = (...keys: string[]) =>
              keys.reduce((sum, key) => sum + (sheet.counts[key] ?? 0), 0);
            const summary = [
              ['Плиты', count('slab', 'foundation')],
              ['Вырезы', count('slab_hole')],
              [
                'Стены и колонны',
                count('vertical', 'column', 'wall', 'core', 'core_candidate', 'pillar'),
              ],
              ['Возможные проёмы', count('shaft_review')],
              ['Соседние части плит', count('side_slab')],
              ['Зоны', count('zone')],
              ['Балки', count('beam')],
              ['Капители', count('capital')],
              ['Лестницы', count('stairs')],
              [
                'Спорные фрагменты',
                count('review', 'unresolved_zone', 'frame', 'perimeter_review'),
              ],
            ] as const;
            const floors =
              preview?.revision_id === source.revision_id
                ? preview.floors.filter((f) => f.view.startsWith(`${page}.`))
                : [];
            const flights =
              preview?.stairs?.filter((s) =>
                floors.some((f) => f.floor === s.floor && f.view === s.view && f.grid === s.grid),
              ) ?? [];
            const stair = flights[0];
            const action =
              status === 'blocked'
                ? 'Открыть PDF'
                : !canWrite || status === 'approved'
                  ? 'Открыть лист'
                  : status === 'open'
                    ? 'Проверить лист'
                    : 'Перепроверить лист';
            return (
              <article
                id={'sheet-' + source.revision_id + '-' + page}
                key={sheet.id}
                aria-labelledby={titleId}
                className={`min-w-0 rounded-[var(--radius-lg)] border bg-surface px-4 pt-4 text-sm [overflow-wrap:anywhere] md:px-5 ${first ? 'border-accent' : 'border-border'}`}
              >
                <div className="grid min-w-0 gap-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-center md:gap-6">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
                      <StatusBadge tone={tones[status]}>{reviewLabels[status]}</StatusBadge>
                      {sheet.building_keys.length > 0 && (
                        <span>Корпус {sheet.building_keys.join(', ')}</span>
                      )}
                      {sheet.elevation_m != null && <span>{sheet.elevation_m} м</span>}
                      {sources.length > 1 && !volume && (
                        <span className="min-w-0 truncate" title={source.filename}>
                          {source.filename}
                        </span>
                      )}
                    </div>
                    <h2 id={titleId} className="mt-2 text-base font-semibold leading-snug">
                      Лист {page}
                      {sheet.title && ' · ' + sheet.title}
                    </h2>
                    {advice && (
                      <div className="mt-3 border-l-2 border-accent pl-3">
                        <p className="font-medium">{advice.title}</p>
                        <p className="mt-1 max-w-[75ch] text-md text-muted">{advice.hint}</p>
                      </div>
                    )}
                  </div>
                  <div className="flex min-w-0 flex-wrap gap-2 md:flex-col">
                    <Button
                      variant={first ? 'primary' : 'default'}
                      className="min-h-11 flex-auto"
                      aria-describedby={titleId}
                      onClick={() =>
                        open(row, status === 'blocked' ? 'pdf' : 'plan', advice?.frame)
                      }
                    >
                      {action} {page} →
                    </Button>
                    {sheet.has_mask_3d && (
                      <Button
                        variant="ghost"
                        className="min-h-11"
                        aria-label={'3D листа · ' + page}
                        onClick={() => open(row, '3d')}
                      >
                        В 3D
                      </Button>
                    )}
                  </div>
                </div>
                {first && canWrite && (
                  <p className="mt-2 text-xs text-muted">
                    Если контур расходится с PDF, обведите это место и оставьте замечание.
                  </p>
                )}
                <details className="mt-1 text-sm text-muted">
                  <summary className="min-h-11 cursor-pointer content-center py-2 text-accent">
                    Сведения о листе
                  </summary>
                  <div className="space-y-2 border-t border-border py-3">
                    <p>{source.filename}</p>
                    <p>
                      {sheet.has_axes ? 'Оси найдены' : 'Проверьте оси'} ·{' '}
                      {sheet.scale_confirmed ? 'Масштаб подтверждён' : 'Проверьте масштаб по видам'}
                    </p>
                    {floors.length > 0 && (
                      <p>Этажи в 3D · {floors.map((f) => f.floor).join(', ')}</p>
                    )}
                    {status !== 'blocked' && (
                      <p>
                        {summary
                          .filter(([, n]) => n > 0)
                          .map(([label, n]) => label + ' · ' + n)
                          .join('   /   ')}
                      </p>
                    )}
                    {sheet.qa_notes.map((note, i) => (
                      <p key={i}>{note}</p>
                    ))}
                    {sheet.review_frames?.map((frame, i) => (
                      <div className="flex flex-wrap items-center gap-x-2" key={i}>
                        {!frame.resolved && status !== 'approved' && status !== 'blocked' ? (
                          <Button className="min-h-11" onClick={() => open(row, 'plan', i)}>
                            К рамке №{i + 1}
                          </Button>
                        ) : (
                          <span>
                            Рамка №{i + 1}
                            {frame.resolved && ' · Закрыто'}
                          </span>
                        )}
                        <span className="min-w-0 flex-[1_1_180px]">{frame.comment}</span>
                      </div>
                    ))}
                    {stair && (
                      <Button
                        className="min-h-11"
                        onClick={() => onStairs(stair.grid, stair.floor)}
                      >
                        Лестницы в 3D
                      </Button>
                    )}
                  </div>
                </details>
                {filter === 'focus' && (
                  <ReviewGroup
                    lead={row}
                    others={focus.groups.get(row)}
                    onOpen={(other) => open(other, 'plan', undefined, page)}
                  />
                )}
              </article>
            );
          })}
        </div>
        {!visible.length && (
          <div className="space-y-3 rounded-[var(--radius-lg)] border border-border bg-surface p-4 text-sm">
            <p role="status">
              {filter === 'focus'
                ? total > counts.approved
                  ? 'Первую проверку завершили. Осталось сверить другие листы или проверить замечания.'
                  : total
                    ? 'Все листы с контурами приняты.'
                    : 'Готовых контуров пока нет. Проверьте исходные листы.'
                : 'По этому фильтру листов нет.'}
            </p>
            {rows.length > 0 && filter && (
              <Button
                className="min-h-11"
                onClick={() =>
                  setFilter(filter === 'focus' && total > counts.approved ? 'review' : '')
                }
              >
                {filter === 'focus' && total > counts.approved
                  ? 'Показать непринятые листы'
                  : 'Все листы'}
              </Button>
            )}
            {volume && !rows.length && <Button onClick={() => setVolume('')}>Все тома</Button>}
          </div>
        )}
      </div>
    </section>
  );
}
