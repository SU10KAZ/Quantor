'use client';

import { useState, type FC } from 'react';

import { Chevron } from './Chevron';
import { ROW_BUTTON } from './cells';

interface ILinesProps {
  readonly title: string;
  readonly lines: readonly string[];
}

/** Свёрнутый перечень: не вошедшие листы, предупреждения. Пустой не показывается. */
export const Lines: FC<ILinesProps> = ({ title, lines }) => {
  const [open, setOpen] = useState(false);
  if (lines.length === 0) return null;
  return (
    <div className="text-sm">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className={`${ROW_BUTTON} text-muted hover:text-text`}
      >
        <Chevron open={open} />
        {title}: {lines.length}
      </button>
      {open && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-2)] pt-0 pb-[var(--s-4)] pl-[var(--s-7)] text-muted [overflow-wrap:anywhere]">
          {lines.map((line, at) => (
            <li key={at}>{line}</li>
          ))}
        </ul>
      )}
    </div>
  );
};
