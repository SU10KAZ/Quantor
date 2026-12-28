'use client';

import { useState, type FC } from 'react';

import type { CadWaterproofingTemplateRead } from '@quantor/api-client';

import { WetField, WetSelect } from '@/components/cad/wet/WetFields';
import { TEXT_MAX, draftFromTemplate } from '@/components/cad/wet/wet-template';
import { BASES, BASIS_LABELS } from '@/components/cad/wet/wet-texts';
import { Button } from '@/components/ui';
import { useCadDraft } from '@/components/workspace/cad/cad-drafts';
import { wetErrorText } from '@/lib/cad/errors';
import {
  useCreateWaterproofingTemplate,
  useUpdateWaterproofingTemplate,
} from '@/lib/cad/wet-queries';

import {
  emptyUndergroundTemplate,
  undergroundTemplateBody,
  undergroundTemplateProblems,
  type UndergroundTemplateDraft,
} from './underground-template';

interface IEditorProps {
  readonly projectId: string;
  /** Редактируемый состав; `null` - новый. */
  readonly template: CadWaterproofingTemplateRead | null;
  readonly onClose: () => void;
}

/** Форма состава подземной части. Все числа вводит человек по проекту. */
export const UndergroundTemplateEditor: FC<IEditorProps> = ({ projectId, template, onClose }) => {
  const create = useCreateWaterproofingTemplate(projectId);
  const update = useUpdateWaterproofingTemplate(projectId);
  const [initial] = useState<UndergroundTemplateDraft>(() =>
    template === null ? emptyUndergroundTemplate() : draftFromTemplate(template),
  );
  const [draft, setDraft] = useState(initial);
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const pending = create.isPending || update.isPending;
  useCadDraft('состав', JSON.stringify(draft) !== JSON.stringify(initial));
  const patch = (change: Partial<UndergroundTemplateDraft>) => {
    setDraft({ ...draft, ...change });
    setFailure(null);
  };
  const problems = touched ? undergroundTemplateProblems(draft) : {};

  const submit = () => {
    setTouched(true);
    const body = undergroundTemplateBody(draft);
    if (body === null || pending) return;
    setFailure(null);
    const handlers = {
      onSuccess: onClose,
      onError: (error: unknown) => setFailure(wetErrorText(error)),
    };
    if (template === null) create.mutate({ ...body, scope: 'underground' }, handlers);
    else update.mutate({ id: template.id, body }, handlers);
  };

  const text = (field: 'name' | 'work' | 'material', title: string) => (
    <WetField
      title={title}
      value={draft[field]}
      maxLength={TEXT_MAX}
      problem={problems[field]}
      disabled={pending}
      onChange={(value) => patch({ [field]: value })}
    />
  );
  const number = (field: 'coats' | 'thickness', title: string, hint: string) => (
    <WetField
      title={title}
      value={draft[field]}
      numeric
      hint={hint}
      problem={problems[field]}
      disabled={pending}
      onChange={(value) => patch({ [field]: value })}
    />
  );

  return (
    <form
      aria-label={template === null ? 'Новый состав' : `Состав: ${template.name}`}
      noValidate
      className="flex min-w-0 flex-col gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-border-strong p-[var(--s-4)]"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {text('name', 'Название состава')}
      {text('work', 'Работа')}
      {text('material', 'Материал')}
      {number('coats', 'Число слоёв', 'На площадь не умножается.')}
      {number('thickness', 'Толщина, мм', 'Можно не заполнять.')}
      <WetSelect
        title="Основание"
        value={draft.basis ?? ''}
        placeholder={draft.basis === null ? 'Выберите' : undefined}
        options={BASES.map((value) => ({ value, label: BASIS_LABELS[value] }))}
        problem={problems.basis}
        disabled={pending}
        onChange={(basis) => patch({ basis: basis === '' ? null : basis })}
      />
      {Object.keys(problems).length > 0 && (
        <p role="alert" className="text-xs text-danger">
          Исправьте отмеченные поля.
        </p>
      )}
      {failure !== null && (
        <p role="alert" className="text-xs text-danger">
          {failure}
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
