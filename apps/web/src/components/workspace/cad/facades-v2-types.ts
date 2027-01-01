import type { FacadeBindingRead, FacadeViewTakeoff } from '@quantor/api-client';

import type { FacadeLayer } from '@/lib/cad/facades-painter';
import type { IFacadeElementRef } from '@/lib/cad/facades-v2';

import type { IWorkspaceCadFacades } from './types';

/** Оболочка фасада (ADR-0082): слои разметки листа и выбранный элемент. */
export interface IWorkspaceCadFacadesV2 {
  readonly projectId: string;
  readonly layers: ReadonlySet<FacadeLayer>;
  readonly onLayers: (layers: ReadonlySet<FacadeLayer>) => void;
  /** Выбранный элемент (выделен на листе); `null` - нет. */
  readonly activeElement: IFacadeElementRef | null;
  readonly onSelectElement: (element: IFacadeElementRef | null) => void;
}

export interface ICadFacadesPanelProps extends IWorkspaceCadFacades {
  /** Нет - вкладка только показывает данные v2 из ответа, без правок и ведомости. */
  readonly v2?: IWorkspaceCadFacadesV2;
  /** `false` - роль без права на правку: запуска, решений и исправлений нет. По умолчанию `true`. */
  readonly canEdit?: boolean;
}

/** Что известно о видах сверх списка: привязка к зданию и площади, по id вида. */
export interface IFacadeViewExtras {
  readonly bindings: ReadonlyMap<string, FacadeBindingRead>;
  readonly takeoffs: ReadonlyMap<string, FacadeViewTakeoff>;
  readonly activeElement?: IFacadeElementRef | null;
  readonly onSelectElement?: (element: IFacadeElementRef | null) => void;
}
