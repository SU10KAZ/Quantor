import type { FC, SVGProps } from 'react';

/** Знаки строки листа и полосы под чертежом, которых нет в общем наборе. */
const Icon: FC<SVGProps<SVGSVGElement>> = ({ children, ...rest }) => (
  <svg
    aria-hidden="true"
    viewBox="0 0 24 24"
    width="16"
    height="16"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
    {...rest}
  >
    {children}
  </svg>
);

export const IconMinus = () => (
  <Icon>
    <path d="M5 12h14" />
  </Icon>
);

export const IconPlus = () => (
  <Icon>
    <path d="M12 5v14M5 12h14" />
  </Icon>
);

export const IconFit = () => (
  <Icon>
    <path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5" />
  </Icon>
);

export const IconRuler = () => (
  <Icon>
    <path d="M4 15L15 4l5 5L9 20zM8 11l2 2M11 8l2 2" />
  </Icon>
);

export const IconPencil = () => (
  <Icon>
    <path d="M4 20h4L19 9l-4-4L4 16z" />
  </Icon>
);

export const IconCheck = () => (
  <Icon>
    <path d="M5 12l5 5L20 7" />
  </Icon>
);
