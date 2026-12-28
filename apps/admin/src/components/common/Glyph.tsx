const paths = {
  dashboard: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  users:
    'M15 20v-1a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v1 M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0 M16 4a3.5 3.5 0 0 1 0 7 M17 14a5 5 0 0 1 5 5v1',
  workspaces: 'M3 20V4h12v16 M15 10h6v10 M2 20h20 M7 8h1m3 0h.1 M7 12h1m3 0h.1 M8 20v-4h2v4',
  jobs: 'M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1',
  health: 'M2 12h5l3-9 4 18 3-9h5',
  audit: 'M3 10a9 9 0 1 1 2 8 M3 4v6h6 M12 7v5l3 2',
  settings:
    'M3 7h3m5 0h10 M3 17h10m5 0h3 M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0 M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  'feature-flags': 'M5 22V4c6-5 9 4 16 0v11c-7 4-10-5-16 0',
  integrations:
    'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2',
  'model-providers': 'M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10',
  portal: 'M21 12H3m7-7-7 7 7 7',
  menu: 'M3 6h18M3 12h18M3 18h18',
  close: 'M6 6l12 12M6 18 18 6',
  arrow: 'M5 12h14m-6-6 6 6-6 6',
  next: 'M9 6l6 6-6 6',
  refresh: 'M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6 M4 14a8 8 0 0 0 14 4l3-3m0 6v-6h-6',
  copy: 'M9 9h12v12H9z M5 15H3V3h12v2',
  queued: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2',
  running: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M10 8l6 4-6 4z',
  failed: 'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3z M12 9v4m0 4h.01',
  workers: 'M3 4h18v6H3z M3 14h18v6H3z M7 7h1m-1 10h1',
  auth: 'M5 10h14v11H5z M8 10V7a4 4 0 1 1 8 0v3 M12 14v3',
  database: 'M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0 M4 6v12a8 3 0 1 0 16 0V6 M4 12a8 3 0 1 0 16 0',
  database_schema: 'M3 3h18v18H3z M3 9h18 M9 9v12 M3 15h18',
  object_storage: 'M3 6h7l2 3h9v11H3z',
} as const;

export type GlyphName = keyof typeof paths;
export const Glyph = ({ name, size = 18 }: { name: GlyphName; size?: number }) => (
  <svg
    aria-hidden="true"
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.75"
    strokeLinecap="round"
    strokeLinejoin="round"
    className="shrink-0"
  >
    <path d={paths[name]} />
  </svg>
);
