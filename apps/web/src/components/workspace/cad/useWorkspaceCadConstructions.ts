'use client';

import type { CadConstructionProps, CadSheetLevelsWrite } from '@quantor/api-client';
import { useMemo, useState } from 'react';

import { cadErrorText } from '@/lib/cad/errors';
import {
  CAD_CONSTRUCTIONS_VISIBLE_KEY,
  buildConstructionIndex,
  buildShapes,
  doorsOf,
  groupIds,
  groupKeyOf,
  sameGroupIds,
  vorGroupKeyOf,
} from '@/lib/cad/constructions';
import {
  isWallsActive,
  latestWallsFailure,
  latestWallsStatus,
  useBulkConstructionProps,
  useCadConstructions,
  useRebuildCadWallsByRemarks,
  useRecomputeCadWalls,
  useReconvertCadViewByRemarks,
  useSaveConstructionProps,
  useSaveSheetLevels,
  WALLS_BUSY,
  WALLS_NOT_READY,
  wallsJobStatus,
} from '@/lib/cad/constructions-queries';
import {
  readConstructionColors,
  type IConstructionPaintData,
} from '@/lib/cad/constructions-painter';
import type { ICadFrame } from '@/lib/cad/frame';
import {
  monolithPaintedByShapes,
  withoutHiddenCategories,
  type CadLayerCategory,
} from '@/lib/cad/layer-categories';
import { useCadRemarksList } from '@/lib/cad/queries';
import {
  cameraForBbox,
  countRebuildRemarks,
  countReconvertRemarks,
  type BboxPt,
  type IRemarkBinding,
} from '@/lib/cad/remarks';
import { useStoredBoolean } from '@/lib/cad/useStoredBoolean';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import { extractCode } from '@/lib/errors';
import { useTheme } from '@/lib/theme';
import type { Camera, Viewport } from '@/lib/viewer/camera';
import type { NormalizedBounds } from '@/lib/viewer/spatial-index';

import { CARD_DRAFT, runUnguarded, type GuardDrafts } from './cad-drafts';

import type {
  IWorkspaceCadConstructionCard,
  IWorkspaceCadConstructionPicker,
  IWorkspaceCadConstructions,
} from './types';
import { useCadGroupFocus } from './useCadGroupFocus';
import { useWorkspaceCadVor } from './useWorkspaceCadVor';

const NO_IDS: ReadonlySet<string> = new Set<string>();
// Запрос замечаний выключен без привязки; ключу всё равно нужна привязка.
const NO_BINDING: IRemarkBinding = {
  projectId: '',
  revisionId: '',
  jobId: '',
  attempt: 0,
  pageIndex: 0,
  legacyPdfPage: 0,
  view: 0,
  dxfSha256: null,
};

interface IInput {
  /** Родитель вида (задание, лист, вид); `null` - вида нет, запросов нет. */
  params: ICadViewParams | null;
  frame: ICadFrame | null;
  pageSize: { width: number; height: number } | null;
  camera: Camera;
  /** Флаг `cad.export` включён и вкладка CAD открывалась хотя бы раз. */
  load: boolean;
  /** Вкладка CAD открыта: слой рисуется и выбор работает только на ней. */
  active: boolean;
  /** Идёт отметка замечания или рисование зоны: они занимают холст. */
  blocked: boolean;
  /** Скрытые категории вкладки «Слои»: не рисуются и не выбираются кликом. */
  hiddenCategories?: ReadonlySet<CadLayerCategory>;
  /** Имена скрытых слоёв DXF: конструкция скрыта, когда скрыты все её слои-источники. */
  hiddenLayerNames?: ReadonlySet<string>;
  /** Привязка замечаний показанного вида: по ней считаются замечания для перестроения. */
  remarkBinding?: IRemarkBinding | null;
  /** Страж несохранённого: смена выбора и закрытие карточки губят её черновик. */
  guardDrafts?: GuardDrafts;
  /** `?group=` из адреса: ключ группы ВОР, конструкции которой выбрать и вписать в план. */
  focusGroup?: string | null;
  viewportSize?: () => Viewport;
  /** Перед подводом: убрать то, что закрывает план. */
  onFocus?: () => void;
}

export interface IWorkspaceCadConstructionsState {
  readonly side: IWorkspaceCadConstructions | null;
  /** Галка «Контуры всех конструкций» панели слоёв (полный показ); `null` - конструкций на листе нет. */
  readonly layers: { visible: boolean; onVisibleChange: (visible: boolean) => void } | null;
  /** Данные рисовальщика; `null` - рисовать нечего. */
  readonly paintData: IConstructionPaintData | null;
  /** Данные выбора по клику; `null` - выбор выключен. */
  readonly picker: IWorkspaceCadConstructionPicker | null;
  /** Карточка выбранной конструкции для правой панели; `null` - ничего не выбрано. */
  readonly card: IWorkspaceCadConstructionCard | null;
  /** Общий выбор плана и 3D: множество id и выбор из 3D (`null` - снять). */
  readonly selection: {
    readonly selectedIds: ReadonlySet<string>;
    readonly onSelectConstruction: (id: string | null, after?: () => void) => void;
    /** Всё, что меняет 3D вместе с выбором, выполняется тем же действием: до ответа не меняется. */
    readonly guardSelection: (next: string | null, action: () => void) => boolean;
  };
  /** Место конструкции на листе (доли листа); `null` - на плане её нет. */
  readonly boundsOf: (id: string) => NormalizedBounds | null;
}

const notReadyText = (status: string | null): string =>
  isWallsActive(status)
    ? 'Конструкции считаются. Результат появится здесь сам.'
    : status === null
      ? 'Конструкции этого листа ещё не считались.'
      : 'Расчёт конструкций не удался. Посчитайте ещё раз.';

/** Рамка конструкции в pt листа: в тех же единицах, что и участок замечания. */
const placeOf = (
  bounds: NormalizedBounds | undefined,
  page: { width: number; height: number } | null,
): BboxPt | null =>
  bounds && page
    ? [
        bounds.minX * page.width,
        bounds.minY * page.height,
        bounds.maxX * page.width,
        bounds.maxY * page.height,
      ]
    : null;

/**
 * Конструкции листа: данные сервера, слой на холсте, выбор по клику и свод.
 *
 * Величины приходят с сервера; здесь их показывают и отправляют параметры человека. Выделение,
 * карточка и подсветка группы - локальное состояние листа. Карточка живёт в правой панели, пока
 * конструкция выбрана на плане или в 3D: движение камеры её не закрывает.
 */
export const useWorkspaceCadConstructions = ({
  params,
  frame,
  pageSize,
  camera,
  load,
  active,
  blocked,
  hiddenCategories,
  hiddenLayerNames,
  remarkBinding = null,
  guardDrafts = runUnguarded,
  focusGroup = null,
  viewportSize,
  onFocus,
}: IInput): IWorkspaceCadConstructionsState => {
  const theme = useTheme();
  const colors = useMemo(() => {
    void theme;
    return readConstructionColors();
  }, [theme]);

  const [visible, setVisible] = useStoredBoolean(CAD_CONSTRUCTIONS_VISIBLE_KEY, false);
  const [selected, setSelected] = useState<ReadonlySet<string>>(NO_IDS);
  const [groupKey, setGroupKey] = useState<string | null>(null);
  // Одна выбранная конструкция (план или 3D): по ней открыта карточка. У группы из свода её нет.
  const [chosenId, setChosenId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [cardError, setCardError] = useState<string | null>(null);
  const [reconvertQueued, setReconvertQueued] = useState(false);

  // Выбор принадлежит виду: на другом они означали бы другое место.
  const scope = params ? `${params.jobId}:${params.pageIndex}:${params.view}` : null;
  const [seenScope, setSeenScope] = useState(scope);
  if (seenScope !== scope) {
    setSeenScope(scope);
    setSelected(NO_IDS);
    setGroupKey(null);
    setChosenId(null);
    setActionError(null);
    setCardError(null);
    setReconvertQueued(false);
  }

  const enabled = load && params !== null;
  const query = useCadConstructions(params, enabled);
  const data = query.data ?? null;

  const vor = useWorkspaceCadVor({
    params,
    enabled: enabled && data !== null,
    stamp: query.dataUpdatedAt,
  });

  const recompute = useRecomputeCadWalls(params);
  const rebuild = useRebuildCadWallsByRemarks(params);
  const reconvert = useReconvertCadViewByRemarks(params);
  const remarksList = useCadRemarksList(
    remarkBinding ?? NO_BINDING,
    enabled && remarkBinding !== null,
  );
  const rebuildCount = countRebuildRemarks(remarksList.data ?? []);
  const reconvertCount = countReconvertRemarks(remarksList.data ?? []);
  const saveProps = useSaveConstructionProps(params);
  const bulkProps = useBulkConstructionProps(params);
  const saveLevels = useSaveSheetLevels(params);

  const allShapes = useMemo(
    () => (data && frame && pageSize ? buildShapes(data.constructions, frame, pageSize) : []),
    [data, frame, pageSize],
  );
  // Скрытая категория не попадает под клик (индекс и выбор строятся без неё); не рисует её сам рисовальщик.
  const shapes = useMemo(
    () => withoutHiddenCategories(allShapes, hiddenCategories, hiddenLayerNames),
    [allShapes, hiddenCategories, hiddenLayerNames],
  );
  const index = useMemo(() => buildConstructionIndex(shapes), [shapes]);

  const live = useMemo<ReadonlySet<string>>(() => {
    if (selected.size === 0) return NO_IDS;
    const known = new Set(shapes.map((shape) => shape.id));
    return new Set([...selected].filter((id) => known.has(id)));
  }, [selected, shapes]);

  // Включена ровно одна монолитная строка - монолит рисует сам слой конструкций, а не DXF.
  const alwaysCategories = useMemo(
    () => monolithPaintedByShapes(hiddenCategories),
    [hiddenCategories],
  );

  const paintData = useMemo<IConstructionPaintData | null>(
    () =>
      active && shapes.length > 0
        ? {
            shapes: allShapes,
            colors,
            selected: live,
            showAll: visible,
            notInVor: vor.notInVor,
            hiddenCategories,
            hiddenLayerNames,
            alwaysCategories,
          }
        : null,
    [
      active,
      visible,
      shapes.length,
      allShapes,
      colors,
      live,
      vor.notInVor,
      hiddenCategories,
      hiddenLayerNames,
      alwaysCategories,
    ],
  );

  // --- карточка ---
  const construction =
    chosenId !== null && live.has(chosenId)
      ? (data?.constructions.find((item) => item.id === chosenId) ?? null)
      : null;
  /** Действие, после которого карточка станет другой (`next`), сначала спрашивает про черновик. */
  const guardSelection = (next: string | null, action: () => void): boolean => {
    if (next !== chosenId) return guardDrafts(action, CARD_DRAFT);
    action();
    return true;
  };
  /** Выбрать одну конструкцию или снять выбор; панель закрыта - выбранное показывает карточка листа. */
  const select = (id: string | null) => {
    setCardError(null);
    setGroupKey(null);
    setChosenId(id);
    setSelected(id === null ? NO_IDS : new Set([id]));
  };
  const choose = (id: string | null, after?: () => void) => {
    guardSelection(id, () => {
      select(id);
      after?.();
    });
  };
  // Ссылка «лист …» из ВОР и «Объёмов»: группы на листе нет - просто открытый лист. У перемычек
  // своих конструкций нет: выделять стены под ними было бы обманом.
  useCadGroupFocus(
    focusGroup,
    active && data !== null && frame !== null && pageSize !== null,
    (key) => {
      const group = data?.totals.find((total) => vorGroupKeyOf(total) === key);
      if (!data || !pageSize || !group || group.element === 'lintel') return;
      const ids = new Set(groupIds(data.constructions, group));
      if (ids.size === 0) return;
      guardSelection(null, () => {
        setCardError(null);
        setChosenId(null);
        setGroupKey(groupKeyOf(group));
        setSelected(ids);
        onFocus?.();
        const found = shapes.filter((shape) => ids.has(shape.id));
        if (found.length === 0 || !viewportSize) return;
        const state = cameraForBbox(
          [
            Math.min(...found.map((shape) => shape.bounds.minX)) * pageSize.width,
            Math.min(...found.map((shape) => shape.bounds.minY)) * pageSize.height,
            Math.max(...found.map((shape) => shape.bounds.maxX)) * pageSize.width,
            Math.max(...found.map((shape) => shape.bounds.maxY)) * pageSize.height,
          ],
          viewportSize(),
        );
        if (state) camera.set(state);
      });
    },
  );

  const failure = (setError: (text: string) => void) => (error: unknown) =>
    setError(cadErrorText(error));

  const card: IWorkspaceCadConstructionCard | null =
    active && construction !== null && data !== null
      ? {
          construction,
          place: placeOf(shapes.find((shape) => shape.id === construction.id)?.bounds, pageSize),
          doors: doorsOf(data.openings, construction).length,
          groupCount: sameGroupIds(data.constructions, construction).length,
          saving: saveProps.isPending || bulkProps.isPending,
          error: cardError,
          suspended: blocked,
          onClose: (after) => choose(null, after),
          onSave: (props: CadConstructionProps) => {
            setCardError(null);
            saveProps.mutate({ key: construction.id, props }, { onError: failure(setCardError) });
          },
          onBulk: (patch: CadConstructionProps) => {
            setCardError(null);
            bulkProps.mutate(
              { keys: sameGroupIds(data.constructions, construction), patch },
              { onError: failure(setCardError) },
            );
          },
          onAccept: (accepted: boolean) => {
            setCardError(null);
            saveProps.mutate(
              {
                key: construction.id,
                props: construction.props,
                accepted,
                wallsSha256: data.walls_sha256,
              },
              { onError: failure(setCardError) },
            );
          },
        }
      : null;

  const picker: IWorkspaceCadConstructionPicker | null =
    active && !blocked && pageSize !== null && shapes.length > 0
      ? {
          camera,
          page: pageSize,
          index,
          // Повторный щелчок по выбранной конструкции снимает выбор.
          onPick: (id) => choose(id !== null && chosenId === id && selected.has(id) ? null : id),
        }
      : null;

  // --- свод ---
  const status = query.error !== null ? wallsJobStatus(query.error) : null;
  const notReady = query.error !== null && extractCode(query.error) === WALLS_NOT_READY;
  // Свежее задание: при готовом результате - из ответа, без него - из отказа 404.
  const calculating =
    recompute.isPending ||
    rebuild.isPending ||
    isWallsActive(notReady ? status : latestWallsStatus(data ?? undefined));

  const side: IWorkspaceCadConstructions | null = enabled
    ? {
        showOutlineReview: true,
        status: data ? 'ready' : notReady ? 'not-ready' : query.isError ? 'error' : 'loading',
        data,
        notReadyText: notReady ? notReadyText(status) : null,
        loadError: query.isError && !notReady ? cadErrorText(query.error) : null,
        onReload: () => void query.refetch(),
        calculating,
        actionError,
        recomputeFailure: latestWallsFailure(data),
        onCompute: () => {
          setActionError(null);
          recompute.mutate(undefined, {
            onError: (error) => {
              if (extractCode(error) === WALLS_BUSY) {
                setActionError('Конструкции уже считаются. Результат появится здесь сам.');
              } else {
                setActionError(cadErrorText(error));
              }
            },
          });
        },
        rebuild: {
          count: rebuildCount,
          pending: rebuild.isPending,
          onRebuild: () => {
            setActionError(null);
            rebuild.mutate(undefined, {
              onError: (error) => {
                if (extractCode(error) === WALLS_BUSY) {
                  setActionError('Конструкции уже считаются. Результат появится здесь сам.');
                } else {
                  setActionError(cadErrorText(error));
                }
              },
            });
          },
        },
        reconvert: {
          count: reconvertCount,
          pending: reconvert.isPending,
          queued: reconvertQueued,
          onReconvert: () => {
            setActionError(null);
            setReconvertQueued(false);
            reconvert.mutate(undefined, {
              onSuccess: () => setReconvertQueued(true),
              onError: (error) => setActionError(cadErrorText(error)),
            });
          },
        },
        levelsSaving: saveLevels.isPending,
        onSaveLevels: (levels: CadSheetLevelsWrite) => {
          setActionError(null);
          saveLevels.mutate(levels, { onError: failure(setActionError) });
        },
        activeGroup: groupKey,
        onSelectGroup: (key, ids) => {
          guardSelection(null, () => {
            setChosenId(null);
            if (key === groupKey || ids.length === 0) {
              setGroupKey(null);
              setSelected(NO_IDS);
              return;
            }
            setGroupKey(key);
            setSelected(new Set(ids));
          });
        },
        vor: vor.side,
      }
    : null;

  return {
    side,
    layers: data !== null ? { visible, onVisibleChange: setVisible } : null,
    paintData,
    picker,
    card,
    selection: { selectedIds: selected, onSelectConstruction: choose, guardSelection },
    boundsOf: (id) => shapes.find((shape) => shape.id === id)?.bounds ?? null,
  };
};
