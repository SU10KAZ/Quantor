'use client';

import { useState, type FC } from 'react';

import { Button } from '@/components/ui';

interface IWetConfirmProps {
  /** Надпись на кнопке. */
  action: string;
  /** Доступное имя, когда таких кнопок на экране несколько. */
  label?: string;
  question: string;
  disabled: boolean;
  onConfirm: () => void;
}

/** Кнопка с вопросом на месте: удалённое не вернуть. */
export const WetConfirm: FC<IWetConfirmProps> = ({
  action,
  label = action,
  question,
  disabled,
  onConfirm,
}) => {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <Button
        compact
        variant="ghost"
        aria-label={label}
        disabled={disabled}
        className="max-md:h-[44px]"
        onClick={() => setAsking(true)}
      >
        {action}
      </Button>
    );
  }
  return (
    <div role="alert" className="flex min-w-0 flex-wrap items-center gap-[var(--s-2)]">
      <span className="text-xs">{question}</span>
      <Button
        compact
        variant="danger"
        disabled={disabled}
        className="max-md:h-[44px]"
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        {action}
      </Button>
      <Button compact className="max-md:h-[44px]" onClick={() => setAsking(false)}>
        Отмена
      </Button>
    </div>
  );
};
