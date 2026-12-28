'use client';

import { useEffect, useRef, type FC, type ReactNode } from 'react';

import { Button } from '@/components/ui';

interface IOverviewPanelProps {
  readonly title: string;
  readonly onClose: () => void;
  readonly children: ReactNode;
}

/** Обработка поверх дома: страница справа остаётся рабочей, поэтому окно не модальное. */
export const OverviewPanel: FC<IOverviewPanelProps> = ({ title, onClose, children }) => {
  const panel = useRef<HTMLElement>(null);

  useEffect(() => {
    const before = document.activeElement;
    panel.current?.focus({ preventScroll: true });
    return () => {
      // Фокус возвращается к строке, с которой панель открыли, если человек не ушёл дальше сам.
      if (before instanceof HTMLElement && document.activeElement === document.body) before.focus();
    };
  }, []);

  return (
    <section
      ref={panel}
      aria-label={title}
      tabIndex={-1}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && !event.defaultPrevented) onClose();
      }}
      className="absolute inset-0 z-10 flex flex-col bg-bg outline-none"
    >
      <header className="flex flex-none items-center justify-between gap-[var(--s-4)] px-[var(--s-6)] pt-[var(--s-5)] pb-[var(--s-4)]">
        <h2 className="m-0 text-lg font-semibold">{title}</h2>
        <Button onClick={onClose}>Закрыть</Button>
      </header>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain px-[var(--s-6)] pb-[var(--s-6)]">
        {children}
      </div>
    </section>
  );
};
