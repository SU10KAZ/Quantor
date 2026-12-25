'use client';

import { cx } from '@quantor/ui';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { SourceLens } from '@/components/viewer/SourceLens';
import { usePageRaster } from '@/components/viewer/usePageRaster';
import { useViewportInput } from '@/components/viewer/useViewportInput';
import { useViewportLayers } from '@/components/viewer/useViewportLayers';
import type { RenderBackend } from '@/lib/viewer/backend';
import type { Camera, CameraState } from '@/lib/viewer/camera';
import { decideFit, isMeasurable, keepsView, type IHostSize } from '@/lib/viewer/fit-gate';
import { GestureSettle } from '@/lib/viewer/gesture-settle';
import { isWholeSheetVisible, reframeSheet } from '@/lib/viewer/reframe';
import { withMaskReview, type MaskMode } from '@/lib/viewer/mask-review';
import type { OverlayRegion } from '@/lib/viewer/overlay';
import type { ScaleDraft } from '@/lib/viewer/scale-draft';
import type { OverlayMeasurement } from '@/lib/viewer/measurement-overlay';
import { ShapeIndex } from '@/lib/viewer/shape-index';
import type { ToolController } from '@/lib/viewer/tool-controller';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

/** Инструменты, которые понимает холст. Остальные живут выше и сюда не доходят. */
export type ViewportTool = 'pointer' | 'pan' | 'scale';

/**
 * Холст рабочей области: страница документа и слои наложения.
 *
 * Страница — растры pdf.js в стопке, которая двигается CSS-преобразованием: весь лист, пока он
 * укладывается в предел пикселей, выше — подложка и резкая часть по видимой области
 * (`usePageRaster`, ADR-0025). Слои областей, черновика масштаба и измерений — холсты размером
 * с область просмотра поверх стопки; на кадре камеры их пиксели сдвигаются, а дорисовываются
 * только открывшиеся полосы (`useViewportLayers`). До Stage 2B слои лежали в стопке во весь
 * лист: на A1 при 266 % это 64 Мп на каждый, и панорама упиралась в их композитирование.
 *
 * Панорамирование и зум идут мимо состояния React: камера хранит трансформацию, а этот
 * компонент подписан на неё и двигает стопку стилями. Через состояние React каждое движение
 * мыши перерисовывало бы панели и список областей (ADR-0004).
 */

/**
 * Страница, готовая к отрисовке.
 *
 * Размер — в единицах документа при масштабе 1, то есть ровно то, что вернул отрисовщик.
 * Поворота здесь нет намеренно: pdf.js применяет `/Rotate` сам, и координаты областей
 * записаны в той же конечной системе.
 */
export interface ViewportSheet {
  readonly pageIndex: number;
  readonly width: number;
  readonly height: number;
}

interface IDrawingViewportProps {
  backend: RenderBackend | null;
  /** Документ листа: вид сохраняется только между листами одного документа. */
  documentKey?: string | null;
  sheet: ViewportSheet | null;
  regions: readonly OverlayRegion[];
  hiddenTypes: ReadonlySet<string>;
  overlayVisible: boolean;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  camera: Camera;
  tool: ViewportTool;
  /**
   * Черновик калибровки. Приходит снаружи, потому что подтверждать его будет рабочая
   * область: холст только рисует и ставит точки.
   */
  scaleDraft?: ScaleDraft | null;
  /** Сохранённые измерения текущего листа. */
  measurements?: readonly OverlayMeasurement[];
  /** Контроллер инструментов обмера. Приходит снаружи: холст рисует и шлёт события. */
  tools?: ToolController | null;
  /** Цвета строк обмера по ключу палитры. */
  measurementColors?: Readonly<Record<string, string>>;
  /**
   * Дополнительный слой наложения поверх остальных (CAD-просмотр). Тот же протокол, что у
   * слоёв рабочей области: рисовальщик получает размещение листа и полосы панорамы. Новый
   * объект перерисовывает слой целиком; `null` - слоя нет.
   */
  extraPainter?: LayerPainter | null;
  /**
   * Непрозрачность подложки PDF, 0-1 (по умолчанию 1). Ставится CSS-свойством на стопку страницы:
   * ни перерисовки растра, ни слоёв, ни кадров камеры значение не требует.
   */
  pageOpacity?: number;
  /**
   * Область делится с 3D (режим «Рядом»). Смена значения меняет размер области осознанно: лист,
   * видный целиком, вписывается заново, приближенное место остаётся в середине.
   */
  shared?: boolean;
  /**
   * Узкая раскладка: инструментов нет, лист двигают любым указателем, видный целиком лист
   * вписывается заново, а место листа держится за область, а не за экран - строка над чертежом
   * появляется и исчезает, и переход к месту промахивался бы на её высоту.
   */
  compact?: boolean;
  onViewChange?: (state: CameraState) => void;
  onError?: (code: string) => void;
  /** Растр листа поставлен: ошибка отрисовки, о которой сообщал `onError`, больше не актуальна. */
  onRendered?: () => void;
}

/** Холст слоя перекрывает область просмотра, а не лист; сдвигается от левого верхнего угла. */
/** Лупа ходит за курсором, «H» нажимают на клавиатуре: на касании ни того, ни другого нет. */
const NO_HOVER_HIDDEN = '[@media(hover:none)]:hidden';

const LAYER_CLASS = 'pointer-events-none absolute top-0 left-0 origin-top-left';

/**
 * Пауза после последнего изменения вида, после которой жест считается затихшим: недостающий
 * растр листа рисуется, растянутые зумом слои перерисовываются резкими.
 */
const SETTLE_DELAY_MS = 180;

// Общие пустые значения: новый объект на каждый рендер пересоздавал бы функции отрисовки.
const NO_MEASUREMENTS: readonly OverlayMeasurement[] = [];
const NO_COLORS: Readonly<Record<string, string>> = {};

export const DrawingViewport = ({
  backend,
  documentKey = null,
  sheet,
  regions,
  hiddenTypes,
  overlayVisible,
  selectedId,
  onSelect,
  camera,
  tool,
  scaleDraft = null,
  measurements = NO_MEASUREMENTS,
  tools = null,
  measurementColors = NO_COLORS,
  extraPainter = null,
  pageOpacity = 1,
  shared: beside = false,
  compact = false,
  onViewChange,
  onError,
  onRendered,
}: IDrawingViewportProps) => {
  const shared = beside || compact;
  const host = useRef<HTMLDivElement>(null);
  const stack = useRef<HTMLDivElement>(null);
  // Растры страницы живут внутри этого контейнера и меняются целиком после каждой отрисовки,
  // поэтому управляются императивно, а не React: см. `usePageRaster`.
  const pageHost = useRef<HTMLDivElement>(null);
  // Слои — отдельные холсты: `Region` — свидетельство распознавалки, черновик масштаба и
  // измерение — намерение человека, и смешивать их нельзя (ADR-0015).
  const overlayCanvas = useRef<HTMLCanvasElement>(null);
  const scaleCanvas = useRef<HTMLCanvasElement>(null);
  const measurementCanvas = useRef<HTMLCanvasElement>(null);
  const extraCanvas = useRef<HTMLCanvasElement>(null);
  const [lens, setLens] = useState(false);
  const [peek, setPeek] = useState(false);
  const [mode, setMode] = useState<MaskMode | 'source'>('fill');
  const [thin, setThin] = useState(false);
  const [masks, setMasks] = useState(false);
  const source = peek || (extraPainter && mode === 'source');
  const opacity = source ? 1 : pageOpacity;
  const selectedMode =
    (mode === 'differences' && !extraPainter?.hasDifferences) || (mode === 'outline' && !masks)
      ? 'fill'
      : mode;
  const reviewedPainter = useMemo(() => {
    if (!extraPainter) return null;
    return withMaskReview(
      extraPainter,
      {
        thin,
        mode: selectedMode === 'source' ? 'fill' : selectedMode,
      },
      setMasks,
    );
  }, [extraPainter, thin, selectedMode]);

  useEffect(() => {
    const down = (event: KeyboardEvent) => {
      if (
        event.code !== 'KeyH' ||
        event.repeat ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        event.defaultPrevented ||
        event.isComposing
      )
        return;
      if (
        event.target instanceof HTMLElement &&
        !event.target.closest('[data-viewport-review]') &&
        (event.target.isContentEditable ||
          event.target.closest('input, textarea, select, [role="textbox"]'))
      )
        return;
      setPeek(true);
    };
    const reset = () => setPeek(false);
    const up = (event: KeyboardEvent) => {
      if (event.code === 'KeyH') reset();
    };
    document.addEventListener('keydown', down);
    document.addEventListener('keyup', up);
    window.addEventListener('blur', reset);
    return () => {
      document.removeEventListener('keydown', down);
      document.removeEventListener('keyup', up);
      window.removeEventListener('blur', reset);
    };
  }, []);

  // Состояние камеры и наведения читается обработчиками кадра, поэтому живёт в ссылках:
  // класть его в состояние React значило бы перерисовывать дерево на каждом кадре.
  const cameraState = useRef<CameraState>(camera.getState());
  const hovered = useRef<string | null>(null);
  // Пространственный индекс измерений (промт 04). Один на холст: отсечение и попадание
  // синхронизируют его со списком сами, в момент обращения, а не при рендере.
  const [measurementIndex] = useState(() => new ShapeIndex<OverlayMeasurement>());

  // Обработчики родителя приходят стрелками и пересоздаются на каждый рендер. Держим их
  // в ссылках, чтобы подписки на камеру не пересоздавались вместе с ними.
  const viewChanged = useRef(onViewChange);
  const failed = useRef(onError);

  useEffect(() => {
    viewChanged.current = onViewChange;
    failed.current = onError;
  }, [onViewChange, onError]);

  // Лист приходит объектом и пересоздаётся вместе с рендером родителя. Всё, что
  // перезапускает отрисовку, зависит от значений, а не от ссылки: иначе холст обрывал
  // собственную задачу на каждый рендер и не дорисовывал страницу никогда.
  const pageIndex = sheet?.pageIndex ?? null;
  const pageWidth = sheet?.width ?? null;
  const pageHeight = sheet?.height ?? null;

  const page = useMemo(
    () =>
      pageIndex !== null && pageWidth !== null && pageHeight !== null
        ? { pageIndex, width: pageWidth, height: pageHeight }
        : null,
    [pageIndex, pageWidth, pageHeight],
  );

  // Стопка страницы двигается императивно, поэтому и непрозрачность - императивно, мимо React.
  useEffect(() => {
    const element = stack.current;
    if (!element) return;
    if (opacity >= 1) element.style.removeProperty('opacity');
    else element.style.opacity = String(Math.max(opacity, 0));
  }, [opacity]);

  const reportError = useCallback((code: string) => failed.current?.(code), []);

  const { rendering, placeStack, settleRaster } = usePageRaster({
    backend,
    page,
    cameraRef: cameraState,
    hostRef: host,
    stackRef: stack,
    pageHostRef: pageHost,
    onError: reportError,
    onRendered,
  });

  const { followCamera, settleLayers, paintRegions } = useViewportLayers(
    {
      hostRef: host,
      regionsRef: overlayCanvas,
      scaleRef: scaleCanvas,
      measurementsRef: measurementCanvas,
      extraRef: extraCanvas,
    },
    {
      page,
      cameraRef: cameraState,
      hoveredRef: hovered,
      regions,
      hiddenTypes,
      overlayVisible,
      selectedId,
      scaleDraft,
      tools,
      measurements,
      measurementIndex,
      measurementColors,
      extraPainter: reviewedPainter,
    },
  );

  /**
   * Двигает стопку страницы и догоняет камеру слоями. Вызывается на каждом кадре камеры.
   *
   * Слои не едут вместе со стопкой, а считаются по той же камере: так они не отстают от листа
   * ни при панораме, ни после перерисовки страницы в новом масштабе.
   */
  const applyCamera = useCallback(
    (state: CameraState) => {
      cameraState.current = state;
      placeStack(state);
      followCamera(state);
      viewChanged.current?.(state);
    },
    [placeStack, followCamera],
  );

  useEffect(() => {
    applyCamera(camera.getState());
    return camera.subscribe(applyCamera);
  }, [camera, applyCamera]);

  // Актуальный applyCamera для наблюдателя размера: сам наблюдатель от него не зависит,
  // иначе каждая новая функция заново вписывала бы лист.
  const applyCameraRef = useRef(applyCamera);
  useEffect(() => {
    applyCameraRef.current = applyCamera;
  }, [applyCamera]);

  // Жест затих — растянутые зумом слои перерисовываются резкими, а лист получает недостающий
  // растр. Одно определение затихания на оба: слои и лист резкость набирают вместе.
  //
  // Подписка зависит только от камеры и стабильных функций: обработчики, пересоздаваемые на
  // каждый рендер, сбрасывали бы отсчёт раньше, чем жест затихнет.
  useEffect(() => {
    const settle = new GestureSettle(SETTLE_DELAY_MS, () => {
      settleLayers();
      settleRaster();
    });
    const unsubscribe = camera.subscribe(() => settle.change());
    return () => {
      settle.dispose();
      unsubscribe();
    };
  }, [camera, settleLayers, settleRaster]);

  const fitted = useRef<{ readonly key: string | null; readonly content: IHostSize } | null>(null);
  // Место области на экране живёт дольше листа: при смене листа строка над чертежом пропадает и
  // возвращается, и оба сдвига должны погасить друг друга.
  const place = useRef({ left: 0, top: 0 });
  // Размер области, под который стоит нынешний вид; `null` - лист ещё не вписан.
  const seenSize = useRef<IHostSize | null>(null);
  const sharedBefore = useRef(shared);
  const compactRef = useRef(compact);
  useLayoutEffect(() => {
    compactRef.current = compact;
  }, [compact]);

  // Вписываем лист только при его смене и только если он другого размера. Изменение размера области (панели слева и справа)
  // вид не сбрасывает: лист остаётся на том же месте экрана, область лишь открывает или
  // закрывает края. Сдвиг левой кромки области компенсируется смещением камеры; холсты
  // слоёв под новый размер подгоняет принудительный кадр камеры.
  useEffect(() => {
    const element = host.current;
    if (!element || !page) return;

    const content = { width: page.width, height: page.height };
    const hostSize = (): IHostSize => ({
      width: element.clientWidth,
      height: element.clientHeight,
    });

    const previous = fitted.current?.key === documentKey ? fitted.current.content : null;
    // Скрытая область (`hidden lg:flex` на узком окне) даёт размер 0x0: вписка при нём дала бы
    // минимальный масштаб. Откладываем её до первого ненулевого размера.
    let fitPending = !isMeasurable(hostSize()) || !keepsView(previous, content);
    const fitIfReady = (): boolean => {
      const size = hostSize();
      if (decideFit(size, fitPending) !== 'fit') return false;
      camera.fitPage(content, size);
      fitPending = false;
      fitted.current = { key: documentKey, content };
      const rect = element.getBoundingClientRect();
      place.current = { left: rect.left, top: rect.top };
      seenSize.current = size;
      return true;
    };
    fitIfReady();

    const keepPlace = () => {
      if (fitPending) {
        if (!fitIfReady()) return;
        applyCameraRef.current(camera.getState());
        return;
      }
      const rect = element.getBoundingClientRect();
      const deltaX = place.current.left - rect.left;
      const deltaY = place.current.top - rect.top;
      place.current = { left: rect.left, top: rect.top };
      const whole =
        seenSize.current !== null && isWholeSheetVisible(camera, content, seenSize.current);
      if (!compactRef.current && (deltaX !== 0 || deltaY !== 0)) camera.panBy(deltaX, deltaY);
      // Половина экрана мала: если строка над чертежом подросла и срезала лист, вписываем его снова.
      const after = hostSize();
      seenSize.current = after;
      // На узком экране вписываем всегда: после закрытия панели лист снова занимает всё место.
      const cut = !isWholeSheetVisible(camera, content, after);
      if (whole && (compactRef.current || (sharedBefore.current && cut))) {
        camera.fitPage(content, after);
      }
      applyCameraRef.current(camera.getState());
    };

    const observer = new ResizeObserver(keepPlace);
    observer.observe(element);
    return () => observer.disconnect();
  }, [page, camera, documentKey]);

  // До наблюдателя размера: он увидит уже новое место и сдвигать лист не станет.
  useLayoutEffect(() => {
    if (sharedBefore.current === shared) return;
    sharedBefore.current = shared;
    const element = host.current;
    if (!element || !page || !seenSize.current) return;
    const size = { width: element.clientWidth, height: element.clientHeight };
    if (!isMeasurable(size)) return;
    reframeSheet(camera, page, seenSize.current, size);
    seenSize.current = size;
    const rect = element.getBoundingClientRect();
    place.current = { left: rect.left, top: rect.top };
  }, [shared, page, camera]);

  const { handlers, panning, measuring } = useViewportInput({
    hostRef: host,
    camera,
    cameraStateRef: cameraState,
    hoveredRef: hovered,
    page,
    regions,
    hiddenTypes,
    overlayVisible,
    measurements,
    measurementIndex,
    tools,
    scaleDraft,
    tool,
    dragPan: compact,
    onSelect,
    paintRegions,
  });

  return (
    <div
      ref={host}
      {...handlers}
      data-testid="viewport"
      className={cx(
        // Жесты касания ведёт сам просмотрщик: без touch-none браузер прокручивал бы страницу.
        'relative h-full w-full touch-none overflow-hidden bg-canvas-well select-none',
        panning
          ? 'cursor-grab'
          : measuring
            ? 'cursor-crosshair'
            : 'cursor-default data-[hover=region]:cursor-pointer',
      )}
    >
      <div
        ref={stack}
        className="pointer-events-none absolute top-0 left-0 origin-top-left will-change-transform"
      >
        <div ref={pageHost} />
      </div>
      <canvas
        ref={overlayCanvas}
        data-testid="regions-layer"
        className={cx(LAYER_CLASS, (!overlayVisible || source) && 'opacity-0')}
      />
      <canvas
        ref={scaleCanvas}
        data-testid="scale-layer"
        className={cx(LAYER_CLASS, (!measuring || source) && 'hidden')}
      />
      <canvas
        ref={measurementCanvas}
        data-testid="measurement-layer"
        className={cx(LAYER_CLASS, (!tools || source) && 'hidden')}
      />
      <canvas
        ref={extraCanvas}
        data-testid="extra-layer"
        className={cx(LAYER_CLASS, (!extraPainter || source) && 'hidden')}
      />

      {backend && page && lens && (
        <SourceLens backend={backend} camera={camera} page={page} host={host} />
      )}
      {page && (backend || extraPainter) && (
        <div
          data-viewport-review=""
          className={cx(
            'absolute bottom-12 left-2 flex max-w-full flex-wrap items-center gap-2 rounded bg-surface px-2 py-1 text-micro shadow',
            !extraPainter && NO_HOVER_HIDDEN,
          )}
          onPointerDown={(event) => event.stopPropagation()}
          onPointerMove={(event) => event.stopPropagation()}
          onPointerUp={(event) => event.stopPropagation()}
          onWheel={(event) => event.stopPropagation()}
        >
          {extraPainter && (
            <select
              aria-label="Режим проверки"
              value={selectedMode}
              onChange={(event) => setMode(event.target.value as MaskMode | 'source')}
            >
              <option value="source">Исходник</option>
              {masks && <option value="outline">Только контуры</option>}
              <option value="fill">{masks ? 'Заливка' : 'Наложения'}</option>
              {extraPainter.hasDifferences && <option value="differences">Различия</option>}
            </select>
          )}
          {extraPainter && masks && (
            <label>
              <input
                type="checkbox"
                checked={thin}
                onChange={(event) => setThin(event.target.checked)}
              />{' '}
              Тонкие линии
            </label>
          )}
          {backend && (
            <label className={NO_HOVER_HIDDEN}>
              <input
                type="checkbox"
                checked={lens}
                onChange={(event) => setLens(event.target.checked)}
              />{' '}
              Лупа PDF ×3
            </label>
          )}
          <span title="Удерживайте H, чтобы скрыть наложения" className={NO_HOVER_HIDDEN}>
            H — исходник
          </span>
        </div>
      )}

      {rendering && (
        <span
          role="status"
          className="absolute top-[var(--s-4)] right-[var(--s-4)] rounded-[var(--radius-sm)] bg-surface px-[var(--s-4)] py-[var(--s-2)] text-micro text-muted"
        >
          {rendering === 'preview' ? 'Подложка · уточняю PDF…' : 'отрисовка…'}
        </span>
      )}
    </div>
  );
};
