'use client';

import { useId, type FC } from 'react';

import { Button, Dialog, DialogActions, cx } from '@/components/ui';

import { IconPencil } from '../sheet-frame/icons';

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

interface IEditModeToggleOwnProps extends IEditModeToggleProps {
  /** Вид кнопки в полосе, где она стоит; нет - обычная кнопка. */
  readonly className?: string;
}

/**
 * Переключатель «Исправить» / «Готово» в полосе под чертежом. Кнопка одна и та же, поэтому фокус с
 * клавиатуры остаётся на ней. Пока на листе что-то чертят, она закрыта, а причина - строкой над
 * полосой: `absolute`, поэтому ни кнопка, ни лист с места не сдвигаются (`relative` - у полосы).
 */
export const EditModeToggle: FC<IEditModeToggleOwnProps> = ({
  editing,
  block,
  asking,
  unsaved,
  onToggle,
  onStay,
  onDiscard,
  className,
}) => {
  const hint = useId();
  return (
    <div className="flex min-w-0 items-center">
      <Button
        variant={editing ? 'primary' : className ? 'ghost' : 'default'}
        aria-pressed={editing}
        aria-describedby={block !== null ? hint : undefined}
        disabled={block !== null}
        icon={editing ? undefined : <IconPencil />}
        className={cx('max-lg:h-[44px]', !editing && className)}
        onClick={onToggle}
      >
        {editing ? 'Готово' : 'Исправить'}
      </Button>
      {block !== null && (
        <span
          id={hint}
          role="note"
          className="pointer-events-none absolute bottom-[calc(100%+var(--s-2))] left-0 z-20 w-max max-w-[min(420px,80vw)] rounded-[var(--radius-sm)] border border-border bg-surface-raised px-[var(--s-4)] py-[var(--s-2)] text-xs text-muted shadow-[var(--shadow-1)]"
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
