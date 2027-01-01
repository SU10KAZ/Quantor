import type { ReactNode } from 'react';

export interface IFacadeOption<T extends string> {
  readonly value: T;
  readonly label: string;
}

/** Варианты выбора из словаря подписей, в его порядке. */
export const labelOptions = <T extends string>(
  labels: Readonly<Record<T, string>>,
): readonly IFacadeOption<T>[] =>
  (Object.entries(labels) as [T, string][]).map(([value, label]) => ({ value, label }));

interface IFacadeSelectProps<T extends string> {
  readonly label: string;
  readonly value: T;
  readonly options: readonly IFacadeOption<T>[];
  readonly onChange: (value: T) => void;
}

/** Подписанный список вкладки «Фасады»: на телефоне 44 px и кегль 16 px. */
export const FacadeSelect = <T extends string>({
  label,
  value,
  options,
  onChange,
}: IFacadeSelectProps<T>): ReactNode => (
  <label className="flex min-w-0 flex-col gap-[var(--s-1)] text-xs text-muted">
    {label}
    <select
      value={value}
      onChange={(event) => {
        const next = options.find((option) => option.value === event.target.value);
        if (next !== undefined) onChange(next.value);
      }}
      className="h-[var(--h-ctl)] w-full min-w-0 rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-4)] text-base text-text max-md:h-[44px] md:text-sm"
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  </label>
);
