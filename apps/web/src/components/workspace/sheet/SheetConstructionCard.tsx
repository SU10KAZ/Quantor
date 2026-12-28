'use client';

import type { CadOpeningRead } from '@quantor/api-client';
import { useMemo, type FC } from 'react';

import type {
  IWorkspaceCadConstructionCard,
  IWorkspaceCadRemarks,
} from '@/components/workspace/cad/types';
import { constructionBrief } from '@/lib/cad/construction-formula';
import { isFloorSlab, isMonolith } from '@/lib/cad/construction-labels';

import { SheetSelectionCard } from './SheetSelectionCard';
import { captionNote } from './sheet-brief-model';
import { useCardEscape } from './useCardEscape';

interface ISheetConstructionCardProps {
  readonly card: IWorkspaceCadConstructionCard;
  readonly openings: readonly CadOpeningRead[];
  readonly placement: 'float' | 'below3d' | 'sheet';
  /** «на проверке»; `null` - лист принят. */
  readonly caption: string | null;
  /** Лист АР: монолит на нём - только для сверки. */
  readonly byKr: boolean;
  /** Замечания вида; `null` - писать здесь нельзя. */
  readonly remarks: Pick<IWorkspaceCadRemarks, 'draft' | 'onDraftStart'> | null;
  readonly onRemark: () => void;
  readonly onFix: (() => void) | null;
  /** Вернуть фокус после закрытия с клавиатуры. */
  readonly onClosed: () => void;
}

export const SheetConstructionCard: FC<ISheetConstructionCardProps> = ({
  card,
  openings,
  placement,
  caption,
  byKr,
  remarks,
  onRemark,
  onFix,
  onClosed,
}) => {
  const { construction, place, onClose } = card;
  const brief = useMemo(() => constructionBrief(construction, openings), [construction, openings]);
  useCardEscape(() => onClose());

  const concrete = isMonolith(construction.kind) || isFloorSlab(construction.kind);
  const notes = [
    byKr && concrete ? 'Для сверки: монолит считаем по КР' : null,
    brief.total !== null ? captionNote(caption) : null,
  ].filter((note) => note !== null);
  return (
    <SheetSelectionCard
      brief={brief}
      placement={placement}
      notes={notes}
      // При несохранённом сначала вопрос: фокус - после самого закрытия.
      onClose={(byKeyboard) => onClose(byKeyboard ? onClosed : undefined)}
      onFix={onFix}
      remark={
        remarks && {
          blocked:
            place === null
              ? 'Место конструкции на листе не определено'
              : remarks.draft !== null
                ? 'Сначала закончите начатое замечание'
                : null,
          onClick: () => {
            if (place === null) return;
            remarks.onDraftStart(place);
            onRemark();
          },
        }
      }
    />
  );
};
