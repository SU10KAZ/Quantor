import type { FC, ReactNode } from 'react';

/** Строка свойства замечания: название слева, значение справа; внутри `<dl>`. */
export const RemarkProperty: FC<{ name: string; children: ReactNode }> = ({ name, children }) => (
  <div className="flex justify-between gap-[var(--s-5)] border-t border-border py-[var(--s-3)]">
    <dt className="text-muted">{name}</dt>
    <dd className="m-0 min-w-0 text-right [overflow-wrap:anywhere]">{children}</dd>
  </div>
);
