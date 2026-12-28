'use client';

import { useState, type FC } from 'react';

import { WetConfirm } from '@/components/cad/wet/WetConfirm';
import { WetSelect } from '@/components/cad/wet/WetFields';
import { Button } from '@/components/ui';
import { useCadDraft } from '@/components/workspace/cad/cad-drafts';

import { sameSheet, type IPlanRequest, type Joint, type Ledger, type SheetRef } from './types';
import type { IJointLines } from './underground-shapes';
import { JOINT_LABELS, JOINT_MODES, undergroundErrorText } from './underground-texts';
import { SheetNameText } from './UndergroundSheet';
import type { SaveSettings } from './UndergroundSettings';

/** Новый стык: стороны и точки набираются по очереди. */
export interface IJointDraft extends IJointLines {
  readonly mode: Joint['mode'];
}

interface IJointsProps {
  readonly projectId: string;
  readonly settings: Ledger['settings'];
  readonly draft: IJointDraft | null;
  /** Открытый лист: у «разных мест» сторона - он. */
  readonly sheet: SheetRef | null;
  readonly canWrite: boolean;
  readonly pending: boolean;
  /** Открыта форма участка или лист занят другой обводкой. */
  readonly locked: boolean;
  readonly drawing: boolean;
  readonly compact: boolean;
  readonly onDraft: (draft: IJointDraft | null) => void;
  readonly onRequest: (request: IPlanRequest) => void;
  readonly onShow: (sheet: SheetRef) => void;
  readonly onSave: SaveSettings;
}

const MODE_HINTS: Readonly<Record<Joint['mode'], string>> = {
  cut: 'Отметьте на обоих листах одни и те же 2 точки в одном порядке. Через них пройдёт стык: за ним на листе не считаем.',
  overlay:
    'Отметьте на обоих листах одни и те же 2 точки в одном порядке: по ним проверим, не обведено ли место дважды.',
  separate: 'Откройте нужный лист и возьмите его.',
};

const SIDES = [
  ['first', 'Первый лист'],
  ['second', 'Второй лист'],
] as const;

/** Как листы стыкуются: без этого участки на разных листах не складываются. */
export const UndergroundJoints: FC<IJointsProps> = ({
  projectId,
  settings,
  draft,
  sheet,
  canWrite,
  pending,
  locked,
  drawing,
  compact,
  onDraft,
  onRequest,
  onShow,
  onSave,
}) => {
  const [failure, setFailure] = useState<string | null>(null);
  useCadDraft('стык листов', draft !== null);
  const joints = settings.joints ?? [];
  const fail = (error: unknown) => setFailure(undergroundErrorText(error));
  const put = (next: Joint[], onSuccess?: () => void) => {
    setFailure(null);
    onSave({ ...settings, joints: next }, { onSuccess, onError: fail });
  };
  const patch = (change: Partial<IJointDraft>) => {
    if (draft === null) return;
    setFailure(null);
    onDraft({ ...draft, ...change });
  };

  const take = (side: 'first' | 'second') => {
    if (draft === null) return;
    if (draft.mode === 'separate') {
      if (sheet !== null) patch({ [side]: { ...sheet } });
      return;
    }
    onRequest({
      mode: 'line',
      hint:
        side === 'first'
          ? 'Откройте первый лист и отметьте 2 точки на линии стыка.'
          : 'Откройте второй лист и отметьте те же 2 точки в том же порядке.',
      sheet: null,
      onDone: ({ sheet: at, points: [start, end] }) => {
        if (start === undefined || end === undefined) return;
        // Другой первый лист - другая и считаемая сторона.
        patch({
          [side]: { ...at, line: [start, end] },
          ...(side === 'first' ? { keep: null } : {}),
        });
      },
    });
  };
  const takeKeep = () => {
    if (draft === null || draft.first === null) return;
    onRequest({
      mode: 'count',
      hint: 'Щёлкните по той стороне от стыка, которую на этом листе считаем.',
      sheet: { revision_id: draft.first.revision_id, page_index: draft.first.page_index },
      onDone: ({ points: [point] }) => {
        if (point !== undefined) patch({ keep: point });
      },
    });
  };

  const twice = draft !== null && sameSheet(draft.first, draft.second);
  const ready =
    draft !== null &&
    draft.first !== null &&
    draft.second !== null &&
    !twice &&
    (draft.mode !== 'cut' || Boolean(draft.keep));
  const save = () => {
    if (draft === null || draft.first === null || draft.second === null || !ready) return;
    const { mode, first, second } = draft;
    put(
      [...joints, { mode, first, second, keep: mode === 'cut' ? (draft.keep ?? null) : null }],
      () => onDraft(null),
    );
  };

  return (
    <section aria-label="Стыки листов" className="flex min-w-0 flex-col gap-[var(--s-3)] text-xs">
      <h4 className="font-semibold">Стыки листов</h4>
      {joints.length === 0 && draft === null && (
        <p className="text-muted">Нужны, если плита или стены обведены на разных листах.</p>
      )}
      {joints.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0">
          {joints.map((joint, index) => (
            <li
              key={`${joint.first.revision_id}-${joint.first.page_index}-${joint.second.revision_id}-${joint.second.page_index}`}
              className="flex min-w-0 flex-col gap-[var(--s-1)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)] [overflow-wrap:anywhere]"
            >
              <span className="font-medium">{JOINT_LABELS[joint.mode]}</span>
              {SIDES.map(([side, title]) => (
                <button
                  key={side}
                  type="button"
                  aria-label={`${title} стыка ${index + 1}: показать`}
                  onClick={() => onShow(joint[side])}
                  className="min-h-[28px] text-left text-accent underline-offset-4 hover:underline max-md:min-h-[44px]"
                >
                  <SheetNameText projectId={projectId} sheet={joint[side]} />
                </button>
              ))}
              {canWrite && (
                <div>
                  <WetConfirm
                    action="Удалить"
                    label={`Удалить стык ${index + 1}`}
                    question="Удалить стык?"
                    disabled={pending || locked || draft !== null}
                    onConfirm={() => put(joints.filter((item) => item !== joint))}
                  />
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {draft !== null && (
        <div
          role="group"
          aria-label="Новый стык"
          className="flex min-w-0 flex-col gap-[var(--s-3)] rounded-[var(--radius-sm)] border border-border-strong p-[var(--s-4)]"
        >
          <WetSelect
            title="Как связаны листы"
            value={draft.mode}
            options={JOINT_MODES.map((value) => ({ value, label: JOINT_LABELS[value] }))}
            disabled={pending || drawing}
            onChange={(mode) => {
              if (mode !== '' && mode !== draft.mode) {
                onDraft({ mode, first: null, second: null });
              }
            }}
          />
          <p className="text-muted">{MODE_HINTS[draft.mode]}</p>
          {SIDES.map(([side, title]) => {
            const taken = draft[side];
            return (
              <div key={side} className="flex min-w-0 flex-col gap-[var(--s-1)]">
                <span>
                  {title}:{' '}
                  {taken === null ? (
                    <span className="text-muted">не выбран</span>
                  ) : (
                    <SheetNameText projectId={projectId} sheet={taken} />
                  )}
                </span>
                <Button
                  compact
                  className="self-start"
                  aria-label={`${title}: ${draft.mode === 'separate' ? 'взять открытый' : 'отметить 2 точки'}`}
                  disabled={
                    pending ||
                    drawing ||
                    (compact && draft.mode !== 'separate') ||
                    (side === 'second' && draft.first === null) ||
                    (draft.mode === 'separate' && sheet === null)
                  }
                  onClick={() => take(side)}
                >
                  {draft.mode === 'separate' ? 'Взять открытый лист' : 'Отметить 2 точки'}
                </Button>
              </div>
            );
          })}
          {draft.mode === 'cut' && (
            <div className="flex min-w-0 flex-col gap-[var(--s-1)]">
              <span>
                Что считаем на первом листе:{' '}
                <span className="text-muted">{draft.keep ? 'отмечено' : 'не отмечено'}</span>
              </span>
              <Button
                compact
                className="self-start"
                disabled={pending || drawing || compact || draft.first === null}
                onClick={takeKeep}
              >
                Отметить сторону
              </Button>
            </div>
          )}
          {twice && <p className="text-danger">Это один и тот же лист: выберите другой.</p>}
          <div className="flex flex-wrap gap-[var(--s-2)]">
            <Button variant="primary" disabled={!ready || pending || drawing} onClick={save}>
              Сохранить стык
            </Button>
            <Button disabled={pending || drawing} onClick={() => onDraft(null)}>
              Отмена
            </Button>
          </div>
        </div>
      )}
      {failure !== null && (
        <p role="alert" className="text-danger">
          {failure}
        </p>
      )}
      {canWrite && draft === null && !compact && (
        <Button
          className="self-start"
          disabled={pending || locked}
          onClick={() => {
            setFailure(null);
            onDraft({ mode: 'cut', first: null, second: null });
          }}
        >
          Добавить стык
        </Button>
      )}
      {canWrite && compact && <p className="text-muted">Стык отмечают на компьютере.</p>}
    </section>
  );
};
