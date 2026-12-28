'use client';

import type { CadMonolithMaskElementRead, CadMonolithSheetMasksRead } from '@quantor/api-client';
import { useMemo, useState } from 'react';

import { Button } from '@/components/ui';
import { hasLocalGap, maskLinks } from '@/lib/cad/mask-review';
import { maskReviewGroups } from '@/lib/cad/mask-review-groups';
import { maskLayer } from '@/lib/cad/monolith-painter';

import { labelForClass } from './CadMonolithSheetSpec';
import type { IWorkspaceCadMonolith } from './types';

interface Props extends Pick<
  IWorkspaceCadMonolith,
  'focusId' | 'onFocusMask' | 'onRelatedMask' | 'onFitMask'
> {
  masks: CadMonolithSheetMasksRead;
}

const field =
  'min-h-8 min-w-0 max-w-full rounded border border-border bg-surface px-[var(--s-3)] text-text max-md:min-h-[44px]';

const groupKey = (el: CadMonolithMaskElementRead) =>
  maskLayer(el) === 'vertical_review' ? 'vertical_review' : el.element_class;

function queueOptions(
  groups: ReturnType<typeof maskReviewGroups>,
  filter: string,
  sampleId: string,
) {
  const ordered = groups.flatMap(({ typical, exceptions }) => [...typical, ...exceptions]);
  const classes = new Map<string, number>();
  for (const {
    item: { el },
  } of ordered) {
    const key = groupKey(el);
    classes.set(key, (classes.get(key) ?? 0) + 1);
  }
  const gaps = ordered.filter(({ item }) => hasLocalGap(item.el));
  const checks = ordered.filter((m) => m.priority === 6);
  const canFilter =
    ordered.length > 1 && (classes.size > 1 || gaps.length > 0 || checks.length > 0);
  const byClass = (key: string) => {
    if (key === 'gaps') return gaps;
    if (key === 'checks') return checks;
    return key ? ordered.filter(({ item }) => groupKey(item.el) === key) : ordered;
  };
  const subset = byClass(filter);
  // После обновления листа выбранной группы может уже не быть.
  const activeFilter = subset.length ? filter : '';
  const visible = activeFilter ? subset : ordered;
  const causes = groups.filter(
    (g) =>
      g.sample.priority !== 6 &&
      (!activeFilter ||
        (activeFilter === 'gaps'
          ? hasLocalGap(g.sample.item.el)
          : groupKey(g.sample.item.el) === activeFilter)),
  );
  const group = causes.find((g) => filter === activeFilter && g.sample.item.el.id === sampleId);
  const entries = group ? [...group.typical, ...group.exceptions] : visible;
  const items = entries.map(({ item }) => item.el);
  const filters = canFilter && (
    <>
      <option value="">Все группы ({ordered.length})</option>
      {Array.from(classes, ([key, count]) => (
        <option key={key} value={key}>
          {labelForClass(key)} ({count})
        </option>
      ))}
      {gaps.length > 0 && <option value="gaps">Зазоры у капителей ({gaps.length})</option>}
      {checks.length > 0 && <option value="checks">Выборочная сверка ({checks.length})</option>}
    </>
  );
  const causeOptions =
    visible.length > 1 &&
    causes.map(({ sample, typical, exceptions }) => (
      <option key={sample.item.el.id} value={sample.item.el.id}>
        {sample.cause} · {sample.item.place ?? 'оси не определены'} · {sample.item.el.id} ·
        повторов: {typical.length - 1} · исключений: {exceptions.length}
      </option>
    ));
  const maskOptions = entries.map(({ item: { el, detail, place }, cause }, index) => (
    <option key={el.id} value={el.id}>
      {group &&
        (index === 0
          ? 'Образец · '
          : index >= group.typical.length
            ? 'Исключение · '
            : 'Повтор · ')}
      {[cause, groupKey(el) === 'vertical_review' && place, el.id, detail]
        .filter(Boolean)
        .join(' · ')}
    </option>
  ));
  return { filters, activeFilter, byClass, causeOptions, group, entries, items, maskOptions };
}

export function MaskReviewQueue({ masks, focusId, onFocusMask, onRelatedMask, onFitMask }: Props) {
  const [filter, setFilter] = useState('');
  const [sampleId, setSampleId] = useState('');
  const groups = useMemo(() => maskReviewGroups(masks), [masks]);
  // При переходе между контурами меняется выбор, состав списков остаётся прежним.
  const { filters, activeFilter, byClass, causeOptions, group, entries, items, maskOptions } =
    useMemo(() => queueOptions(groups, filter, sampleId), [groups, filter, sampleId]);
  // Выбор пришёл с плана или из 3D мимо фильтра: показываем все группы, чтобы он был в списке.
  const [seenFocus, setSeenFocus] = useState(focusId);
  if (seenFocus !== focusId) {
    setSeenFocus(focusId);
    if (
      focusId &&
      !items.some((el) => el.id === focusId) &&
      masks.elements.some((el) => el.id === focusId)
    ) {
      setFilter('');
      setSampleId('');
    }
  }
  const firstItem = items[0];
  const at = items.findIndex((el) => el.id === focusId);
  const selected = items[at];
  const links = selected ? maskLinks(selected) : [];
  const current = entries[at];
  const notes = selected?.details?.opening_notes;
  const choose = (id: string) => {
    onFocusMask?.(id);
    onFitMask?.(id);
  };
  return (
    <>
      {masks.scale_confirmed === false && (
        <span className="text-warning">Сначала проверьте масштаб по видам.</span>
      )}
      {filters && (
        <select
          aria-label="Группа контуров"
          className={field}
          value={activeFilter}
          onChange={(event) => {
            const key = event.target.value;
            setFilter(key);
            setSampleId('');
            choose(key ? (byClass(key)[0]?.item.el.id ?? '') : '');
          }}
        >
          {filters}
        </select>
      )}
      {causeOptions && !!causeOptions.length && (
        <select
          aria-label="Причина и узел"
          className={field}
          value={group?.sample.item.el.id ?? ''}
          onChange={(e) => {
            setSampleId(e.target.value);
            choose(e.target.value);
          }}
        >
          <option value="">Все причины по приоритету ({causeOptions.length})</option>
          {causeOptions}
        </select>
      )}
      {group && items.length > 1 && (
        <span className="text-xs text-muted">
          Образец: {group.sample.item.el.id} · повторов: {group.typical.length - 1} · исключений:{' '}
          {group.exceptions.length}. Сверьте каждый контур отдельно.
        </span>
      )}
      {items.length > 1 && (
        <select
          aria-label="Выделить один контур"
          className={field}
          value={selected?.id ?? ''}
          onChange={(event) => choose(event.target.value)}
        >
          <option value="">Выберите контур</option>
          {maskOptions}
        </select>
      )}
      {items.length === 1 && firstItem && (
        <span className="text-muted [overflow-wrap:anywhere]">
          {labelForClass(groupKey(firstItem))} · {firstItem.id}
          {!current && entries[0] && ` · ${entries[0].item.detail || entries[0].cause}`}
        </span>
      )}
      <div className="flex flex-wrap items-center gap-[var(--s-2)]">
        {at === -1 && firstItem ? (
          <Button compact onClick={() => choose(firstItem.id)}>
            {items.length === 1 ? 'Показать контур' : `Начать проверку (${items.length})`}
          </Button>
        ) : (
          items.length > 1 && (
            <>
              <Button
                compact
                aria-label="Предыдущий контур"
                disabled={at <= 0}
                onClick={() => choose(items[at - 1]!.id)}
              >
                ←
              </Button>
              <span className="px-[var(--s-2)] tabular" aria-live="polite">
                {at + 1} из {items.length}
              </span>
              <Button
                compact
                aria-label="Следующий контур"
                disabled={at + 1 >= items.length}
                onClick={() => choose(items[at + 1]!.id)}
              >
                →
              </Button>
            </>
          )
        )}
        {selected && (
          <Button compact onClick={() => onFitMask?.(selected.id)}>
            К контуру
          </Button>
        )}
        {focusId && (
          <Button compact onClick={() => choose('')}>
            Весь лист
          </Button>
        )}
      </div>
      {current && (
        <span>
          {[current.cause, current.item.place, current.item.detail].filter(Boolean).join(' · ')}
        </span>
      )}
      {selected?.element_class === 'shaft_review' && (
        <p className="text-xs text-muted [overflow-wrap:anywhere]">
          {selected.details?.opening_review === 'location_confirmed'
            ? 'Расположение проёма подтверждено.'
            : selected.details?.opening_review === 'stairs'
              ? 'Показана зона двух маршей. Границу выреза уточните по плану плиты.'
              : selected.details?.opening_review === 'partial'
                ? 'Знак проёма с разрывом рамки. Проверьте границы.'
                : 'Возможный проём.'}{' '}
          Не вычтен из плиты.
          {Array.isArray(notes) &&
            ` Подписи внутри контура: ${notes.filter((s) => typeof s === 'string').join(' · ')}`}
        </p>
      )}
      {selected?.details?.state === 'ambiguous_intersection' && (
        <span className="text-warning">Пересечение соседних зон. Толщина не назначена.</span>
      )}
      {links.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          Связанные контуры:
          {links.map(({ target, label }) => (
            <Button
              compact
              key={`${target.view}:${target.index}`}
              onClick={() => {
                setFilter('');
                setSampleId('');
                onRelatedMask?.(target);
              }}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
    </>
  );
}
