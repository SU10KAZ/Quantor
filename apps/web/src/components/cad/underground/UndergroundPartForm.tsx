'use client';

import { useState, type FC } from 'react';

import type { CadUndergroundPartWrite, CadWaterproofingTemplateRead } from '@quantor/api-client';

import { TemplateSelect, WetField, WetSelect } from '@/components/cad/wet/WetFields';
import { Button } from '@/components/ui';
import { useCadDraft } from '@/components/workspace/cad/cad-drafts';

import { canBeAbsent, isAbsent, type IDrawn, type Ledger, type Part, type PartKind } from './types';
import {
  NAME_MAX,
  SOURCE_MAX,
  draftOf,
  emptyDraft,
  partBody,
  partProblems,
  partStamp,
  type IPartDraft,
} from './underground-draft';
import {
  ABSENT_SOURCE,
  KIND_LABELS,
  LOCATIONS,
  LOCATION_LABELS,
  decisionLabel,
  formatElevation,
  undergroundErrorText,
} from './underground-texts';
import { DoorsTable, MarksTable, NumberCell } from './UndergroundFields';
import { SheetNameText } from './UndergroundSheet';
import { UndergroundSlopes } from './UndergroundSlopes';

interface IPartFormProps {
  readonly projectId: string;
  readonly kind: PartKind;
  /** Участок, каким его открыли; `null` - новый. */
  readonly original: Part | null;
  readonly ledger: Ledger;
  /** `null` - список составов не прочитан: выбранный состав остаётся как был. */
  readonly templates: readonly CadWaterproofingTemplateRead[] | null;
  readonly drawn: IDrawn | null;
  /** Сейчас ведут линию на листе. */
  readonly drawing: boolean;
  readonly compact: boolean;
  readonly pending: boolean;
  readonly onDrawn: (drawn: IDrawn) => void;
  /** `absent` - ведут место, где по проекту ничего нет: линия идёт по контуру плиты. */
  readonly onDraw: (absent: boolean) => void;
  /** Запись; `partId: null` - новым участком. Ошибка возвращается сюда: набранное остаётся. */
  readonly onSave: (
    partId: string | null,
    body: Omit<CadUndergroundPartWrite, 'seen_sha256'>,
    onError: (error: unknown) => void,
  ) => void;
  readonly onClose: () => void;
}

const drawnOf = (part: Part | null): IDrawn | null =>
  part?.sheet ? { sheet: part.sheet, points: part.points } : null;

/** Форма участка: поля зависят от вида. Площадь появится после сохранения - её считает сервер. */
export const UndergroundPartForm: FC<IPartFormProps> = ({
  projectId,
  kind,
  original,
  ledger,
  templates,
  drawn,
  drawing,
  compact,
  pending,
  onDrawn,
  onDraw,
  onSave,
  onClose,
}) => {
  const same = ledger.parts.filter((part) => part.kind === kind);
  const [initial, setInitial] = useState<IPartDraft>(() =>
    original === null
      ? emptyDraft(
          kind,
          same.length + 1,
          same.filter((part) => !isAbsent(part)).at(-1)?.template_id ?? null,
        )
      : draftOf(original),
  );
  const [draft, setDraft] = useState(initial);
  const [seen, setSeen] = useState(original);
  const [touched, setTouched] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const current = ledger.parts.find((part) => part.id === original?.id) ?? null;
  const removed = original !== null && current === null;
  const changed = current !== null && seen !== null && partStamp(current) !== partStamp(seen);
  const decided = current !== null && seen !== null && current.decision !== seen.decision;
  const redrawn = JSON.stringify(drawn) !== JSON.stringify(drawnOf(original));
  useCadDraft('участок', redrawn || JSON.stringify(draft) !== JSON.stringify(initial));

  const patch = (change: Partial<IPartDraft>) => {
    setDraft({ ...draft, ...change });
    setFailure(null);
  };
  const problems = touched ? partProblems(kind, draft) : {};
  const needsLine = kind !== 'slope';
  const absent = draft.absent && canBeAbsent(kind);
  // Состав могли удалить, пока форма открыта: сервер такой не примет.
  const templateId =
    templates === null || templates.some((item) => item.id === draft.templateId)
      ? draft.templateId
      : null;
  const { slab_top_mm: slabTop, zero_abs_mm: zero } = ledger.settings;

  const reload = () => {
    if (!current) return;
    const fresh = draftOf(current);
    setInitial(fresh);
    setDraft(fresh);
    setSeen(current);
    setFailure(null);
    const line = drawnOf(current);
    if (line !== null) onDrawn(line);
  };

  const submit = () => {
    setTouched(true);
    const body = partBody(kind, { ...draft, templateId }, drawn, current);
    if (body === null || pending || drawing) return;
    setFailure(null);
    onSave(removed ? null : (original?.id ?? null), body, (error) =>
      setFailure(undergroundErrorText(error)),
    );
  };

  const size = (field: 'size' | 'heightStart' | 'heightEnd', title: string) => (
    <NumberCell
      title={title}
      label={title}
      value={draft[field]}
      problem={problems[field]}
      disabled={pending}
      onChange={(value) => patch({ [field]: value })}
    />
  );
  const marks = (field: 'ground' | 'top' | 'deck', title: string, hint?: string) => (
    <MarksTable
      title={title}
      hint={hint}
      marks={draft[field]}
      problems={problems}
      disabled={pending}
      onChange={(value) => patch({ [field]: value })}
    />
  );
  const groundHint =
    'Абсолютные, с плана благоустройства. Между отметками высота меняется ровно.' +
    (zero === null || zero === undefined ? ' Нужна отметка нуля в настройках объекта.' : '');

  return (
    <form
      aria-label={original === null ? `Новый участок: ${KIND_LABELS[kind]}` : original.name}
      noValidate
      className="flex min-w-0 flex-col gap-[var(--s-4)] rounded-[var(--radius-sm)] border border-border-strong p-[var(--s-4)]"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {(removed || changed || decided) && (
        <div role="alert" className="flex flex-col gap-[var(--s-2)] text-xs text-warning">
          {removed && <span>Этот участок удалили. Сохраните — он появится заново.</span>}
          {changed && <span>Участок уже изменили. Сохранение заменит те данные вашими.</span>}
          {decided && (
            <span>
              Решение по участку изменилось: теперь «{decisionLabel(current.decision)}». Сохранение
              его не изменит.
            </span>
          )}
          {changed && (
            <Button compact className="self-start max-md:h-[44px]" onClick={reload}>
              Взять новые данные
            </Button>
          )}
        </div>
      )}
      <WetField
        title="Название участка"
        value={draft.name}
        maxLength={NAME_MAX}
        problem={problems.name}
        disabled={pending}
        onChange={(name) => patch({ name })}
      />

      {canBeAbsent(kind) && (
        <label className="flex min-h-[28px] cursor-pointer items-center gap-[var(--s-3)] text-xs max-md:min-h-[44px]">
          <input
            type="checkbox"
            checked={draft.absent}
            // Пока ведут линию, над листом стоит подсказка для прежнего выбора.
            disabled={pending || drawing}
            onChange={(event) => patch({ absent: event.target.checked })}
            className="h-[18px] w-[18px] shrink-0 accent-[var(--accent)]"
          />
          Здесь по проекту нет
        </label>
      )}
      {current !== null && isAbsent(current) !== absent && (
        <p className="text-xs text-warning">
          {absent && 'Введённые размеры и состав при сохранении сотрутся. '}
          Участок нужно будет принять заново.
        </p>
      )}

      {needsLine && (
        <div className="flex min-w-0 flex-col gap-[var(--s-2)] text-xs">
          <span className={touched && drawn === null ? 'text-danger' : 'text-muted'}>
            {drawn === null ? (
              compact ? (
                'Обводка — на компьютере.'
              ) : (
                'Не обведено.'
              )
            ) : (
              <>
                Обведено: <SheetNameText projectId={projectId} sheet={drawn.sheet} />
                {!compact && '. Точки на листе можно сдвинуть мышью.'}
              </>
            )}
          </span>
          {absent && !compact && <span className="text-muted">Ведите линию по контуру плиты.</span>}
          {!compact && (
            <Button
              compact
              variant={drawn === null ? 'primary' : undefined}
              className="self-start"
              disabled={pending || drawing}
              onClick={() => onDraw(absent)}
            >
              {drawn === null ? 'Обвести на листе' : 'Обвести заново'}
            </Button>
          )}
        </div>
      )}

      {kind === 'wall' && !absent && (
        <>
          <WetSelect
            title="Где стена"
            value={draft.location}
            options={LOCATIONS.map((value) => ({ value, label: LOCATION_LABELS[value] }))}
            disabled={pending}
            onChange={(location) => {
              if (location !== '') patch({ location });
            }}
          />
          <NumberCell
            title="Низ стены, м"
            label="Низ стены, м"
            value={draft.bottom}
            problem={problems.bottom}
            hint={
              slabTop === null || slabTop === undefined
                ? 'Пусто — верх плиты из настроек объекта, он ещё не введён.'
                : `Пусто — верх плиты из настроек: ${formatElevation(slabTop)}.`
            }
            disabled={pending}
            signed
            onChange={(bottom) => patch({ bottom })}
          />
          {draft.location === 'facade'
            ? marks('ground', 'Отметки земли', groundHint)
            : marks('top', 'Отметки верха стены', 'От нуля здания, например −1,500.')}
        </>
      )}
      {kind === 'yard_wall' && (
        <>
          {marks('deck', 'Верх плиты двора', 'От нуля здания, например −1,500.')}
          {marks('ground', 'Отметки земли', groundHint)}
          <DoorsTable
            doors={draft.doors}
            problems={problems}
            disabled={pending}
            onChange={(doors) => patch({ doors })}
          />
        </>
      )}
      {(kind === 'step' || (kind === 'edge' && !absent)) && size('size', 'Высота, мм')}
      {kind === 'shelf' && size('size', 'Ширина, мм')}
      {kind === 'deck_step' && (
        <div className="grid min-w-0 grid-cols-2 gap-[var(--s-2)]">
          {size('heightStart', 'Высота в начале, мм')}
          {size('heightEnd', 'Высота в конце, мм')}
        </div>
      )}
      {kind === 'slope' && (
        <UndergroundSlopes
          rows={draft.rows}
          problems={problems}
          disabled={pending}
          onChange={(rows) => patch({ rows })}
        />
      )}

      <WetField
        title="Источник"
        value={draft.source}
        maxLength={SOURCE_MAX}
        hint={
          absent
            ? ABSENT_SOURCE[kind]
            : 'Лист, узел или таблица. Без источника участок в итог не войдёт.'
        }
        problem={problems.source}
        disabled={pending}
        onChange={(source) => patch({ source })}
      />
      {!absent && (
        <label className="flex min-h-[28px] cursor-pointer items-center gap-[var(--s-3)] text-xs max-md:min-h-[44px]">
          <input
            type="checkbox"
            checked={draft.assumption}
            disabled={pending}
            onChange={(event) => patch({ assumption: event.target.checked })}
            className="h-[18px] w-[18px] shrink-0 accent-[var(--accent)]"
          />
          Допущение: размера в проекте нет
        </label>
      )}
      {!absent && templates !== null && templates.length > 0 && (
        <TemplateSelect
          label="Состав"
          fitting={templates}
          value={templateId}
          disabled={pending}
          onChange={(value) => patch({ templateId: value })}
        />
      )}
      {!absent && templates?.length === 0 && (
        <p className="text-xs text-muted">Составов пока нет: добавьте их в конце списка.</p>
      )}

      {(Object.keys(problems).length > 0 || (touched && needsLine && drawn === null)) && (
        <p role="alert" className="text-xs text-danger">
          {Object.keys(problems).length > 0
            ? 'Исправьте отмеченные поля.'
            : 'Обведите участок на листе.'}
        </p>
      )}
      {failure !== null && (
        <p role="alert" className="text-xs text-danger">
          {failure}
        </p>
      )}
      <div className="flex flex-wrap gap-[var(--s-2)]">
        <Button
          type="submit"
          variant="primary"
          disabled={pending || drawing}
          className="max-md:h-[44px]"
        >
          {pending ? 'Сохраняем…' : 'Сохранить'}
        </Button>
        <Button disabled={pending} className="max-md:h-[44px]" onClick={onClose}>
          Отмена
        </Button>
      </div>
    </form>
  );
};
