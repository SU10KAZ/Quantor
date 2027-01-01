'use client';

import type { FacadesRead } from '@quantor/api-client';
import { useMemo, type FC, type ReactNode } from 'react';

import { cx } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import {
  FACADE_LAYER_LABELS,
  FACADE_LAYER_STROKES,
  FACADE_LAYERS,
  type FacadeLayer,
} from '@/lib/cad/facades-painter';
import {
  FACADES_WRITE_PERMISSION,
  useFacadeBindings,
  useFacadeTakeoff,
} from '@/lib/cad/facades-v2-queries';
import { useHasPermission } from '@/lib/session';

import { CadFacadesLegendPanel } from './CadFacadesLegendPanel';
import { CadFacadesTakeoffPanel } from './CadFacadesTakeoffPanel';
import type { IFacadeViewExtras, IWorkspaceCadFacadesV2 } from './facades-v2-types';

interface ILayerTogglesProps {
  readonly layers: ReadonlySet<FacadeLayer>;
  readonly onLayers: (layers: ReadonlySet<FacadeLayer>) => void;
}

/** Слои разметки листа. Образец линии повторяет штрих и толщину: слой узнаётся и без цвета. */
export const FacadeLayerToggles: FC<ILayerTogglesProps> = ({ layers, onLayers }) => (
  <fieldset className="m-0 min-w-0 border-0 p-0">
    <legend className="p-0 text-xs text-muted">Слои на листе</legend>
    <div className="flex flex-wrap gap-x-[var(--s-5)]">
      {FACADE_LAYERS.map((layer) => {
        const { dash, width, token } = FACADE_LAYER_STROKES[layer];
        return (
          <label
            key={layer}
            className={cx(
              'flex min-h-[28px] cursor-pointer items-center gap-[var(--s-2)] text-xs max-md:min-h-[44px]',
              !layers.has(layer) && 'text-muted',
            )}
          >
            <input
              type="checkbox"
              checked={layers.has(layer)}
              onChange={(event) => {
                const next = new Set(layers);
                if (event.target.checked) next.add(layer);
                else next.delete(layer);
                onLayers(next);
              }}
              className="size-4 accent-accent"
            />
            <svg aria-hidden="true" viewBox="0 0 28 8" className="h-[8px] w-[28px] shrink-0">
              <line
                x1="0"
                y1="4"
                x2="28"
                y2="4"
                stroke={`var(${token})`}
                strokeWidth={width}
                strokeDasharray={dash.length > 0 ? dash.join(' ') : undefined}
              />
            </svg>
            {FACADE_LAYER_LABELS[layer]}
          </label>
        );
      })}
    </div>
  </fieldset>
);

interface ICadFacadesV2SectionProps {
  readonly v2: IWorkspaceCadFacadesV2;
  readonly data: FacadesRead;
  /** Список видов вкладки: сюда передаются привязки и площади по видам. */
  readonly renderViews: (extras: IFacadeViewExtras) => ReactNode;
  /** `false` - правки нет и при праве записи: вкладка открыта только для просмотра. */
  readonly canEdit?: boolean;
}

/**
 * Оболочка фасада на вкладке «Фасады»: слои листа, виды с привязкой и площадями, легенда и ведомость.
 * Отказ привязок или ведомости список видов не закрывает: остаются сохранённые привязки ответа.
 */
export const CadFacadesV2Section: FC<ICadFacadesV2SectionProps> = ({
  v2,
  data,
  renderViews,
  canEdit = true,
}) => {
  const { projectId, activeElement, onSelectElement } = v2;
  const revisionId = data.revision_id;
  const canWrite = useHasPermission(FACADES_WRITE_PERMISSION);
  const bindingsQuery = useFacadeBindings(projectId, revisionId, true);
  const takeoffQuery = useFacadeTakeoff(projectId, revisionId, { enabled: true });

  const bindings = bindingsQuery.data ?? data.bindings;
  const takeoff = takeoffQuery.data ?? null;
  const extras = useMemo<IFacadeViewExtras>(
    () => ({
      bindings: new Map((bindings ?? []).map((item) => [item.facade_view_id, item])),
      takeoffs: new Map((takeoff?.views ?? []).map((item) => [item.view_id, item])),
      activeElement,
      onSelectElement,
    }),
    [bindings, takeoff, activeElement, onSelectElement],
  );

  return (
    <>
      <FacadeLayerToggles layers={v2.layers} onLayers={v2.onLayers} />
      {bindingsQuery.isError && (
        <p role="status" className="text-xs text-warning [overflow-wrap:anywhere]">
          Привязка к 3D не посчитана. {cadErrorText(bindingsQuery.error)}
        </p>
      )}
      {renderViews(extras)}
      <CadFacadesLegendPanel
        projectId={projectId}
        revisionId={revisionId}
        items={data.legend_items ?? []}
        views={data.views}
        canEdit={canEdit && canWrite}
        activeElement={activeElement}
        onSelectElement={onSelectElement}
      />
      <CadFacadesTakeoffPanel
        projectId={projectId}
        takeoff={takeoff}
        error={takeoffQuery.isError ? cadErrorText(takeoffQuery.error) : null}
        onReload={() => void takeoffQuery.refetch()}
      />
    </>
  );
};
