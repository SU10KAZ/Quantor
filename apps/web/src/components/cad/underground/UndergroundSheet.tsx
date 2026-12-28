'use client';

import type { FC } from 'react';

import { WetSelect } from '@/components/cad/wet/WetFields';
import { useSheets } from '@/lib/queries';

import type { SheetRef } from './types';
import { pageName, useSheetDocuments, useSheetName } from './useSheetNames';

interface ISheetProps {
  readonly projectId: string;
  readonly sheet: SheetRef;
}

export const SheetNameText: FC<ISheetProps> = ({ projectId, sheet }) => (
  <>{useSheetName(projectId, sheet)?.full}</>
);

/** Масштаб задаёт человек в рабочей области; вкладка новая - набранное здесь не пропадёт. */
export const ScaleLink: FC<ISheetProps> = ({ projectId, sheet }) => {
  const name = useSheetName(projectId, sheet);
  if (name === null) return null;
  return (
    <a
      href={name.workspaceHref}
      target="_blank"
      rel="noreferrer"
      aria-label={`Задать масштаб: ${name.full}`}
      title="Откроется лист: кнопка «Масштаб» внизу"
      className="inline-flex min-h-[44px] items-center text-xs text-accent underline-offset-4 hover:underline md:min-h-[28px]"
    >
      Задать масштаб
    </a>
  );
};

interface IPickerProps {
  readonly projectId: string;
  readonly sheet: SheetRef | null;
  readonly disabled: boolean;
  readonly onChange: (sheet: SheetRef) => void;
}

/** Выбор листа: документ и страница. */
export const SheetPicker: FC<IPickerProps> = ({ projectId, sheet, disabled, onChange }) => {
  const documents = useSheetDocuments(projectId);
  const current = useSheetName(projectId, sheet);
  const pages = useSheets(sheet?.revision_id ?? null).data?.items ?? [];
  const known = documents.some((item) => item.revisionId === sheet?.revision_id);
  const options = documents.map((item) => ({ value: item.revisionId, label: item.name }));
  // Участок мог быть обведён на прежней ревизии: она остаётся в списке, пока открыта.
  if (sheet !== null && !known) {
    options.push({
      value: sheet.revision_id,
      label: current?.document ? `${current.document} (прежняя версия)` : 'Документ',
    });
  }
  return (
    <div className="grid min-w-0 flex-1 grid-cols-1 gap-[var(--s-2)] sm:grid-cols-2">
      <WetSelect
        title="Документ"
        value={sheet?.revision_id ?? ''}
        placeholder={sheet === null ? 'Выберите документ' : undefined}
        options={options}
        disabled={disabled}
        onChange={(revision) => {
          if (revision !== '') onChange({ revision_id: revision, page_index: 0 });
        }}
      />
      <WetSelect
        title="Лист"
        value={sheet === null ? '' : String(sheet.page_index)}
        placeholder={sheet === null ? 'Сначала документ' : undefined}
        options={pages.map((page) => ({ value: String(page.page_index), label: pageName(page) }))}
        disabled={disabled || sheet === null}
        onChange={(page) => {
          if (sheet !== null && page !== '') onChange({ ...sheet, page_index: Number(page) });
        }}
      />
    </div>
  );
};
