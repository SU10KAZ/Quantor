import type { FC } from 'react';

/** Знак Quantor из `public/quantor-favicon.svg`: цвета - от темы, поэтому в разметке, а не картинкой. */
export const QuantorMark: FC = () => (
  <svg aria-hidden="true" viewBox="0 0 512 512" width="32" height="32">
    <rect width="512" height="512" rx="112" className="fill-accent" />
    <path
      strokeWidth="34"
      strokeLinecap="square"
      className="fill-none stroke-accent-contrast"
      d="M256 124a132 132 0 1 0 0 264 132 132 0 0 0 0-264ZM300 300l85 85"
    />
  </svg>
);
