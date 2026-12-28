'use client';

import type { FC, ReactNode } from 'react';

import { Button } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';

import type { IDoorDraft, IMarkDraft, PartProblems } from './underground-draft';
import { MAX_DOORS, MAX_MARKS, emptyDoor, emptyMark } from './underground-draft';

interface ICellProps {
  /** Полное имя поля для программ чтения: «Земля: отметка 2, м». */
  readonly label: string;
  /** Видимая подпись; нет - подпись стоит в шапке таблицы. */
  readonly title?: string;
  readonly value: string;
  readonly problem?: string;
  readonly hint?: string;
  readonly disabled: boolean;
  /** Отметка со знаком: у цифровой клавиатуры iPhone минуса нет. */
  readonly signed?: boolean;
  readonly onChange: (value: string) => void;
}

/** Числовое поле с крестиком и ошибкой под ним. */
export const NumberCell: FC<ICellProps> = ({
  label,
  title,
  value,
  problem,
  hint,
  disabled,
  signed = false,
  onChange,
}) => (
  <div className="flex min-w-0 flex-col gap-[var(--s-1)] text-micro text-muted">
    {title !== undefined && <span aria-hidden="true">{title}</span>}
    <ClearableInput
      label={label}
      value={value}
      maxLength={14}
      inputMode={signed ? undefined : 'decimal'}
      autoComplete="off"
      disabled={disabled}
      aria-invalid={problem !== undefined}
      wrapperClassName="w-full"
      onChange={(event) => onChange(event.target.value)}
      onClear={() => onChange('')}
    />
    {problem !== undefined && <span className="text-danger">{problem}</span>}
    {hint !== undefined && problem === undefined && <span>{hint}</span>}
  </div>
);

interface IRemoveProps {
  readonly label: string;
  readonly disabled: boolean;
  readonly onClick: () => void;
}

export const RemoveRow: FC<IRemoveProps> = ({ label, disabled, onClick }) => (
  <Button
    iconOnly
    variant="ghost"
    aria-label={label}
    title={label}
    disabled={disabled}
    onClick={onClick}
  >
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      className="h-[16px] w-[16px]"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M4 7h16M9 7V4h6v3M6.5 7l1 13h9l1-13" />
    </svg>
  </Button>
);

const PAIR =
  'grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-start gap-[var(--s-2)]';

interface IPairTableProps {
  readonly title: string;
  readonly hint?: string;
  readonly heads: readonly [string, string];
  readonly add: string;
  readonly full: boolean;
  readonly disabled: boolean;
  readonly empty: boolean;
  readonly onAdd: () => void;
  readonly children: ReactNode;
}

const PairTable: FC<IPairTableProps> = ({
  title,
  hint,
  heads,
  add,
  full,
  disabled,
  empty,
  onAdd,
  children,
}) => (
  <fieldset className="m-0 flex min-w-0 flex-col gap-[var(--s-2)] border-0 p-0">
    <legend className="p-0 text-xs font-medium text-text">{title}</legend>
    {hint !== undefined && <p className="text-micro text-muted">{hint}</p>}
    {!empty && (
      <div aria-hidden="true" className={`${PAIR} text-micro text-muted`}>
        <span>{heads[0]}</span>
        <span>{heads[1]}</span>
        <span className="w-[var(--h-ctl)] max-md:w-[44px]" />
      </div>
    )}
    {children}
    <Button compact className="self-start" disabled={disabled || full} onClick={onAdd}>
      {add}
    </Button>
  </fieldset>
);

interface IMarksProps {
  readonly title: string;
  readonly hint?: string;
  readonly marks: readonly IMarkDraft[];
  readonly problems: PartProblems;
  readonly disabled: boolean;
  readonly onChange: (marks: readonly IMarkDraft[]) => void;
}

/** Таблица «расстояние от начала - отметка». */
export const MarksTable: FC<IMarksProps> = ({
  title,
  hint,
  marks,
  problems,
  disabled,
  onChange,
}) => {
  const patch = (key: number, change: Partial<IMarkDraft>) =>
    onChange(marks.map((mark) => (mark.key === key ? { ...mark, ...change } : mark)));
  return (
    <PairTable
      title={title}
      hint={hint}
      heads={['От начала, м', 'Отметка, м']}
      add="Добавить отметку"
      full={marks.length >= MAX_MARKS}
      disabled={disabled}
      empty={marks.length === 0}
      onAdd={() => onChange([...marks, emptyMark(marks.length === 0)])}
    >
      {marks.map((mark, index) => (
        <div key={mark.key} className={PAIR}>
          <NumberCell
            label={`${title}: от начала ${index + 1}, м`}
            value={mark.at}
            problem={problems[`${mark.key}.at`]}
            disabled={disabled}
            signed
            onChange={(at) => patch(mark.key, { at })}
          />
          <NumberCell
            label={`${title}: отметка ${index + 1}, м`}
            value={mark.elevation}
            problem={problems[`${mark.key}.elevation`]}
            disabled={disabled}
            signed
            onChange={(elevation) => patch(mark.key, { elevation })}
          />
          <RemoveRow
            label={`${title}: убрать строку ${index + 1}`}
            disabled={disabled}
            onClick={() => onChange(marks.filter((item) => item.key !== mark.key))}
          />
        </div>
      ))}
    </PairTable>
  );
};

interface IDoorsProps {
  readonly doors: readonly IDoorDraft[];
  readonly problems: PartProblems;
  readonly disabled: boolean;
  readonly onChange: (doors: readonly IDoorDraft[]) => void;
}

export const DoorsTable: FC<IDoorsProps> = ({ doors, problems, disabled, onChange }) => {
  const patch = (key: number, change: Partial<IDoorDraft>) =>
    onChange(doors.map((door) => (door.key === key ? { ...door, ...change } : door)));
  return (
    <fieldset className="m-0 flex min-w-0 flex-col gap-[var(--s-2)] border-0 p-0">
      <legend className="p-0 text-xs font-medium text-text">Двери</legend>
      <p className="text-micro text-muted">У двери изоляция выше земли не поднимается.</p>
      {doors.map((door, index) => {
        const cell = (field: 'width' | 'count' | 'at', title: string, hint?: string) => (
          <NumberCell
            title={title}
            label={`Дверь ${index + 1}: ${title.toLowerCase()}`}
            value={door[field]}
            problem={problems[`${door.key}.${field}`]}
            hint={hint}
            disabled={disabled}
            onChange={(value) => patch(door.key, { [field]: value })}
          />
        );
        return (
          <div
            key={door.key}
            className="grid min-w-0 grid-cols-2 items-start gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)]"
          >
            {cell('width', 'Ширина, мм')}
            {cell('count', 'Штук')}
            {cell('at', 'От начала, м', 'Нужно, если стену режет стык листов.')}
            <div className="self-start justify-self-end pt-[18px]">
              <RemoveRow
                label={`Убрать дверь ${index + 1}`}
                disabled={disabled}
                onClick={() => onChange(doors.filter((item) => item.key !== door.key))}
              />
            </div>
          </div>
        );
      })}
      <Button
        compact
        className="self-start max-md:h-[44px]"
        disabled={disabled || doors.length >= MAX_DOORS}
        onClick={() => onChange([...doors, emptyDoor()])}
      >
        Добавить дверь
      </Button>
    </fieldset>
  );
};
