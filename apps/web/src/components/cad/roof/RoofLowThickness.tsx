'use client';

import { useState, type FC } from 'react';

import { Button } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { parseDecimal } from '@/lib/cad/finish-template';
import { ROOF_THICKNESS_PROBLEM, draftNumber, isRoofThickness } from '@/lib/cad/roof';

interface IRoofLowThicknessProps {
  /** Номер участка по порядку ведомости. */
  number: number;
  /** Сохранённая толщина; `null` - действует толщина состава. */
  value: number | null;
  /** Число слоёв по уклону в составе: толщина применяется, когда он один. */
  slopeLayers: number;
  pending: boolean;
  onSave: (value: number | null) => void;
}

/** Наименьшая толщина слоя по уклону на одном участке: заменяет толщину состава. */
export const RoofLowThickness: FC<IRoofLowThicknessProps> = ({
  number,
  value,
  slopeLayers,
  pending,
  onSave,
}) => {
  const [text, setText] = useState(draftNumber(value));
  const parsed = parseDecimal(text);
  const problem = parsed !== null && !isRoofThickness(parsed);
  const label = `Толщина у воронки на участке ${number}, мм`;

  return (
    <form
      aria-label={`Толщина участка ${number}`}
      noValidate
      className="flex min-w-0 flex-col gap-[var(--s-1)] text-micro text-muted"
      onSubmit={(event) => {
        event.preventDefault();
        if (!problem && !pending && parsed !== value) onSave(parsed);
      }}
    >
      <span>Толщина у воронки на этом участке, мм</span>
      <div className="flex min-w-0 flex-wrap gap-[var(--s-2)]">
        <ClearableInput
          label={label}
          value={text}
          maxLength={8}
          inputMode="decimal"
          disabled={pending}
          aria-invalid={problem}
          wrapperClassName="min-w-[120px] flex-1"
          onChange={(event) => setText(event.target.value)}
          onClear={() => setText('')}
        />
        <Button
          compact
          type="submit"
          className="max-md:h-[44px]"
          aria-label={`Сохранить толщину участка ${number}`}
          disabled={pending || problem || parsed === value}
        >
          Сохранить
        </Button>
      </div>
      {problem && <span className="text-danger">{ROOF_THICKNESS_PROBLEM}</span>}
      <span>
        {slopeLayers === 1
          ? 'Заменяет наименьшую толщину слоя по уклону. Пусто — как в составе.'
          : slopeLayers === 0
            ? 'В составе нет слоя по уклону: эта толщина не применяется.'
            : 'В составе больше одного слоя по уклону: эта толщина не применяется.'}
      </span>
    </form>
  );
};
