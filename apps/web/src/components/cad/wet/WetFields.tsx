'use client';

import type { FC } from 'react';

import type { CadWaterproofingTemplateRead } from '@quantor/api-client';

import { ClearableInput } from '@/components/ui/ClearableInput';

import type { TemplateChoice } from './wet-rooms';
import { OWNERS, OWNER_LABELS, type RoomOwner } from './wet-texts';

const LABEL = 'flex min-w-0 flex-col gap-[var(--s-1)] text-micro text-muted';

interface ISelectProps<T extends string> {
  title: string;
  /** Доступное имя, когда одной подписи мало: таких полей на экране несколько. */
  label?: string;
  value: T | '';
  /** Что показать, пока ничего не выбрано; нет - пустого пункта нет. */
  placeholder?: string;
  options: readonly { readonly value: T; readonly label: string }[];
  problem?: string;
  disabled: boolean;
  onChange: (value: T | '') => void;
}

/** Выпадающий список раздела: на телефоне 44 px и шрифт 16 px, иначе Safari увеличит страницу. */
export const WetSelect = <T extends string>({
  title,
  label = title,
  value,
  placeholder,
  options,
  problem,
  disabled,
  onChange,
}: ISelectProps<T>) => (
  <label className={LABEL}>
    {title}
    <select
      aria-label={label}
      aria-invalid={problem !== undefined}
      value={value}
      disabled={disabled}
      onChange={(event) => {
        const next = options.find((option) => option.value === event.target.value);
        onChange(next?.value ?? '');
      }}
      className="h-[var(--h-ctl)] w-full min-w-0 rounded-[var(--radius-sm)] border border-border-control bg-surface px-[var(--s-3)] text-base text-text max-md:h-[44px] md:text-sm"
    >
      {placeholder !== undefined && <option value="">{placeholder}</option>}
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
    {problem !== undefined && <span className="text-danger">{problem}</span>}
  </label>
);

interface IOwnerSelectProps {
  label: string;
  value: RoomOwner | null;
  disabled: boolean;
  onChange: (owner: RoomOwner) => void;
}

export const OwnerSelect: FC<IOwnerSelectProps> = ({ label, value, disabled, onChange }) => (
  <WetSelect
    title="Чьё помещение"
    label={label}
    value={value ?? ''}
    placeholder={value === null ? 'Выберите' : undefined}
    options={OWNERS.map((owner) => ({ value: owner, label: OWNER_LABELS[owner] }))}
    disabled={disabled}
    onChange={(owner) => {
      if (owner !== '') onChange(owner);
    }}
  />
);

const NO_TEMPLATE = 'none';

interface ITemplateSelectProps {
  label: string;
  /** Только составы, подходящие виду и владельцу. */
  fitting: readonly CadWaterproofingTemplateRead[];
  value: TemplateChoice;
  disabled: boolean;
  onChange: (templateId: string | null) => void;
}

export const TemplateSelect: FC<ITemplateSelectProps> = ({
  label,
  fitting,
  value,
  disabled,
  onChange,
}) => (
  <WetSelect
    title="Состав"
    label={label}
    value={value === null ? NO_TEMPLATE : (value ?? '')}
    placeholder={value === undefined ? 'Выберите состав' : undefined}
    options={[
      ...fitting.map((template) => ({ value: template.id, label: template.name })),
      { value: NO_TEMPLATE, label: 'Без состава' },
    ]}
    disabled={disabled}
    onChange={(next) => {
      if (next !== '') onChange(next === NO_TEMPLATE ? null : next);
    }}
  />
);

interface IFieldProps {
  title: string;
  value: string;
  maxLength?: number;
  hint?: string;
  problem?: string;
  numeric?: boolean;
  disabled: boolean;
  onChange: (value: string) => void;
}

/** Поле с крестиком «Очистить» и текстом ошибки под ним. */
export const WetField: FC<IFieldProps> = ({
  title,
  value,
  maxLength = 200,
  hint,
  problem,
  numeric = false,
  disabled,
  onChange,
}) => (
  <label className={LABEL}>
    {title}
    <ClearableInput
      label={title}
      value={value}
      maxLength={numeric ? 8 : maxLength}
      inputMode={numeric ? 'decimal' : undefined}
      disabled={disabled}
      aria-invalid={problem !== undefined}
      wrapperClassName="w-full"
      onChange={(event) => onChange(event.target.value)}
      onClear={() => onChange('')}
    />
    {problem !== undefined && <span className="text-danger">{problem}</span>}
    {hint !== undefined && problem === undefined && <span>{hint}</span>}
  </label>
);
