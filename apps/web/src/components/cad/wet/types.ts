import type {
  CadWaterproofingTemplateRead,
  CadWetRoomDecisionWrite,
  CadWetSheetRead,
} from '@quantor/api-client';

import type { ICadViewParams } from '@/lib/cad/view-queries';

import type { RoomOwner, SideKind, WetRoomClass } from './wet-texts';

/** Что известно о помещении до обводки: марка с листа или контур, который человек перерисовывает. */
export interface IWetSeed {
  readonly mark: string;
  readonly name: string;
  readonly roomClass: WetRoomClass | null;
  readonly owner: RoomOwner | null;
  /** Марка без контура, которую закрывает обводка; `null` - обводят не по марке. */
  readonly markId: string | null;
  /** Марка кухни целиком: к ней сервер привязывает только кухонную зону. */
  readonly kitchenOnly: boolean;
  /** Помещение с неверным контуром, вместо которого обводят; `null` - такого нет. */
  readonly replaces: string | null;
}

/** Обведённый контур: точки в долях листа и вид каждой стороны (от точки `i` к следующей). */
export interface IWetContour {
  readonly points: [number, number][];
  readonly sides: readonly SideKind[];
}

/** Чего больше нет на листе после пересчёта: пометки или прежнего контура. */
export type WetLost = 'mark' | 'room';

/** Ручная обводка помещения. */
export interface IWetManual {
  /** Почему обвести нельзя (узкий экран, нет масштаба, лист занят); `null` - можно. */
  readonly disabledReason: string | null;
  /** Начатая обводка с id из показанной ведомости; `null` - не обводят. */
  readonly seed: IWetSeed | null;
  /** Стены пересчитали, и привязка обводки пропала; `null` - привязка верна или её не было. */
  readonly lost: WetLost | null;
  /** Замкнутый контур; `null` - его ещё рисуют на плане. */
  readonly contour: IWetContour | null;
  readonly onStart: (seed: IWetSeed) => void;
  readonly onSideChange: (index: number, kind: SideKind) => void;
  readonly onRedraw: () => void;
  readonly onCancel: () => void;
}

/** Раздел «Мокрые помещения» (ADR-0072). */
export interface IWorkspaceCadWet {
  /** `null` - ведомость не прочитана: причина в `loadError`. */
  readonly data: CadWetSheetRead | null;
  readonly loadError: string | null;
  readonly onReload: () => void;
  /** Родитель вида: по нему пишутся решения. */
  readonly params: ICadViewParams;
  /** Выбранное помещение или марка без контура (её `id`). */
  readonly activeId: string | null;
  readonly onSelect: (id: string | null) => void;
  readonly manual: IWetManual;
}

/** Действия раздела: их делят группы, карточки и список «Проверить». */
export interface IWetActions {
  /** Право записи; без него всё только читается. */
  readonly canWrite: boolean;
  /** Масштаб подтверждён: решения можно сопоставить с помещениями и записать. */
  readonly canDecide: boolean;
  /** Идёт запись: кнопки листа ждут. */
  readonly pending: boolean;
  readonly templates: readonly CadWaterproofingTemplateRead[];
  /** Составы прочитаны: до этого не видно, есть ли подходящий, и принимать рано. */
  readonly templatesReady: boolean;
  readonly onAccept: (decisions: readonly CadWetRoomDecisionWrite[]) => void;
  /** Исключить помещение или не считать марку без контура. */
  readonly onExclude: (roomId: string) => void;
  /** Снять решение по помещению или марке либо удалить ручной контур. */
  readonly onClear: (roomId: string) => void;
  /** Открыть форму нового состава под этот вид и владельца. */
  readonly onNewTemplate: (roomClass: WetRoomClass, owner: RoomOwner) => void;
}
