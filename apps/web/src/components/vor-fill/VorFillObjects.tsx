import type { VorObjectRead } from '@quantor/api-client';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import { OBJECT_KIND_LABELS, objectQuantitiesText } from '@/lib/vor-fill/format';

import { SheetLinks } from './SheetLinks';

/** Объекты Quantor: «нет в ВОР» (без связи) или все объекты проекта; «Связать» открывает выбор строк. */

interface IObjectsProps {
  readonly projectId: string;
  readonly objects: readonly VorObjectRead[];
  readonly canLink: boolean;
  readonly emptyText: string;
  readonly onLink: (object: VorObjectRead) => void;
  /** Открыть трассировку объекта; без обработчика кнопки нет. */
  readonly onTrace?: (object: VorObjectRead) => void;
}

export const VorFillObjects: FC<IObjectsProps> = ({
  projectId,
  objects,
  canLink,
  emptyText,
  onLink,
  onTrace,
}) => {
  if (objects.length === 0) return <p className="m-0 text-sm text-muted">{emptyText}</p>;
  return (
    <ul className="m-0 flex list-none flex-col p-0">
      {objects.map((object) => (
        <li
          key={object.group_key}
          className="flex flex-wrap items-center gap-[var(--s-3)] border-t border-border py-[var(--s-2)] first:border-t-0"
        >
          <span className="min-w-0 flex-1 basis-[240px] text-sm [overflow-wrap:anywhere]">
            <span className="text-text">{object.title}</span>
            <span className="block text-muted">
              {OBJECT_KIND_LABELS[object.kind]} · {objectQuantitiesText(object)} · листов:{' '}
              {object.sources.length}
            </span>
            {object.note && <span className="block text-muted">{object.note}</span>}
            <SheetLinks
              projectId={projectId}
              sources={object.sources}
              groupFor={() => object.group_key}
            />
          </span>
          {onTrace && (
            <Button
              compact
              variant="ghost"
              aria-label={`Трассировка: ${object.title}`}
              onClick={() => onTrace(object)}
            >
              Трассировка
            </Button>
          )}
          {canLink && (
            <Button compact onClick={() => onLink(object)}>
              Связать с ВОР
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
};
