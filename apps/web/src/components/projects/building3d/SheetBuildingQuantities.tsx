import { Button } from '@/components/ui';
import { volumeQuantities } from '@/lib/cad/floor-quantities';
import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';
import { QuantityList } from './shell/QuantityList';

export function SheetBuildingQuantities({
  volumes,
  multiple,
}: {
  volumes: readonly ISheetVolumeState[];
  multiple: boolean;
}) {
  return (
    <>
      {' '}
      {volumes.map(({ source, volume, loading: busy, error, retry }) =>
        volume === null ? (
          // Ход загрузки назван над моделью; здесь - только отказ.
          !busy &&
          error && (
            <div
              key={source.revisionId}
              className="flex flex-wrap items-center justify-between gap-[var(--s-3)]"
            >
              <p className="text-sm text-danger [overflow-wrap:anywhere]">
                {source.name} не загружен
              </p>
              <Button onClick={() => void retry()}>Повторить</Button>
            </div>
          )
        ) : (
          <section key={source.revisionId} aria-label={source.name} className="min-w-0">
            {multiple && (
              <h3 className="text-sm font-medium [overflow-wrap:anywhere]">{source.name}</h3>
            )}
            {volumeQuantities(volume).map(({ state, rows }) => (
              <QuantityList
                key={String(state)}
                rows={rows}
                state={state}
                review={state === 'review'}
              />
            ))}
          </section>
        ),
      )}
    </>
  );
}
