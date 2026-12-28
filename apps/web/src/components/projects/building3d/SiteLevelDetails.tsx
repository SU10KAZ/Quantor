import type { CadSiteLevelRead, CadSiteProbeRead } from '@quantor/api-client';

import { elevationText } from '@/lib/cad/floor-names';
import type { SheetState } from '@/lib/cad/sheet-state';

import { Button } from '@/components/ui';
import { IconPdf } from '@/components/ui/icons';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import { siteLevelName } from '@/lib/cad/mask-site';

import { modelSelect } from './model-select';
import { FloorCard } from './shell/FloorCard';

interface ISiteLevelDetailsProps {
  active: CadSiteLevelRead;
  /** Часть здания или название сборки. */
  place: string;
  state: SheetState | null;
  draft?: boolean;
  slab?: CadSiteProbeRead;
  vertical?: CadSiteProbeRead;
  peer?: CadSiteLevelRead;
  together: boolean;
  isolated: boolean;
  failed: boolean;
  top: number | null;
  onTop: (value: number | null) => void;
  /** Показать только этот уровень или вернуть остальные. */
  onIsolate: (isolated: boolean) => void;
  onPair: () => void;
  onOpen: (page: number) => void;
}

export const SiteLevelDetails = ({
  active,
  place,
  state,
  draft,
  slab,
  vertical,
  peer,
  together,
  isolated,
  failed,
  top,
  onTop,
  onIsolate,
  onPair,
  onOpen,
}: ISiteLevelDetailsProps) => {
  const checks = [...new Set([slab, vertical])];
  const candidates = vertical?.supports ?? [];
  const patches = slab?.patches?.filter((p) => p.thickness_mm !== null) ?? [];
  const elevations = [...new Set(patches.map((p) => p.top_mm))].sort((a, b) => a - b);
  const sources = [...checks, active.height_evidence];
  const pages = [...new Set(sources.flatMap((c) => c?.pages ?? []))];
  const notes = [...new Set(sources.flatMap((c) => c?.notes ?? []))];
  const pdfLink =
    'flex min-h-[var(--h-ctl)] cursor-pointer items-center gap-1 text-accent hover:underline';
  return (
    <FloorCard
      title={siteLevelName(active, !!slab?.patches?.length)}
      place={place}
      state={state}
      elevation={elevationText(top ?? active.top_mm)}
      onOpenPlan={() => onOpen(Number(active.slab_view.split('.')[0]))}
      secondary={
        !failed && (
          <Button
            variant="ghost"
            className="w-full justify-center"
            onClick={() => onIsolate(!isolated)}
          >
            {isolated ? 'Вернуть остальные этажи' : 'Только этот этаж'}
          </Button>
        )
      }
    >
      <p className="text-sm text-muted">Проба вне подсчёта: объёмов у этой модели нет</p>
      {peer && (
        <Button className="w-full" aria-pressed={together} onClick={onPair}>
          {together
            ? `Только ${active.slab_view}`
            : `Плиты вместе · ${[active.slab_view, peer.slab_view].sort().join(' + ')}`}
        </Button>
      )}
      {together && peer && (
        <p className="text-xs text-muted">
          Также показана плита {peer.slab_view} · {peer.label}
        </p>
      )}
      {elevations.length > 1 && (
        <label className="flex items-center justify-between gap-2 text-muted">
          Верх плиты
          <select
            className={modelSelect}
            value={top ?? ''}
            onChange={(e) => onTop(e.target.value === '' ? null : Number(e.target.value))}
          >
            <option value="">Все отметки</option>
            {elevations.map((value) => (
              <option key={value} value={value}>
                {formatElevation(value)} м
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="flex flex-wrap gap-x-4 empty:hidden">
        {active.vertical_view && active.vertical_view !== active.slab_view && (
          <button
            type="button"
            className={pdfLink}
            onClick={() => onOpen(Number(active.vertical_view?.split('.')[0]))}
          >
            <IconPdf /> Стены и колонны · {active.vertical_view}
          </button>
        )}
      </div>
      {draft && (
        <p className="text-xs text-muted">
          Чтобы оставить замечание к контуру, откройте план этажа.
        </p>
      )}
      {active.note && (draft || (!slab?.patches?.length && !vertical?.spans_mm?.some(Boolean))) && (
        <p className="text-xs text-muted">
          {draft && 'Исходная проверка: '}
          {active.note}
        </p>
      )}
      {!!(candidates.length || elevations.length || notes.length || pages.length) && (
        <details className="space-y-2 text-xs">
          <summary className="max-lg:py-[13px] cursor-pointer py-2 text-sm font-medium">
            Проверка и источники
          </summary>
          {!!candidates.length && (
            <p>
              Колонны: {candidates.filter((c) => c.kind === 'column').length}. Другие опоры:{' '}
              {candidates.filter((c) => c.kind === 'vertical').length}. Спорные:{' '}
              {candidates.filter((c) => c.kind === 'unresolved').length}.
            </p>
          )}
          {elevations.map((value) => (
            <div key={value} className="flex justify-between gap-3 tabular-nums">
              <span className="shrink-0">{formatElevation(value)} м</span>
              <span className="text-right">
                {[
                  ...new Set(patches.filter((p) => p.top_mm === value).map((p) => p.thickness_mm)),
                ].join(', ')}{' '}
                мм
              </span>
            </div>
          ))}
          {notes.map((text) => (
            <p key={text}>{text}</p>
          ))}
          <div className="flex flex-wrap gap-x-4">
            {pages.map((page) => (
              <button type="button" className={pdfLink} key={page} onClick={() => onOpen(page)}>
                PDF {page}
              </button>
            ))}
          </div>
        </details>
      )}
    </FloorCard>
  );
};
