'use client';

import { useId, type FC } from 'react';

import { Button, Dialog, DialogActions } from '@/components/ui';

export interface IEditModeToggleProps {
  readonly editing: boolean;
  /** Почему переключить сейчас нельзя; `null` - можно. */
  readonly block: string | null;
  /** Действие («Готово», смена выбора или листа) ждёт решения по несохранённому. */
  readonly asking: boolean;
  /** Формы с несохранённым; остаются и после ответа, пока окно закрывается. */
  readonly unsaved: readonly string[];
  readonly onToggle: () => void;
  readonly onStay: () => void;
  readonly onDiscard: () => void;
}

/**
 * Переключатель «Правка» / «Готово» над чертежом. Кнопка одна и та же, поэтому фокус с клавиатуры
 * остаётся на ней. Пока на листе что-то чертят, она закрыта, а причина - строкой под рядом: она
 * ложится поверх верхнего края чертежа, поэтому ни кнопка, ни лист с места не сдвигаются.
 * Строка `absolute` - место ей даёт `relative` у строки над чертежом.
 */
export const EditModeToggle: FC<IEditModeToggleProps> = ({
  editing,
  block,
  asking,
  unsaved,
  onToggle,
  onStay,
  onDiscard,
}) => {
  const hint = useId();
  return (
    <div className="flex min-w-0 items-center">
      <Button
        variant={editing ? 'primary' : 'default'}
        aria-pressed={editing}
        aria-describedby={block !== null ? hint : undefined}
        disabled={block !== null}
        className="max-md:h-[44px]"
        onClick={onToggle}
      >
        {editing ? 'Готово' : 'Правка'}
      </Button>
      {block !== null && (
        <span
          id={hint}
          role="note"
          className="pointer-events-none absolute inset-x-0 top-full z-20 border-b border-border bg-surface px-[var(--s-5)] py-[var(--s-2)] text-xs text-muted"
        >
          {block}
        </span>
      )}
      <Dialog
        open={asking}
        onClose={onStay}
        title="Закончить без сохранения?"
        footer={
          <DialogActions>
            <Button onClick={onStay}>Остаться в правке</Button>
            <Button variant="danger" onClick={onDiscard}>
              Не сохранять
            </Button>
          </DialogActions>
        }
      >
        <p className="m-0 text-sm text-muted">
          Несохранённые правки будут потеряны: {unsaved.join(', ')}.
        </p>
      </Dialog>
    </div>
  );
};
