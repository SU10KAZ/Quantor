'use client';

import { useState, type FC } from 'react';

import { IconWarning } from '@/components/ui/icons';
import type { IMepInfo, IMepInfoRow, IMepInfoSection } from '@/lib/cad/floor3d-mep-info';

/** Сколько позиций списка видно до «ещё N». */
export const VISIBLE_ITEMS = 12;

const Rows: FC<{ rows: readonly IMepInfoRow[] }> = ({ rows }) =>
  rows.map((row, index) => (
    <p key={`${index}:${row.label}`} className="m-0 text-xs [overflow-wrap:anywhere]">
      <span className="text-muted">{row.label}: </span>
      {row.value}
    </p>
  ));

const Items: FC<{ items: readonly string[] }> = ({ items }) => {
  const [all, setAll] = useState(false);
  const shown = all ? items : items.slice(0, VISIBLE_ITEMS);
  const rest = items.length - VISIBLE_ITEMS;
  return (
    <>
      <ul className="m-0 flex list-none flex-col gap-[var(--s-1)] p-0 text-xs">
        {shown.map((item, index) => (
          <li key={`${index}:${item}`} className="[overflow-wrap:anywhere]">
            {item}
          </li>
        ))}
      </ul>
      {rest > 0 && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll((value) => !value)}
          className="press min-h-[44px] self-start text-xs text-accent md:min-h-[28px]"
        >
          {all ? 'свернуть' : `ещё ${rest}`}
        </button>
      )}
    </>
  );
};

const Section: FC<{ section: IMepInfoSection }> = ({ section }) => (
  <section aria-label={section.title} className="flex flex-col gap-[var(--s-1)]">
    <p className="m-0 text-xs font-semibold">{section.title}</p>
    <Rows rows={section.rows} />
    {section.warning && (
      <p className="m-0 flex items-center gap-[var(--s-2)] text-xs font-semibold text-warning">
        <IconWarning aria-hidden="true" />
        {section.warning}
      </p>
    )}
    {section.items && <Items items={section.items} />}
  </section>
);

/** Тело карточки объекта: разделами, а без них - общим списком строк. */
export const MepInfoBody: FC<{ info: IMepInfo }> = ({ info }) =>
  info.sections ? (
    info.sections.map((section) => <Section key={section.title} section={section} />)
  ) : (
    <Rows rows={info.rows} />
  );
