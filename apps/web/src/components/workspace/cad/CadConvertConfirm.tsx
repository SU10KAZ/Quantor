'use client';

import type { FC } from 'react';

import { Button, Dialog, DialogActions } from '@/components/ui';

/** Сервер вернул то же задание: параметры и правила прежние, считать заново нечего. */
export const CONVERT_UP_TO_DATE =
  'Лист уже посчитан с этой калибровкой по действующим правилам, заново он не считался. Изменения стен, плиты и зон применяются пересчётом шага «Конструкции» или «Зоны», упавший шаг — кнопкой «Повторить» у шага.';

export interface ICadConvertConfirmProps {
  readonly open: boolean;
  /** Запрос отправлен: окно не закрыть. */
  readonly busy: boolean;
  readonly onClose: () => void;
  readonly onConfirm: () => void;
}

/** Вопрос перед расчётом уже посчитанного листа: приёмка и ручные параметры могут пропасть. */
export const CadConvertConfirm: FC<ICadConvertConfirmProps> = ({
  open,
  busy,
  onClose,
  onConfirm,
}) => (
  <Dialog
    open={open}
    onClose={onClose}
    busy={busy}
    title="Посчитать лист заново?"
    footer={
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Отмена
        </Button>
        <Button variant="primary" loading={busy} onClick={onConfirm}>
          Посчитать заново
        </Button>
      </DialogActions>
    }
  >
    <p className="text-sm">
      Лист будет посчитан по действующим правилам. Конструкции пересчитаются автоматически, зоны
      листа сохранятся. Приёмку вида и трассы нужно будет сделать заново; ручные параметры части
      конструкций могут сброситься.
    </p>
  </Dialog>
);
