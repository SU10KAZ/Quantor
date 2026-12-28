'use client';

import { create } from 'zustand';

/**
 * Эфемерное состояние рабочей области.
 *
 * Здесь только то, что не является ни серверными данными, ни адресом страницы:
 * ширина и свёрнутость панелей, активная вкладка, видимость типов областей.
 *
 * Камера и высокочастотные преобразования сюда не попадают намеренно — они живут
 * в собственном контроллере, потому что обновляются десятки раз в секунду (ADR-0004).
 * Что видит пользователь — лист, документ, выбранная область — живёт в URL, чтобы
 * ссылка на конкретный лист работала.
 */

/** Левая вкладка: одна и та же в обоих режимах рабочей области. */
export type LeftTab = 'documents' | 'recognition' | 'takeoff';
/** Режим рабочей области: «Листы» или CAD. Меняет правую панель и центр, левая вкладка не трогается. */
export type WorkspaceMode = 'sheets' | 'cad';
/** Панель, открытая на узком экране. */
export type CompactPane = 'left' | 'right';
export type Tool = 'pointer' | 'pan' | 'scale';

const MIN_LEFT = 200;
const MAX_LEFT = 420;
const MIN_RIGHT = 240;
const MAX_RIGHT = 480;

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max);

interface WorkspaceState {
  mode: WorkspaceMode;
  leftTab: LeftTab;
  leftWidth: number | null;
  rightWidth: number | null;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
  /**
   * Панель, открытая на телефоне и планшете: там обе по умолчанию закрыты, и свёрнутость десктопа
   * на них не влияет.
   */
  compactPane: CompactPane | null;
  tool: Tool;
  overlayVisible: boolean;
  /** Типы областей, скрытые пользователем. Пустое множество — показаны все. */
  hiddenTypes: ReadonlySet<string>;

  setMode: (mode: WorkspaceMode) => void;
  /** `'cad'` - прежний способ открыть режим CAD (`?tab=cad`): включает режим, вкладку не меняет. */
  setLeftTab: (tab: LeftTab | 'cad') => void;
  setLeftWidth: (width: number) => void;
  setRightWidth: (width: number) => void;
  toggleLeft: () => void;
  toggleRight: () => void;
  /** Показать правую панель на любом экране: выбор на чертеже, замечания, раздел обработки. */
  openRight: () => void;
  /** Закрыть правую панель и вернуть место чертежу; список листов на узком экране не трогает. */
  closeRight: () => void;
  setCompactPane: (pane: CompactPane | null) => void;
  setTool: (tool: Tool) => void;
  toggleOverlay: () => void;
  toggleType: (type: string) => void;
}

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  // Лист открывается сразу на проверку; без права на CAD режим даёт `resolveMode`.
  mode: 'cad',
  leftTab: 'documents',
  // null означает «ширина из токена»: пока пользователь не тянул разделитель,
  // панель должна слушаться дизайн-системы, в том числе на широком мониторе.
  leftWidth: null,
  rightWidth: null,
  leftCollapsed: false,
  // Правая панель - инструмент правки и проверки: лист открывается чертежом во всю ширину.
  rightCollapsed: true,
  compactPane: null,
  tool: 'pointer',
  // Распознанные блоки - второстепенный просмотр: по умолчанию скрыты, включает пользователь.
  overlayVisible: false,
  hiddenTypes: new Set<string>(),

  setMode: (mode) => set({ mode }),
  setLeftTab: (tab) => set(tab === 'cad' ? { mode: 'cad' } : { leftTab: tab }),
  setLeftWidth: (width) => set({ leftWidth: clamp(width, MIN_LEFT, MAX_LEFT) }),
  setRightWidth: (width) => set({ rightWidth: clamp(width, MIN_RIGHT, MAX_RIGHT) }),
  toggleLeft: () => set((state) => ({ leftCollapsed: !state.leftCollapsed })),
  toggleRight: () => set((state) => ({ rightCollapsed: !state.rightCollapsed })),
  openRight: () => set({ rightCollapsed: false, compactPane: 'right' }),
  closeRight: () =>
    set((state) => ({
      rightCollapsed: true,
      compactPane: state.compactPane === 'right' ? null : state.compactPane,
    })),
  // Открытая здесь панель не свёрнута и после поворота: свёрнутая размонтировала бы набранный текст.
  setCompactPane: (compactPane) =>
    set(compactPane === 'right' ? { compactPane, rightCollapsed: false } : { compactPane }),
  setTool: (tool) => set({ tool }),
  toggleOverlay: () => set((state) => ({ overlayVisible: !state.overlayVisible })),
  toggleType: (type) =>
    set((state) => {
      const next = new Set(state.hiddenTypes);
      if (next.has(type)) {
        next.delete(type);
      } else {
        next.add(type);
      }
      return { hiddenTypes: next };
    }),
}));

/** Уход с экрана листа: следующий вход снова начинается с листа, закрытой панели и «Выбора». */
export const resetSheetPanels = (): void =>
  useWorkspaceStore.setState({
    mode: 'cad',
    leftTab: 'documents',
    rightCollapsed: true,
    compactPane: null,
    tool: 'pointer',
    overlayVisible: false,
  });

export const PANE_LIMITS = { MIN_LEFT, MAX_LEFT, MIN_RIGHT, MAX_RIGHT } as const;
