'use client';

import { useState, type FC } from 'react';

import { WetConfirm } from '@/components/cad/wet/WetConfirm';
import { BASIS_LABELS } from '@/components/cad/wet/wet-texts';
import { Button, Skeleton } from '@/components/ui';
import { wetErrorText } from '@/lib/cad/errors';
import { useUndergroundTemplates } from '@/lib/cad/underground-queries';
import { formatNumber } from '@/lib/cad/view-format';
import { useDeleteWaterproofingTemplate } from '@/lib/cad/wet-queries';

import { UndergroundTemplateEditor } from './UndergroundTemplateEditor';

interface ITemplatesProps {
  readonly projectId: string;
  readonly canWrite: boolean;
}

/** Составы подземной гидроизоляции проекта. */
export const UndergroundTemplates: FC<ITemplatesProps> = ({ projectId, canWrite }) => {
  const list = useUndergroundTemplates(projectId);
  const remove = useDeleteWaterproofingTemplate(projectId);
  /** Открытая форма: `null` в `id` - новый состав. */
  const [editing, setEditing] = useState<{ readonly id: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const templates = list.data ?? [];
  const close = () => setEditing(null);
  const edit = (id: string | null) => {
    setError(null);
    setEditing({ id });
  };

  return (
    <section
      aria-label="Составы"
      className="flex min-w-0 flex-col gap-[var(--s-3)] border-t border-border px-[var(--s-5)] py-[var(--s-4)] md:px-[var(--s-6)]"
    >
      <h3 className="text-sm font-semibold">Составы</h3>
      {list.isPending && (
        <div role="status" aria-label="Загрузка составов">
          <Skeleton className="h-[20px] w-[60%]" />
        </div>
      )}
      {list.isError && (
        <div role="alert" className="flex flex-col gap-[var(--s-2)] text-xs text-danger">
          <span>Не удалось загрузить составы. {wetErrorText(list.error)}</span>
          <Button className="self-start max-md:h-[44px]" onClick={() => void list.refetch()}>
            Повторить
          </Button>
        </div>
      )}
      {list.isSuccess && templates.length === 0 && editing === null && (
        <p className="text-xs text-muted">
          Составов пока нет. Без состава участок входит в итог, но не попадает в ВОР.
        </p>
      )}
      {templates.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-3)] p-0">
          {templates.map((template) =>
            canWrite && editing?.id === template.id ? (
              <li key={template.id} className="min-w-0">
                <UndergroundTemplateEditor
                  projectId={projectId}
                  template={template}
                  onClose={close}
                />
              </li>
            ) : (
              <li
                key={template.id}
                aria-label={template.name}
                className="flex min-w-0 flex-col gap-[var(--s-1)] rounded-[var(--radius-sm)] border border-border p-[var(--s-4)] text-xs [overflow-wrap:anywhere]"
              >
                <span className="text-sm font-medium">{template.name}</span>
                <span>
                  {template.work}: {template.material}
                </span>
                <span className="text-muted">
                  слоёв: {template.coats}
                  {template.thickness_mm !== null &&
                    ` · толщина ${formatNumber(template.thickness_mm, 1, 'мм')}`}{' '}
                  · {BASIS_LABELS[template.basis].toLowerCase()}
                </span>
                {canWrite && (
                  <div className="flex flex-wrap items-center gap-[var(--s-2)]">
                    <Button
                      compact
                      variant="ghost"
                      aria-label={`Изменить состав: ${template.name}`}
                      className="max-md:h-[44px]"
                      disabled={editing !== null}
                      onClick={() => edit(template.id)}
                    >
                      Изменить
                    </Button>
                    <WetConfirm
                      action="Удалить"
                      label={`Удалить состав: ${template.name}`}
                      question="Удалить состав? Участки с ним останутся без состава."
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
      {canWrite && editing !== null && editing.id === null && (
        <UndergroundTemplateEditor projectId={projectId} template={null} onClose={close} />
      )}
      {canWrite && editing === null && (
        <Button
          className="self-start max-md:h-[44px]"
          disabled={!list.isSuccess}
          onClick={() => edit(null)}
        >
          Новый состав
        </Button>
      )}
    </section>
  );
};
