'use client';

import type { CadFloorSheetRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { Button, Dialog, DialogActions } from '@/components/ui';
import { SHEETS_FORMS, countOf } from '@/lib/format';

import { SheetsList } from './SheetsList';

interface ISheetsDialogProps {
  readonly projectId: string;
  readonly title: string;
  /** `null` - окно закрыто. */
  readonly sheets: readonly CadFloorSheetRead[] | null;
  readonly onClose: () => void;
}

interface IShown {
  readonly title: string;
  readonly sheets: readonly CadFloorSheetRead[];
}

/** Листы группы этажей или листы с ошибкой. */
export const SheetsDialog: FC<ISheetsDialogProps> = ({ projectId, title, sheets, onClose }) => {
  // Окно закрывается с анимацией: содержимое держим до её конца, иначе список исчез бы раньше окна.
  const [shown, setShown] = useState<IShown | null>(null);
  if (sheets !== null && (shown?.sheets !== sheets || shown.title !== title)) {
    setShown({ title, sheets });
  }
  return (
    <Dialog
      open={sheets !== null}
      onClose={onClose}
      onExited={() => setShown(null)}
      title={shown?.title ?? title}
      description={shown ? countOf(shown.sheets.length, SHEETS_FORMS) : undefined}
      footer={
        <DialogActions>
          <Button onClick={onClose}>Закрыть</Button>
        </DialogActions>
      }
    >
      {shown && <SheetsList projectId={projectId} sheets={shown.sheets} />}
    </Dialog>
  );
};
