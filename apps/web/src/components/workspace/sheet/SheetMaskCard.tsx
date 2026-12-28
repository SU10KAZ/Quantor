'use client';

import type { CadMonolithMaskElementRead } from '@quantor/api-client';
import type { FC } from 'react';

import { labelForClass } from '@/components/workspace/cad/CadMonolithSheetSpec';
import type { IWorkspaceCadMonolith } from '@/components/workspace/cad/types';
import { maskElementBrief } from '@/lib/cad/sheet-brief-mask';

import { captionNote } from './sheet-brief-model';
import { SheetSelectionCard } from './SheetSelectionCard';

interface ISheetMaskCardProps {
  readonly monolith: IWorkspaceCadMonolith;
  readonly element: CadMonolithMaskElementRead;
  readonly placement: 'float' | 'below3d' | 'sheet';
  readonly caption: string | null;
  readonly onRemark: (() => void) | null;
  readonly onFix: (() => void) | null;
  readonly onClosed: () => void;
}

/** Выбранный контур листа КР. Esc снимает его сам блок контуров (`useMaskPick`). */
export const SheetMaskCard: FC<ISheetMaskCardProps> = ({
  monolith,
  element,
  placement,
  caption,
  onRemark,
  onFix,
  onClosed,
}) => {
  const brief = maskElementBrief(element, labelForClass(element.element_class), monolith.sheet);
  const note = brief.total === null ? null : captionNote(caption);
  return (
    <SheetSelectionCard
      brief={brief}
      placement={placement}
      notes={note === null ? [] : [note]}
      onClose={(byKeyboard) => {
        monolith.onFocusMask?.('');
        if (byKeyboard) onClosed();
      }}
      onFix={onFix}
      remark={onRemark && { onClick: onRemark, blocked: null }}
    />
  );
};
