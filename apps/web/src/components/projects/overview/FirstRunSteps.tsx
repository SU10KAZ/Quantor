import type { FC } from 'react';

import { cx } from '@/components/ui';
import type { IFirstRunStep, StepStatus } from '@/lib/overview/first-run';

const CIRCLES: Readonly<Record<StepStatus, string>> = {
  done: 'bg-accent text-accent-contrast',
  current: 'border-2 border-accent bg-surface text-accent',
  next: 'border border-border-strong bg-surface-sunken text-muted',
};
const SPOKEN: Readonly<Record<StepStatus, string>> = {
  done: 'пройден',
  current: 'сейчас',
  next: 'впереди',
};

/** Путь от файлов до проверки: на телефоне - столбиком, шире - строкой. */
export const FirstRunSteps: FC<{ readonly steps: readonly IFirstRunStep[] }> = ({ steps }) => (
  <ol
    aria-label="Ход расчёта"
    className="m-0 flex list-none flex-col gap-[var(--s-5)] p-0 md:flex-row md:gap-0"
  >
    {steps.map((step, index) => {
      const last = index === steps.length - 1;
      return (
        <li
          key={step.key}
          aria-current={step.status === 'current' ? 'step' : undefined}
          className={cx(
            'flex min-w-0 gap-[var(--s-5)] md:flex-col md:gap-[var(--s-4)]',
            last ? 'md:flex-none' : 'md:flex-1',
          )}
        >
          <div className="flex flex-none items-center gap-[var(--s-4)] md:pr-[var(--s-4)]">
            <span
              aria-hidden
              className={cx(
                'flex size-[32px] flex-none items-center justify-center rounded-full text-md font-semibold',
                CIRCLES[step.status],
              )}
            >
              {step.status === 'done' ? (
                <svg
                  viewBox="0 0 24 24"
                  width={18}
                  height={18}
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={2}
                >
                  <path d="M5 12l5 5L20 7" />
                </svg>
              ) : (
                index + 1
              )}
            </span>
            {!last && (
              <span
                aria-hidden
                className={cx(
                  'hidden h-[2px] flex-1 rounded-full md:block',
                  step.status === 'done' ? 'bg-accent' : 'bg-border-strong',
                )}
              />
            )}
          </div>
          <div className="min-w-0">
            <p className="m-0 text-md font-semibold">
              {step.title}
              <span className="sr-only">, {SPOKEN[step.status]}</span>
            </p>
            <p className="m-0 text-md text-muted">{step.note}</p>
          </div>
        </li>
      );
    })}
  </ol>
);
