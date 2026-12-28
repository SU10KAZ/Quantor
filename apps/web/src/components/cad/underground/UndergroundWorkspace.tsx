'use client';

import { useEffect, useMemo, useState, type FC } from 'react';

import { Button, cx } from '@/components/ui';
import { useUndergroundTemplates } from '@/lib/cad/underground-queries';
import { useCompact } from '@/lib/use-compact';

import { isAbsent, sameSheet, type Ledger, type Part, type PartKind, type SheetRef } from './types';
import { SECTIONS, formatAbsolute, formatElevation } from './underground-texts';
import { absentShapes, jointShapes, sheetShapes, type IPlanLabel } from './underground-shapes';
import { UndergroundIssues } from './UndergroundIssues';
import { UndergroundJoints, type IJointDraft } from './UndergroundJoints';
import { UndergroundPartForm } from './UndergroundPartForm';
import { UndergroundPlan } from './UndergroundPlan';
import { UndergroundSection } from './UndergroundSection';
import { UndergroundSettings } from './UndergroundSettings';
import { SheetPicker } from './UndergroundSheet';
import { UndergroundTemplates } from './UndergroundTemplates';
import { UndergroundTotals } from './UndergroundTotals';
import { useUndergroundEditing } from './useUndergroundEditing';

interface IWorkspaceProps {
  readonly projectId: string;
  readonly ledger: Ledger;
  readonly canWrite: boolean;
  /** Из ссылки: вид и лист строки ВОР. */
  readonly initialKind: PartKind | null;
  readonly initialSheet: SheetRef | null;
}

const sectionOf = (kind: PartKind): string | undefined =>
  SECTIONS.find((section) => section.kinds.includes(kind))?.key;

/** Открыто то, где есть непроверенное; у нового объекта - плита: с неё начинают. */
const openAtStart = (parts: readonly Part[], kind: PartKind | null): ReadonlySet<string> => {
  const kinds =
    kind !== null ? [kind] : parts.flatMap((part) => (part.decision ? [] : [part.kind]));
  const keys = kinds.flatMap((item) => sectionOf(item) ?? []);
  return new Set(keys.length > 0 || parts.length > 0 ? keys : ['slab']);
};

const isSet = (value: number | null | undefined): value is number =>
  value !== null && value !== undefined;

const settingsReady = ({ zero_abs_mm, raise_mm, slab_top_mm }: Ledger['settings']): boolean =>
  [zero_abs_mm, raise_mm, slab_top_mm].every(isSet);

const settingsSummary = (settings: Ledger['settings']): string => {
  if (!settingsReady(settings)) return 'заполнены не все: без них высоты стен не посчитать';
  const { zero_abs_mm: zero, raise_mm: raise, slab_top_mm: top, joints = [] } = settings;
  return [
    ...(isSet(zero) ? [`ноль ${formatAbsolute(zero)}`] : []),
    ...(isSet(top) ? [`верх плиты ${formatElevation(top)}`] : []),
    ...(isSet(raise) ? [`заведение ${raise} мм`] : []),
    ...(joints.length > 0 ? [`стыков листов: ${joints.length}`] : []),
  ].join(' · ');
};

/** Участки, где важно, с какого конца вели: от начала считаются отметки. */
const DIRECTED: ReadonlySet<PartKind> = new Set(['wall', 'yard_wall', 'deck_step']);

const DRAW_HINTS = {
  polygon: 'Ставьте точки по контуру плиты. Чтобы закончить, щёлкните первую точку или «Готово».',
  directed: 'Ведите линию вдоль стены. От первой точки считаются отметки. В конце — «Готово».',
  line: 'Ставьте точки вдоль участка. В конце — «Готово».',
  absent: 'Ведите линию по контуру плиты. В конце — «Готово».',
} as const;

/** Страница целиком: слева итог и участки, справа лист. На узком экране - что-то одно. */
export const UndergroundWorkspace: FC<IWorkspaceProps> = ({
  projectId,
  ledger,
  canWrite,
  initialKind,
  initialSheet,
}) => {
  const compact = useCompact();
  const { parts, settings, warnings } = ledger;
  const templates = useUndergroundTemplates(projectId).data ?? null;
  const [picked, setPicked] = useState<SheetRef | null>(initialSheet);
  const [open, setOpen] = useState(() => openAtStart(parts, initialKind));
  const [activeId, setActiveId] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ readonly id: string } | null>(null);
  const [planOpen, setPlanOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(() => !settingsReady(settings));
  const [joint, setJoint] = useState<IJointDraft | null>(null);

  const expand = (kind: PartKind) => {
    const key = sectionOf(kind);
    if (key !== undefined) setOpen((current) => new Set([...current, key]));
  };
  const edit = useUndergroundEditing(projectId, ledger, canWrite, {
    onOpen: ({ kind, original }) => {
      expand(kind);
      setActiveId(original?.id ?? null);
      if (original?.sheet) {
        setPicked(original.sheet);
        setFocus({ id: 'draft' });
      }
    },
    onSaved: setActiveId,
  });
  const { form, request, actions } = edit;
  // Окно сузили во время обводки: листа с «Отменой» рядом нет, просьба осталась бы висеть.
  if (compact && request !== null) edit.cancelRequest();

  // Пока лист не выбрали - тот, где уже есть участки.
  const sheet =
    request?.sheet ?? picked ?? parts.find((part) => part.sheet !== null)?.sheet ?? null;

  const show = (part: Part) => {
    expand(part.kind);
    setActiveId(part.id);
    if (part.sheet === null) return;
    setPicked(part.sheet);
    setFocus({ id: part.id });
  };
  const select = (id: string | null) => {
    setActiveId(id);
    const part = parts.find((item) => item.id === id);
    if (part) expand(part.kind);
  };

  useEffect(() => {
    if (initialKind === null) return;
    const key = sectionOf(initialKind);
    void document.getElementById(`underground-${key}`)?.scrollIntoView?.({ block: 'start' });
  }, [initialKind]);

  const { shapes, dashed, labels } = useMemo(() => {
    const absent = absentShapes(parts, sheet, form?.original?.id ?? null);
    const drawn = form?.drawn ?? null;
    const joints = jointShapes(
      [...(settings.joints ?? []), ...(joint === null ? [] : [joint])],
      sheet,
    );
    const active = parts.find((part) => part.id === activeId && part.id !== form?.original?.id);
    const started = [
      ...(form && drawn && DIRECTED.has(form.kind) ? [drawn] : []),
      ...(active?.sheet && DIRECTED.has(active.kind) && !isAbsent(active)
        ? [active as { sheet: SheetRef } & Part]
        : []),
    ].flatMap((item, index): IPlanLabel[] => {
      const [first] = item.points;
      return first && sameSheet(item.sheet, sheet)
        ? [{ key: `start-${index}`, point: first, text: 'начало' }]
        : [];
    });
    return {
      shapes: [
        ...sheetShapes(
          parts,
          sheet,
          form?.original?.id ?? null,
          drawn === null ? null : { drawn, closed: form?.kind === 'slab' },
        ),
        ...joints.shapes,
      ],
      dashed: absent.dashed,
      labels: [...joints.labels, ...absent.labels, ...started],
    };
  }, [parts, sheet, form, settings.joints, joint, activeId]);

  const draw = (absent: boolean) => {
    if (form === null) return;
    const closed = form.kind === 'slab';
    const along = DIRECTED.has(form.kind) ? 'directed' : 'line';
    edit.openRequest({
      mode: closed ? 'polygon' : 'polyline',
      hint: DRAW_HINTS[closed ? 'polygon' : absent ? 'absent' : along],
      sheet: null,
      onDone: (drawn) => {
        setPicked(drawn.sheet);
        edit.setDrawn(drawn);
      },
    });
  };

  const formNode = form && {
    kind: form.kind,
    partId: form.original?.id ?? null,
    node: (
      <UndergroundPartForm
        key={form.original?.id ?? `new-${form.kind}`}
        projectId={projectId}
        kind={form.kind}
        original={form.original}
        ledger={ledger}
        templates={templates}
        drawn={form.drawn}
        drawing={request !== null}
        compact={compact}
        pending={edit.pending}
        onDrawn={edit.setDrawn}
        onDraw={draw}
        onSave={edit.savePart}
        onClose={edit.closeForm}
      />
    ),
  };

  const planShown = !compact || planOpen;
  return (
    <div className="grid min-w-0 flex-1 grid-cols-1 lg:min-h-0 lg:grid-cols-[minmax(340px,440px)_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)]">
      <div
        className={cx(
          'flex min-w-0 flex-col bg-surface lg:min-h-0 lg:overflow-y-auto lg:overscroll-contain lg:border-r lg:border-border-strong',
          compact && planOpen && 'hidden',
        )}
      >
        {!canWrite && (
          <p className="px-[var(--s-5)] pt-[var(--s-4)] text-xs text-muted md:px-[var(--s-6)]">
            Только просмотр: права менять участки нет.
          </p>
        )}
        {edit.failure !== null && (
          <p
            role="alert"
            className="sticky top-0 z-10 bg-danger-soft px-[var(--s-5)] py-[var(--s-3)] text-xs text-danger md:px-[var(--s-6)]"
          >
            {edit.failure}
          </p>
        )}
        <UndergroundTotals ledger={ledger} />
        <UndergroundIssues
          warnings={warnings}
          parts={parts}
          onOpen={(part) => {
            show(part);
          }}
        />
        <section
          aria-label="Настройки объекта"
          className="flex min-w-0 flex-col border-t border-border px-[var(--s-5)] py-[var(--s-3)] md:px-[var(--s-6)]"
        >
          <button
            type="button"
            aria-expanded={settingsOpen}
            // Открытая форма или начатый стык пропали бы вместе с разделом: он прячется, а не убирается.
            onClick={() => setSettingsOpen(!settingsOpen)}
            className="flex min-h-[44px] w-full min-w-0 items-center justify-between gap-[var(--s-3)] text-left"
          >
            <span className="flex min-w-0 flex-col">
              <span className="text-sm font-semibold">Настройки объекта</span>
              <span className="text-xs text-muted">{settingsSummary(settings)}</span>
            </span>
            <span aria-hidden="true" className="shrink-0 text-muted">
              {settingsOpen ? '−' : '+'}
            </span>
          </button>
          <div
            className={cx(
              'flex min-w-0 flex-col gap-[var(--s-5)] py-[var(--s-3)]',
              !settingsOpen && 'hidden',
            )}
          >
            <UndergroundSettings
              settings={settings}
              canWrite={canWrite}
              pending={edit.pending}
              onSave={edit.saveSettings}
            />
            <UndergroundJoints
              projectId={projectId}
              settings={settings}
              draft={joint}
              sheet={sheet}
              canWrite={canWrite}
              pending={edit.pending}
              locked={form !== null}
              drawing={request !== null}
              compact={compact}
              onDraft={setJoint}
              onRequest={edit.openRequest}
              onShow={(side) => {
                setPicked({ revision_id: side.revision_id, page_index: side.page_index });
                setPlanOpen(true);
              }}
              onSave={edit.saveSettings}
            />
          </div>
        </section>
        {SECTIONS.map((section) => (
          <UndergroundSection
            key={section.key}
            projectId={projectId}
            section={section}
            ledger={ledger}
            open={open.has(section.key)}
            activeId={activeId}
            // Пока отмечают стык, лист занят.
            actions={{ ...actions, locked: actions.locked || joint !== null }}
            hasTemplates={(templates?.length ?? 0) > 0}
            compact={compact}
            form={formNode}
            onToggle={() =>
              setOpen((current) => {
                const next = new Set(current);
                if (!next.delete(section.key)) next.add(section.key);
                return next;
              })
            }
            onShow={(part) => {
              show(part);
              setPlanOpen(true);
            }}
          />
        ))}
        <UndergroundTemplates projectId={projectId} canWrite={canWrite} />
      </div>
      {planShown && (
        <div className="flex min-w-0 flex-col lg:min-h-0">
          <UndergroundPlan
            projectId={projectId}
            sheet={sheet}
            shapes={shapes}
            dashed={dashed}
            labels={labels}
            activeId={activeId}
            focus={focus}
            request={compact ? null : request}
            editing={form !== null && form.drawn !== null && request === null && !compact}
            compact={compact}
            onSelect={select}
            onVertices={(points) => {
              if (form?.drawn) edit.setDrawn({ sheet: form.drawn.sheet, points });
            }}
            onCancel={edit.cancelRequest}
            head={
              <>
                {compact && (
                  <div className="basis-full">
                    <Button className="max-md:h-[44px]" onClick={() => setPlanOpen(false)}>
                      К списку
                    </Button>
                  </div>
                )}
                <SheetPicker
                  projectId={projectId}
                  sheet={sheet}
                  disabled={request !== null && request.sheet !== null}
                  onChange={setPicked}
                />
              </>
            }
          />
        </div>
      )}
      {compact && !planOpen && (
        <div className="sticky bottom-0 border-t border-border-strong bg-surface px-[var(--s-5)] pt-[var(--s-3)] pb-[max(var(--s-3),env(safe-area-inset-bottom))]">
          <Button className="w-full max-md:h-[44px]" onClick={() => setPlanOpen(true)}>
            Открыть лист
          </Button>
        </div>
      )}
    </div>
  );
};
