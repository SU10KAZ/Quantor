import type { FC } from 'react';

import { cx } from '@/components/ui';
import { UNIT_LABELS } from '@/lib/vor-fill/format';
import type { IVolumeSection } from '@/lib/volumes/table-model';

import { HEAD_CELL, HEAD_TITLE_CELL, HEAD_UNIT_CELL, NUMBER_CELL, ROW } from './cells';
import { Lines } from './Lines';
import { PartCells } from './PartCells';
import { VolumeRow, type IVolumeRowActions } from './VolumeRow';

interface IVolumesTableProps extends IVolumeRowActions {
  readonly sections: readonly IVolumeSection[];
}

const SECTION_CELL = 'text-left align-middle text-md font-semibold md:py-[var(--s-4)]';

/** Раздел вида: итог сервера, если величины вида складываются, иначе - почему его нет. */
const SectionRows: FC<IVolumeRowActions & { readonly section: IVolumeSection }> = ({
  section,
  ...actions
}) => {
  const tailSpan = actions.vorState === null ? 1 : 2;
  if (section.unavailable !== null) {
    return (
      <tr className={cx(ROW, 'border-border-strong')}>
        <th scope="colgroup" className={cx(SECTION_CELL, 'max-md:col-span-full')}>
          {section.title}
        </th>
        <td
          colSpan={3 + tailSpan}
          className="py-[var(--s-2)] text-sm text-muted max-md:col-span-full md:px-[var(--s-4)] md:py-[var(--s-4)]"
        >
          нет данных: {section.unavailable}
        </td>
      </tr>
    );
  }
  const total = section.parts !== null || section.undivided !== null;
  return (
    <>
      <tr className={cx(ROW, 'border-border-strong')}>
        <th scope="colgroup" className={cx(SECTION_CELL, 'max-md:col-span-full')}>
          {section.title}
        </th>
        {total ? (
          <>
            <td className="text-muted max-md:hidden md:px-[var(--s-3)]">
              {UNIT_LABELS[section.unit]}
            </td>
            <PartCells
              unit={section.unit}
              parts={section.parts}
              total={section.undivided ?? { state: 'unknown' }}
            />
            <td colSpan={tailSpan} className={cx(NUMBER_CELL, 'max-md:hidden')} />
          </>
        ) : (
          <td colSpan={3 + tailSpan} className="max-md:hidden" />
        )}
      </tr>
      {section.rows.map((row) => (
        <VolumeRow
          key={row.key}
          {...actions}
          kind={section.kind}
          row={row}
          incompleteReason={section.incompleteReason}
        />
      ))}
      {section.gaps.length > 0 && (
        <tr className="border-t border-border max-md:block md:table-row">
          <td colSpan={4 + tailSpan} className="max-md:block">
            <Lines
              title="Вошли не полностью, листов"
              lines={section.gaps.map((gap) => `${gap.label}: ${gap.reasons.join('; ')}`)}
            />
          </td>
        </tr>
      )}
    </>
  );
};

/** «По конструкциям»: разделы, строки и этажи под строкой. На телефоне строки - карточки. */
export const VolumesTable: FC<IVolumesTableProps> = ({ sections, ...actions }) => (
  <table
    aria-label="Объёмы по конструкциям"
    className="block w-full border-collapse border-b border-border text-md md:table"
  >
    <thead className="sr-only md:not-sr-only md:table-header-group">
      <tr>
        <th scope="col" className={HEAD_TITLE_CELL}>
          Конструкция
        </th>
        <th scope="col" className={HEAD_UNIT_CELL}>
          Ед.
        </th>
        <th scope="col" className={HEAD_CELL}>
          Принято
        </th>
        <th scope="col" className={HEAD_CELL}>
          На проверке
        </th>
        {actions.vorState === null ? (
          <th scope="col" className={HEAD_CELL}>
            Листы
          </th>
        ) : (
          <>
            <th scope="col" className={HEAD_CELL}>
              ВОР Заказчика
            </th>
            <th scope="col" className={HEAD_CELL}>
              Quantor − ВОР
            </th>
          </>
        )}
      </tr>
    </thead>
    <tbody className="block md:table-row-group">
      {sections.map((section) => (
        <SectionRows key={section.kind} {...actions} section={section} />
      ))}
    </tbody>
  </table>
);
