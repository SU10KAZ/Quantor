import type { DocumentRead, DocumentRevisionRead, SheetRead } from '@quantor/api-client';

import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import type { IWorkspaceCadPipeline } from '@/components/workspace/cad/useWorkspaceCadPipeline';
import { sheetGroupOf, type ISheetListPage } from '@/components/workspace/SheetList';
import type { ISheetTab } from '@/components/workspace/SheetTabs';
import type { ISourceSheetEntry } from '@/components/workspace/sources/useWorkspaceSources';
import type { ITakeoffAccess } from '@/components/workspace/takeoff-access';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import { documentSection, type SectionId } from '@/lib/documentSections';
import { revisionTitle } from '@/lib/format';
import { SHEET_STATUS, type SheetGroup } from '@/lib/sheet-status';
import { SOURCE_SHEET_NOTE } from '@/lib/tender/sources';

import { sheetProcessOf, type ISheetProcess } from './processing';
import { sheetPlace, sheetTooltip, type ISheetHeading } from './sheet-heading';
import type { ISheetLeftTab } from './SheetLeft';
import { sheetNameOf } from './sheet-names';

interface IPagesInput {
  readonly pages: readonly SheetRead[];
  readonly pageIndex: number;
  readonly document: DocumentRead | null;
  readonly revision: DocumentRevisionRead | null;
  readonly pipeline: IWorkspaceCadPipeline;
  readonly cad: IWorkspaceCad;
  readonly cadOn: boolean;
  /** Показан лист, а не обмер: только тогда видно, прежний это расчёт или последний. */
  readonly shown: boolean;
  /** Листы-источники расчётов TENDER по номеру страницы. */
  readonly sources?: ReadonlyMap<number, ISourceSheetEntry>;
}

export interface ISheetPages {
  readonly list: readonly ISheetListPage[];
  readonly section: SectionId | null;
  readonly documentTitle: string;
  readonly heading: ISheetHeading;
  /** `null` - состояние открытого листа ещё не прочитано. */
  readonly group: SheetGroup | null;
  readonly process: ISheetProcess;
  /** Лист без чертежа CAD, данные которого уже в расчётах: предлагать «Посчитать лист» незачем. */
  readonly taken: boolean;
}

/** Строки списка, имя и состояние открытого листа - из одного ответа конвейера. */
export const sheetPagesOf = ({
  pages,
  pageIndex,
  document,
  revision,
  pipeline,
  cad,
  cadOn,
  shown,
  sources,
}: IPagesInput): ISheetPages => {
  const rows = new Map(pipeline.sheets.map((row) => [row.page_index, row] as const));
  const monoliths = cad.monolithSheetsByPageIndex;
  const list = pages.map((item): ISheetListPage => {
    const monolith = monoliths.get(item.page_index);
    const row = rows.get(item.page_index);
    const source = sources?.get(item.page_index);
    return {
      id: item.id,
      index: item.page_index,
      label: item.page_label,
      floorTitle: row?.floor_title ?? null,
      // Те же источники, что у «Обзора»: штампа нет - название из строки КР.
      title: item.title ?? row?.title ?? monolith?.title ?? null,
      state: row?.state ?? null,
      source: source ? { caption: source.label, badges: source.badges } : null,
      monolith: monolith
        ? {
            status: monolith.mask_status,
            hasMasks: monolith.has_masks,
            volumeRunning: cad.monolithJobActive,
          }
        : null,
    };
  });
  const open = list[pageIndex] ?? null;
  const documentTitle = document?.display_name ?? revision?.source_filename ?? '…';
  const { section, code } = document
    ? documentSection(document.display_name, document.document_kind)
    : { section: null, code: null };

  // Конвейер не прочитан - состояние неизвестно, а не «Не посчитан».
  const known = cadOn && open !== null && !pipeline.isPending && !pipeline.isError;
  const group = known ? sheetGroupOf(open) : null;
  const computed = sheetProcessOf(
    pipeline,
    open ? (monoliths.get(open.index) ?? null) : null,
    cad.monolithJobActive,
  );
  // Лист без CAD и контуров, но взятый в расчёты: это важнее, чем «не посчитан».
  const calcs = open ? (sources?.get(open.index)?.calcs ?? 0) : 0;
  const taken = group === 'rest' && pipeline.sheet?.convert == null && calcs > 0;
  const process = taken ? { ...computed, detail: SOURCE_SHEET_NOTE } : computed;
  const status = group ? SHEET_STATUS[group] : null;
  const shownJob = shown ? (cad.bar?.diagnostics?.job_id ?? null) : null;
  const latestJob = pipeline.sheet?.convert?.job_id ?? null;
  const name = open ? sheetNameOf(open) : null;
  return {
    list,
    section,
    documentTitle,
    group,
    process,
    taken,
    heading: {
      title: name?.title ?? '…',
      place:
        open && name
          ? sheetPlace({ name, sheet: open.label ?? String(open.index + 1), code, documentTitle })
          : documentTitle,
      tooltip: name
        ? sheetTooltip({
            name,
            documentTitle,
            revision: revision ? revisionTitle(revision) : null,
          })
        : documentTitle,
      status:
        status && taken
          ? { ...status, label: `Взято в расчёты: ${calcs}`, tone: 'success' }
          : status,
      busy: process.busy,
      detail: process.detail,
      oldRun: known && shownJob !== null && latestJob !== null && shownJob !== latestJob,
    },
  };
};

/** Разделы левой панели: пока не измеряют и не смотрят распознавание, там одни листы. */
export const leftTabsOf = (
  takeoff: ITakeoffAccess,
  recognition: boolean,
  measuring: boolean,
): readonly ISheetLeftTab[] => [
  { id: 'documents', label: 'Листы' },
  ...(recognition ? [{ id: 'recognition' as const, label: 'Распознавание' }] : []),
  // Обмер — пилотная возможность: раздел следует тому же флагу, что и сервер (ADR-0023).
  ...(measuring ? [{ id: 'takeoff' as const, label: 'Обмеры', hint: takeoff.hint }] : []),
];

/** Вкладки открытых листов; номера - с 1, как в адресе. */
export const sheetTabsOf = (
  list: readonly ISheetListPage[],
  open: readonly number[],
): readonly ISheetTab[] =>
  open.flatMap((position) => {
    const item = list[position - 1];
    if (!item) return [];
    return {
      position,
      floorTitle: formatFloorTitle(item.floorTitle, '') || (item.source?.caption ?? ''),
      fullTitle: formatFloorTitleFull(item.floorTitle) ?? item.source?.caption ?? null,
      sheetLabel: `Лист ${item.label ?? item.index + 1}`,
    };
  });
