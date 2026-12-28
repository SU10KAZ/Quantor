import { StatusBadge, type BadgeTone } from '@quantor/ui';
import type { ReactNode } from 'react';

/**
 * Плитка состояния.
 *
 * Правило одно и оно важнее вида: неизвестное показывается неизвестным. Ни ноль, ни
 * «в порядке» вместо «не знаю» — по этой панели принимают решения, и правдоподобная
 * цифра хуже прочерка.
 */
export const Tile = ({
  label,
  value,
  tone,
  badge,
  hint,
}: {
  label: string;
  value: ReactNode;
  tone?: BadgeTone;
  badge?: string;
  hint?: ReactNode;
}) => (
  <div className="flex flex-col gap-[var(--s-3)] rounded-[var(--radius-lg)] border border-border bg-surface p-[var(--s-6)]">
    <span className="text-sm text-muted">{label}</span>
    <span
      className={`text-xl font-semibold tabular wrap-anywhere ${tone === 'danger' ? 'text-danger' : ''}`}
    >
      {value}
    </span>
    {badge && <StatusBadge tone={tone ?? 'neutral'}>{badge}</StatusBadge>}
    {hint && <span className="text-xs text-muted">{hint}</span>}
  </div>
);
