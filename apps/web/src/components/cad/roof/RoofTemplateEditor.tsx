'use client';

import { useState, type FC } from 'react';

import type { CadRoofTemplateRead } from '@quantor/api-client';

import { Button, cx } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { useCadDraft } from '@/components/workspace/cad/cad-drafts';
import { cadErrorText } from '@/lib/cad/errors';
import {
  ROOF_MAX_LAYERS,
  ROOF_TEXT_MAX,
  draftFromRoofTemplate,
  emptyRoofDraft,
  emptyRoofLayer,
  isExtraSlopeLayer,
  isRoofDraftValid,
  roofLayerProblems,
  roofNameProblem,
  toRoofBody,
  type IRoofDraft,
  type IRoofLayerDraft,
} from '@/lib/cad/roof';
import { useCreateCadRoofTemplate, useUpdateCadRoofTemplate } from '@/lib/cad/roof-queries';
import { extractCode } from '@/lib/errors';

interface IRoofTemplateEditorProps {
  projectId: string;
  /** Редактируемый состав; `null` - новый. */
  template: CadRoofTemplateRead | null;
  onClose: () => void;
}

const LABEL = 'flex min-w-0 flex-col gap-[var(--s-1)] text-micro text-muted';
const ERROR = 'text-micro text-danger';
const ACTION = 'min-w-[44px] max-md:h-[44px]';
const NAME_TAKEN = 'CAD_ROOF_TEMPLATE_NAME_TAKEN';

interface IFieldProps {
  label: string;
  title: string;
  value: string;
  onChange: (value: string) => void;
  problem?: string;
  numeric?: boolean;
  disabled: boolean;
}

const Field: FC<IFieldProps> = ({
  label,
  title,
  value,
  onChange,
  problem,
  numeric = false,
  disabled,
}) => (
  <label className={LABEL}>
    {title}
    <ClearableInput
      label={label}
      value={value}
      maxLength={numeric ? 8 : ROOF_TEXT_MAX}
      inputMode={numeric ? 'decimal' : undefined}
      disabled={disabled}
      aria-invalid={problem !== undefined}
      wrapperClassName="w-full"
      onChange={(event) => onChange(event.target.value)}
      onClear={() => onChange('')}
    />
    {problem !== undefined && <span className={ERROR}>{problem}</span>}
  </label>
);

/**
 * Форма состава кровли: название и слои по порядку. Числа вводит человек - заготовок нет.
 * Занятое название (409) - текстом у поля названия, остальные отказы - у кнопок.
 */
export const RoofTemplateEditor: FC<IRoofTemplateEditorProps> = ({
  projectId,
  template,
  onClose,
}) => {
  const create = useCreateCadRoofTemplate(projectId);
  const update = useUpdateCadRoofTemplate(projectId);
  const [initial] = useState<IRoofDraft>(() =>
    template === null ? emptyRoofDraft() : draftFromRoofTemplate(template),
  );
  const [draft, setDraft] = useState(initial);
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<{ code: string; text: string } | null>(null);
  const pending = create.isPending || update.isPending;
  useCadDraft('состав кровли', JSON.stringify(draft) !== JSON.stringify(initial));

  const setLayers = (layers: readonly IRoofLayerDraft[]) => {
    setDraft({ ...draft, layers });
    setFailure(null);
  };
  const patch = (key: string, change: Partial<IRoofLayerDraft>) =>
    setLayers(draft.layers.map((layer) => (layer.key === key ? { ...layer, ...change } : layer)));
  const move = (index: number, step: -1 | 1) => {
    const next = [...draft.layers];
    const [layer] = next.splice(index, 1);
    if (layer) next.splice(index + step, 0, layer);
    setLayers(next);
  };

  const submit = () => {
    setTouched(true);
    if (!isRoofDraftValid(draft) || pending) return;
    setFailure(null);
    const handlers = {
      onSuccess: onClose,
      onError: (error: unknown) =>
        setFailure({ code: extractCode(error), text: cadErrorText(error) }),
    };
    if (template === null) create.mutate(toRoofBody(draft), handlers);
    else update.mutate({ id: template.id, body: toRoofBody(draft) }, handlers);
  };

  const nameProblem = touched ? roofNameProblem(draft) : undefined;
  const taken = failure?.code === NAME_TAKEN;

  return (
    <form
      aria-label={template === null ? 'Новый состав кровли' : `Состав кровли: ${template.name}`}
      noValidate
      className="flex min-w-0 flex-col gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-border-strong p-[var(--s-4)]"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <label className={LABEL}>
        Название состава
        <ClearableInput
          label="Название состава"
          value={draft.name}
          maxLength={ROOF_TEXT_MAX}
          disabled={pending}
          aria-invalid={nameProblem !== undefined || taken}
          wrapperClassName="w-full"
          onChange={(event) => {
            setDraft({ ...draft, name: event.target.value });
            setFailure(null);
          }}
          onClear={() => {
            setDraft({ ...draft, name: '' });
            setFailure(null);
          }}
        />
        {nameProblem !== undefined && <span className={ERROR}>{nameProblem}</span>}
        {taken && (
          <span role="alert" className={ERROR}>
            {failure.text}
          </span>
        )}
      </label>

      {draft.layers.map((layer, index) => {
        const number = index + 1;
        const problems = touched ? roofLayerProblems(layer) : {};
        return (
          <fieldset
            key={layer.key}
            className="m-0 flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)]"
          >
            <legend className="px-[var(--s-2)] text-xs font-semibold">Слой {number}</legend>
            <Field
              label={`Работа: слой ${number}`}
              title="Работа"
              value={layer.work}
              problem={problems.work}
              disabled={pending}
              onChange={(work) => patch(layer.key, { work })}
            />
            <Field
              label={`Материал: слой ${number}`}
              title="Материал"
              value={layer.material}
              disabled={pending}
              onChange={(material) => patch(layer.key, { material })}
            />
            {/* Длинные подписи слоя по уклону в две колонки на 360 px не помещаются. */}
            <div className={cx('grid gap-[var(--s-2)]', !layer.bySlope && 'grid-cols-2')}>
              <Field
                label={`${layer.bySlope ? 'Наименьшая толщина' : 'Толщина'}, мм: слой ${number}`}
                title={layer.bySlope ? 'Наименьшая толщина, мм' : 'Толщина, мм'}
                value={layer.thickness}
                problem={problems.thickness}
                numeric
                disabled={pending}
                onChange={(thickness) => patch(layer.key, { thickness })}
              />
              {layer.bySlope ? (
                <Field
                  label={`Предел толщины, мм: слой ${number}`}
                  title="Предел толщины, мм"
                  value={layer.thicknessMax}
                  problem={problems.thicknessMax}
                  numeric
                  disabled={pending}
                  onChange={(thicknessMax) => patch(layer.key, { thicknessMax })}
                />
              ) : (
                <Field
                  label={`Число слоёв: слой ${number}`}
                  title="Число слоёв"
                  value={layer.coats}
                  problem={problems.coats}
                  numeric
                  disabled={pending}
                  onChange={(coats) => patch(layer.key, { coats })}
                />
              )}
            </div>
            {layer.bySlope ? (
              <p className="text-micro text-muted">
                Наименьшая толщина — в самом низком месте участка, подъём добавится по чертежу.
                Предел — из проекта, можно не заполнять.
              </p>
            ) : (
              <>
                <Field
                  label={`Завод на стены и парапет, мм: слой ${number}`}
                  title="Завод на стены и парапет, мм"
                  value={layer.upstand}
                  problem={problems.upstand}
                  numeric
                  disabled={pending}
                  onChange={(upstand) => patch(layer.key, { upstand })}
                />
                <p className="text-micro text-muted">
                  Можно не заполнять. Считается по всей границе участка, даже где стены нет; если
                  высоты в проекте нет — это ваше допущение.
                </p>
              </>
            )}
            <label className="flex min-h-[44px] cursor-pointer items-center gap-[var(--s-3)] text-xs">
              <input
                type="checkbox"
                aria-label={`По уклону: слой ${number}`}
                checked={layer.bySlope}
                disabled={pending}
                onChange={(event) => patch(layer.key, { bySlope: event.target.checked })}
                className="h-[18px] w-[18px] shrink-0 accent-[var(--accent)]"
              />
              По уклону
            </label>
            {isExtraSlopeLayer(draft, layer.key) && (
              <span role="alert" className={ERROR}>
                Слой по уклону в составе может быть только один
              </span>
            )}
            <div className="flex flex-wrap gap-[var(--s-2)]">
              <Button
                compact
                variant="ghost"
                className={ACTION}
                aria-label={`Выше: слой ${number}`}
                disabled={pending || index === 0}
                onClick={() => move(index, -1)}
              >
                ↑
              </Button>
              <Button
                compact
                variant="ghost"
                className={ACTION}
                aria-label={`Ниже: слой ${number}`}
                disabled={pending || index === draft.layers.length - 1}
                onClick={() => move(index, 1)}
              >
                ↓
              </Button>
              <Button
                compact
                variant="ghost"
                className={ACTION}
                aria-label={`Удалить слой ${number}`}
                disabled={pending || draft.layers.length === 1}
                onClick={() => setLayers(draft.layers.filter((item) => item.key !== layer.key))}
              >
                Удалить слой
              </Button>
            </div>
          </fieldset>
        );
      })}

      <Button
        compact
        className="self-start max-md:h-[44px]"
        disabled={pending || draft.layers.length >= ROOF_MAX_LAYERS}
        onClick={() => setLayers([...draft.layers, emptyRoofLayer()])}
      >
        Добавить слой
      </Button>

      {touched && !isRoofDraftValid(draft) && (
        <p role="alert" className={ERROR}>
          Исправьте отмеченные поля.
        </p>
      )}
      {failure !== null && !taken && (
        <p role="alert" className={ERROR}>
          {failure.text}
        </p>
      )}

      <div className="flex flex-wrap gap-[var(--s-2)]">
        <Button type="submit" variant="primary" disabled={pending} className="max-md:h-[44px]">
          {template === null ? 'Создать состав' : 'Сохранить'}
        </Button>
        <Button disabled={pending} className="max-md:h-[44px]" onClick={onClose}>
          Отмена
        </Button>
      </div>
    </form>
  );
};
