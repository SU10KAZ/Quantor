import { createContext, useCallback, useContext, useEffect, useId, useRef, useState } from 'react';

/** Формы правки с несохранённым: ключ формы -> её название для подтверждения. */
export type CadDrafts = Map<string, string>;

/** Черновик карточки конструкции: его одного губит смена выбора. */
export const CARD_DRAFT = 'параметры конструкции';

/** Реестр черновиков режима «Правка»; без него (форма вне листа CAD) отметка не нужна. */
export const CadDraftsContext = createContext<CadDrafts | null>(null);

const warnOnUnload = (event: BeforeUnloadEvent): void => {
  event.preventDefault();
  event.returnValue = '';
};

/** Вопрос браузера при закрытии и обновлении страницы - только пока есть черновик. */
const syncUnloadWarning = (drafts: CadDrafts): void => {
  if (drafts.size > 0) window.addEventListener('beforeunload', warnOnUnload);
  else window.removeEventListener('beforeunload', warnOnUnload);
};

/**
 * Отмечает форму с несохранёнными правками. Реестр - не состояние React: его читает только страж
 * перед действием, перерисовывать из-за каждой буквы в форме нечего.
 */
export const useCadDraft = (label: string, dirty: boolean): void => {
  const drafts = useContext(CadDraftsContext);
  const key = useId();
  useEffect(() => {
    if (!drafts || !dirty) return undefined;
    drafts.set(key, label);
    syncUnloadWarning(drafts);
    return () => {
      drafts.delete(key);
      syncUnloadWarning(drafts);
    };
  }, [drafts, key, label, dirty]);
};

/**
 * Выполняет действие, которое губит черновики: все или только названные `only`. Без них - сразу,
 * в том же вызове (`true`); иначе сначала вопрос, и до ответа не меняется ничего (`false`).
 */
export type GuardDrafts = (action: () => void, only?: string) => boolean;

/** Без реестра спрашивать не о чем. */
export const runUnguarded: GuardDrafts = (action) => {
  action();
  return true;
};

export interface ICadDraftGuard {
  readonly drafts: CadDrafts;
  readonly guard: GuardDrafts;
  /** Вопрос о несохранённом открыт. */
  readonly asking: boolean;
  /** Что будет потеряно; остаётся и после ответа, пока окно закрывается. */
  readonly unsaved: readonly string[];
  readonly stay: () => void;
  readonly discard: () => void;
}

/** Страж черновиков листа CAD. `onResetAll` начинает все формы заново - действие их не убирает. */
export const useCadDraftGuard = (onResetAll: () => void): ICadDraftGuard => {
  const [drafts] = useState<CadDrafts>(() => new Map());
  const [question, setQuestion] = useState<{
    readonly asking: boolean;
    readonly unsaved: readonly string[];
  }>({ asking: false, unsaved: [] });
  const pending = useRef<{ readonly run: () => void; readonly only?: string } | null>(null);

  const guard = useCallback<GuardDrafts>(
    (action, only) => {
      const unsaved = [...new Set(drafts.values())].filter(
        (label) => only === undefined || label === only,
      );
      if (unsaved.length === 0) {
        action();
        return true;
      }
      // Одно нажатие может дойти до двух обработчиков (Esc в 3D и в карточке): решает первый.
      if (pending.current === null) {
        pending.current = { run: action, only };
        setQuestion({ asking: true, unsaved });
      }
      return false;
    },
    [drafts],
  );

  const stay = () => {
    pending.current = null;
    setQuestion((current) => ({ ...current, asking: false }));
  };

  const discard = () => {
    const request = pending.current;
    stay();
    if (request === null) return;
    // Черновик брошен до действия: вложенная проверка внутри него уже не спрашивает.
    for (const [key, label] of drafts) {
      if (request.only === undefined || label === request.only) drafts.delete(key);
    }
    syncUnloadWarning(drafts);
    if (request.only === undefined) onResetAll();
    request.run();
  };

  return { drafts, guard, ...question, stay, discard };
};
