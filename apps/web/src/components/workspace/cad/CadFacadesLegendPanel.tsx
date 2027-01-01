'use client';

import type { FacadeLegendItemRead, FacadeLegendPatch, FacadeViewRead } from '@quantor/api-client';
import { useState, type CSSProperties, type FC, type FormEvent } from 'react';

import { Button, StatusBadge } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { cadErrorText } from '@/lib/cad/errors';
import type { IFacadeElementRef } from '@/lib/cad/facades-v2';
import {
  FACADE_ITEM_STATUS_LABELS,
  facadeSystemText,
  usePatchFacadeLegend,
} from '@/lib/cad/facades-v2-queries';
import { formatNumber } from '@/lib/cad/view-format';

import { CadFacadeElementForm } from './CadFacadeElementForm';

const TONES = { accepted: 'success', candidate: 'warning', rejected: 'neutral' } as const;

const hasHatch = (item: FacadeLegendItemRead): boolean =>
  Object.keys(item.hatch_signature ?? {}).length > 0;

/** Цвет берётся с чертежа, поэтому он приходит значением, а не токеном темы. */
const swatchStyle = (item: FacadeLegendItemRead): CSSProperties => ({
  ...(item.fill_rgb && { backgroundColor: `rgb(${item.fill_rgb.map(Math.round).join(' ')})` }),
  ...(hasHatch(item) && {
    backgroundImage: 'repeating-linear-gradient(45deg, currentColor 0 1px, transparent 1px 5px)',
  }),
});

const swatchText = (item: FacadeLegendItemRead): string => {
  const parts = [item.fill_rgb ? 'заливка' : null, hasHatch(item) ? 'штриховка' : null].filter(
    (part) => part !== null,
  );
  return parts.length > 0 ? `Образец: ${parts.join(' и ')}` : 'Образец без заливки и штриховки';
};

const draftOf = (value: number | null | undefined): string =>
  value === null || value === undefined ? '' : String(value).replace('.', ',');

/** Пусто - размер не задан (`null`); `undefined` - ввод не годится. */
const parseMm = (draft: string): number | null | undefined => {
  const text = draft.trim().replace(',', '.');
  if (text === '') return null;
  const value = Number(text);
  return Number.isFinite(value) && value > 0 ? value : undefined;
};

interface IMmFieldProps {
  readonly label: string;
  readonly name: string;
  readonly value: string;
  readonly onChange: (value: string) => void;
}

const MmField: FC<IMmFieldProps> = ({ label, name, value, onChange }) => {
  const invalid = parseMm(value) === undefined;
  return (
    <span className="flex min-w-[8rem] flex-1 flex-col gap-[var(--s-1)] text-xs text-muted">
      <span aria-hidden="true">{label}</span>
      <ClearableInput
        label={`${label}: ${name}`}
        inputMode="decimal"
        value={value}
        aria-invalid={invalid}
        onChange={(event) => onChange(event.target.value)}
        onClear={() => onChange('')}
      />
      {invalid && (
        <span role="alert" className="text-danger">
          Нужно число больше нуля
        </span>
      )}
    </span>
  );
};

interface ILegendItemProps {
  readonly item: FacadeLegendItemRead;
  readonly canEdit: boolean;
  readonly saving: boolean;
  readonly busy: boolean;
  readonly onPatch: (patch: FacadeLegendPatch) => void;
}

const LegendItem: FC<ILegendItemProps> = ({ item, canEdit, saving, busy, onPatch }) => {
  const [finish, setFinish] = useState(draftOf(item.finish_thickness_mm));
  const [reveal, setReveal] = useState(draftOf(item.reveal_depth_mm));
  const name = item.label.trim() || item.legend_key;
  const [finishMm, revealMm] = [parseMm(finish), parseMm(reveal)];
  const valid = finishMm !== undefined && revealMm !== undefined;
  const patch: FacadeLegendPatch = {
    ...(finishMm !== (item.finish_thickness_mm ?? null) && { finish_thickness_mm: finishMm }),
    ...(revealMm !== (item.reveal_depth_mm ?? null) && { reveal_depth_mm: revealMm }),
  };
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    if (valid && Object.keys(patch).length > 0) onPatch(patch);
  };

  return (
    <li
      data-testid="facade-legend-item"
      className="flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)]"
    >
      <div className="flex min-w-0 items-center gap-[var(--s-3)]">
        <span
          role="img"
          aria-label={swatchText(item)}
          className="h-[24px] w-[36px] shrink-0 rounded-[var(--radius-xs)] border border-border-control"
          style={swatchStyle(item)}
        />
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="text-xs font-medium [overflow-wrap:anywhere]">{name}</span>
          <span className="text-micro text-muted [overflow-wrap:anywhere]">
            {[facadeSystemText(item.system), item.material_label]
              .filter((part) => part && part !== name)
              .join(' · ')}
          </span>
        </span>
        <StatusBadge tone={TONES[item.status]}>
          {FACADE_ITEM_STATUS_LABELS[item.status]}
        </StatusBadge>
      </div>
      {canEdit ? (
        <form
          aria-label={`Образец: ${name}`}
          onSubmit={submit}
          className="flex min-w-0 flex-col gap-[var(--s-3)]"
        >
          <div className="flex flex-wrap gap-[var(--s-3)]">
            <MmField label="Толщина отделки, мм" name={name} value={finish} onChange={setFinish} />
            <MmField label="Глубина откоса, мм" name={name} value={reveal} onChange={setReveal} />
          </div>
          <div className="flex flex-wrap gap-[var(--s-2)]">
            <Button
              type="submit"
              compact
              loading={saving}
              disabled={busy || !valid || Object.keys(patch).length === 0}
              aria-label={`Сохранить: ${name}`}
              className="max-md:h-[44px]"
            >
              Сохранить
            </Button>
            <Button
              compact
              variant="ghost"
              disabled={busy}
              aria-label={`${item.status === 'accepted' ? 'Вернуть в кандидаты' : 'Принять'}: ${name}`}
              onClick={() =>
                onPatch({ status: item.status === 'accepted' ? 'candidate' : 'accepted' })
              }
              className="max-md:h-[44px]"
            >
              {item.status === 'accepted' ? 'Вернуть' : 'Принять'}
            </Button>
          </div>
        </form>
      ) : (
        <p className="text-micro text-muted">
          Толщина отделки: {formatNumber(item.finish_thickness_mm, 1, 'мм')} · глубина откоса:{' '}
          {formatNumber(item.reveal_depth_mm, 1, 'мм')}
        </p>
      )}
    </li>
  );
};

interface ICadFacadesLegendPanelProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly items: readonly FacadeLegendItemRead[];
  readonly views: readonly FacadeViewRead[];
  /** Есть право записи; нет - только просмотр. */
  readonly canEdit: boolean;
  readonly activeElement: IFacadeElementRef | null;
  readonly onSelectElement: (element: IFacadeElementRef | null) => void;
}

/**
 * Легенда отделки ревизии и исправление отдельного элемента. В площади идут размеры только принятого
 * образца: правка размеров его не принимает.
 */
export const CadFacadesLegendPanel: FC<ICadFacadesLegendPanelProps> = ({
  projectId,
  revisionId,
  items,
  views,
  canEdit,
  activeElement,
  onSelectElement,
}) => {
  const save = usePatchFacadeLegend(projectId, revisionId);
  return (
    <>
      <section
        aria-label="Легенда отделки"
        className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]"
      >
        <h4 className="text-sm font-semibold">Легенда отделки</h4>
        {items.length === 0 ? (
          <p className="text-xs text-muted">Условных обозначений отделки на листах не найдено.</p>
        ) : (
          <>
            <p className="text-xs text-muted">
              В площадях откосов учитываются размеры принятых образцов.
              {!canEdit && ' Только просмотр.'}
            </p>
            <ul className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0">
              {items.map((item) => (
                <LegendItem
                  // Сервер ответил новым значением - черновик начинается с него.
                  key={`${item.id}:${item.finish_thickness_mm ?? ''}:${item.reveal_depth_mm ?? ''}`}
                  item={item}
                  canEdit={canEdit}
                  saving={save.isPending && save.variables.itemId === item.id}
                  busy={save.isPending}
                  onPatch={(patch) => save.mutate({ itemId: item.id, patch })}
                />
              ))}
            </ul>
          </>
        )}
        {save.isError && (
          <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
            Образец не сохранён. {cadErrorText(save.error)}
          </p>
        )}
      </section>
      {canEdit && (
        <CadFacadeElementForm
          projectId={projectId}
          revisionId={revisionId}
          views={views}
          activeElement={activeElement}
          onSelectElement={onSelectElement}
        />
      )}
    </>
  );
};
