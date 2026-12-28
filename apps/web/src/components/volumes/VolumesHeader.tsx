import type { FC } from 'react';

import { Button, SegmentedControl } from '@/components/ui';
import type { PrimaryAction } from '@/lib/volumes/table-model';

export type VolumesView = 'constructions' | 'floors' | 'vor';

const VIEWS: readonly { readonly value: VolumesView; readonly label: string }[] = [
  { value: 'constructions', label: 'По конструкциям' },
  { value: 'floors', label: 'По этажам' },
  { value: 'vor', label: 'Связь с ВОР' },
];

interface IVolumesHeaderProps {
  readonly view: VolumesView;
  readonly primary: PrimaryAction | null;
  /** `null` - ещё не известно, загружен ли ВОР. */
  readonly hasVor: boolean | null;
  readonly canUpload: boolean;
  readonly exporting: boolean;
  readonly onView: (view: VolumesView) => void;
  readonly onUpload: () => void;
  readonly onExport: () => void;
}

/** Заголовок, вид таблицы и действия. Главная кнопка одна; без права загрузки кнопок ВОР нет. */
export const VolumesHeader: FC<IVolumesHeaderProps> = ({
  view,
  primary,
  hasVor,
  canUpload,
  exporting,
  onView,
  onUpload,
  onExport,
}) => (
  <header className="flex flex-wrap items-center gap-x-[var(--s-5)] gap-y-[var(--s-4)]">
    <h1 className="m-0 mr-auto text-xl font-semibold md:text-[28px] md:leading-tight">Объёмы</h1>
    <SegmentedControl<VolumesView>
      label="Вид объёмов"
      value={view}
      options={VIEWS}
      onChange={onView}
      className="bg-surface-muted max-md:order-last max-md:w-full max-md:[&>button]:flex-1 max-md:[&>button]:px-[var(--s-2)]"
    />
    {canUpload && hasVor !== null && (
      <div className="flex flex-wrap gap-[var(--s-4)]">
        <Button
          variant={primary === 'upload' ? 'primary' : 'default'}
          onClick={onUpload}
          className="max-md:min-h-[44px]"
        >
          {hasVor ? 'Заменить ВОР' : 'Загрузить ВОР'}
        </Button>
        {hasVor && (
          <Button
            variant={primary === 'export' ? 'primary' : 'default'}
            loading={exporting}
            onClick={onExport}
            className="max-md:min-h-[44px]"
          >
            Скачать Excel
          </Button>
        )}
      </div>
    )}
  </header>
);
