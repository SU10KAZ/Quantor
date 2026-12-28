'use client';

import type { FC } from 'react';

import { cx } from '@/components/ui';
import { applyTheme, useTheme, type Theme } from '@/lib/theme';

const THEMES: readonly { readonly id: Theme; readonly label: string }[] = [
  { id: 'light', label: 'Светлая' },
  { id: 'dark', label: 'Тёмная' },
];

/** Тема в меню учётной записи: выбор меню не закрывает, результат виден сразу. */
export const ThemeMenuGroup: FC = () => {
  const theme = useTheme();
  return (
    <div role="group" aria-label="Тема" className="px-[var(--s-4)] pb-[var(--s-3)]">
      <div className="flex rounded-[var(--radius-md)] bg-surface-muted p-[2px]">
        {THEMES.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            role="menuitemradio"
            tabIndex={-1}
            aria-checked={theme === id}
            onClick={() => applyTheme(id)}
            className={cx(
              'press min-h-8 flex-1 touch-manipulation rounded-[var(--radius-sm)] text-sm max-lg:min-h-[44px]',
              theme === id
                ? 'bg-surface-raised font-medium text-text shadow-[var(--shadow-1)]'
                : 'text-muted hover:text-text',
            )}
          >
            {label}
          </button>
        ))}
      </div>
    </div>
  );
};
