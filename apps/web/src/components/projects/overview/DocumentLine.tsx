'use client';

import type {
  CadDocumentSummaryRead,
  DocumentRead,
  DocumentRevisionRead,
} from '@quantor/api-client';
import { useEffect, useRef, type FC, type ReactNode } from 'react';

import { SheetStatusMark } from '@/components/cad/SheetStatusMark';
import { Skeleton, StatusBadge, cx } from '@/components/ui';
import { IconBim, IconChevronRight, IconPdf, IconZip } from '@/components/ui/icons';
import type { IDocumentProcessActivity } from '@/lib/cad/document-activity';
import { baseName } from '@/lib/documentSections';
import { documentLine } from '@/lib/overview/document-line';
import { sheetStatusOf } from '@/lib/sheet-status';

const ICONS: Readonly<Partial<Record<string, typeof IconPdf>>> = {
  recognized_package: IconZip,
  revit: IconBim,
  navisworks: IconBim,
  ifc: IconBim,
};

interface IDocumentLineProps {
  readonly document: DocumentRead;
  /** `null`, пока версии файла не загружены. */
  readonly revisions: readonly DocumentRevisionRead[] | null;
  readonly counts: CadDocumentSummaryRead | null;
  readonly activity: IDocumentProcessActivity | null;
  readonly open: boolean;
  readonly onToggle: () => void;
  /** Обработка документа под строкой: на узком экране сбоку ей места нет. */
  readonly children?: ReactNode;
}

/** Документ одной строкой: имя, число планов, состояние. Нажатие открывает его обработку. */
export const DocumentLine: FC<IDocumentLineProps> = ({
  document,
  revisions,
  counts,
  activity,
  open,
  onToggle,
  children,
}) => {
  const row = useRef<HTMLButtonElement>(null);
  const expanded = Boolean(children);
  useEffect(() => {
    // Обработку могли открыть из общего списка ниже: строка документа тогда за краем экрана.
    if (expanded) row.current?.scrollIntoView({ block: 'nearest' });
  }, [expanded]);

  const Icon = ICONS[document.document_kind] ?? IconPdf;
  const line = documentLine(document, revisions?.at(-1) ?? null, counts);
  const sheets = line.sheets && {
    status: sheetStatusOf(line.sheets.state),
    text: line.sheets.text,
  };

  return (
    <li className="border-b border-border">
      <button
        ref={row}
        type="button"
        aria-expanded={open}
        title={document.display_name}
        onClick={onToggle}
        className={cx(
          'flex min-h-[48px] w-full scroll-mt-[calc(var(--h-topbar)+var(--s-4))] cursor-pointer items-center gap-x-[var(--s-4)] py-[var(--s-3)] text-left text-md hover:text-accent',
          open && 'text-accent',
        )}
      >
        <Icon className="flex-none text-muted" />
        <span className="line-clamp-2 min-w-0 flex-1 [overflow-wrap:anywhere]">
          {baseName(document.display_name)}
        </span>
        <span className="flex flex-none flex-col items-end gap-[2px] text-sm text-muted sm:flex-row sm:items-center sm:gap-[var(--s-5)]">
          {revisions === null && <Skeleton className="h-[14px] w-[96px]" />}
          {line.file && <StatusBadge tone={line.file.tone}>{line.file.label}</StatusBadge>}
          {activity ? (
            <span className="flex items-center gap-[var(--s-3)]" title={activity.label}>
              <SheetStatusMark status={sheetStatusOf('running')} />
              {activity.running > 0 ? 'Считается' : 'В очереди'}
            </span>
          ) : (
            sheets && (
              <span className="flex items-center gap-[var(--s-3)]">
                <SheetStatusMark status={sheets.status} />
                {sheets.text}
              </span>
            )
          )}
          {line.size && <span className="tabular text-right sm:min-w-[72px]">{line.size}</span>}
        </span>
        <IconChevronRight
          width={14}
          height={14}
          className={cx('flex-none text-muted', open && 'rotate-90')}
        />
      </button>
      {expanded && <div className="pb-[var(--s-5)]">{children}</div>}
    </li>
  );
};
