'use client';
import { Button } from '@/components/ui';
import type { IWorkspaceCadMonolith } from '@/components/workspace/cad/types';
import type { useSheetScreen } from './useSheetScreen';
import type { GuideView } from './IfcWalkthrough';
import { viewportSize } from './regions';

interface Props {
  screen: ReturnType<typeof useSheetScreen>;
  mask: IWorkspaceCadMonolith;
  compact: boolean;
  busy: boolean;
  split: boolean;
  view: GuideView;
  onView: (mode: GuideView) => void;
  onTools: (element: HTMLDivElement | null) => void;
  fitTarget: () => void;
  showTarget: boolean;
}
const tap = 'min-h-11 min-w-11 shrink-0 whitespace-nowrap';
export function GuideViewport({
  screen,
  mask,
  compact,
  busy,
  split,
  view,
  onView,
  onTools,
  fitTarget,
  showTarget,
}: Props) {
  const { camera, viewportSheet, zoomPercent } = screen;
  return (
    <div className="flex min-w-0 items-center gap-1 border-t border-border px-2 text-xs max-sm:px-1">
      <div
        role="group"
        aria-label="Вид и масштаб PDF"
        className="flex min-w-0 flex-1 items-center gap-1 py-1 max-sm:gap-0"
      >
        {split && (
          <select
            className="mr-1 min-h-11 shrink-0 rounded border border-border bg-surface px-2 text-base text-text max-sm:w-[99px] max-sm:px-0"
            aria-label="Режим просмотра"
            disabled={busy}
            value={view}
            onChange={(e) => {
              onView(e.target.value as GuideView);
            }}
          >
            <option value="split">PDF + 3D</option>
            <option value="plan">PDF</option>
            <option value="3d">3D</option>
          </select>
        )}
        {(!split || view !== '3d') && (
          <>
            <Button
              className={tap}
              compact
              aria-label="Уменьшить PDF"
              disabled={!viewportSheet || busy}
              onClick={() => camera.zoomOut(viewportSize())}
            >
              −
            </Button>
            <span className="min-w-10 text-center tabular-nums max-[349px]:sr-only">
              {zoomPercent}%
            </span>
            <Button
              className={tap}
              compact
              aria-label="Увеличить PDF"
              disabled={!viewportSheet || busy}
              onClick={() => camera.zoomIn(viewportSize())}
            >
              +
            </Button>
            {!compact && (
              <>
                <Button
                  className={tap}
                  compact
                  disabled={busy || !viewportSheet}
                  onClick={fitTarget}
                >
                  {showTarget ? 'К месту' : 'Весь лист'}
                </Button>
                <Button
                  className={tap}
                  compact
                  disabled={busy}
                  aria-pressed={mask.visible}
                  onClick={() => mask.onVisibleChange(!mask.visible)}
                >
                  Контуры
                </Button>
              </>
            )}
          </>
        )}
      </div>
      <div
        ref={onTools}
        className={
          split && view !== 'plan'
            ? 'min-w-0 max-w-[52%] max-lg:[&_[data-testid=scene3d-panel]]:left-auto max-lg:[&_[data-testid=scene3d-panel]]:w-[min(94vw,360px)] max-lg:[&_[data-testid=scene3d-panel]]:max-h-[50dvh]'
            : 'hidden'
        }
      />
    </div>
  );
}
