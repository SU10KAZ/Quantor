'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useState } from 'react';

import {
  focusedRows,
  matchesReviewSearch,
  reviewFocus,
  reviewSheets,
  type ReviewRow,
} from '@/lib/cad/ifc-review-queue';
import { reviewLabels } from '@/lib/cad/manual-mask-review';
import type { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { sheetKey } from '@/lib/overview/floor-groups';
import { useReturnRow } from '@/lib/overview/use-return-row';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useHasPermission } from '@/lib/session';

import { ReviewGroup } from './ReviewGroup';

export function IfcQueue({
  projectId,
  masks,
}: {
  projectId: string;
  masks: ReturnType<typeof useBuildingMasks>;
}) {
  const params = useSearchParams();
  const [filter, setFilter] = useState(params.get('status') ?? 'focus');
  const [query, setQuery] = useState(params.get('q') ?? '');
  const [limit, setLimit] = useState(Math.max(10, Number(params.get('limit')) || 0));
  const { open, pending, error } = useOpenSheet(projectId, true);
  const write = useHasPermission('document.upload');
  const selected = params.get('volume');
  const rows = reviewSheets(
    (masks.data?.sources ?? []).filter((s) => !selected || s.revision_id === selected),
  );
  const focus = reviewFocus(rows);
  const approved = rows.filter((r) => r.state === 'approved').length;
  const needle = query.trim().toLowerCase();
  const scoped =
    filter === 'focus' ? focusedRows(focus, needle) : filter === 'risks' ? focus.risks : rows;
  const found = scoped.filter(
    (r) =>
      (filter === 'focus' ||
        filter === 'risks' ||
        filter === 'all' ||
        (filter === 'pending' ? r.state !== 'approved' : r.state === filter)) &&
      matchesReviewSearch(r, needle),
  );
  const openRow = (row: ReviewRow, anchor = row) => {
    const url = new URL(location.href);
    url.searchParams.set('status', filter);
    if (query) url.searchParams.set('q', query);
    else url.searchParams.delete('q');
    url.searchParams.set('limit', String(limit));
    url.hash = 'sheet-' + anchor.sheet.id;
    window.history.replaceState(null, '', url);
    open(row);
  };
  useReturnRow(found.length > 0);
  const root = '/projects/' + projectId;
  if (masks.isPending) return <p role="status">Загружаем контуры КР…</p>;
  if (masks.isError)
    return (
      <button type="button" className="q-ifc-go" onClick={() => void masks.refetch()}>
        Не удалось загрузить очередь · Повторить
      </button>
    );
  return (
    <section aria-label="Очередь проверки IFC" className="q-ifc-check mt-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2>Листы КР · PDF и 3D</h2>
          <p role="status">
            {rows.length
              ? 'Принято ' +
                approved +
                ' из ' +
                rows.length +
                ' · Осталось ' +
                (rows.length - approved)
              : 'Пока нет готовых контуров КР. Проверьте ход обработки на обзоре проекта.'}
          </p>
          {!write && <p>Только просмотр</p>}
        </div>
        <nav className="flex flex-wrap gap-4" aria-label="Связанные разделы">
          {selected && <Link href={root + '/building3d?check=1'}>Все тома КР</Link>}
          {rows.length ? (
            <Link href={root + '/building3d?source=masks&list=1'}>Все листы КР</Link>
          ) : (
            <Link className="q-ifc-go" href={root}>
              Открыть обзор
            </Link>
          )}
          {Boolean(masks.data?.sources.length) && (
            <Link href={root + '/remarks?tab=ifc'}>Рамки КР</Link>
          )}
        </nav>
      </div>
      {rows.length > 0 && (
        <>
          <div className="q-ifc-note">
            <strong>В первую очередь · {focus.rows.length}</strong>
            <p>
              Требуют внимания · {focus.risks.length} · Для выборочной сверки ·{' '}
              {focus.examples.length}
            </p>
            <p>
              Похожие листы · {focus.similar} · На доработке · {focus.returned}
            </p>
            {focus.groups.size > 0 && (
              <p>
                Групп замечаний · {focus.groups.size} · Листов в группах · {focus.grouped}. Сначала
                показан лист с наибольшим числом спорных элементов. Группировка по признакам
                замечаний, геометрия может отличаться. Каждый лист требует отдельной приёмки.
              </p>
            )}
            {focus.similar > 0 && (
              <p>
                В каждой группе с одинаковым составом и площадями выбран один пример. Геометрия
                может отличаться. Остальные листы остаются непринятыми.
              </p>
            )}
          </div>
          <div className="q-ifc-tools">
            <select
              className="text-text"
              aria-label="Состояние листа"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setLimit(10);
              }}
            >
              <option value="focus">В первую очередь · {focus.rows.length}</option>
              <option value="risks">Требуют внимания · {focus.risks.length}</option>
              <option value="pending">Осталось проверить</option>
              <option value="all">Все листы с контурами</option>
              {(['recheck', 'open', 'returned', 'approved'] as const).map((s) => (
                <option key={s} value={s}>
                  {reviewLabels[s]}
                </option>
              ))}
            </select>
            <input
              className="text-text"
              aria-label="Найти лист"
              type="search"
              placeholder="Страница, том или название"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setLimit(10);
              }}
            />
          </div>
          {error && <p role="alert">{error}</p>}
          {!found.length && (
            <p role="status">
              {!needle && approved === rows.length && (filter === 'pending' || filter === 'focus')
                ? 'Листы приняты. Перед выгрузкой проверьте состав модели.'
                : !needle && filter === 'focus'
                  ? 'Первая проверка завершена. Открыть оставшиеся листы можно в полном списке.'
                  : 'Нет листов по выбранным условиям.'}
            </p>
          )}
          {!found.length && (needle || filter !== 'pending') && (
            <button
              className="q-ifc-go"
              type="button"
              onClick={() => {
                setFilter(approved === rows.length ? 'all' : 'pending');
                setQuery('');
                setLimit(10);
                const url = new URL(location.href);
                for (const k of ['q', 'status', 'limit']) url.searchParams.delete(k);
                url.hash = '';
                window.history.replaceState(null, '', url);
              }}
            >
              {filter === 'focus' && !needle && approved !== rows.length
                ? 'Показать непринятые листы'
                : 'Сбросить фильтры'}
            </button>
          )}
          <ol>
            {found.slice(0, limit).map((r) => (
              <li key={sheetKey(r)} id={'sheet-' + r.sheet.id}>
                <small id={'file-' + r.sheet.id}>{r.file}</small>
                <div className="q-ifc-line">
                  <strong>Стр. {r.sheet.page_index}</strong>
                  <span>{reviewLabels[r.state]}</span>
                  <button
                    aria-describedby={'file-' + r.sheet.id}
                    type="button"
                    disabled={pending !== null}
                    className="q-ifc-go"
                    onClick={() => openRow(r)}
                  >
                    {pending === sheetKey(r)
                      ? 'Открываем…'
                      : (!write || r.state === 'approved' ? 'Открыть' : 'Проверить') +
                        ' лист ' +
                        r.sheet.page_index +
                        ' →'}
                  </button>
                </div>

                {r.sheet.title && <h3>{r.sheet.title}</h3>}
                {focus.reasons.has(r) && <p className="text-muted">{focus.reasons.get(r)}</p>}
                {r.sheet.qa_notes?.[0] && (
                  <p className="text-muted [overflow-wrap:anywhere]">{r.sheet.qa_notes[0]}</p>
                )}
                {filter === 'focus' && (
                  <ReviewGroup
                    lead={r}
                    others={focus.groups.get(r)}
                    busy={pending !== null}
                    onOpen={(row) => openRow(row, r)}
                  />
                )}
              </li>
            ))}
          </ol>
          {found.length > limit && (
            <button type="button" className="q-ifc-go" onClick={() => setLimit(limit + 10)}>
              Показать ещё · {limit} из {found.length}
            </button>
          )}
        </>
      )}
    </section>
  );
}
