'use client';

import { useEffect, useRef, useState, type FC } from 'react';

import type { CadWaterproofingTemplateRead } from '@quantor/api-client';

import { Button } from '@/components/ui';
import { useCadDraft } from '@/components/workspace/cad/cad-drafts';
import { wetErrorText } from '@/lib/cad/errors';
import {
  useCreateWaterproofingTemplate,
  useUpdateWaterproofingTemplate,
} from '@/lib/cad/wet-queries';
import { extractCode } from '@/lib/errors';

import { WetField, WetSelect } from './WetFields';
import {
  TEXT_MAX,
  draftFromTemplate,
  emptyTemplateDraft,
  templateBody,
  templateProblems,
  type IWetTemplateDraft,
} from './wet-template';
import {
  BASES,
  BASIS_LABELS,
  CLASS_LABELS,
  OWNERS,
  OWNER_LABELS,
  WET_CLASSES,
  type RoomOwner,
  type WetRoomClass,
} from './wet-texts';

interface IWetTemplateEditorProps {
  projectId: string;
  /** Редактируемый состав; `null` - новый. */
  template: CadWaterproofingTemplateRead | null;
  /** Для кого создают новый состав: пара из группы, где состава не нашлось. */
  preset?: { readonly roomClass: WetRoomClass; readonly owner: RoomOwner } | null;
  onClose: () => void;
}

const NAME_TAKEN = 'CAD_WATERPROOFING_TEMPLATE_NAME_TAKEN';

interface IChecksProps<T extends string> {
  title: string;
  options: readonly T[];
  labels: Readonly<Record<T, string>>;
  value: readonly T[];
  problem?: string;
  disabled: boolean;
  onChange: (value: readonly T[]) => void;
}

const Checks = <T extends string>({
  title,
  options,
  labels,
  value,
  problem,
  disabled,
  onChange,
}: IChecksProps<T>) => (
  <fieldset className="m-0 flex min-w-0 flex-col border-0 p-0">
    <legend className="p-0 text-micro text-muted">{title}</legend>
    {options.map((option) => (
      <label
        key={option}
        className="flex min-h-[28px] cursor-pointer items-center gap-[var(--s-3)] text-xs max-md:min-h-[44px]"
      >
        <input
          type="checkbox"
          checked={value.includes(option)}
          disabled={disabled}
          onChange={(event) =>
            onChange(
              // Порядок списка, а не щелчков: так состав читается одинаково.
              options.filter((item) =>
                item === option ? event.target.checked : value.includes(item),
              ),
            )
          }
          className="h-[18px] w-[18px] shrink-0 accent-[var(--accent)]"
        />
        {labels[option]}
      </label>
    ))}
    {problem !== undefined && <span className="text-micro text-danger">{problem}</span>}
  </fieldset>
);

/** Форма состава. Все числа вводит человек по проекту: заготовок нет. */
export const WetTemplateEditor: FC<IWetTemplateEditorProps> = ({
  projectId,
  template,
  preset = null,
  onClose,
}) => {
  const create = useCreateWaterproofingTemplate(projectId);
  const update = useUpdateWaterproofingTemplate(projectId);
  const [initial] = useState<IWetTemplateDraft>(() =>
    template === null
      ? emptyTemplateDraft(preset ? [preset.roomClass] : [], preset ? [preset.owner] : [])
      : draftFromTemplate(template),
  );
  const [draft, setDraft] = useState(initial);
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<{ code: string; text: string } | null>(null);
  const pending = create.isPending || update.isPending;
  useCadDraft('состав гидроизоляции', JSON.stringify(draft) !== JSON.stringify(initial));

  // Форму открывают и из группы помещений, а стоит она внизу раздела.
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    // Без фигурных скобок эффект вернул бы Promise: новый Chromium отдаёт его из scrollIntoView.
    void form.current?.scrollIntoView?.({ block: 'nearest' });
  }, []);

  const patch = (change: Partial<IWetTemplateDraft>) => {
    setDraft({ ...draft, ...change });
    setFailure(null);
  };
  const problems = touched ? templateProblems(draft) : {};
  const taken = failure?.code === NAME_TAKEN;

  const submit = () => {
    setTouched(true);
    const body = templateBody(draft);
    if (body === null || pending) return;
    setFailure(null);
    const handlers = {
      onSuccess: onClose,
      onError: (error: unknown) =>
        setFailure({ code: extractCode(error), text: wetErrorText(error) }),
    };
    if (template === null) create.mutate({ ...body, scope: 'rooms' }, handlers);
    else update.mutate({ id: template.id, body }, handlers);
  };

  return (
    <form
      ref={form}
      aria-label={template === null ? 'Новый состав' : `Состав: ${template.name}`}
      noValidate
      className="flex min-w-0 flex-col gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-border-strong p-[var(--s-4)]"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <WetField
        title="Название состава"
        value={draft.name}
        maxLength={TEXT_MAX}
        problem={taken ? failure.text : problems.name}
        disabled={pending}
        onChange={(name) => patch({ name })}
      />
      <WetField
        title="Работа"
        value={draft.work}
        maxLength={TEXT_MAX}
        problem={problems.work}
        disabled={pending}
        onChange={(work) => patch({ work })}
      />
      <WetField
        title="Материал"
        value={draft.material}
        maxLength={TEXT_MAX}
        problem={problems.material}
        disabled={pending}
        onChange={(material) => patch({ material })}
      />
      <WetField
        title="Число слоёв"
        value={draft.coats}
        numeric
        hint="На площадь не умножается."
        problem={problems.coats}
        disabled={pending}
        onChange={(coats) => patch({ coats })}
      />
      <WetField
        title="Толщина, мм"
        value={draft.thickness}
        numeric
        hint="Можно не заполнять."
        problem={problems.thickness}
        disabled={pending}
        onChange={(thickness) => patch({ thickness })}
      />
      <WetField
        title="Завод на стены, мм"
        value={draft.upstand}
        numeric
        hint="0 — на стены не заводится."
        problem={problems.upstand}
        disabled={pending}
        onChange={(upstand) => patch({ upstand })}
      />
      <WetSelect
        title="Основание"
        value={draft.basis ?? ''}
        placeholder={draft.basis === null ? 'Выберите' : undefined}
        options={BASES.map((value) => ({ value, label: BASIS_LABELS[value] }))}
        problem={problems.basis}
        disabled={pending}
        onChange={(basis) => patch({ basis: basis === '' ? null : basis })}
      />
      <Checks
        title="Для каких помещений"
        options={WET_CLASSES}
        labels={CLASS_LABELS}
        value={draft.classes}
        problem={problems.classes}
        disabled={pending}
        onChange={(classes) => patch({ classes })}
      />
      <Checks
        title="Чьи помещения"
        options={OWNERS}
        labels={OWNER_LABELS}
        value={draft.owners}
        problem={problems.owners}
        disabled={pending}
        onChange={(owners) => patch({ owners })}
      />

      {Object.keys(problems).length > 0 && (
        <p role="alert" className="text-micro text-danger">
          Исправьте отмеченные поля.
        </p>
      )}
      {failure !== null && !taken && (
        <p role="alert" className="text-micro text-danger">
          {failure.text}
        </p>
      )}

      <div className="flex flex-wrap gap-[var(--s-2)]">
        <Button
          compact
          type="submit"
          variant="primary"
          disabled={pending}
          className="max-md:h-[44px]"
        >
          {template === null ? 'Создать состав' : 'Сохранить'}
        </Button>
        <Button compact disabled={pending} className="max-md:h-[44px]" onClick={onClose}>
          Отмена
        </Button>
      </div>
    </form>
  );
};
