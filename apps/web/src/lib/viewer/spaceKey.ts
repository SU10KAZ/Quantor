/** Клавиши, которыми человек сам переводит фокус. */
const FOCUS_KEYS: ReadonlySet<string> = new Set([
  'Tab',
  'ArrowUp',
  'ArrowDown',
  'ArrowLeft',
  'ArrowRight',
  'Home',
  'End',
]);

/** Элементы, которые пробел нажимает сам. */
const SPACE_CONTROLS =
  'button, a[href], select, summary, [role="button"], [role="tab"], [role="menuitem"], [role="checkbox"], [role="switch"]';

type InputSource = 'pointer' | 'keyboard';

let lastInput: InputSource = 'pointer';
let movesFocus = false;
let focusSource: InputSource = 'pointer';
/** Чем человек выбрал элемент: по нему судим о фокусе, который вернул закрытый диалог. */
const chosenBy = new WeakMap<Element, InputSource>();

/**
 * Запоминает, чем элемент получил фокус: щелчком или клавиатурой. Возвращает отписку.
 *
 * `:focus-visible` для этого не годится: Chrome включает его у кнопки, нажатой мышью, уже на
 * следующем нажатии любой клавиши - то есть к обработчику пробела он всегда истинен.
 */
export const watchFocusSource = (): (() => void) => {
  const onPointerDown = (event: Event) => {
    lastInput = 'pointer';
    focusSource = 'pointer';
    movesFocus = false;
    const control = event.target instanceof Element ? event.target.closest(SPACE_CONTROLS) : null;
    if (control) chosenBy.set(control, 'pointer');
  };
  const onKeyDown = (event: KeyboardEvent) => {
    lastInput = 'keyboard';
    movesFocus = FOCUS_KEYS.has(event.key);
  };
  const onFocusIn = (event: FocusEvent) => {
    const target = event.target instanceof Element ? event.target : null;
    const known = target ? chosenBy.get(target) : undefined;
    // Диалог, закрытый по Esc, возвращает фокус на кнопку, по которой раньше щёлкнули: выбором с
    // клавиатуры это не становится.
    focusSource = movesFocus ? 'keyboard' : (known ?? lastInput);
    if (target) chosenBy.set(target, focusSource);
  };

  // Перехват: всплытие могут остановить панели, а порядок с обработчиками пробела важен.
  document.addEventListener('pointerdown', onPointerDown, true);
  document.addEventListener('keydown', onKeyDown, true);
  document.addEventListener('focusin', onFocusIn, true);
  return () => {
    document.removeEventListener('pointerdown', onPointerDown, true);
    document.removeEventListener('keydown', onKeyDown, true);
    document.removeEventListener('focusin', onFocusIn, true);
  };
};

/**
 * Пробел принадлежит элементу управления, а не панораме.
 *
 * Кнопка с фокусом от клавиатуры нажимается пробелом, как везде. После щелчка мышью фокус тоже
 * остаётся на кнопке, но там пробел по-прежнему двигает чертёж.
 */
export const spaceBelongsToControl = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  target.closest(SPACE_CONTROLS) !== null &&
  focusSource === 'keyboard';
