/**
 * Тема выставляется до первой отрисовки — иначе при загрузке мигает чужая палитра.
 *
 * Скрипт синхронный и в <head> намеренно: любая асинхронность здесь означает кадр
 * с неправильными цветами. `color-scheme` ставится вместе с темой, чтобы системные
 * элементы — полосы прокрутки и поля ввода — не остались светлыми на тёмном фоне.
 *
 * Здесь же ставится движение (`motion.ts`): иначе первые переходы шли бы не по выбору.
 */
const THEME_SCRIPT = `
(function () {
  try {
    var saved = localStorage.getItem('quantor-theme');
    var theme = saved === 'dark' || saved === 'light' ? saved : null;
    if (theme) {
      document.documentElement.setAttribute('data-theme', theme);
      document.documentElement.style.colorScheme = theme;
    }
    var dark = theme
      ? theme === 'dark'
      : matchMedia('(prefers-color-scheme: dark)').matches;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', dark ? '#0f1216' : '#f1f4f7');
  } catch (error) {
    /* приватный режим — остаётся системная тема */
  }
  var system = matchMedia('(prefers-reduced-motion: reduce)');
  var setMotion = function () {
    var choice = null;
    try {
      choice = localStorage.getItem('quantor-motion');
    } catch (error) {
      /* приватный режим — движение как в системе */
    }
    var reduce = choice === 'on' ? false : choice === 'off' ? true : system.matches;
    document.documentElement.setAttribute('data-motion', reduce ? 'reduce' : 'full');
  };
  setMotion();
  system.addEventListener('change', setMotion);
})();
`;

export const ThemeScript = () => (
  <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} suppressHydrationWarning />
);
