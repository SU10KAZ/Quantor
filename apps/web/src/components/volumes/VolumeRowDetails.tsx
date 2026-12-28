'use client';

import type { VorFillItemRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import { vorItemTitle } from '@/lib/cad/vor';
import { differenceText, quantityText } from '@/lib/vor-fill/format';
import { quantitiesText } from '@/lib/volumes/format';
import { itemDifference, rowDifference, type IVolumeRow } from '@/lib/volumes/table-model';

export interface ILinkTarget {
  readonly groupKey: string;
  readonly title: string;
}

interface IVolumeRowDetailsProps {
  readonly row: IVolumeRow;
  /** Почему величина вида неполна: причину сервер называет на вид целиком. */
  readonly incompleteReason: string | null;
  readonly canLink: boolean;
  readonly colSpan: number;
  readonly onLink: (target: ILinkTarget) => void;
}

const lowerFirst = (text: string): string => text.charAt(0).toLowerCase() + text.slice(1);

/** Разница всей позиции: у общей она относится ко всем её конструкциям, а не к этой строке. */
const positionText = (item: VorFillItemRead): string => {
  const difference = itemDifference(item);
  return difference.state === 'value' ? differenceText(item) : difference.text;
};

/** Под этажами: прочие величины, почему неполно и позиции ВОР конструкции. */
export const VolumeRowDetails: FC<IVolumeRowDetailsProps> = ({
  row,
  incompleteReason,
  canLink,
  colSpan,
  onLink,
}) => {
  const items =
    row.vor === null || row.vor.state === 'unlinked'
      ? []
      : row.vor.state === 'single'
        ? [row.vor.item]
        : row.vor.items;
  const difference =
    row.vor?.state === 'single' ? rowDifference(row.vor.item, row.parts, row.total) : null;
  const facts: readonly string[] = [
    ...(row.others.length > 0 ? [`Ещё по этой конструкции: ${quantitiesText(row.others)}`] : []),
    ...(row.incomplete ? [`Неполно: ${incompleteReason ?? 'часть величин не определена'}`] : []),
    ...(row.note ? [row.note] : []),
    ...(difference?.state === 'words'
      ? [`Разница с ВОР не показана: ${lowerFirst(difference.reason)}`]
      : []),
  ];
  if (facts.length === 0 && items.length === 0 && !canLink) return null;
  return (
    <tr className="border-t border-border bg-surface-muted/50 max-md:block md:table-row">
      <td colSpan={colSpan} className="max-md:block max-md:px-[var(--s-4)]">
        <div className="flex flex-col gap-[var(--s-3)] py-[var(--s-4)] text-sm text-muted [overflow-wrap:anywhere] md:pl-[var(--s-7)]">
          {facts.map((fact) => (
            <p key={fact} className="m-0">
              {fact}
            </p>
          ))}
          {items.map((item) => (
            <p key={item.item.id} className="m-0">
              ВОР: <span className="text-text">{vorItemTitle(item.item)}</span>
              {item.customer_quantity !== null &&
                `, ${quantityText(item.customer_quantity, null)} ${item.item.unit ?? ''}`.trimEnd()}
              {item.group_keys.length > 1 && `, общая для ${item.group_keys.length} конструкций`}
              {row.vor?.state !== 'single' && `. Quantor − ВОР по позиции: ${positionText(item)}`}
            </p>
          ))}
          {canLink && (
            <span>
              <Button compact onClick={() => onLink({ groupKey: row.key, title: row.title })}>
                {items.length > 0 ? 'Изменить связь с ВОР' : 'Связать с ВОР'}
              </Button>
            </span>
          )}
        </div>
      </td>
    </tr>
  );
};
