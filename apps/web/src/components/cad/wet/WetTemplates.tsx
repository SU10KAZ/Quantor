'use client';

import { useState, type FC } from 'react';

import type { CadWaterproofingTemplateRead } from '@quantor/api-client';

import { Button, Skeleton } from '@/components/ui';
import { wetErrorText } from '@/lib/cad/errors';
import { formatNumber } from '@/lib/cad/view-format';
import { useDeleteWaterproofingTemplate, useWaterproofingTemplates } from '@/lib/cad/wet-queries';

import { WetConfirm } from './WetConfirm';
import { WetTemplateEditor } from './WetTemplateEditor';
import {
  BASIS_LABELS,
  CLASS_LABELS,
  OWNER_LABELS,
  type RoomOwner,
  type WetRoomClass,
} from './wet-texts';

/** Открытая форма: правка состава или новый, под вид и владельца из группы помещений. */
export type WetTemplateEditing =
  | { readonly id: string }
  | {
      readonly id: null;
      readonly preset: { readonly roomClass: WetRoomClass; readonly owner: RoomOwner } | null;
    };

interface IWetTemplatesProps {
  projectId: string;
  canWrite: boolean;
  editing: WetTemplateEditing | null;
  onEdit: (editing: WetTemplateEditing | null) => void;
}

const numbersText = (template: CadWaterproofingTemplateRead): string =>
  [
    `слоёв: ${template.coats}`,
    ...(template.thickness_mm === null
      ? []
      : [`толщина ${formatNumber(template.thickness_mm, 1, 'мм')}`]),
    template.upstand_mm === 0
      ? 'на стены не заводится'
      : `завод на стены ${formatNumber(template.upstand_mm, 0, 'мм')}`,
  ].join(' · ');

/** Составы гидроизоляции проекта: общие для всех листов. */
export const WetTemplates: FC<IWetTemplatesProps> = ({ projectId, canWrite, editing, onEdit }) => {
  const list = useWaterproofingTemplates(projectId);
  const remove = useDeleteWaterproofingTemplate(projectId);
  const [error, setError] = useState<string | null>(null);
  const templates = list.data ?? [];
  const close = () => onEdit(null);

  return (
    <section
      aria-label="Составы гидроизоляции"
      className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border pt-[var(--s-4)]"
    >
      <h3 className="text-sm font-semibold">Составы проекта</h3>
      {list.isPending && (
        <div role="status" aria-label="Загрузка составов">
          <Skeleton className="h-[20px] w-[60%]" />
        </div>
      )}
      {list.isError && (
        <div role="alert" className="flex flex-col gap-[var(--s-2)] text-xs text-danger">
          <span>
            Не удалось загрузить составы, принимать помещения пока нельзя.{' '}
            {wetErrorText(list.error)}
          </span>
          <Button
            compact
            className="self-start max-md:h-[44px]"
            onClick={() => void list.refetch()}
          >
            Повторить
          </Button>
        </div>
      )}
      {list.isSuccess && templates.length === 0 && editing === null && (
        <p className="text-xs text-muted">Составов пока нет.</p>
      )}

      {templates.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0">
          {templates.map((template) =>
            canWrite && editing?.id === template.id ? (
              <li key={template.id} className="min-w-0">
                <WetTemplateEditor projectId={projectId} template={template} onClose={close} />
              </li>
            ) : (
              <li
                key={template.id}
                aria-label={template.name}
                className="flex min-w-0 flex-col gap-[var(--s-1)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)] text-xs [overflow-wrap:anywhere]"
              >
                <span className="text-sm font-medium">{template.name}</span>
                <span>
                  {template.work}: {template.material}
                </span>
                <span>{numbersText(template)}</span>
                <span className="text-muted">
                  {BASIS_LABELS[template.basis]} ·{' '}
                  {template.room_classes.map((item) => CLASS_LABELS[item].toLowerCase()).join(', ')}{' '}
                  · {template.owners.map((item) => OWNER_LABELS[item]).join(', ')}
                </span>
                {canWrite && (
                  <div className="flex flex-wrap items-center gap-[var(--s-2)]">
                    <Button
                      compact
                      variant="ghost"
                      aria-label={`Изменить состав: ${template.name}`}
                      className="max-md:h-[44px]"
                      disabled={editing !== null}
                      onClick={() => {
                        setError(null);
                        onEdit({ id: template.id });
                      }}
                    >
                      Изменить
                    </Button>
                    <WetConfirm
                      action="Удалить"
                      label={`Удалить состав: ${template.name}`}
                      question="Удалить состав? Помещения с ним выйдут из итога."
                      disabled={remove.isPending || editing !== null}
                      onConfirm={() => {
                        setError(null);
                        remove.mutate(template.id, {
                          onError: (failure) => setError(wetErrorText(failure)),
                        });
                      }}
                    />
                  </div>
                )}
              </li>
            ),
          )}
        </ul>
      )}

      {error !== null && (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}

      {canWrite && editing?.id === null && (
        <WetTemplateEditor
          projectId={projectId}
          template={null}
          preset={editing.preset}
          onClose={close}
        />
      )}
      {canWrite && editing === null && (
        <Button
          compact
          className="self-start max-md:h-[44px]"
          disabled={!list.isSuccess}
          onClick={() => {
            setError(null);
            onEdit({ id: null, preset: null });
          }}
        >
          Новый состав
        </Button>
      )}
    </section>
  );
};
