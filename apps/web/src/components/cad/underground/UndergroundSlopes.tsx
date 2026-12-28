'use client';

import type { FC } from 'react';

import { WetField, WetSelect } from '@/components/cad/wet/WetFields';
import { Button } from '@/components/ui';

import { MAX_ROWS, nextSlope, type ISlopeDraft, type PartProblems } from './underground-draft';
import { NumberCell, RemoveRow } from './UndergroundFields';

const SHAPES = [
  { value: 'rect', label: 'Приямок или утолщение' },
  { value: 'strip', label: 'Скос вдоль линии' },
] as const;

const SIDES = [
  { value: 'wide', label: 'По широкой стороне' },
  { value: 'narrow', label: 'По узкой стороне' },
] as const;

interface ISlopesProps {
  readonly rows: readonly ISlopeDraft[];
  readonly problems: PartProblems;
  readonly disabled: boolean;
  readonly onChange: (rows: readonly ISlopeDraft[]) => void;
}

/** Типоразмеры скосов: размеры берут со схемы плиты, прибавку к площади считает сервер. */
export const UndergroundSlopes: FC<ISlopesProps> = ({ rows, problems, disabled, onChange }) => {
  const patch = (key: number, change: Partial<ISlopeDraft>) =>
    onChange(rows.map((row) => (row.key === key ? { ...row, ...change } : row)));
  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
      {rows.map((row, index) => {
        const label = `Скос ${index + 1}`;
        const cell = (field: 'length' | 'width' | 'depth' | 'angle' | 'count', title: string) => (
          <NumberCell
            title={title}
            label={`${label}: ${title.toLowerCase()}`}
            value={row[field]}
            problem={problems[`${row.key}.${field}`]}
            disabled={disabled}
            onChange={(value) => patch(row.key, { [field]: value })}
          />
        );
        return (
          <fieldset
            key={row.key}
            className="m-0 flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)]"
          >
            <legend className="visually-hidden">{label}</legend>
            <div className="flex items-end gap-[var(--s-2)]">
              <div className="min-w-0 flex-1">
                <WetSelect
                  title={label}
                  label={`${label}: вид`}
                  value={row.shape}
                  options={SHAPES}
                  disabled={disabled}
                  onChange={(shape) => patch(row.key, { shape: shape === '' ? 'rect' : shape })}
                />
              </div>
              <RemoveRow
                label={`Убрать скос ${index + 1}`}
                disabled={disabled}
                onClick={() => onChange(rows.filter((item) => item.key !== row.key))}
              />
            </div>
            <WetField
              title={`${label}: марка или место`}
              value={row.name}
              disabled={disabled}
              onChange={(name) => patch(row.key, { name })}
            />
            <div className="grid min-w-0 grid-cols-2 gap-[var(--s-2)] sm:grid-cols-3">
              {cell('length', 'Длина, мм')}
              {row.shape === 'rect' && cell('width', 'Ширина, мм')}
              {cell('depth', 'Глубина, мм')}
              {cell('angle', 'Угол, °')}
              {cell('count', 'Штук')}
            </div>
            {row.shape === 'rect' && (
              <WetSelect
                title="Как даны размеры"
                label={`${label}: как даны размеры`}
                value={row.sizeAt}
                options={SIDES}
                disabled={disabled}
                onChange={(sizeAt) => patch(row.key, { sizeAt: sizeAt === '' ? 'wide' : sizeAt })}
              />
            )}
          </fieldset>
        );
      })}
      <p className="text-micro text-muted">
        Угол — к горизонтали: 90° у отвесной грани. Глубина — перепад по высоте.
      </p>
      <Button
        compact
        className="self-start"
        disabled={disabled || rows.length >= MAX_ROWS}
        onClick={() => onChange([...rows, nextSlope(rows.at(-1))])}
      >
        Добавить типоразмер
      </Button>
    </div>
  );
};
