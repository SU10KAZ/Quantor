import type { FrameTrialControls } from './useFrameTrial';
import type {
  CadConstructionProps,
  CadConstructionRead,
  CadConstructionsRead,
  CadDecisionRead,
  CadFinishTemplateRead,
  CadJobRead,
  CadMonolithJobRead,
  CadMonolithSheetMasksRead,
  CadMonolithSheetRead,
  CadRoofSheetRead,
  CadRouteJobRead,
  CadSheetFloorTitle,
  CadSheetLevelsWrite,
  CadStylePreviewResult,
  CadStyleVersionRead,
  CadViewDiagnosticsRead,
  CadVorCoverageRead,
  CadVorDocumentRead,
  CadZoneRead,
  FacadesRead,
  JobStatus,
  SectionsRead,
} from '@quantor/api-client';

import type { IFinishAssignOutcome } from '@/components/cad/finishes/CadZoneFinishBar';
import type { ICadTenderLayers } from '@/components/cad/tender/CadTenderLayers';
import type { ICadZoneLayers } from '@/components/cad/viewer/CadZoneLayers';
import type { ICadRemarks, IRemarkDraft } from '@/components/cad/viewer/useCadRemarks';
import type { IConstructionIndex } from '@/lib/cad/constructions';
import type { CadExtraCategory } from '@/lib/cad/layer-categories';
import type { ICadLayerCounts } from '@/lib/cad/layer-counts';
import type { MaskLink } from '@/lib/cad/mask-review';
import type { MonolithLayerKey } from '@/lib/cad/monolith-painter';
import type { BboxPt, IPageSizePt, IRemarkBinding } from '@/lib/cad/remarks';
import type { RoomType } from '@/lib/cad/room-types';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import type { StyleClass, StyleSample } from '@/lib/cad/style-profile';
import type { ParkingType, ZoneKind } from '@/lib/cad/zones';
import type { Camera, CameraState, Viewport } from '@/lib/viewer/camera';
import type { NormalizedRect } from '@/lib/viewer/coordinates';

import type { ICadFacadesPanelProps } from './facades-v2-types';

/** Замечания вида: всё, что нужно разделу «Замечания» (тот же, что был на странице CAD). */
export interface IWorkspaceCadRemarks {
  readonly binding: IRemarkBinding;
  readonly store: ICadRemarks;
  readonly page: IPageSizePt | null;
  readonly marking: boolean;
  readonly onMarkingChange: (value: boolean) => void;
  readonly markDisabledReason: string | null;
  readonly draft: BboxPt | null;
  /** Начать замечание с готового места, без рисования рамки. */
  readonly onDraftStart: (bbox: BboxPt) => void;
  readonly onDraftSave: (draft: IRemarkDraft) => void;
  readonly onDraftCancel: () => void;
  readonly activeId: string | null;
  readonly onActivate: (id: string | null) => void;
  readonly onFocusCamera: (state: CameraState) => void;
  readonly viewport: () => Viewport;
  /** Рамки замечаний рисуются на листе. */
  readonly marksVisible?: boolean;
  readonly onMarksVisibleChange?: (visible: boolean) => void;
}

/** Назначение шаблона отделки зонам из списка зон (ADR-0042). */
export interface IWorkspaceCadZoneFinish {
  readonly templates: readonly CadFinishTemplateRead[];
  readonly assigning: boolean;
  /** Отказ последнего назначения. */
  readonly error: string | null;
  /** Назначить шаблон зонам; `null` снимает явное назначение. `null` в ответе - отказ. */
  readonly onAssign: (
    zoneIds: readonly string[],
    templateId: string | null,
  ) => Promise<IFinishAssignOutcome | null>;
}

/** Раздел «Отделка»: к какому листу относится ведомость (шаблоны - на весь проект). */
export interface IWorkspaceCadFinishes {
  readonly projectId: string;
  readonly revisionId: string | null;
  readonly pageIndex: number | null;
  /** Флаг `cad.export` включён и вкладка CAD открывалась: без этого запросов нет. */
  readonly load: boolean;
}

/** Автоматическая разметка зон листа: то же задание, что кнопка в окне «Обработка листа». */
export interface IWorkspaceCadAutoZones {
  readonly onStart: () => void;
  /** Постановка идёт или задание зон листа в очереди либо выполняется. */
  readonly starting: boolean;
  /** Отказ последнего запуска. */
  readonly error: string | null;
}

/** Раздел «Зоны»: помещения квартир, МОП и двери открытого листа. */
export interface IWorkspaceCadZones {
  readonly zones: readonly CadZoneRead[];
  readonly loading: boolean;
  readonly loadError: string | null;
  readonly onReload: () => void;
  /** Вид зоны, которую рисуют. */
  readonly kind: ZoneKind;
  readonly onKindChange: (kind: ZoneKind) => void;
  readonly apartmentNo: string;
  readonly onApartmentNoChange: (value: string) => void;
  readonly roomMark: string;
  readonly onRoomMarkChange: (value: string) => void;
  /** Высота проёма двери, мм: текст поля. */
  readonly doorHeight: string;
  readonly onDoorHeightChange: (value: string) => void;
  /** Тип машино-места, которое рисуют. */
  readonly parkingType: ParkingType;
  readonly onParkingTypeChange: (type: ParkingType) => void;
  /** Сменить тип у готового машино-места. */
  readonly onSetParkingType: (id: string, type: ParkingType) => void;
  /** Сменить тип помещения у зоны (МОП или квартира); нет - тип в списке не правится. */
  readonly onSetRoomType?: (id: string, type: RoomType | null) => void;
  /** Выбор зон и назначение шаблона отделки; `null` или нет - выбора нет. */
  readonly finish?: IWorkspaceCadZoneFinish | null;
  /** Режим рисования включён: поверх холста лежит слой захвата. */
  readonly drawing: boolean;
  /** Почему рисовать нельзя (не заполнено поле, страница не загружена); `null` - можно. */
  readonly drawDisabledReason: string | null;
  readonly onStartDrawing: () => void;
  readonly onStopDrawing: () => void;
  readonly activeId: string | null;
  readonly onActivate: (id: string | null) => void;
  /** Запись или удаление идёт. */
  readonly saving: boolean;
  /** Отказ последней операции. */
  readonly error: string | null;
  readonly onRename: (id: string, name: string) => void;
  readonly onDelete: (id: string) => void;
  /** Включён режим правки контура или разреза зоны-помещения; `null` - выключен. */
  readonly shapeEdit: { readonly id: string; readonly mode: 'edit' | 'split' } | null;
  /** Почему править контур нельзя (страница не загружена, идёт отметка замечания); `null` - можно. */
  readonly shapeEditDisabledReason: string | null;
  readonly onStartEdit: (id: string) => void;
  readonly onStartSplit: (id: string) => void;
  /** Автоматическая разметка; `null` или нет - кнопки нет (нет вида с DXF). */
  readonly autoZones?: IWorkspaceCadAutoZones | null;
}

/** ВОР Заказчика в разделе «Конструкции»: только объект сверки, на расчёт не влияет (ADR-0038 п. 5). */
export interface IWorkspaceCadVor {
  readonly projectId: string;
  /** Текущий документ ВОР проекта; `null` - не загружен. */
  readonly document: CadVorDocumentRead | null;
  /** Все документы ВОР проекта, текущий - первый; `null` - ещё не прочитаны. */
  readonly documents: readonly CadVorDocumentRead[] | null;
  /** Сверка листа; `null` - ещё не прочитана. */
  readonly coverage: CadVorCoverageRead | null;
  readonly loading: boolean;
  readonly deleting: boolean;
  /** Отказ последней операции (удаление, чтение). */
  readonly error: string | null;
  readonly onDelete: () => void;
  /** Подсвечивать на холсте конструкции «не в ВОР». */
  readonly showNotInVor: boolean;
  readonly onShowNotInVorChange: (visible: boolean) => void;
}

/** Раздел «Конструкции»: свод кладки и монолита листа (ADR-0038). */
export interface IWorkspaceCadConstructions {
  /** Отчёт по опубликованному расчёту выбранного вида. */
  readonly showOutlineReview?: boolean;
  /** `loading` - читается; `not-ready` - результата расчёта нет; `error` - отказ чтения. */
  readonly status: 'loading' | 'ready' | 'not-ready' | 'error';
  readonly data: CadConstructionsRead | null;
  /** Что сказать, когда результата нет (ещё считается, ошибка, не запускалось). */
  readonly notReadyText: string | null;
  readonly loadError: string | null;
  readonly onReload: () => void;
  /** Расчёт идёт (задание в очереди или выполняется). */
  readonly calculating: boolean;
  /** Отказ последнего действия (запуск расчёта, высоты). */
  readonly actionError: string | null;
  /** Самый свежий пересчёт упал, показан прежний результат: текст причины. */
  readonly recomputeFailure?: string | null;
  readonly onCompute: () => void;
  readonly levelsSaving: boolean;
  readonly onSaveLevels: (levels: CadSheetLevelsWrite) => void;
  /** Ключ подсвеченной строки свода; `null` - ничего. */
  readonly activeGroup: string | null;
  /** Подсветить конструкции строки на холсте; повтор по той же строке снимает подсветку. */
  readonly onSelectGroup: (key: string, ids: readonly string[]) => void;
  /** Сверка с ВОР Заказчика; нет - блок не показывается. */
  readonly vor?: IWorkspaceCadVor | null;
  /** Перестроение по замечаниям; нет - кнопки нет. */
  readonly rebuild?: IWorkspaceCadRebuild | null;
  /** Повторное преобразование PDF→DXF с подсказками из замечаний; нет - кнопки нет. */
  readonly reconvert?: IWorkspaceCadReconvert | null;
}

/** Перестроение вида по открытым замечаниям: счётчик подходящих замечаний и запуск. */
export interface IWorkspaceCadRebuild {
  /** Открытых замечаний типов «нет стены», «ложная стена», «нет двери». */
  readonly count: number;
  /** Запуск идёт: кнопка заблокирована. */
  readonly pending: boolean;
  readonly onRebuild: () => void;
}

/** Повторное преобразование PDF→DXF страницы с подсказками из открытых замечаний. */
export interface IWorkspaceCadReconvert {
  /** Открытых замечаний типов «нет стены», «нет двери». */
  readonly count: number;
  /** Запуск идёт: кнопка заблокирована. */
  readonly pending: boolean;
  /** Новое задание преобразования поставлено в очередь. */
  readonly queued: boolean;
  readonly onReconvert: () => void;
}

/** Карточка выбранной конструкции в правой панели. */
export interface IWorkspaceCadConstructionCard {
  readonly construction: CadConstructionRead;
  /** Место конструкции на листе для замечания; `null` - контур не построен. */
  readonly place: BboxPt | null;
  /** Дверей, стоящих в этой конструкции. */
  readonly doors: number;
  /** Конструкций того же вида и номинала на листе, включая выбранную. */
  readonly groupCount: number;
  readonly saving: boolean;
  readonly error: string | null;
  /** Холст занят рамкой или зоной: карточка скрыта, но черновик параметров в ней цел. */
  readonly suspended?: boolean;
  /** `after` - после самого закрытия: при несохранённом оно ждёт ответа на вопрос. */
  readonly onClose: (after?: () => void) => void;
  readonly onSave: (props: CadConstructionProps) => void;
  readonly onBulk: (patch: CadConstructionProps) => void;
  readonly onAccept: (accepted: boolean) => void;
}

/** Блок масок для 3D листа: выбор элемента из сцены (`null` - щелчок в пустоту). */
export type IWorkspaceCadMask3d = IWorkspaceCadMonolith & {
  readonly guideTools?: HTMLElement | null;
  readonly onPickElement: (id: string | null) => void;
};

/** Выбор конструкции щелчком по холсту. */
export interface IWorkspaceCadConstructionPicker {
  readonly camera: Camera;
  /** Размер листа у отрисовщика (pt при масштабе 1). */
  readonly page: { readonly width: number; readonly height: number };
  readonly index: IConstructionIndex;
  /** Щелчок: конструкция под курсором или `null` (пустое место). */
  readonly onPick: (id: string | null) => void;
}

/** Левая панель вкладки CAD: листы и задания ревизии рабочей области. */
export interface IWorkspaceCadLeftProps {
  readonly projectId: string;
  readonly revisionId: string;
  /** Индекс страницы листа, открытого в рабочей области. */
  readonly activePage: number | null;
  readonly selectedJobId: string | null;
  readonly onOpenSheet: (pageIndex: number) => void;
  readonly onSelectJob: (jobId: string) => void;
  /** Нужна ли панели широкая колонка: хотя бы в одной строке листа есть бейдж. */
  readonly onWideChange?: (wide: boolean) => void;
}

/** Решение по показанному виду в строке над чертежом. */
export interface IWorkspaceSheetApproval {
  /** Вид одобрен, и открытых замечаний на нём нет. */
  readonly reviewed: boolean;
  /** Следующий непроверенный: «вид 2» или «лист 7»; `null` - непроверенных больше нет. */
  readonly nextLabel: string | null;
  /** Почему одобрить нельзя; `null` - можно. */
  readonly block: string | null;
  /** Одобрение мешают дать открытые замечания: их можно открыть отсюда. */
  readonly hasOpenRemarks: boolean;
  readonly pending: boolean;
  readonly error: string | null;
  /** Что одобрено перед переходом сюда («Лист 6»); `null` - пометки нет. */
  readonly justApproved: string | null;
  readonly onApprove: (afterMask?: () => void) => void;
  readonly onNext: () => void;
  readonly onBack: () => void;
  readonly onOpenRemarks: () => void;
  /** Решают по контурам КР: видимость DXF и число видов к приёмке не относятся. */
  readonly byMask?: boolean;
  /** Открытые замечания, которые приёмка закроет (лист КР). */
  readonly closes?: readonly string[];
  /** Что изменится после приёмки; нет - подсказки нет. */
  readonly hint?: string | null;
  /** Лист ждёт исправлений: перейти дальше можно и без приёмки. */
  readonly canSkip?: boolean;
  /** Роль может одобрять; `false` - кнопки «Одобрить вид» нет, состояние вида видно. */
  readonly canApprove?: boolean;
}

/** Что показывает холст: план, 3D или оба рядом (один выбор конструкций на двоих). */
export type CanvasMode = 'plan' | 'split' | '3d';

/** Строка над холстом: заголовок вида, переключатель видов, «Вписать» для камеры рабочей области. */
export interface IWorkspaceCadBarProps {
  readonly diagnostics: CadViewDiagnosticsRead | null;
  readonly views: readonly number[];
  readonly view: number | null;
  readonly onViewChange: (view: number) => void;
  readonly onFit: () => void;
  /** Предупреждения о показанной геометрии (упрощена, предпросмотр не принят). */
  readonly notices: readonly { readonly tone: 'note' | 'alert'; readonly text: string }[];
  readonly loading: boolean;
  /** Показанный вид одобрен человеком. */
  readonly approved?: boolean;
  /** DXF вида наложен на лист: одобряют то, что видно. */
  readonly geometryShown?: boolean;
  /** Переключатель «План | Рядом | 3D» (ADR-0039); нет - переключателя нет. */
  readonly floor3d?: {
    readonly mode: CanvasMode;
    readonly onModeChange: (mode: CanvasMode) => void;
    readonly source?: 'masks' | 'dxf';
    readonly onSourceChange?: (source: 'masks' | 'dxf') => void;
  } | null;
}

/** Группа «Трассы механики» панели «Слои»: слои route-задания, которые есть в превью. */
export interface IWorkspaceCadMepLayers {
  /** Имена слоёв DXF трасс, в порядке показа. */
  readonly names: readonly string[];
  /** Подписи пунктов списка, по одной на имя. */
  readonly titles: readonly string[];
  /** Индексы показанных слоёв. */
  readonly visible: ReadonlySet<number>;
  readonly onToggle: (index: number) => void;
  /** Скрыть или показать несколько слоёв разом (переключатель группы). */
  readonly onSetHidden: (indices: readonly number[], hidden: boolean) => void;
  /** Число рядом с пунктом по индексу `names`; `null` или нет массива - без числа. */
  readonly counts?: readonly (number | null)[];
}

export interface IWorkspaceCadLayers {
  /** Трассы механики выбранного route-задания; `null` - их на листе нет. */
  readonly mep?: IWorkspaceCadMepLayers | null;
  readonly layers: readonly string[];
  readonly visibleLayers: ReadonlySet<number>;
  readonly onToggleLayer: (index: number) => void;
  /** Скрыть или показать несколько слоёв разом (переключатель группы). */
  readonly onSetLayersHidden: (indices: readonly number[], hidden: boolean) => void;
  /** Скрыть все контуры разом или вернуть вид, что был до этого; нет - переключателя нет. */
  readonly onContoursVisible?: (visible: boolean) => void;
  /** Открыт режим «3D»: слои без категории конструкций доступны только в плане. */
  readonly mode3d?: boolean;
  /** Строки без слоя DXF («Монолит», «Плита»): видимость в плане и в 3D. */
  readonly categories?: {
    readonly monolithVertical: boolean;
    readonly monolithColumn: boolean;
    readonly slab: boolean;
    readonly onChange: (category: CadExtraCategory, visible: boolean) => void;
  } | null;
  /** Числа справа у строк и групп; нет - без чисел. */
  readonly counts?: ICadLayerCounts | null;
  readonly pdfOpacity: number;
  readonly onPdfOpacityChange: (value: number) => void;
  readonly pdfOpacityActive: boolean;
  readonly cadShown: boolean;
  readonly previewAvailable: boolean;
  readonly pointCount: number | null;
  readonly cropAvailable: boolean;
  readonly cropVisible: boolean;
  readonly onCropChange: (visible: boolean) => void;
  /** Слой «Конструкции»; `null` или нет - переключателя нет (конструкции не считались). */
  readonly constructions?: {
    readonly visible: boolean;
    readonly onVisibleChange: (visible: boolean) => void;
  } | null;
  /** Блок «Зоны» (цвет, скрытие по типам, подписи); `null` или нет - на листе зон нет. */
  readonly zones?: ICadZoneLayers | null;
  /** Разметка разрезов на листе (вкл/выкл); `null` или нет - переключателя нет (разрезов нет). */
  readonly sections?: {
    readonly visible: boolean;
    readonly onVisibleChange: (visible: boolean) => void;
  } | null;
  /** Рамки замечаний на листе (вкл/выкл); `null` или нет - замечаний на виде нет. */
  readonly remarks?: {
    readonly visible: boolean;
    readonly onVisibleChange: (visible: boolean) => void;
  } | null;
  /** Группа «Расчёты» (TENDER): версии расчётов на виде; `null` или нет - расчётов на виде нет. */
  readonly tender?: ICadTenderLayers | null;
}

/** Выбранное route-задание: то, что нужно блоку «Принять трассы». */
export interface IWorkspaceCadMepRoute {
  readonly summaryId: string;
  /** Полное задание; `null` - ещё читается. */
  readonly job: CadJobRead | null;
  /** Параметры чтения вида трасс (задание, попытка-результат, лист, вид); `null` - результата нет. */
  readonly params: ICadViewParams | null;
  /** Принятие трасс; `null` - не приняты. */
  readonly acceptance: CadDecisionRead | null;
  /** Отозванные принятия этого вида, старые сверху. */
  readonly revokedDecisions: readonly CadDecisionRead[];
  /** Отказ чтения задания, вида или превью. */
  readonly error: string | null;
}

/** Вкладка «Трассы»: одобрение вида, построение, принятие, скачивание. */
export interface IWorkspaceCadMep {
  /** Родитель: задание преобразования, попытка с результатом, лист и вид. */
  readonly parent: ICadViewParams;
  readonly approval: CadDecisionRead | null;
  /** Отозванные одобрения этого вида, старые сверху. */
  readonly revokedDecisions: readonly CadDecisionRead[];
  /** Route-задания этого вида, новые сверху. */
  readonly routeJobs: readonly CadRouteJobRead[];
  readonly route: IWorkspaceCadMepRoute | null;
  /** Открытые замечания показанного вида (родителя или трасс); `null` - ещё не прочитаны. */
  readonly openRemarks: number | null;
  /** Открыть трассы (задание) или вернуться к виду (`null`). */
  readonly onSelectRoute: (jobId: string | null) => void;
  /** Разрезы ревизии для блока «Высота из разрезов»; `null` или нет - блока нет. */
  readonly sections?: IWorkspaceCadSectionsLink | null;
  /**
   * Трассы ВИС движка открыты флагом `cad.mep_engine`; нет - открыты. Выключен: остаётся только
   * одобрение вида, построение, список трасс и спецификация скрыты.
   */
  readonly engineRoutes?: boolean;
}

/** Вид листа с диагностикой: слои, замечания, масштаб и файлы. */
export interface IWorkspaceCadView {
  readonly diagnostics: CadViewDiagnosticsRead;
  readonly layers: IWorkspaceCadLayers;
  /** `null` - параметры вида не получены (трассы недоступны). */
  readonly mep?: IWorkspaceCadMep | null;
  /** `null` - замечания пока недоступны. */
  readonly remarks: IWorkspaceCadRemarks | null;
}

/** Задание листа: то, что нужно разделу «Лист» (ход преобразования и файлы). */
export interface IWorkspaceCadJob {
  readonly projectId: string;
  readonly revisionId: string;
  readonly jobId: string;
  /** Полное задание; `null` - ещё читается. */
  readonly detail: CadJobRead | null;
  /** Последнее задание листа закончилось отказом: лист можно преобразовать заново. */
  readonly failed: boolean;
  readonly page: number | null;
  readonly view: number | null;
  readonly onSelectView: (page: number, view: number) => void;
}

/** Запуск преобразования открытого листа в CAD (одна страница). */
export interface IWorkspaceCadConvert {
  readonly projectId: string;
  readonly revisionId: string;
  readonly sheetId: string;
  /** Индекс страницы PDF открытого листа. */
  readonly pageIndex: number;
  /** Включает инструмент «Масштаб» на открытом листе в текущем окне. */
  readonly onCalibrate: () => void;
  /** Задание создано: рабочая область открывает его. */
  readonly onJobCreated: (jobId: string, pages: readonly number[]) => void;
  /** Режим «Посчитать заново» для листа, уже преобразованного в CAD. */
  readonly again?: boolean;
  /** Текущее задание преобразования листа: совпадение с ответом сервера - повтор не нужен. */
  readonly currentJobId?: string | null;
}

export type WorkspaceCadState =
  /** Лист не выбран. */
  | 'no-sheet'
  /** Список заданий ещё не получен. */
  | 'loading'
  /** Список заданий не получен. */
  | 'error'
  /** По листу заданий не было. */
  | 'none'
  /** У листа есть задание. */
  | 'ready';

/** Обновление CAD листа: более новый прогон после показанного (идёт или упал). */
export interface IWorkspaceCadUpdate {
  readonly status: JobStatus;
  /** Когда создан показанный (прежний) прогон; `null` - неизвестно. */
  readonly shownAt: string | null;
  /** Понятная причина отказа обновления; `null` - не указана. */
  readonly errorText: string | null;
}

/** Раздел «Кровля» (ADR-0064): ведомость вида листа и выбор участка на чертеже. */
export interface IWorkspaceCadRoof {
  readonly data: CadRoofSheetRead;
  /** Родитель вида: по нему пишутся решения. */
  readonly params: ICadViewParams;
  readonly activeAreaId: string | null;
  readonly onSelectArea: (id: string | null) => void;
}

export interface IWorkspaceCadSideProps {
  readonly state: WorkspaceCadState;
  /** Подпись листа для подсказок. */
  readonly sheetLabel: string | null;
  /** Заголовок плана листа (корпус, секция, этаж): лист подписывается этажом, номер - второй. */
  readonly floorTitle?: CadSheetFloorTitle | null;
  readonly loadError: string | null;
  readonly onRetry: () => void;
  readonly job: IWorkspaceCadJob | null;
  /** Обновление CAD листа поверх показанного прогона; `null` или нет - обновления нет. */
  readonly update?: IWorkspaceCadUpdate | null;
  /** `null` - лист или ревизия не выбраны. */
  readonly convert: IWorkspaceCadConvert | null;
  /** Диагностика вида ещё читается. */
  readonly viewLoading: boolean;
  /** Отказ чтения задания или диагностики. */
  readonly viewError: { readonly code: string; readonly text: string } | null;
  readonly view: IWorkspaceCadView | null;
  /** Раздел «Зоны»; `null` или нет - раздела нет. */
  readonly zones?: IWorkspaceCadZones | null;
  /** Раздел «Конструкции»; `null` или нет - раздела нет. */
  readonly constructions?: IWorkspaceCadConstructions | null;
  /** Раздел «Кровля» (только лист кровли); `null` или нет - раздела нет. */
  readonly roof?: IWorkspaceCadRoof | null;
  /** Карточка выбранной конструкции над разделами; `null` или нет - ничего не выбрано. */
  readonly constructionCard?: IWorkspaceCadConstructionCard | null;
  /** Раздел «Отделка» (нужен и раздел «Зоны»: выбор зон идёт через него); `null` или нет - раздела нет. */
  readonly finishes?: IWorkspaceCadFinishes | null;
  /** Раздел «Разрезы»; `null` или нет - раздела нет. */
  readonly sections?: IWorkspaceCadSections | null;
  /** Данные раздела «Фасады»; вкладку открывает ещё и флаг `cad.facades_v2`. `null` или нет - раздела нет. */
  readonly facades?: ICadFacadesPanelProps | null;
  /** Раздел «Профиль оформления» (флаг `cad.export`); `null` или нет - раздела нет. */
  readonly style?: IWorkspaceCadStyle | null;
  /** Маски монолита КР текущего листа (`cad_monolith_sheets`); `null` или нет - блока нет. */
  readonly monolith?: IWorkspaceCadMonolith | null;
  /** Том КР, у открытого листа которого масок ещё нет: нужна только кнопка построения. */
  readonly monolithVolume?: IWorkspaceMonolithVolume | null;
}

export interface IFrameIssue {
  readonly message: string;
  readonly refresh?: () => void;
  readonly recheck?: () => void;
}

/** Том КР, которому принадлежит открытый лист. */
export interface IWorkspaceMonolithVolume {
  readonly projectId: string;
  readonly revisionId: string;
}

/** Блок управления маской монолита КР текущего листа в боковой панели CAD. */
export interface IWorkspaceCadMonolith {
  readonly onOpenGuide?: () => void;
  readonly sheet: CadMonolithSheetRead;
  /** Том для кнопки построения масок и метки версии; нет — блок не показывается. */
  readonly launch?: IWorkspaceMonolithVolume | null;
  /** Отрисовка маски поверх PDF включена. */
  readonly visible: boolean;
  readonly onVisibleChange: (visible: boolean) => void;
  /** Видимость слоёв маски (`axes`, `plan_roi`, `slab`, `slab_hole`, `wall`, `column`, `other`). */
  readonly layers: Readonly<Record<MonolithLayerKey, boolean>>;
  readonly onToggleLayer: (key: MonolithLayerKey) => void;
  /** Число распознанных элементов по каждому слою. */
  readonly layerCounts: Readonly<Record<MonolithLayerKey, number>>;
  /** Загруженные обводки и поэлементные данные маски текущего листа; `null` — нет. */
  readonly masks?: CadMonolithSheetMasksRead | null;
  /** Полигоны маски текущего листа загружаются. */
  readonly masksLoading: boolean;
  /** Ошибка загрузки масок; `null` - нет. */
  readonly masksError: string | null;
  /** Идёт сохранение статуса проверки. */
  readonly updating: boolean;
  /** Ошибка сохранения статуса проверки; `null` - нет. */
  readonly updateError: string | null;
  /** `after` - после ответа сервера, если человек остался на этой публикации листа. */
  readonly onSetStatus: (status: 'approved' | 'needs_review', after?: () => void) => void;
  /** Снять отметки человека с листа без масок: пока они есть, лист не уходит из тома. */
  readonly onClearMarks?: () => void;
  readonly review?: {
    readonly href: string;
    readonly snapshotId?: string;
    readonly stairsHref?: string;
    readonly accepted: number;
    readonly total: number;
    readonly step: number | null;
    readonly show: (index: number | null) => void;
    /** Принять лист; до конца сверки ничего не делает. */
    readonly accept: (after?: () => void) => void;
    readonly drawing: boolean;
    readonly draft: NormalizedRect | null;
    readonly frameIssue?: IFrameIssue;
    readonly rechecking?: boolean;
    readonly startFrame: () => void;
    readonly startFrameAt?: (rect: NormalizedRect | null) => void;
    readonly cancelFrame: () => void;
    readonly drawFrame: (rect: NormalizedRect) => void;
    readonly recovered?: { rect: NormalizedRect; question: string; text: string };
    readonly rememberText?: (text: string) => void;
    readonly startAnswerFrame?: (question: string, rect: NormalizedRect | null) => void;
    readonly answer?: (key: string, after: () => void) => void;
    readonly retryLoad?: () => void;
    readonly saveFrame: (comment: string) => void;
    readonly selectedFrame?: number;
    readonly comparison?: FrameTrialControls;
    /** Приближена область замечания, включая закрытые записи из истории. */
    readonly frameArea?: boolean;
    readonly locateFrame: (index: number) => void;
  };
  readonly focusId?: string;
  /** `onSheet` - выбор щелчком по плану или в 3D: остальные маски остаются на плане. */
  readonly onFocusMask?: (id: string, onSheet?: boolean) => void;
  readonly sourcePreview?: boolean;
  readonly onSourcePreview?: (enabled: boolean) => void;
  readonly onRelatedMask?: (target: MaskLink) => void;
  readonly onFitMask?: (id: string) => void;
  readonly depthIndex?: number;
  readonly onFitDepth?: (index: number | null) => void;
  /** Задание обработки монолита в очереди или выполняется. */
  readonly jobActive?: boolean;
  /** Последнее задание монолита ревизии; `null` — не запускалось. */
  readonly latestJob?: CadMonolithJobRead | null;
  /** Идёт отправка запроса на запуск задания. */
  readonly launching?: boolean;
  /** Ошибка запуска задания; `null` — нет. */
  readonly launchError?: string | null;
  /** Запустить полистовую ИИ-доработку текущего листа. */
  readonly onRefineWithAi?: () => void;
  /** Запустить детерминированный пересчёт текущего листа. */
  readonly onRecomputeSheet?: () => void;
}

/** Предпросмотр профиля: ход задания и его итог. */
export interface IWorkspaceCadStylePreview {
  /** Задание идёт (постановка или опрос). */
  readonly running: boolean;
  /** Итог готового предпросмотра; `null` - задание ещё идёт или упало. */
  readonly result: CadStylePreviewResult | null;
  /** Отказ задания или чтения; `null` - нет. */
  readonly error: string | null;
}

/** Раздел «Профиль оформления»: текущая версия, образцы на листе, предпросмотр и принятие (ADR-0049). */
export interface IWorkspaceCadStyle {
  readonly status: 'loading' | 'ready' | 'error';
  /** Текущая версия профиля тома; `null` - профиля нет. */
  readonly current: CadStyleVersionRead | null;
  readonly loadError: string | null;
  /** Ошибка фонового перечитывания при уже загруженном профиле; `null` - нет. */
  readonly refreshError: string | null;
  readonly onReload: () => void;
  /** Режим образцов включён: щелчки по листу ставят образцы. */
  readonly sampling: boolean;
  /** Почему режим включить нельзя; `null` - можно. */
  readonly startDisabledReason: string | null;
  readonly onStartSampling: () => void;
  /** Выйти из режима: образцы и предпросмотр сохраняются до повторного входа. */
  readonly onStopSampling: () => void;
  readonly activeClass: StyleClass;
  readonly onClassChange: (value: StyleClass) => void;
  readonly negative: boolean;
  readonly onNegativeChange: (value: boolean) => void;
  readonly samples: readonly StyleSample[];
  readonly onRemoveSample: (index: number) => void;
  readonly onClearSamples: () => void;
  /** Предпросмотр по текущим образцам; `null` - не запрашивался или образцы изменились. */
  readonly preview: IWorkspaceCadStylePreview | null;
  readonly onPreview: () => void;
  readonly accepting: boolean;
  readonly onAccept: (title: string) => void;
  /** Отказ принятия (в том числе конфликт версий). */
  readonly acceptError: string | null;
  /** Версия, только что сохранённая принятием; `null` - нет. */
  readonly savedVersion: number | null;
}

/** Раздел «Фасады»: разбор фасадов ревизии, виды с окнами и решения человека по видам. */
export interface IWorkspaceCadFacades {
  readonly status: 'loading' | 'ready' | 'error';
  readonly data: FacadesRead | null;
  readonly loadError: string | null;
  readonly onReload: () => void;
  /** Индекс страницы открытого листа: его виды идут в списке первыми; `null` - лист не выбран. */
  readonly pageIndex?: number | null;
  /** Постановка задания идёт. */
  readonly starting: boolean;
  readonly onStart: () => void;
  /** Решение по видам отправлено и не завершено. */
  readonly deciding: boolean;
  readonly onDecide: (viewIds: readonly string[], decision: 'accept' | 'reject' | 'reset') => void;
  /** Отказ последнего действия (постановка, решение). */
  readonly actionError: string | null;
  /** Выбранный вид (выделен на листе); `null` - нет. */
  readonly activeViewId: string | null;
  readonly onSelectView: (id: string | null) => void;
  /** Вкладка «Фасады» открыта или закрыта: разметка на листе рисуется только при открытой. */
  readonly onPanelShown: (shown: boolean) => void;
  /** Перейти на страницу вида в рабочей области. */
  readonly onOpenPage: (pageIndex: number) => void;
}

/** Раздел «Разрезы»: распознавание разрезов ревизии, кандидаты уровней и их принятие. */
export interface IWorkspaceCadSections {
  /** `loading` - читается; `error` - отказ чтения; `ready` - данные есть (возможно, пустые). */
  readonly status: 'loading' | 'ready' | 'error';
  readonly data: SectionsRead | null;
  readonly loadError: string | null;
  readonly onReload: () => void;
  /** Индекс страницы открытого листа; `null` - лист не выбран. */
  readonly pageIndex: number | null;
  /** Открытый лист - страница-разрез (есть в `data.pages`): только на ней есть вкладка «Разрезы». */
  readonly isSectionPage: boolean;
  /** Постановка задания идёт. */
  readonly starting: boolean;
  readonly onStart: () => void;
  /** Решение по уровням отправлено и не завершено. */
  readonly deciding: boolean;
  readonly onDecide: (levelIds: readonly string[], decision: 'accept' | 'reject' | 'reset') => void;
  /** Отказ последнего действия (постановка, решение). */
  readonly actionError: string | null;
  /** Выбранный уровень (выделен на листе); `null` - нет. */
  readonly activeLevelId: string | null;
  readonly onSelectLevel: (id: string | null) => void;
  /** Разметка разрезов рисуется на листе. */
  readonly markupVisible: boolean;
  readonly onMarkupVisibleChange: (visible: boolean) => void;
  /** Открыть страницу-разрез в рабочей области. */
  readonly onOpenPage: (pageIndex: number) => void;
}

/** Срез разрезов для запуска трасс: сводка, запуск распознавания и переход на страницу-разрез. */
export type IWorkspaceCadSectionsLink = Pick<
  IWorkspaceCadSections,
  'status' | 'data' | 'starting' | 'onStart' | 'onOpenPage' | 'actionError'
>;
