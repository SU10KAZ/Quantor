/** Фокус в поле ввода: клавиши принадлежат тексту. */
export const isTyping = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  (target.tagName === 'INPUT' ||
    target.tagName === 'TEXTAREA' ||
    target.tagName === 'SELECT' ||
    target.isContentEditable);

/** Где стрелки заняты своим делом: переключатели, меню, вкладки, разделитель, окно и 3D. */
const ARROW_OWNERS =
  '[role="radiogroup"], [role="tablist"], [role="menu"], [role="separator"], [role="slider"], [role="dialog"], [data-testid="scene-pane"]';

const STEPS: Readonly<Record<string, -1 | 1>> = {
  ArrowLeft: -1,
  ArrowRight: 1,
  PageUp: -1,
  PageDown: 1,
};

/**
 * Соседний лист по клавише: стрелки влево и вправо, PageUp и PageDown. `null` - нажатие не про
 * листы: набирают текст, зажат модификатор или фокус в элементе, у которого стрелки свои.
 */
export const sheetStepOf = (event: KeyboardEvent): -1 | 1 | null => {
  const step = STEPS[event.key];
  if (step === undefined || event.defaultPrevented) return null;
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return null;
  if (isTyping(event.target)) return null;
  if (event.target instanceof Element) {
    if (event.target.closest(ARROW_OWNERS)) return null;
    // В панелях PageUp и PageDown прокручивают содержимое.
    if (event.key.startsWith('Page') && event.target.closest('aside')) return null;
  }
  // Открыто окно подтверждения: лист под ним не листают.
  if (document.querySelector('[role="dialog"]')) return null;
  return step;
};
