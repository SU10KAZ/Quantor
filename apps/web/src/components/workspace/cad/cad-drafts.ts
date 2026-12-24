import { createContext, useContext, useEffect, useId } from 'react';

/** Формы правки с несохранённым: ключ формы -> её название для подтверждения. */
export type CadDrafts = Map<string, string>;

/** Реестр черновиков режима «Правка»; без него (форма вне листа CAD) отметка не нужна. */
export const CadDraftsContext = createContext<CadDrafts | null>(null);

/**
 * Отмечает форму с несохранёнными правками. Реестр - не состояние React: его читает только нажатие
 * «Готово», перерисовывать из-за каждой буквы в форме нечего.
 */
export const useCadDraft = (label: string, dirty: boolean): void => {
  const drafts = useContext(CadDraftsContext);
  const key = useId();
  useEffect(() => {
    if (!drafts || !dirty) return undefined;
    drafts.set(key, label);
    return () => {
      drafts.delete(key);
    };
  }, [drafts, key, label, dirty]);
};
