'use client';

import type { CadSheetFloorTitle } from '@quantor/api-client';
import { useEffect, useRef, type FC } from 'react';

import { StatusBadge, cx, type BadgeTone } from '@/components/ui';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import type { ISourceBadge } from '@/lib/tender/sources';
import { opensInNewTab } from '@/lib/viewer/sheet-tabs';

export interface ISheetListPage {
  id: string;
  index: number;
  label: string | null;
  /** Заголовок плана из CAD (корпус, секция, этаж); нет - лист подписан номером. */
  floorTitle?: CadSheetFloorTitle | null;
  /** Название листа из штампа распознавалки; нет штампа - null. */
  title?: string | null;
  regionCount: number;
  /** У листа есть готовый DXF (результат CAD без одной диагностики). */
  cad: boolean;
  /** Все виды листа с DXF одобрены человеком, открытых замечаний нет. */
  approved?: boolean;
  /** Что взято с листа в расчёты TENDER; `null` или нет — лист не источник. */
  source?: { readonly caption: string; readonly badges: readonly ISourceBadge[] } | null;
  /** Разметка маски монолита КР листа; `null` или нет — масок нет. */
  monolith?: { readonly status: string; readonly hasMasks: boolean } | null;
}

const monolithBadgeOf = (
  monolith: ISheetListPage['monolith'],
): { readonly label: string; readonly tone: BadgeTone } | null => {
  if (!monolith?.hasMasks) return null;
  switch (monolith.status) {
    case 'approved':
      return { label: 'Принят КР', tone: 'success' };
    case 'needs_review':
      return { label: 'Проверка КР', tone: 'warning' };
    case 'ready':
      return { label: 'Размечен КР', tone: 'accent' };
    default:
      return null;
  }
};

/** Нужна ли листу проверка человеком: есть DXF или маски КР. */
const needsReview = (page: ISheetListPage): boolean => page.cad || page.monolith?.hasMasks === true;

/** Решение человека есть по всему, что ждёт его на листе: виды CAD одобрены, маска КР принята. */
const isReviewed = (page: ISheetListPage): boolean =>
  (!page.cad || page.approved === true) &&
  (page.monolith?.hasMasks !== true || page.monolith.status === 'approved');

interface ISheetListProps {
  pages: readonly ISheetListPage[];
  activeIndex: number;
  /** `newTab` - Ctrl (Cmd) с щелчком или средняя кнопка: лист открывается в новой вкладке. */
  onSelect: (index: number, newTab: boolean) => void;
}

/**
 * Список листов.
 *
 * Показываются только видимые строки: у документа их 77, и держать в разметке все
 * вместе с миниатюрами значило бы рисовать весь документ ради панели шириной 264 px.
 * Ярлыки справа независимы: «Распознан» — есть регионы, «CAD» — есть готовый DXF.
 * «ЭОМ · план», «СС · схема», «ВИС · текст» — с листа взяты данные расчётов этих разделов, после
 * точки — вид листа; выделены только планы. У такого листа ярлыки стоят столбиком: подпись не
 * сжимается. Нет признака — нет ярлыка. «Одобрен» заменяет «CAD»: виды листа проверил человек.
 * Ctrl + щелчок и средняя кнопка открывают лист в новой вкладке.
 */
export const SheetList: FC<ISheetListProps> = ({ pages, activeIndex, onSelect }) => {
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    container.current?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex]);

  if (pages.length === 0) {
    return <p className="p-[var(--s-4)] text-xs text-muted">Листов пока нет.</p>;
  }

  const toReview = pages.filter(needsReview);
  const sources = pages.filter((page) => page.source != null);

  return (
    <div ref={container} className="flex flex-col py-[var(--s-2)]">
      {toReview.length > 0 && (
        <p className="tabular px-[var(--s-4)] py-[var(--s-2)] text-xs text-muted">
          Одобрено листов: {toReview.filter(isReviewed).length} из {toReview.length}
        </p>
      )}
      {sources.length > 0 && (
        <p className="tabular px-[var(--s-4)] py-[var(--s-2)] text-xs text-muted">
          В расчётах листов: {sources.length} из {pages.length}
        </p>
      )}
      {pages.map((page) => {
        const recognized = page.regionCount > 0;
        const monolithBadge = monolithBadgeOf(page.monolith);
        const floorTitle = formatFloorTitle(page.floorTitle, '');
        const sourceBadges = page.source?.badges ?? [];
        // Этаж из CAD точнее всего, за ним - подпись источника; штамп - если нет ни того, ни другого.
        const caption = floorTitle !== '' ? floorTitle : (page.source?.caption ?? page.title ?? '');
        return (
          <button
            key={page.id}
            type="button"
            aria-current={page.index === activeIndex}
            title="Ctrl + щелчок или средняя кнопка — открыть в новой вкладке"
            onClick={(event) => onSelect(page.index, opensInNewTab(event))}
            // Средняя кнопка: без этого браузер включает автопрокрутку вместо щелчка.
            onMouseDown={(event) => {
              if (event.button === 1) event.preventDefault();
            }}
            onAuxClick={(event) => {
              if (event.button !== 1) return;
              event.preventDefault();
              onSelect(page.index, true);
            }}
            className={cx(
              'flex min-h-[var(--h-row-tree)] items-center gap-[var(--s-3)] px-[var(--s-4)] py-[var(--s-1)] text-left text-xs transition-colors',
              page.index === activeIndex
                ? 'bg-accent-soft text-text'
                : 'text-muted hover:bg-surface-muted hover:text-text',
            )}
          >
            {/* Длинная метка листа обрезается: иначе строка растёт в высоту и теснит ярлыки. */}
            <span
              className="tabular min-w-[28px] max-w-[64px] flex-none truncate"
              title={page.label ?? undefined}
            >
              {page.label ?? page.index + 1}
            </span>
            {/* Номер листа первым, этаж — следом: нумерация в списке не прерывается. */}
            <span
              className="min-w-0 flex-1 truncate"
              title={
                formatFloorTitleFull(page.floorTitle) ??
                page.source?.caption ??
                page.title ??
                undefined
              }
            >
              Лист {page.index + 1}
              {caption !== '' && <span className="text-text"> · {caption}</span>}
            </span>
            {recognized && (
              <span className="tabular flex-none text-micro text-muted">{page.regionCount}</span>
            )}
            {(recognized || page.cad || monolithBadge !== null || sourceBadges.length > 0) && (
              <span
                className={cx(
                  'flex flex-none justify-end gap-[var(--s-2)]',
                  sourceBadges.length > 0 ? 'flex-col items-end' : 'flex-wrap items-center',
                )}
              >
                {monolithBadge !== null && (
                  <StatusBadge tone={monolithBadge.tone} dot={false}>
                    {monolithBadge.label}
                  </StatusBadge>
                )}
                {recognized && monolithBadge === null && (
                  <StatusBadge tone="success" dot={false}>
                    Распознан
                  </StatusBadge>
                )}
                {page.cad && (
                  <StatusBadge tone={page.approved ? 'success' : 'accent'} dot={false}>
                    {page.approved ? 'Одобрен' : 'CAD'}
                  </StatusBadge>
                )}
                {sourceBadges.map((badge) => (
                  <span key={badge.label} title={badge.title}>
                    <StatusBadge tone={badge.tone} dot={false}>
                      {badge.label}
                    </StatusBadge>
                  </span>
                ))}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
};
