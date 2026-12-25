'use client';

import type { FC } from 'react';

import { Button, Dialog, DialogActions } from '@/components/ui';

interface IDeleteMeasurementDialogProps {
  readonly open: boolean;
  readonly busy: boolean;
  readonly onClose: () => void;
  readonly onConfirm: () => void;
}

/** Подтверждение удаления измерения: вернуть его нельзя, а Delete легко нажать случайно. */
export const DeleteMeasurementDialog: FC<IDeleteMeasurementDialogProps> = ({
  open,
  busy,
  onClose,
  onConfirm,
}) => (
  <Dialog
    open={open}
    onClose={onClose}
    busy={busy}
    title="Удалить измерение?"
    description="Измерение исчезнет с листа и из итогов обмера. Вернуть его нельзя."
    footer={
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Оставить
        </Button>
        <Button variant="danger" onClick={onConfirm} disabled={busy}>
          Удалить
        </Button>
      </DialogActions>
    }
  >
    {null}
  </Dialog>
);
