'use client';

import type { ProjectVolumeGroupRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { SheetLinks } from '@/components/vor-fill/SheetLinks';
import { cx } from '@/components/ui';
import { objectQuantitiesText } from '@/lib/vor-fill/format';
import { sheetKey } from '@/lib/vor-fill/sheet-links';

/** Свод объёмов по видам: на смартфоне - карточки, от 768 px - таблица; объекты - по раскрытию. */

const CELL =
  'block px-[var(--s-4)] py-[var(--s-1)] align-top md:table-cell md:px-[var(--s-3)] md:py-[var(--s-3)]';
// Подпись колонки в карточке: шапка таблицы на узком экране скрыта.
const LABEL = 'mr-[var(--s-3)] text-muted md:hidden';

const groupSheets = (group: ProjectVolumeGroupRead): number =>
  new Set(group.objects.flatMap((object) => object.sources.map(sheetKey))).size;

const totalsText = (group: ProjectVolumeGroupRead): string => {
  if (group.quantities.length > 0)
    return objectQuantitiesText({ quantities: group.quantities, incomplete: false });
  // Слои отделки и кровли не складываются: количества - в объектах.
  return group.objects.some((object) => object.quantities.length > 0)
    ? `по позициям: ${group.objects.length}`
    : 'не определено';
};

interface IGroupProps {
  readonly projectId: string;
  readonly group: ProjectVolumeGroupRead;
}

const GroupRows: FC<IGroupProps> = ({ projectId, group }) => {
  const [open, setOpen] = useState(false);
  const row = 'block border-t border-border py-[var(--s-2)] md:table-row md:py-0';
  if (group.unavailable !== null) {
    return (
      <tr className={row}>
        <th scope="row" className={`${CELL} text-left font-normal text-muted`}>
          {group.title}
        </th>
        <td colSpan={3} className={`${CELL} text-muted`}>
          не посчитано: {group.unavailable}
        </td>
      </tr>
    );
  }
  return (
    <>
      <tr className={row}>
        <th scope="row" className={`${CELL} text-left font-medium`}>
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className="flex min-h-[44px] w-full cursor-pointer items-center gap-[var(--s-2)] text-left [-webkit-tap-highlight-color:transparent] [touch-action:manipulation] md:min-h-0"
          >
            <span aria-hidden className="w-[1em] text-muted">
              {open ? '▾' : '▸'}
            </span>
            {group.title}
          </button>
        </th>
        <td className={`${CELL} tabular-nums`}>
          <span className={LABEL}>Посчитано</span>
          {totalsText(group)}
        </td>
        <td className={cx(CELL, group.incomplete && 'text-warning')}>
          <span className={LABEL}>Полнота</span>
          {group.incomplete ? `неполно: ${group.incomplete_reason ?? ''}` : 'полностью'}
        </td>
        <td className={`${CELL} tabular-nums md:text-right`}>
          <span className={LABEL}>Листы</span>
          {groupSheets(group)}
        </td>
      </tr>
      {open && (
        <tr className="block md:table-row">
          <td colSpan={4} className="block px-[var(--s-4)] pb-[var(--s-4)] md:table-cell">
            <ul className="m-0 flex list-none flex-col p-0">
              {group.objects.map((object) => (
                <li
                  key={object.group_key}
                  className="border-t border-border py-[var(--s-2)] [overflow-wrap:anywhere] first:border-t-0"
                >
                  <span className="text-text">{object.title}</span>
                  <span className="block text-muted tabular-nums">
                    {objectQuantitiesText(object)}
                  </span>
                  <SheetLinks
                    projectId={projectId}
                    sources={object.sources}
                    groupFor={() => object.group_key}
                  />
                </li>
              ))}
            </ul>
          </td>
        </tr>
      )}
    </>
  );
};

export const ProjectVolumesTable: FC<{
  readonly projectId: string;
  readonly groups: readonly ProjectVolumeGroupRead[];
}> = ({ projectId, groups }) => (
  <table className="block w-full border-collapse text-left text-xs md:table">
    <thead className="sr-only md:not-sr-only md:table-header-group">
      <tr className="text-muted">
        <th scope="col" className="px-[var(--s-3)] py-[var(--s-2)] font-medium">
          Группа
        </th>
        <th scope="col" className="px-[var(--s-3)] py-[var(--s-2)] font-medium">
          Посчитано
        </th>
        <th scope="col" className="px-[var(--s-3)] py-[var(--s-2)] font-medium">
          Полнота
        </th>
        <th scope="col" className="px-[var(--s-3)] py-[var(--s-2)] text-right font-medium">
          Листы
        </th>
      </tr>
    </thead>
    <tbody className="block md:table-row-group">
      {groups.map((group) => (
        <GroupRows key={group.kind} projectId={projectId} group={group} />
      ))}
    </tbody>
  </table>
);
