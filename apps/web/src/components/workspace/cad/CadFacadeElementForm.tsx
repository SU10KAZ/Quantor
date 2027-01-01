'use client';

import type {
  FacadeElementReclassifyRequest,
  FacadeElementV2,
  FacadeViewRead,
} from '@quantor/api-client';
import { useState, type FC, type FormEvent } from 'react';

import { Button } from '@/components/ui';
import { ClearableInput } from '@/components/ui/ClearableInput';
import { cadErrorText } from '@/lib/cad/errors';
import { mmOrEmpty } from '@/lib/cad/facades';
import { reclassifyKinds, type IFacadeElementRef } from '@/lib/cad/facades-v2';
import {
  FACADE_ITEM_STATUS_LABELS,
  FACADE_KIND_LABELS,
  FACADE_SYSTEM_LABELS,
  useReclassifyFacadeElement,
  type FacadeElementKind,
  type FacadeItemStatus,
  type FacadeSystem,
} from '@/lib/cad/facades-v2-queries';

import { FacadeSelect, labelOptions } from './FacadeSelect';

const SYSTEMS = labelOptions(FACADE_SYSTEM_LABELS);
const STATUSES = labelOptions(FACADE_ITEM_STATUS_LABELS);

interface IElementFieldsProps {
  readonly element: FacadeElementV2;
  readonly saving: boolean;
  readonly onSave: (patch: FacadeElementReclassifyRequest) => void;
}

const ElementFields: FC<IElementFieldsProps> = ({ element, saving, onSave }) => {
  const initial = {
    kind: element.element_kind,
    system: element.system ?? 'unknown',
    material: element.material_label ?? '',
    status: element.status ?? 'candidate',
  };
  const [kind, setKind] = useState<FacadeElementKind>(initial.kind);
  const [system, setSystem] = useState<FacadeSystem>(initial.system);
  const [material, setMaterial] = useState(initial.material);
  const [status, setStatus] = useState<FacadeItemStatus>(initial.status);

  const text = material.trim();
  const materialChanged = text !== initial.material.trim();
  // Сервер не даёт обнулить материал: пустое поле - не правка, а ошибка ввода.
  const materialMissing = materialChanged && text === '';
  const patch: FacadeElementReclassifyRequest = {
    ...(kind !== initial.kind && { element_kind: kind }),
    ...(system !== initial.system && { system }),
    ...(materialChanged && { material_label: text }),
    ...(status !== initial.status && { status }),
  };
  const submit = (event: FormEvent): void => {
    event.preventDefault();
    if (!materialMissing && Object.keys(patch).length > 0) onSave(patch);
  };

  return (
    <form
      aria-label="Классификация элемента"
      onSubmit={submit}
      className="flex min-w-0 flex-col gap-[var(--s-3)]"
    >
      <FacadeSelect
        label="Класс элемента"
        value={kind}
        options={reclassifyKinds(initial.kind).map((value) => ({
          value,
          label: FACADE_KIND_LABELS[value],
        }))}
        onChange={setKind}
      />
      <FacadeSelect label="Система отделки" value={system} options={SYSTEMS} onChange={setSystem} />
      <span className="flex min-w-0 flex-col gap-[var(--s-1)] text-xs text-muted">
        <span aria-hidden="true">Материал элемента</span>
        <ClearableInput
          label="Материал элемента"
          value={material}
          aria-invalid={materialMissing}
          onChange={(event) => setMaterial(event.target.value)}
          onClear={() => setMaterial('')}
        />
        {materialMissing && (
          <span role="alert" className="text-danger">
            Укажите материал: пустым его сохранить нельзя
          </span>
        )}
      </span>
      <FacadeSelect
        label="Статус элемента"
        value={status}
        options={STATUSES}
        onChange={setStatus}
      />
      <Button
        type="submit"
        compact
        variant="primary"
        loading={saving}
        disabled={materialMissing || Object.keys(patch).length === 0}
        className="self-start max-md:h-[44px]"
      >
        Сохранить элемент
      </Button>
    </form>
  );
};

const elementLabel = (element: FacadeElementV2): string =>
  [
    FACADE_KIND_LABELS[element.element_kind],
    element.floor === null || element.floor === undefined ? null : `${element.floor} эт.`,
    element.width_mm ? `${mmOrEmpty(element.width_mm)} мм` : null,
    element.element_id,
  ]
    .filter((part) => part !== null)
    .join(' · ');

interface ICadFacadeElementFormProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly views: readonly FacadeViewRead[];
  /** Выбор общий с разметкой листа и таблицей вида. */
  readonly activeElement: IFacadeElementRef | null;
  readonly onSelectElement: (element: IFacadeElementRef | null) => void;
}

/** Ручная переклассификация элемента: класс, система, материал и статус. */
export const CadFacadeElementForm: FC<ICadFacadeElementFormProps> = ({
  projectId,
  revisionId,
  views,
  activeElement,
  onSelectElement,
}) => {
  const [chosenView, setChosenView] = useState<string | null>(null);
  const reclassify = useReclassifyFacadeElement(projectId, revisionId);
  const filled = views.filter((view) => (view.elements_v2?.length ?? 0) > 0);
  const viewId = activeElement?.viewId ?? chosenView;
  const view = filled.find((item) => item.id === viewId) ?? filled[0];
  if (view === undefined) return null;

  const elements = view.elements_v2 ?? [];
  const element =
    activeElement?.viewId === view.id
      ? elements.find((item) => item.element_id === activeElement.elementId)
      : undefined;
  const select = (next: IFacadeElementRef | null): void => {
    reclassify.reset();
    onSelectElement(next);
  };

  return (
    <section
      aria-label="Исправить элемент"
      className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]"
    >
      <h4 className="text-sm font-semibold">Исправить элемент</h4>
      <FacadeSelect
        label="Вид фасада"
        value={view.id}
        options={filled.map((item) => ({
          value: item.id,
          label: `${item.title.trim() || 'Фасад'}, стр. ${item.page_index + 1}`,
        }))}
        onChange={(id) => {
          setChosenView(id);
          select(null);
        }}
      />
      <FacadeSelect
        label="Элемент"
        value={element?.element_id ?? ''}
        options={[
          { value: '', label: 'Выберите элемент' },
          ...elements.map((item) => ({ value: item.element_id, label: elementLabel(item) })),
        ]}
        onChange={(id) => select(id === '' ? null : { viewId: view.id, elementId: id })}
      />
      {element !== undefined && (
        <ElementFields
          key={`${view.id}:${element.element_id}:${element.decided_at ?? ''}`}
          element={element}
          saving={reclassify.isPending}
          onSave={(patch) =>
            reclassify.mutate({ viewId: view.id, elementId: element.element_id, patch })
          }
        />
      )}
      {reclassify.isError && (
        <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
          Элемент не сохранён. {cadErrorText(reclassify.error)}
        </p>
      )}
    </section>
  );
};
