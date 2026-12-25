'use client';

import type { CadConstructionRead } from '@quantor/api-client';
import { useEffect, useMemo, useRef, useState, type FC } from 'react';

import { Button, StatusBadge } from '@/components/ui';
import {
  SLAB_STATUS_LABELS,
  STATUS_LABELS,
  constructionTitle,
  isFloorSlab,
  isFramePartition,
} from '@/lib/cad/construction-labels';
import { draftOf, samePropsDraft, type IPropsDraft } from '@/lib/cad/construction-props';
import { formatNumber } from '@/lib/cad/view-format';
import { useWorkspaceStore } from '@/store/workspace';

import { CARD_DRAFT, useCadDraft } from './cad-drafts';
import { ConstructionComputed } from './ConstructionComputed';
import { ConstructionPropsForm } from './ConstructionPropsForm';
import type { IWorkspaceCadConstructionCard } from './types';

interface IConstructionCardProps extends IWorkspaceCadConstructionCard {
  /** Режим «Правка»: параметры можно менять. В проверке карточка только показывает и принимает. */
  readonly editing?: boolean;
  /** Форму параметров открыть сразу: в правку пришли кнопкой «Править» этой карточки. */
  readonly formOpen?: boolean;
  /** «Править»; `null` или нет - кнопки нет (уже правка, нет права). */
  readonly onEdit?: (() => void) | null;
  readonly editBlocked?: boolean;
  /** Роль может менять конструкции: без права «Принять» нет, остаётся значок «Принято». */
  readonly canEdit?: boolean;
}

/** Где Esc имеет своё значение: поля ввода, окна и меню. Выбор конструкции он там не снимает. */
export const ESC_OWNERS =
  'input, textarea, select, [contenteditable="true"], [role="dialog"], [role="menu"]';

/**
 * Главные величины одной строкой: объём и площадь. У каркасной перегородки объёма нет, она меряется
 * площадью; неизвестное названо словами, а не нулём.
 */
const headline = ({ kind, computed }: CadConstructionRead): string => {
  const area = isFloorSlab(kind) ? computed.area_m2 : computed.wall_area_m2;
  const areaText = area == null ? 'площадь не определена' : formatNumber(area, 2, 'м²');
  if (isFramePartition(kind)) return `Площадь ${areaText}`;
  const volume =
    computed.volume_m3 == null ? 'Объём не определён' : formatNumber(computed.volume_m3, 3, 'м³');
  return `${volume} · ${areaText}`;
};

/**
 * Карточка выбранной конструкции в правой панели, над разделами: чертёж она не закрывает и живёт,
 * пока конструкция выбрана. Сверху - объём и «Принять». Параметры правят только в режиме «Правка»,
 * в проверке вместо них кнопка «Править».
 * Закрывают крестик и Esc (из поля ввода Esc карточку не закрывает), выделение снимается вместе с ней.
 */
export const ConstructionCard: FC<IConstructionCardProps> = ({
  construction,
  doors,
  groupCount,
  saving,
  error,
  suspended = false,
  onClose,
  onSave,
  onBulk,
  onAccept,
  editing = false,
  formOpen = false,
  onEdit = null,
  editBlocked = false,
  canEdit = true,
}) => {
  const stored = useMemo(() => draftOf(construction.props), [construction.props]);
  const [draft, setDraft] = useState<IPropsDraft>(stored);
  // Параметры пришли с сервера другими: черновик начинается заново, раскрытие остаётся.
  const storedKey = JSON.stringify(construction.props);
  const [seenKey, setSeenKey] = useState(storedKey);
  if (seenKey !== storedKey) {
    setSeenKey(storedKey);
    setDraft(stored);
  }
  // Отказ показываем у той кнопки, которую нажали: форма длинная, наверху его не видно.
  const [fromForm, setFromForm] = useState(false);
  const dirty = !samePropsDraft(draft, stored);
  useCadDraft(CARD_DRAFT, dirty);
  const card = useRef<HTMLElement>(null);
  const params = useRef<HTMLDivElement>(null);
  const summary = useRef<HTMLElement>(null);

  // «Править» исчезает вместе с проверкой: фокус переходит в открывшуюся форму, а не теряется.
  const wasEditing = useRef(editing);
  useEffect(() => {
    if (editing && !wasEditing.current && formOpen)
      params.current?.querySelector<HTMLElement>('select, input')?.focus();
    wasEditing.current = editing;
  }, [editing, formOpen]);

  useEffect(() => {
    if (suspended) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (event.target instanceof Element && event.target.closest(ESC_OWNERS)) return;
      // Esc при калибровке отменяет её точки, а не выбор конструкции.
      if (useWorkspaceStore.getState().tool === 'scale') return;
      onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onClose, suspended]);

  const { computed } = construction;
  const statusLabels = isFloorSlab(construction.kind) ? SLAB_STATUS_LABELS : STATUS_LABELS;
  return (
    <section
      ref={card}
      aria-label={`Конструкция: ${constructionTitle(construction)}`}
      data-testid="construction-card"
      hidden={suspended}
      // Пробел и стрелки в полях карточки не должны доходить до горячих клавиш просмотрщика.
      onKeyDown={(event) => {
        if (event.key !== 'Escape') event.stopPropagation();
      }}
      className="scroll-area flex max-h-[60%] min-h-0 flex-none flex-col [&[hidden]]:hidden gap-[var(--s-4)] overflow-y-auto overscroll-contain border-b border-border-strong bg-surface-raised p-[var(--s-5)]"
    >
      <header className="flex min-w-0 items-start justify-between gap-[var(--s-3)]">
        <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
          <h3 className="m-0 text-sm font-medium break-words">{constructionTitle(construction)}</h3>
          <p data-testid="construction-headline" className="m-0 text-lg font-semibold">
            {headline(construction)}
          </p>
          <div className="flex flex-wrap gap-[var(--s-3)]">
            {computed.status !== 'ok' && (
              <StatusBadge tone="warning">{statusLabels[computed.status]}</StatusBadge>
            )}
            {construction.accepted && <StatusBadge tone="success">Принято</StatusBadge>}
          </div>
        </div>
        <button
          type="button"
          aria-label="Закрыть карточку"
          onClick={(event) => {
            // С клавиатуры: карточка исчезает вместе с кнопкой, фокус остаётся в этой же панели, на разделе.
            const next =
              event.detail === 0
                ? card.current?.parentElement?.querySelector<HTMLElement>(
                    '[role="tab"][aria-selected="true"]',
                  )
                : null;
            // При несохранённом сначала вопрос: фокус - после самого закрытия.
            if (dirty) onClose(() => next?.focus());
            else {
              onClose();
              next?.focus();
            }
          }}
          className="press -mt-[var(--s-3)] -mr-[var(--s-3)] grid h-[44px] w-[44px] shrink-0 place-items-center rounded-[var(--radius-xs)] text-muted hover:bg-surface-muted hover:text-text"
        >
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            className="h-[14px] w-[14px]"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          >
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </header>

      <div className="flex min-w-0 flex-col items-start gap-[var(--s-3)] empty:hidden">
        {canEdit && (
          <Button
            disabled={saving || dirty}
            className="max-md:h-[44px]"
            onClick={() => {
              setFromForm(false);
              onAccept(!construction.accepted);
            }}
          >
            {construction.accepted ? 'Снять принятие' : 'Принять'}
          </Button>
        )}
        {canEdit && dirty && (
          <p className="text-xs text-muted">
            Чтобы принять конструкцию, сначала сохраните изменения.
          </p>
        )}
        {error !== null && !fromForm && (
          <p role="alert" className="text-xs text-danger">
            {error}
          </p>
        )}
      </div>

      <ConstructionComputed construction={construction} doors={doors} />

      {onEdit !== null && (
        <Button disabled={editBlocked} className="self-start max-md:h-[44px]" onClick={onEdit}>
          Править
        </Button>
      )}
      {editing && (
        <details className="group min-w-0" open={formOpen}>
          <summary
            ref={summary}
            className="flex min-h-[32px] cursor-pointer items-center text-xs font-medium text-muted hover:text-text max-md:min-h-[44px]"
          >
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              className="mr-[var(--s-2)] h-[12px] w-[12px] flex-none transition-transform duration-150 group-open:rotate-90 motion-reduce:transition-none"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <path d="M9 6l6 6-6 6" />
            </svg>
            Параметры
          </summary>
          <div ref={params} className="pt-[var(--s-3)]">
            <ConstructionPropsForm
              construction={construction}
              stored={stored}
              draft={draft}
              onDraft={setDraft}
              groupCount={groupCount}
              saving={saving}
              onSave={(props) => {
                // «Сохранить» на время запроса недоступна и теряет фокус: он уходит на «Параметры».
                // Enter в поле фокус не теряет - оттуда не уводим.
                if (!document.activeElement?.matches('input, select, textarea'))
                  summary.current?.focus();
                setFromForm(true);
                onSave(props);
              }}
              onBulk={(patch) => {
                setFromForm(true);
                onBulk(patch);
              }}
            />
            {error !== null && fromForm && (
              <p role="alert" className="pt-[var(--s-3)] text-xs text-danger">
                {error}
              </p>
            )}
          </div>
        </details>
      )}
    </section>
  );
};
