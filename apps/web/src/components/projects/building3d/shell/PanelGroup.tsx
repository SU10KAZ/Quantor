import type { FC, ReactNode } from 'react';

interface IPanelGroupProps {
  readonly title: string;
  readonly children: ReactNode;
}

/** Группа внутри плавающей панели «Здания». */
export const PanelGroup: FC<IPanelGroupProps> = ({ title, children }) => (
  <section aria-label={title} className="px-[var(--s-5)] py-[var(--s-4)]">
    <h3 className="pb-[var(--s-1)] text-xs font-medium text-muted">{title}</h3>
    {children}
  </section>
);
