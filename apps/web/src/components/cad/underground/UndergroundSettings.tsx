'use client';

import { useState, type FC } from 'react';

import type { CadUndergroundSettings } from '@quantor/api-client';

import { Button } from '@/components/ui';
import { useCadDraft } from '@/components/workspace/cad/cad-drafts';

import type { Ledger } from './types';
import {
  RAISE_MAX_MM,
  elevationField,
  elevationProblem,
  metresToMm,
  numberField,
  parseNumber,
  sizeProblem,
} from './underground-numbers';
import {
  NOT_DEFINED,
  formatAbsolute,
  formatElevation,
  undergroundErrorText,
} from './underground-texts';
import { NumberCell } from './UndergroundFields';

/** Настройки целиком: сервер заменяет их все сразу, вместе со стыками. */
export type SaveSettings = (
  settings: CadUndergroundSettings,
  handlers: { readonly onSuccess?: () => void; readonly onError: (error: unknown) => void },
) => void;

interface ISettingsProps {
  readonly settings: Ledger['settings'];
  readonly canWrite: boolean;
  readonly pending: boolean;
  readonly onSave: SaveSettings;
}

interface INumbers {
  readonly zero: string;
  readonly raise: string;
  readonly top: string;
}

const numbersOf = (settings: Ledger['settings']): INumbers => ({
  zero: elevationField(settings.zero_abs_mm, true),
  raise: numberField(settings.raise_mm),
  top: elevationField(settings.slab_top_mm, false),
});

const problemsOf = (draft: INumbers): Partial<Record<keyof INumbers, string>> => ({
  zero: elevationProblem(draft.zero, true, false),
  raise: sizeProblem(draft.raise, RAISE_MAX_MM, false, true),
  top: elevationProblem(draft.top, false, false),
});

const shown = <T,>(value: T | null | undefined, format: (value: T) => string): string =>
  value === null || value === undefined ? NOT_DEFINED : format(value);

/** Отметки объекта: от них считаются высоты всех стен. */
export const UndergroundSettings: FC<ISettingsProps> = ({
  settings,
  canWrite,
  pending,
  onSave,
}) => {
  /** Набранное; `null` - поля показывают сохранённое. */
  const [draft, setDraft] = useState<INumbers | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  useCadDraft('настройки объекта', draft !== null);

  const saved = numbersOf(settings);
  const texts: INumbers = {
    zero: shown(settings.zero_abs_mm, (mm) => `${formatAbsolute(mm)} м`),
    raise: shown(settings.raise_mm, (mm) => `${numberField(mm)} мм`),
    top: shown(settings.slab_top_mm, (mm) => `${formatElevation(mm)} м`),
  };
  const titles: Readonly<Record<keyof INumbers, string>> = {
    zero: 'Отметка нуля здания, м',
    raise: 'Заведение на стены выше земли, мм',
    top: 'Верх плиты, м',
  };
  const hints: Readonly<Record<keyof INumbers, string>> = {
    zero: 'Абсолютная, например 158,400.',
    raise: '0 — выше земли не заводится.',
    top: 'От нуля, например −7,200.',
  };
  const fields = ['zero', 'raise', 'top'] as const;

  if (!canWrite) {
    return (
      <dl className="m-0 flex flex-col gap-[var(--s-2)] text-xs">
        {fields.map((field) => (
          <div key={field} className="flex justify-between gap-[var(--s-3)]">
            <dt>{titles[field].replace(/, м{1,2}$/, '')}</dt>
            <dd className="m-0 shrink-0 font-medium">{texts[field]}</dd>
          </div>
        ))}
      </dl>
    );
  }

  const values = draft ?? saved;
  const problems = problemsOf(values);
  const wrong = fields.some((field) => problems[field] !== undefined);
  const save = () => {
    if (draft === null || wrong || pending) return;
    setFailure(null);
    onSave(
      {
        zero_abs_mm: metresToMm(draft.zero),
        raise_mm: parseNumber(draft.raise),
        slab_top_mm: metresToMm(draft.top),
        joints: settings.joints ?? [],
      },
      {
        onSuccess: () => setDraft(null),
        onError: (error) => setFailure(undergroundErrorText(error)),
      },
    );
  };
  return (
    <form
      aria-label="Отметки объекта"
      noValidate
      className="flex min-w-0 flex-col gap-[var(--s-3)]"
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      {fields.map((field) => (
        <NumberCell
          key={field}
          title={titles[field]}
          label={titles[field]}
          value={values[field]}
          problem={problems[field]}
          // Сохранённое видно рядом с набранным: его могли изменить, пока поле открыто.
          hint={values[field] === saved[field] ? hints[field] : `Сохранено: ${texts[field]}`}
          disabled={pending}
          signed={field !== 'raise'}
          onChange={(value) => {
            setFailure(null);
            setDraft({ ...values, [field]: value });
          }}
        />
      ))}
      {failure !== null && (
        <p role="alert" className="text-xs text-danger">
          {failure}
        </p>
      )}
      {draft !== null && (
        <div className="flex flex-wrap gap-[var(--s-2)]">
          <Button
            type="submit"
            variant="primary"
            disabled={pending || wrong}
            className="max-md:h-[44px]"
          >
            Сохранить
          </Button>
          <Button
            disabled={pending}
            className="max-md:h-[44px]"
            onClick={() => {
              setFailure(null);
              setDraft(null);
            }}
          >
            Отмена
          </Button>
        </div>
      )}
    </form>
  );
};
