import type { FC } from 'react';

import type { SectionId } from '@/lib/documentSections';

/** Листы с контурами конструкций бывают в этих разделах; у остальных пометки нет. */
const MARKS: Partial<Readonly<Record<SectionId, string>>> = { ar: 'АР', kr: 'КР' };

/** Нейтральная пометка раздела у листа: «АР» или «КР»; скринридер читает «Раздел КР». */
export const SectionMark: FC<{ readonly section: SectionId | null }> = ({ section }) => {
  const mark = section === null ? undefined : MARKS[section];
  if (mark === undefined) return null;
  return (
    <span className="relative inline-flex flex-none items-center rounded-[var(--radius-xs)] border border-border-strong px-[var(--s-2)] text-micro leading-normal font-medium whitespace-nowrap text-muted">
      <span className="sr-only">{`Раздел ${mark}`}</span>
      <span aria-hidden="true">{mark}</span>
    </span>
  );
};
