'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { reviewSheets } from '@/lib/cad/ifc-review-queue';
import { reviewLabels } from '@/lib/cad/manual-mask-review';
import type { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { sheetKey } from '@/lib/overview/floor-groups';
import { useReturnRow } from '@/lib/overview/use-return-row';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useHasPermission } from '@/lib/session';

export function IfcQueue({
  projectId,
  masks,
}: {
  projectId: string;
  masks: ReturnType<typeof useBuildingMasks>;
}) {
  const params = useSearchParams();
  const [filter, setFilter] = useState(params.get('status') ?? 'pending');
  const [query, setQuery] = useState(params.get('q') ?? '');
  const [limit, setLimit] = useState(Math.max(10, Number(params.get('limit')) || 0));
  const { open, pending, error } = useOpenSheet(projectId, true);
  const write = useHasPermission('document.upload');
  const selected = params.get('volume');
  const rows = reviewSheets(
    (masks.data?.sources ?? []).filter((s) => !selected || s.revision_id === selected),
  );
  const approved = rows.filter((r) => r.state === 'approved').length;
  const needle = query.trim().toLowerCase();
  const found = rows.filter(
    (r) =>
      (filter === 'all' || (filter === 'pending' ? r.state !== 'approved' : r.state === filter)) &&
      (!needle ||
        (/^\d+$/.test(needle)
          ? r.sheet.page_index === Number(needle)
          : [r.file, r.sheet.title].join(' ').toLowerCase().includes(needle))),
  );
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
              : 'Пока нет готовых контуров КР. Откройте здание и проверьте обработку томов.'}
          </p>
          {!write && <p>Только просмотр</p>}
        </div>
        <nav className="flex flex-wrap gap-4" aria-label="Связанные разделы">
          {selected && <Link href={root + '/building3d?check=1'}>Все тома КР</Link>}
          <Link href={root + '/building3d?source=masks&list=1'}>Здание и тома</Link>
          <Link href={root + '/remarks?tab=ifc'}>Рамки КР</Link>
        </nav>
      </div>
      {rows.length > 0 && (
        <>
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
              <option value="pending">Осталось проверить</option>
              <option value="all">Все листы</option>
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
              {!needle && approved === rows.length && filter === 'pending'
                ? 'Листы приняты. Перед выгрузкой проверьте состав модели.'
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
              Сбросить фильтры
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
                    onClick={() => {
                      const url = new URL(location.href);
                      url.searchParams.set('status', filter);
                      if (query) url.searchParams.set('q', query);
                      else url.searchParams.delete('q');
                      url.searchParams.set('limit', String(limit));
                      url.hash = 'sheet-' + r.sheet.id;
                      window.history.replaceState(null, '', url);
                      open(r);
                    }}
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
