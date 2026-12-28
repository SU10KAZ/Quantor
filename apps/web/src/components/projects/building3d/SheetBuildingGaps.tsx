import Link from 'next/link';
import type { FC } from 'react';

import { Button } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import type { ISheetNotBuilt, ISheetOmission, ISheetVolume } from '@/lib/cad/sheet-building';
import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';
import { cubicMetres, sheetName } from '@/lib/cad/sheet-building-text';

interface ISheetBuildingGapsProps {
  readonly projectId: string;
  readonly volumes: readonly ISheetVolumeState[];
  /** Открыть лист тома: номер страницы PDF с 1. */
  readonly onOpen: (page: number, revisionId: string) => void;
}

const OMITTED: Record<ISheetOmission['kind'], string> = {
  zones: 'Участки другой толщины, разница с плитой',
  beams: 'Балки',
  capitals: 'Капители',
};
const SUMMARY = 'flex min-h-11 cursor-pointer items-center gap-2 font-medium';

/** Непостроенный вид и вид, где не хватает части конструкций, считаются раздельно. */
const countText = (items: readonly ISheetNotBuilt[]): string => {
  const partial = items.filter((item) => item.partial).length;
  return [
    items.length > partial && `не построено: ${items.length - partial}`,
    partial > 0 && `частично: ${partial}`,
  ]
    .filter(Boolean)
    .join(' · ');
};

const omissionText = ({ kind, count, volumeM3, withoutVolume }: ISheetOmission): string => {
  if (kind === 'beams' && count === 0) return 'нет пропусков';
  if (count === 0) return 'на листах нет';
  if (withoutVolume === count) return `${count} шт., объём не определён`;
  const rest = withoutVolume > 0 ? `, ещё ${withoutVolume} шт. без объёма` : '';
  return `${count - withoutVolume} шт., ${cubicMetres(volumeM3)}${rest}`;
};

const shortageText = ({ storeys, gapM3 }: ISheetVolume): string => {
  const unknown = storeys.some(({ gaps }) => gaps.some((gap) => gap.volumeM3 === null));
  if (gapM3 > 0) return `${cubicMetres(gapM3)}${unknown ? ' и неизвестный остаток' : ''}`;
  return unknown ? 'объём неизвестен' : 'нет';
};

const NotBuilt: FC<{ volume: ISheetVolume; onOpen: (page: number) => void }> = ({
  volume,
  onOpen,
}) => (
  <ul aria-label="Не построено" className="grid gap-3 pb-3">
    {volume.notBuilt.map((item) => (
      <li key={item.key} className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <Button onClick={() => onOpen(item.page)}>{sheetName(item.key)}</Button>
          <span className={item.partial ? 'text-xs text-warning' : 'text-xs text-danger'}>
            {item.partial ? 'построен частично' : 'не построен'}
          </span>
        </div>
        {item.reasons.map((reason, index) => (
          <p key={index} className="mt-1 text-xs [overflow-wrap:anywhere]">
            {reason}
          </p>
        ))}
      </li>
    ))}
  </ul>
);

const NotDrawn: FC<{ volume: ISheetVolume; onOpen: (page: number) => void }> = ({
  volume,
  onOpen,
}) => (
  <div className="grid gap-2 pb-3 text-xs">
    <h3 className="text-sm font-medium">Не нарисовано</h3>
    <dl className="m-0 grid gap-1">
      {volume.omitted.map((item) => (
        <div key={item.kind} className="flex flex-wrap justify-between gap-x-3">
          <dt>{OMITTED[item.kind]}</dt>
          <dd className="tabular m-0 text-muted">{omissionText(item)}</dd>
        </div>
      ))}
      <div className="flex flex-wrap justify-between gap-x-3">
        <dt>Недостающий объём стен и колонн</dt>
        <dd className="tabular m-0 text-muted">{shortageText(volume)}</dd>
      </div>
    </dl>
    {volume.storeys
      .filter((storey) => storey.gaps.length > 0)
      .map((storey) => (
        <div key={storey.key} className="grid gap-1 border-t border-border pt-2">
          <Button className="justify-self-start" onClick={() => onOpen(storey.page)}>
            {sheetName(storey.view)} · {formatElevation(storey.topMm)}
          </Button>
          {storey.gaps.map((gap) => (
            <p key={gap.reason} className="[overflow-wrap:anywhere]">
              Стены и колонны: {gap.count} шт., не хватает{' '}
              {gap.volumeM3 === null ? 'неизвестного объёма' : cubicMetres(gap.volumeM3)}.{' '}
              {gap.reason}
            </p>
          ))}
        </div>
      ))}
  </div>
);

/** Чего в черновике нет и почему, по томам: листы и виды без тел, затем конструкции, которые не рисуются. */
export const SheetBuildingGaps: FC<ISheetBuildingGapsProps> = ({ volumes, onOpen, projectId }) => (
  <div className="divide-y divide-border">
    {volumes.map(({ source, volume, loading, error }) =>
      volume === null ? (
        <p key={source.revisionId} className="py-3 text-xs text-muted">
          {source.name}:{' '}
          {loading
            ? 'загружаем'
            : error
              ? 'том не загружен, причина — в панели «Конструкции»'
              : '—'}
        </p>
      ) : (
        <details key={source.revisionId} open={volumes.length === 1} className="group">
          <summary className={SUMMARY}>
            <IconChevronRight className="size-4 shrink-0 text-muted group-open:rotate-90" />
            <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{source.name}</span>
            <span className="text-right text-xs font-normal text-muted">
              {countText(volume.notBuilt)}
            </span>
          </summary>
          {volume.notBuilt.length > 0 ? (
            <NotBuilt volume={volume} onOpen={(page) => onOpen(page, source.revisionId)} />
          ) : (
            <p className="pb-3 text-xs text-muted">Нет исключённых видов тома.</p>
          )}
          {volume.omitted.some((item) => item.kind === 'beams' && item.count > 0) && (
            <Link
              className="inline-flex min-h-11 items-center text-sm underline underline-offset-4"
              href={`/projects/${projectId}/building3d?source=masks&list=1&revision=${encodeURIComponent(source.revisionId)}&filter=beam`}
            >
              Проверить балки на листах в 3D
            </Link>
          )}
          <NotDrawn volume={volume} onOpen={(page) => onOpen(page, source.revisionId)} />
        </details>
      ),
    )}
  </div>
);
