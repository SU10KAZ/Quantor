'use client';

import type { CadBuildingMasksRead } from '@quantor/api-client';
import { useState } from 'react';

import { Button } from '@/components/ui';
import { priorities } from '@/lib/cad/review-groups';
import { sheetPriority } from '@/lib/cad/site-review-groups';

interface Props extends Pick<CadBuildingMasksRead, 'sources' | 'preview'> {
  revision: string | null;
  onOpen: (revision: string, page: number, mode: 'plan' | '3d') => void;
}

export function MaskSheets({ sources, revision, preview, onOpen }: Props) {
  const [filter, setFilter] = useState('');
  const [volume, setVolume] = useState(revision ?? '');
  const rows = sources
    .filter((s) => !volume || s.revision_id === volume)
    .flatMap((source) => source.sheets.map((sheet) => ({ sheet, source })));
  const visible = rows
    .filter(({ sheet }) => {
      if (filter === 'sample') return sheetPriority(sheet) === 6;
      if (filter === 'review') return sheet.mask_status !== 'approved';
      if (filter === 'fragments') return (sheet.counts.review ?? 0) > 0;
      if (filter === 'notes') return sheet.qa_notes.length > 0;
      if (filter === 'axes') return !sheet.has_axes || !sheet.scale_confirmed;
      if (filter === 'missing') return !sheet.has_masks;
      if (filter === 'no3d') return !sheet.has_mask_3d;
      return !filter || (sheet.counts[filter] ?? 0) > 0;
    })
    .sort((a, b) => sheetPriority(a.sheet) - sheetPriority(b.sheet));
  return (
    <section className="min-h-0 flex-1 overflow-auto p-4 md:p-6">
      <h1 className="text-lg font-semibold">Проверка масок КР</h1>
      <p className="my-2 text-sm text-muted">
        Откройте лист, чтобы сверить слои с PDF и оставить замечание к контуру.{' '}
        {preview
          ? '3D листа доступен и для планов вне поэтажной сборки.'
          : 'Доступен 3D-вид отдельных листов. Для сборки здания требуется проверка отметок и толщин.'}
      </p>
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
          <option value="review">Не приняты</option>
          <option value="notes">С замечаниями</option>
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
          Показано: {visible.length} из {rows.length} · Принято:{' '}
          {rows.filter((r) => r.sheet.mask_status === 'approved').length}
        </span>
      </div>
      {visible.map(({ source, sheet }) => {
        const count = (...keys: string[]) =>
          keys.reduce((sum, key) => sum + (sheet.counts[key] ?? 0), 0);
        const floors =
          preview?.revision_id === source.revision_id
            ? preview.floors.filter((f) => f.view.startsWith(`${sheet.page_index}.`))
            : [];
        return (
          <article
            key={sheet.id}
            className="flex flex-wrap items-center gap-3 border-t border-border py-3 text-sm"
          >
            <div className="min-w-0 flex-[2_1_320px]">
              <div className="truncate text-xs text-muted" title={source.filename}>
                {source.filename}
              </div>
              <h2 className="font-medium">
                Лист {sheet.page_index} · {sheet.title || 'План'}
              </h2>
              <p className="text-xs">
                {priorities[sheetPriority(sheet)]} ·{' '}
                {sheet.building_keys.join(', ') || 'корпус не указан'}
                {sheet.elevation_m != null && ` · ${sheet.elevation_m} м`}
              </p>
              <div className="text-xs text-muted">
                {sheet.mask_status === 'approved' ? 'Принят' : 'На проверке'} ·{' '}
                {sheet.has_axes ? 'Оси найдены' : 'Проверить оси'} ·{' '}
                {sheet.scale_confirmed ? 'Единый масштаб' : 'Проверить масштаб по видам'}
                {floors.length > 0 && ` · 3D: этажи ${floors.map((f) => f.floor).join(', ')}`}
              </div>
              {sheet.qa_notes.map((note, i) => (
                <p key={i} className="break-words text-xs text-warning">
                  {note}
                </p>
              ))}
            </div>
            <div className="flex-[1_1_290px] text-xs tabular">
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
            </div>
            <Button
              compact
              disabled={!sheet.has_mask_3d}
              onClick={() => onOpen(source.revision_id, sheet.page_index, '3d')}
            >
              3D листа · {sheet.page_index}
            </Button>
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
