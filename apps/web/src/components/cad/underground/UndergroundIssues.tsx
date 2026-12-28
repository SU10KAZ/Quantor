'use client';

import { useState, type FC } from 'react';

import type { Part, Warning } from './types';
import { isBlocking, warningHint, warningText } from './underground-codes';

const SHOWN = 5;

interface IIssueProps {
  readonly warning: Warning;
  readonly parts: readonly Part[];
  readonly onOpen: (part: Part) => void;
}

const Issue: FC<IIssueProps> = ({ warning, parts, onOpen }) => {
  const [all, setAll] = useState(false);
  const found = parts.filter((part) => warning.part_ids?.includes(part.id));
  const hint = warningHint(warning);
  const shown = all ? found : found.slice(0, SHOWN);
  return (
    <li className="flex min-w-0 flex-col text-xs">
      <span>{warningText(warning)}</span>
      {hint !== undefined && <span className="text-muted">{hint}</span>}
      {found.length > 0 && (
        <span className="flex min-w-0 flex-wrap items-center gap-x-[var(--s-4)]">
          {shown.map((part) => (
            <button
              key={part.id}
              type="button"
              onClick={() => onOpen(part)}
              className="min-h-[28px] text-left text-accent [overflow-wrap:anywhere] underline-offset-4 hover:underline max-md:min-h-[44px]"
            >
              {part.name}
            </button>
          ))}
          {shown.length < found.length && (
            <button
              type="button"
              onClick={() => setAll(true)}
              className="min-h-[28px] text-muted underline-offset-4 hover:underline max-md:min-h-[44px]"
            >
              ещё {found.length - shown.length}
            </button>
          )}
        </span>
      )}
    </li>
  );
};

interface IIssuesProps {
  readonly warnings: readonly Warning[];
  readonly parts: readonly Part[];
  readonly onOpen: (part: Part) => void;
}

/** Что мешает полноте итога и что стоит проверить. Имена участков ведут к ним. */
export const UndergroundIssues: FC<IIssuesProps> = ({ warnings, parts, onOpen }) => {
  const groups = [
    { title: 'Что мешает полноте', items: warnings.filter(isBlocking) },
    { title: 'Проверьте', items: warnings.filter((warning) => !isBlocking(warning)) },
  ].filter((group) => group.items.length > 0);
  return groups.map(({ title, items }) => (
    <section
      key={title}
      aria-label={title}
      className="flex min-w-0 flex-col gap-[var(--s-2)] border-t border-border px-[var(--s-5)] py-[var(--s-4)] md:px-[var(--s-6)]"
    >
      <h3 className="text-sm font-semibold">{title}</h3>
      <ul className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0">
        {items.map((warning, index) => (
          <Issue key={`${warning.code}-${index}`} warning={warning} parts={parts} onOpen={onOpen} />
        ))}
      </ul>
    </section>
  ));
};
