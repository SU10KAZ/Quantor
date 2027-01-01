'use client';

import { useId, useMemo, useRef, useState, type FC, type FormEvent, type ReactNode } from 'react';

import { Button } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { ClearableTextarea } from '@/components/ui/ClearableTextarea';

import { modelSelect } from './model-select';

export const LAYERS = [
  { id: 'x_top', label: 'Верх X' },
  { id: 'y_top', label: 'Верх Y' },
  { id: 'x_bot', label: 'Низ X' },
  { id: 'y_bot', label: 'Низ Y' },
] as const;
export type RebarLayer = (typeof LAYERS)[number]['id'];

type LayerValues = Readonly<Record<RebarLayer, string>>;

export interface ModeBFormState {
  readonly file: File | null;
  readonly text: string;
  readonly file_format: 'csv' | 'json';
  readonly masks_job_id: string;
  readonly slab_global_id: string;
  readonly software: string;
  readonly software_version: string;
  readonly moment_unit: string;
  readonly coord_unit: string;
  readonly sign_convention: string;
  readonly local_axes: string;
  readonly load_combination: string;
  readonly includes_gamma_f: boolean;
  readonly apply_gamma_f: string;
  readonly background: LayerValues;
  readonly additional: LayerValues;
  readonly h_mm: string;
  readonly a_mm: string;
  readonly concrete_grade: string;
  readonly steel_grade: string;
}

const NO_REBAR: LayerValues = { x_top: '', y_top: '', x_bot: '', y_bot: '' };
// Единицы, знаки и классы называет человек.
const EMPTY_FORM: ModeBFormState = {
  file: null,
  text: '',
  file_format: 'csv',
  masks_job_id: '',
  slab_global_id: '',
  software: '',
  software_version: '',
  moment_unit: '',
  coord_unit: '',
  sign_convention: '',
  local_axes: '',
  load_combination: '',
  includes_gamma_f: false,
  apply_gamma_f: '',
  background: NO_REBAR,
  additional: NO_REBAR,
  h_mm: '',
  a_mm: '',
  concrete_grade: '',
  steel_grade: '',
};

/** Поля формы, которые хранят одну строку и имеют свою подпись. */
type TextKey = Exclude<
  keyof ModeBFormState,
  'file' | 'text' | 'file_format' | 'includes_gamma_f' | 'background' | 'additional'
>;

interface ISelectField {
  readonly key: TextKey;
  readonly label: string;
  readonly options: readonly string[];
}

const SELECTS: readonly ISelectField[] = [
  { key: 'software', label: 'Программа', options: ['LIRA-SAPR', 'SCAD++'] },
  { key: 'moment_unit', label: 'Единица моментов', options: ['kNm/m', 'tm/m', 'Nm/m'] },
  { key: 'coord_unit', label: 'Единица координат', options: ['m', 'mm'] },
  { key: 'concrete_grade', label: 'Класс бетона', options: ['B20', 'B25', 'B30', 'B35', 'B40'] },
  { key: 'steel_grade', label: 'Класс стали', options: ['A400', 'A500', 'A500C'] },
];
const TEXTS = [
  { key: 'masks_job_id', label: 'Задание масок (masks_job_id)' },
  { key: 'slab_global_id', label: 'GlobalId плиты (slab_global_id)' },
  { key: 'software_version', label: 'Версия программы' },
  { key: 'sign_convention', label: 'Правило знаков' },
  { key: 'local_axes', label: 'Местные оси' },
  { key: 'load_combination', label: 'Сочетание нагрузок' },
] as const;
const SIZES = [
  { key: 'h_mm', label: 'Толщина плиты, мм' },
  { key: 'a_mm', label: 'Расстояние до центра тяжести арматуры a, мм (не защитный слой!)' },
] as const;
const REBARS = [
  { key: 'background', label: 'Фоновое армирование, см²/м', short: 'Фоновое' },
  { key: 'additional', label: 'Дополнительное армирование, см²/м', short: 'Дополнительное' },
] as const;

export const MAX_REQUEST_BYTES = 4 * 1024 * 1024;
const HINTS: Readonly<Record<string, string>> = {
  a_mm: 'в запас берите внутренний ряд: a = c + d₁ + d₂/2 (не защитный слой c)',
  apply_gamma_f: 'В усилиях не учтён γf. Обязательно укажите коэффициент от 1 до 2.',
};
const REQUIRED = 'Заполните поле';

/** Число с запятой или точкой; всё прочее — NaN. */
const toNumber = (value: string): number => {
  const text = value.trim().replace(',', '.');
  const number = Number(text);
  return /^\d+(\.\d+)?$/.test(text) && Number.isFinite(number) ? number : Number.NaN;
};

const sourceError = (file: File | null, text: string): string | null => {
  if (file === null) {
    if (!text.trim()) return 'Выберите файл или вставьте текст';
    return new Blob([text]).size > MAX_REQUEST_BYTES ? 'Таблица больше 4 МБ' : null;
  }
  if (!/\.(csv|json)$/i.test(file.name)) return 'Нужен файл CSV или JSON';
  if (file.size === 0) return 'Файл пуст';
  return file.size > MAX_REQUEST_BYTES ? 'Файл больше 4 МБ' : null;
};

const provided = (form: ModeBFormState, id: RebarLayer): number =>
  (toNumber(form.background[id]) + toNumber(form.additional[id])) * 100;

/** Ошибки по ключу поля; пустой набор — форму можно отправлять. */
const validate = (form: ModeBFormState, source: string | null): ReadonlyMap<string, string> => {
  const errors = new Map<string, string>();
  if (source !== null) errors.set('source', source);
  for (const { key, options } of SELECTS) {
    if (!options.includes(form[key])) errors.set(key, REQUIRED);
  }
  for (const { key } of TEXTS) {
    if (!form[key].trim()) errors.set(key, REQUIRED);
    else if (form[key].trim().length > 256) errors.set(key, 'Не более 256 символов');
  }
  const gamma = toNumber(form.apply_gamma_f);
  if (!form.includes_gamma_f && !(gamma >= 1 && gamma <= 2)) {
    errors.set('apply_gamma_f', form.apply_gamma_f.trim() ? 'Нужно число от 1 до 2' : REQUIRED);
  }
  for (const { key } of SIZES) {
    if (!form[key].trim()) errors.set(key, REQUIRED);
    else if (!(toNumber(form[key]) > 0)) errors.set(key, 'Нужно число больше нуля');
  }
  if (toNumber(form.a_mm) >= toNumber(form.h_mm)) {
    errors.set('a_mm', 'Расстояние должно быть меньше толщины плиты');
  }
  for (const { id } of LAYERS) {
    for (const { key } of REBARS) {
      const value = form[key][id];
      if (!value.trim()) errors.set(`${key}_${id}`, REQUIRED);
      else if (Number.isNaN(toNumber(value))) errors.set(`${key}_${id}`, 'Нужно число от нуля');
    }
    if (provided(form, id) === Infinity) errors.set(`additional_${id}`, 'Слишком большое значение');
  }
  return errors;
};

const readTable = async (file: File): Promise<string> => {
  try {
    // Сохраняем BOM и переносы строк для SHA-256 исходной таблицы.
    const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
    return decoder.decode(await file.arrayBuffer());
  } catch {
    throw new Error('Не удалось прочитать таблицу. Проверьте файл и кодировку UTF-8.');
  }
};

export const modeBRequest = async (revisionId: string, form: ModeBFormState) => {
  if (!revisionId.trim() || revisionId.length > 256) {
    throw new Error('Не удалось определить ревизию. Выберите том заново.');
  }
  const { file } = form;
  const table = file ? await readTable(file) : form.text;
  if (table.length > 3_500_000) throw new Error('В таблице больше 3 500 000 символов');
  return {
    mode: 'mode_b_import',
    provenance: {
      revision_id: revisionId,
      masks_job_id: form.masks_job_id.trim(),
      slab_global_id: form.slab_global_id.trim(),
    },
    slab: {
      h_mm: toNumber(form.h_mm),
      a_mm: toNumber(form.a_mm),
      concrete_grade: form.concrete_grade,
      steel_grade: form.steel_grade,
      gamma_b: 0.9,
    },
    provided_rebar: {
      x_top: provided(form, 'x_top'),
      y_top: provided(form, 'y_top'),
      x_bot: provided(form, 'x_bot'),
      y_bot: provided(form, 'y_bot'),
    },
    metadata: {
      software: form.software,
      software_version: form.software_version.trim(),
      moment_unit: form.moment_unit,
      coord_unit: form.coord_unit,
      sign_convention: form.sign_convention.trim(),
      local_axes: form.local_axes.trim(),
      load_combination: form.load_combination.trim(),
      includes_gamma_f: form.includes_gamma_f,
    },
    file_format: file ? (/\.json$/i.test(file.name) ? 'json' : 'csv') : form.file_format,
    table_text: table,
    ...(form.includes_gamma_f ? {} : { apply_gamma_f: toNumber(form.apply_gamma_f) }),
  } as const;
};

interface IFieldProps {
  readonly id: string;
  readonly label: string;
  readonly error: string | undefined;
  readonly children: ReactNode;
}

const Field: FC<IFieldProps> = ({ id, label, error, children }) => (
  <div className="grid min-w-0 content-start gap-[var(--s-2)]">
    <label htmlFor={id} className="text-text">
      {label}
    </label>
    {children}
    {error !== undefined && (
      <p id={`${id}-error`} className="text-danger">
        {error}
      </p>
    )}
  </div>
);

interface IRebarAuditFormProps {
  readonly masksJobId?: string;
  readonly pending: boolean;
  readonly submitted?: ModeBFormState;
  readonly onSubmit: (form: ModeBFormState) => void;
}

export const RebarAuditForm: FC<IRebarAuditFormProps> = ({
  masksJobId = '',
  pending,
  submitted,
  onSubmit,
}) => {
  const uid = useId();
  const picker = useRef<HTMLInputElement>(null);
  const [form, setForm] = useState<ModeBFormState>({ ...EMPTY_FORM, masks_job_id: masksJobId });
  const [attempted, setAttempted] = useState(false);
  const source = useMemo(() => sourceError(form.file, form.text), [form.file, form.text]);
  const errors = validate(form, source);
  const errorOf = (key: string): string | undefined => (attempted ? errors.get(key) : undefined);
  const patch = (change: Partial<ModeBFormState>) => setForm((prev) => ({ ...prev, ...change }));
  const setText = (key: TextKey, value: string) => setForm((prev) => ({ ...prev, [key]: value }));
  const setRebar = (key: 'background' | 'additional', id: RebarLayer, value: string) =>
    setForm((prev) => ({ ...prev, [key]: { ...prev[key], [id]: value } }));
  const control = (key: string) => ({
    id: `${uid}-${key}`,
    'aria-required': true,
    'aria-invalid': errorOf(key) !== undefined,
    'aria-describedby':
      [HINTS[key] && `${uid}-${key}-hint`, errorOf(key) && `${uid}-${key}-error`]
        .filter(Boolean)
        .join(' ') || undefined,
  });
  const input = (
    key: string,
    label: string,
    value: string,
    onValue: (value: string) => void,
    options: { readonly decimal?: boolean; readonly name?: string } = {},
  ) => (
    <Field key={key} id={`${uid}-${key}`} label={label} error={errorOf(key)}>
      <ClearableInput
        {...control(key)}
        required
        label={options.name ?? label}
        readOnly={key === 'masks_job_id' && !!masksJobId}
        inputMode={options.decimal ? 'decimal' : undefined}
        value={value}
        onChange={(event) => onValue(event.target.value)}
        onClear={() => onValue('')}
      />
      {HINTS[key] && (
        <p id={`${uid}-${key}-hint`} className={key === 'a_mm' ? 'text-muted' : 'text-warning'}>
          {HINTS[key]}
        </p>
      )}
    </Field>
  );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setAttempted(true);
    if (errors.size === 0 && !pending) onSubmit(form);
  };

  return (
    <>
      <form
        noValidate
        aria-label="Импорт усилий"
        onSubmit={submit}
        className="grid gap-[var(--s-5)]"
      >
        <p>
          Выберите файл усилий из ЛИРА-САПР или SCAD++ либо вставьте таблицу в UTF-8. До 50 000
          строк и 3 500 000 символов, весь запрос до 4 МБ.
        </p>
        <Field id={`${uid}-source`} label="Файл усилий, CSV или JSON" error={errorOf('source')}>
          <input
            {...control('source')}
            aria-required={form.text.length === 0}
            ref={picker}
            type="file"
            accept=".csv,.json"
            className="min-h-[44px] w-full min-w-0 text-sm text-text"
            onChange={(event) => patch({ file: event.target.files?.[0] ?? null, text: '' })}
          />
          {form.file === null ? (
            <>
              <label className="grid gap-[var(--s-2)] text-text">
                Формат вставленной таблицы
                <select
                  className={modelSelect}
                  value={form.file_format}
                  onChange={(event) =>
                    patch({ file_format: event.target.value === 'json' ? 'json' : 'csv' })
                  }
                >
                  <option value="csv">CSV</option>
                  <option value="json">JSON</option>
                </select>
              </label>
              <ClearableTextarea
                label="Или вставьте текст таблицы"
                placeholder="Или вставьте текст таблицы"
                aria-describedby={errorOf('source') ? `${uid}-source-error` : undefined}
                aria-invalid={errorOf('source') !== undefined}
                value={form.text}
                onChange={(event) => patch({ text: event.target.value })}
                onClear={() => patch({ text: '' })}
              />
            </>
          ) : (
            <Button
              className="min-h-[44px] justify-self-start"
              onClick={() => {
                if (picker.current) picker.current.value = '';
                patch({ file: null });
                picker.current?.focus();
              }}
            >
              Убрать файл
            </Button>
          )}
        </Field>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,180px),1fr))] gap-[var(--s-4)]">
          {SELECTS.map(({ key, label, options }) => (
            <Field key={key} id={`${uid}-${key}`} label={label} error={errorOf(key)}>
              <select
                {...control(key)}
                className={`${modelSelect} w-full`}
                value={form[key]}
                onChange={(event) => setText(key, event.target.value)}
              >
                <option value="">Выберите</option>
                {options.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            </Field>
          ))}
          {TEXTS.map(({ key, label }) =>
            input(key, label, form[key], (value) => setText(key, value)),
          )}
          {SIZES.map(({ key, label }) =>
            input(key, label, form[key], (value) => setText(key, value), { decimal: true }),
          )}
        </div>
        <label className="flex min-h-[44px] items-center gap-[var(--s-4)] text-text">
          <input
            type="checkbox"
            checked={form.includes_gamma_f}
            onChange={(event) =>
              patch({ includes_gamma_f: event.target.checked, apply_gamma_f: '' })
            }
          />
          Усилия уже расчётные (γf учтён)
        </label>
        {!form.includes_gamma_f &&
          input(
            'apply_gamma_f',
            'Коэффициент γf',
            form.apply_gamma_f,
            (value) => setText('apply_gamma_f', value),
            { decimal: true },
          )}
        {REBARS.map(({ key, label, short }) => (
          <fieldset key={key} className="m-0 min-w-0 border-0 p-0">
            <legend className="mb-[var(--s-3)] font-medium text-text">{label}</legend>
            <div className="grid grid-cols-2 gap-[var(--s-4)]">
              {LAYERS.map((item) =>
                input(
                  `${key}_${item.id}`,
                  item.label,
                  form[key][item.id],
                  (value) => setRebar(key, item.id, value),
                  { decimal: true, name: `${short}: ${item.label}` },
                ),
              )}
            </div>
          </fieldset>
        ))}
        {attempted && errors.size > 0 && (
          <p role="alert" className="text-danger">
            Данные не отправлены. Проверьте поля: {errors.size}
          </p>
        )}
        <Button
          type="submit"
          variant="primary"
          className="min-h-[44px] justify-self-start"
          loading={pending}
          loadingLabel="Проверяем…"
        >
          Проверить армирование
        </Button>
      </form>

      {submitted && submitted !== form && (
        <p role="status" className="font-medium text-warning">
          Форма изменена. Результат ниже относится к прежним данным.
        </p>
      )}
    </>
  );
};
