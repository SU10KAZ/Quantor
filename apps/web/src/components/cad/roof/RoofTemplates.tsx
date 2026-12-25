'use client';

import { useState, type FC } from 'react';

import { Button, Skeleton } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import { useCadRoofTemplates, useDeleteCadRoofTemplate } from '@/lib/cad/roof-queries';

import { RoofTemplateEditor } from './RoofTemplateEditor';

interface IRoofTemplatesProps {
  projectId: string;
  canWrite: boolean;
}

/** `new` - форма нового состава; идентификатор - правка этого состава. */
type Editing = 'new' | string;

const ACTION = 'max-md:h-[44px]';

/** Составы кровли проекта: список, создание, правка, удаление с подтверждением. */
export const RoofTemplates: FC<IRoofTemplatesProps> = ({ projectId, canWrite }) => {
  const list = useCadRoofTemplates(projectId);
  const remove = useDeleteCadRoofTemplate(projectId);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const templates = list.data ?? [];

  return (
    <section aria-label="Составы кровли" className="flex min-w-0 flex-col gap-[var(--s-3)]">
      <h3 className="text-xs font-semibold">Составы</h3>
      {list.isPending && (
        <div role="status" aria-label="Загрузка составов">
          <Skeleton className="h-[20px] w-[60%]" />
        </div>
      )}
      {list.isError && (
        <div role="alert" className="flex flex-col gap-[var(--s-2)] text-xs text-danger">
          <span>Не удалось загрузить составы. {cadErrorText(list.error)}</span>
          <Button compact className={`self-start ${ACTION}`} onClick={() => void list.refetch()}>
            Повторить
          </Button>
        </div>
      )}
      {list.isSuccess && templates.length === 0 && editing === null && (
        <p className="text-xs text-muted">Составов пока нет.</p>
      )}

      {templates.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0">
          {templates.map((template) =>
            editing === template.id ? (
              <li key={template.id} className="min-w-0">
                <RoofTemplateEditor
                  projectId={projectId}
                  template={template}
                  onClose={() => setEditing(null)}
                />
              </li>
            ) : (
              <li
                key={template.id}
                className="flex min-w-0 flex-col gap-[var(--s-2)] rounded-[var(--radius-sm)] border border-border p-[var(--s-3)]"
              >
                <span className="min-w-0 text-sm break-words">{template.name}</span>
                <span className="text-xs break-words text-muted">
                  слоёв: {template.layers.length} ·{' '}
                  {template.layers.map((layer) => layer.work).join(', ')}
                </span>
                {canWrite &&
                  (confirming === template.id ? (
                    <div role="alert" className="flex flex-wrap items-center gap-[var(--s-2)]">
                      <span className="text-xs">
                        Удалить состав? У принятых участков состав снимется.
                      </span>
                      <Button
                        compact
                        variant="danger"
                        disabled={remove.isPending}
                        className={ACTION}
                        onClick={() => {
                          setError(null);
                          remove.mutate(template.id, {
                            onSuccess: () => setConfirming(null),
                            onError: (failure) => {
                              setConfirming(null);
                              setError(cadErrorText(failure));
                            },
                          });
                        }}
                      >
                        Удалить
                      </Button>
                      <Button compact className={ACTION} onClick={() => setConfirming(null)}>
                        Отмена
                      </Button>
                    </div>
                  ) : (
                    <div className="flex flex-wrap gap-[var(--s-2)]">
                      <Button
                        compact
                        variant="ghost"
                        aria-label={`Изменить состав: ${template.name}`}
                        className={ACTION}
                        onClick={() => {
                          setError(null);
                          setEditing(template.id);
                        }}
                      >
                        Изменить
                      </Button>
                      <Button
                        compact
                        variant="ghost"
                        aria-label={`Удалить состав: ${template.name}`}
                        className={ACTION}
                        onClick={() => setConfirming(template.id)}
                      >
                        Удалить
                      </Button>
                    </div>
                  ))}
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

      {canWrite && editing === 'new' && (
        <RoofTemplateEditor
          projectId={projectId}
          template={null}
          onClose={() => setEditing(null)}
        />
      )}
      {canWrite && editing === null && (
        <Button
          compact
          variant="primary"
          disabled={list.isError}
          className={`self-start ${ACTION}`}
          onClick={() => {
            setError(null);
            setEditing('new');
          }}
        >
          Новый состав
        </Button>
      )}
    </section>
  );
};
