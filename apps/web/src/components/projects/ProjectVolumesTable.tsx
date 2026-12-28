import type { FC } from 'react';

import { cx } from '@/components/ui';
import { NUMBER_CELL, ROW } from '@/components/volumes/cells';
import { PartCells } from '@/components/volumes/PartCells';
import { UNIT_LABELS } from '@/lib/vor-fill/format';
import type { IVolumeSection } from '@/lib/volumes/table-model';

/** Свод объёмов по видам на «Обзоре»: принято и на проверке. Строки, этажи и ВОР - в «Объёмах». */

const TITLE = 'text-left text-md font-medium max-md:col-span-full md:py-[var(--s-4)]';
const HEAD = 'px-[var(--s-4)] py-[var(--s-2)] font-medium';

const SectionRow: FC<{ readonly section: IVolumeSection }> = ({ section }) => {
  const summed = section.parts !== null || section.undivided !== null;
  let words: string | null = null;
  if (section.unavailable !== null) words = `нет данных: ${section.unavailable}`;
  else if (!summed) words = `по позициям: ${section.rows.length}`;
  return (
    <tr className={ROW}>
      <th scope="row" className={TITLE}>
        {section.title}
        {summed && <span className="font-normal text-muted">, {UNIT_LABELS[section.unit]}</span>}
        {section.incompleteReason !== null && (
          <span className="block text-xs font-normal text-warning">
            неполно: {section.incompleteReason}
          </span>
        )}
      </th>
      {words !== null ? (
        <td colSpan={2} className={cx(NUMBER_CELL, 'text-sm text-muted max-md:col-span-full')}>
          {words}
        </td>
      ) : (
        <PartCells
          unit={section.unit}
          parts={section.parts}
          total={section.undivided ?? { state: 'unknown' }}
          strong
        />
      )}
    </tr>
  );
};

export const ProjectVolumesTable: FC<{ readonly sections: readonly IVolumeSection[] }> = ({
  sections,
}) => (
  <table className="block w-full border-collapse text-left text-md md:table">
    <thead className="sr-only md:not-sr-only md:table-header-group">
      <tr className="text-sm text-muted">
        <th scope="col" className={cx(HEAD, 'pl-0')}>
          Конструкция
        </th>
        <th scope="col" className={cx(HEAD, 'text-right')}>
          Принято
        </th>
        <th scope="col" className={cx(HEAD, 'text-right')}>
          На проверке
        </th>
      </tr>
    </thead>
    <tbody className="block md:table-row-group">
      {sections.map((section) => (
        <SectionRow key={section.kind} section={section} />
      ))}
    </tbody>
  </table>
);
