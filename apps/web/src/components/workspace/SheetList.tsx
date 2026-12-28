'use client';

import type { CadPipelineSheetRead, CadSheetFloorTitle } from '@quantor/api-client';
import { useEffect, useId, useRef, useState, type FC } from 'react';

import { SectionMark } from '@/components/cad/SectionMark';
import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { StatusBadge, cx } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { mergedSheetState } from '@/lib/cad/sheet-state';
import type { SectionId } from '@/lib/documentSections';
import {
  GROUP_OF_STATE,
  SHEET_STATUS,
  type ISheetStatus,
  type SheetGroup,
} from '@/lib/sheet-status';
import type { ISourceBadge } from '@/lib/tender/sources';
import { opensInNewTab } from '@/lib/viewer/sheet-tabs';

import { repeatedNames, sheetNameOf, type ISheetName } from './sheet-frame/sheet-names';

export interface ISheetListPage {
  id: string;
  index: number;
  label: string | null;
  /** Заголовок плана с чертежа (корпус, секция, этаж); нет - лист подписан номером. */
  floorTitle?: CadSheetFloorTitle | null;
  /** Название листа из штампа распознавалки; нет штампа - null. */
  title?: string | null;
  /** Что взято с листа в расчёты TENDER; `null` или нет — лист не источник. */
  source?: { readonly caption: string; readonly badges: readonly ISourceBadge[] } | null;
  /** Состояние расчёта листа с сервера; `null` - расчёта нет или он ещё не прочитан. */
  state: CadPipelineSheetRead['state'] | null;
  /** Контуры КР листа; `null` или нет - строки нет. `volumeRunning` - задание тома КР идёт. */
  monolith?: {
    readonly status: string;
    readonly hasMasks: boolean;
    readonly volumeRunning?: boolean;
  } | null;
}

/**
 * Группа листа в списке - одно правило на список, строку листа и счётчик «проверено N из M».
 * Состояние - общее по расчёту листа и контурам КР (`mergedSheetState`).
 */
export const sheetGroupOf = ({ state, monolith }: ISheetListPage): SheetGroup =>
  GROUP_OF_STATE[
    mergedSheetState(
      state,
      monolith ? { mask_status: monolith.status, has_masks: monolith.hasMasks } : null,
      monolith?.volumeRunning ?? false,
    )
  ];

/** Сколько листов ждут или уже получили решение и сколько из них проверено. */
export const reviewProgress = (
  pages: readonly ISheetListPage[],
): { readonly done: number; readonly total: number } => ({
  done: pages.filter((page) => sheetGroupOf(page) === 'reviewed').length,
  total: pages.filter((page) => sheetGroupOf(page) !== 'rest').length,
});

/** Сначала то, что ждёт человека. */
const GROUP_ORDER: readonly SheetGroup[] = ['review', 'failed', 'running', 'reviewed', 'rest'];

/** Длинная группа показывается по столько строк: открытый лист всегда среди них. */
const CHUNK = 10;

interface ISheetListProps {
  pages: readonly ISheetListPage[];
  activeIndex: number;
  /** Раздел документа, которому принадлежат листы; `null` - не определился. */
  section?: SectionId | null;
  /** `newTab` - Ctrl (Cmd) с щелчком или средняя кнопка: лист открывается в новой вкладке. */
  onSelect: (index: number, newTab: boolean) => void;
}

interface ISheetRowProps {
  readonly page: ISheetListPage;
  readonly name: ISheetName;
  /** Такое же имя есть у другого листа: рядом нужен номер. */
  readonly numbered: boolean;
  readonly active: boolean;
  /** Состояние для значка; `null` - листы ещё не посчитаны, различать нечего. */
  readonly status: ISheetStatus | null;
  readonly section: SectionId | null;
  readonly onSelect: ISheetListProps['onSelect'];
}

const SheetRow: FC<ISheetRowProps> = ({
  page,
  name,
  numbered,
  active,
  status,
  section,
  onSelect,
}) => (
  <button
    type="button"
    aria-current={active}
    title={`${name.full}\nЛист ${page.label ?? page.index + 1}. Ctrl + щелчок откроет в новой вкладке`}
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
      'mx-[var(--s-3)] flex min-h-[34px] items-center gap-[var(--s-4)] rounded-[var(--radius-sm)] px-[var(--s-4)] py-[var(--s-2)] text-left text-sm transition-colors focus-visible:-outline-offset-2 max-lg:min-h-[44px]',
      active ? 'bg-accent-soft font-medium text-text' : 'text-text hover:bg-surface-muted',
    )}
  >
    {status && <SheetStatusMark status={status} named />}
    <span className="min-w-0 flex-1 truncate">
      {name.short}
      {name.place !== null && <span className="font-normal text-muted">{` · ${name.place}`}</span>}
    </span>
    {numbered && (
      <span className="tabular flex-none text-xs font-normal text-muted">
        л. {page.label ?? page.index + 1}
      </span>
    )}
    <SectionMark section={section} />
    {/* Ярлыки источника стоят столбиком: подпись листа не сжимается. */}
    {page.source && page.source.badges.length > 0 && (
      <span className="flex flex-none flex-col items-end gap-[var(--s-2)]">
        {page.source.badges.map((badge) => (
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

/**
 * Список листов: этаж и раздел, полное имя - в подсказке. Раскрыто то, что ждёт проверки, и группа
 * открытого листа, остальные - строками с числом. Внутри группы - порядок документа.
 * «ЭОМ · план», «СС · схема», «ВИС · текст» - с листа взяты данные расчётов этих разделов, после
 * точки - вид листа; выделены только планы.
 */
export const SheetList: FC<ISheetListProps> = ({
  pages,
  activeIndex,
  section = null,
  onSelect,
}) => {
  const container = useRef<HTMLDivElement>(null);
  const listId = useId();
  /** Что человек раскрыл или свернул сам; остальное - по умолчанию. */
  const [toggled, setToggled] = useState<Partial<Record<SheetGroup, boolean>>>({});
  const [whole, setWhole] = useState<Partial<Record<SheetGroup, boolean>>>({});

  // Группы приходят позже самих листов: открытый лист переезжает и не должен пропасть из виду.
  const active = pages.find((page) => page.index === activeIndex);
  const activeGroup = active ? sheetGroupOf(active) : null;
  useEffect(() => {
    container.current?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, activeGroup]);

  if (pages.length === 0) {
    return <p className="p-[var(--s-4)] text-xs text-muted">Листов пока нет.</p>;
  }

  const sources = pages.filter((page) => page.source != null);
  const sourceCount = sources.length > 0 && (
    <p className="tabular m-0 px-[var(--s-4)] py-[var(--s-2)] text-xs text-muted">
      В расчётах листов: {sources.length} из {pages.length}
    </p>
  );
  const names = new Map(pages.map((page) => [page.id, sheetNameOf(page)] as const));
  const repeated = repeatedNames([...names.values()]);
  const rowOf = (page: ISheetListPage, status: ISheetStatus | null) => {
    const name = names.get(page.id);
    return (
      name && (
        <SheetRow
          key={page.id}
          page={page}
          name={name}
          numbered={repeated.has(`${name.short}|${name.place ?? ''}`)}
          active={page.index === activeIndex}
          status={status}
          section={section}
          onSelect={onSelect}
        />
      )
    );
  };

  const groups = GROUP_ORDER.map((id) => ({
    id,
    status: SHEET_STATUS[id],
    pages: pages.filter((page) => sheetGroupOf(page) === id),
  })).filter((group) => group.pages.length > 0);
  // Ни один лист не посчитан: делить нечего, список остаётся сплошным и без значков.
  if (groups.every((group) => group.id === 'rest')) {
    return (
      <div ref={container} className="flex flex-col py-[var(--s-3)]">
        {sourceCount}
        {pages.map((page) => rowOf(page, null))}
      </div>
    );
  }

  return (
    <div ref={container} className="flex flex-col pb-[var(--s-4)]">
      {sourceCount}
      {groups.map(({ id, status, pages: members }) => {
        const open = toggled[id] ?? (id === 'review' || id === activeGroup);
        const at = members.findIndex((page) => page.index === activeIndex);
        const from = Math.floor(Math.max(at, 0) / CHUNK) * CHUNK;
        const shown = whole[id] ? members : members.slice(from, from + CHUNK);
        const body = `${listId}-${id}`;
        return (
          <section key={id} aria-label={status.plural} className="flex flex-col">
            <h2 className="m-0">
              <button
                type="button"
                aria-expanded={open}
                aria-controls={open ? body : undefined}
                onClick={() => setToggled((current) => ({ ...current, [id]: !open }))}
                className="press flex min-h-9 w-full items-center gap-[var(--s-3)] px-[calc(var(--s-3)+var(--s-4))] pt-[var(--s-2)] text-left text-sm font-semibold hover:text-accent focus-visible:-outline-offset-2 max-lg:min-h-[44px]"
              >
                {`${status.plural}, ${members.length}`}
                <IconChevronRight
                  aria-hidden="true"
                  width={14}
                  height={14}
                  className={cx(
                    'text-muted transition-transform duration-200 ease-out motion-reduce:transition-none',
                    open && 'rotate-90',
                  )}
                />
              </button>
            </h2>
            {open && (
              <div id={body} className="flex flex-col">
                {shown.map((page) => rowOf(page, status))}
                {shown.length < members.length && (
                  <button
                    type="button"
                    onClick={() => setWhole((current) => ({ ...current, [id]: true }))}
                    className="press mx-[var(--s-3)] min-h-[34px] rounded-[var(--radius-sm)] px-[var(--s-4)] text-left text-sm text-accent hover:bg-surface-muted focus-visible:-outline-offset-2 max-lg:min-h-[44px]"
                  >
                    {`Показать все, ${members.length}`}
                  </button>
                )}
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
};
