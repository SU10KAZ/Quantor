/**
 * Цвета темы для 3D. `THREE.Color` понимает hex, имена, `rgb()` и `hsl()`, а токены бывают
 * `light-dark(…)`, `color-mix(…)`: неразобранная строка молча остаётся белой. Такие значения читаются
 * уже вычисленными - через свойство `color` пробного элемента, то есть с учётом действующей темы.
 */

const PLAIN = /^(#[0-9a-f]+|[a-z]+|rgba?\(.*\)|hsla?\(.*\))$/i;
const SRGB = /^color\(srgb ([\d.]+) ([\d.]+) ([\d.]+)/;

const computed = (name: string): string | null => {
  const probe = document.createElement('span');
  probe.style.color = `var(${name})`;
  document.documentElement.appendChild(probe);
  const value = getComputedStyle(probe).color;
  probe.remove();
  const srgb = SRGB.exec(value);
  if (srgb) {
    const [r, g, b] = srgb.slice(1).map((part) => Math.round(Number(part) * 255));
    return `rgb(${r}, ${g}, ${b})`;
  }
  return PLAIN.test(value) ? value : null;
};

/** Читатель токенов действующей темы; нет токена или он не разобран - `fallback`. */
export const themeTokenReader = (): ((name: string, fallback: string) => string) => {
  if (typeof document === 'undefined') return (_name, fallback) => fallback;
  const style = getComputedStyle(document.documentElement);
  return (name, fallback) => {
    const raw = style.getPropertyValue(name).trim();
    if (raw === '') return fallback;
    return PLAIN.test(raw) ? raw : (computed(name) ?? fallback);
  };
};
