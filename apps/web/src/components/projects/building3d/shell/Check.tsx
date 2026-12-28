import type { FC, ReactNode } from 'react';

interface ICheckProps {
  readonly checked: boolean;
  readonly disabled?: boolean;
  readonly onChange: (checked: boolean) => void;
  readonly children: ReactNode;
}

/** Галочка панели «Конструкции» с удобной для касания строкой. */
export const Check: FC<ICheckProps> = ({ checked, disabled, onChange, children }) => (
  <label className="flex min-h-[44px] cursor-pointer items-center gap-[var(--s-3)] has-disabled:cursor-default has-disabled:opacity-45 lg:min-h-[34px]">
    <input
      type="checkbox"
      className="size-5 flex-none accent-accent"
      checked={checked}
      disabled={disabled}
      onChange={(event) => onChange(event.target.checked)}
    />
    <span className="min-w-0 [overflow-wrap:anywhere]">{children}</span>
  </label>
);
