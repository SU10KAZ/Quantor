'use client';

import type { FC, MouseEvent, ReactNode } from 'react';

import { Button, cx } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import {
  CadConvertConfirm,
  type ICadConvertConfirmProps,
} from '@/components/workspace/cad/CadConvertConfirm';

import { IconCheck } from './icons';
import type { ISheetAction, SheetActionKind } from './sheet-action';

export interface ISheetNext {
  /** Куда ведёт переход: «лист 7»; непроверенных больше нет - так и сказано. */
  readonly hint: string;
  readonly onClick: () => void;
}

export interface ISheetDecisionProps {
  /** Главная кнопка; `null` - сейчас от человека ничего не нужно. */
  readonly action: ISheetAction | null;
  /** «Что случилось» второй кнопкой: лист с ошибкой можно принять или он уже принят. */
  readonly problem?: ISheetAction | null;
  /** Вопрос перед повторным расчётом листа. */
  readonly confirm?: ICadConvertConfirmProps | null;
  /** Подсказка главной кнопки: куда приведёт приёмка. */
  readonly hint?: string | null;
  /** Запрос отправлен. */
  readonly pending: boolean;
  /** Данные листа ещё грузятся: решать рано. */
  readonly waiting?: boolean;
  readonly onAction: (kind: SheetActionKind, button: HTMLElement) => void;
  /** «Вернуть на проверку» у принятого листа. */
  readonly revoke?: ReactNode;
  /** «Следующий лист»: лист принят или его можно пропустить. */
  readonly next: ISheetNext | null;
  /** Телефон: кнопка во всю ширину. */
  readonly wide?: boolean;
}

/** Второй щелчок двойного нажатия пришёлся бы уже на следующий лист, которого человек не видел. */
const single =
  (action: (event: MouseEvent<HTMLButtonElement>) => void) =>
  (event: MouseEvent<HTMLButtonElement>): void => {
    if (event.detail <= 1) action(event);
  };

/** Решение по листу: одна главная кнопка или тихие действия у принятого. */
export const SheetDecision: FC<ISheetDecisionProps> = ({
  action,
  problem = null,
  confirm = null,
  hint = null,
  pending,
  waiting = false,
  onAction,
  revoke = null,
  next,
  wide = false,
}) => {
  if (action === null && problem === null && revoke === null && next === null) return null;
  // Три подписи на 360 px в ряд не встают: ширина - по подписи, лишняя кнопка - на вторую строку.
  const wrap = wide && problem !== null;
  const size = wrap ? 'h-12' : wide ? 'h-12 min-w-0 flex-1' : 'max-lg:h-[44px]';
  return (
    <div
      tabIndex={-1}
      role="group"
      aria-label="Решение по листу"
      className={cx(
        'flex min-w-0 items-center gap-[var(--s-4)] outline-none',
        wide && !wrap && '[&>*]:flex-1 [&_button]:w-full',
        wrap && 'flex-wrap [&>*]:flex-auto [&>div_button]:w-full',
      )}
    >
      {revoke}
      {next && (
        <Button
          className={size}
          disabled={pending}
          title={next.hint}
          onClick={single(next.onClick)}
        >
          Следующий лист
          <IconChevronRight aria-hidden="true" width={16} height={16} />
        </Button>
      )}
      {problem && (
        <Button
          className={size}
          onClick={single((event) => onAction(problem.kind, event.currentTarget))}
        >
          {problem.label}
        </Button>
      )}
      {action && (
        <Button
          variant="primary"
          loading={pending}
          disabled={action.blocked !== null || waiting}
          title={action.blocked ?? hint ?? undefined}
          icon={action.kind === 'accept' || action.kind === 'check' ? <IconCheck /> : undefined}
          className={size}
          onClick={single((event) => {
            // Кнопка на время запроса недоступна и теряет фокус: он остаётся на блоке решения.
            if (action.kind === 'accept')
              event.currentTarget.closest<HTMLElement>('[role="group"]')?.focus();
            onAction(action.kind, event.currentTarget);
          })}
        >
          {action.label}
        </Button>
      )}
      {confirm && <CadConvertConfirm {...confirm} />}
    </div>
  );
};
