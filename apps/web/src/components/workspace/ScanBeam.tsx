import type { FC } from 'react';

/**
 * Луч сканирования над чертежом, пока лист распознаётся или строится. Только украшение: ход читается
 * в бейдже листа, поэтому при выключенном движении луча нет. Холсты он не перерисовывает и нажатия
 * пропускает.
 */
export const ScanBeam: FC = () => (
  <div
    aria-hidden="true"
    data-testid="scan-beam"
    className="pointer-events-none absolute inset-0 z-[1] overflow-hidden motion-reduce:hidden"
  >
    <span className="scan-beam absolute inset-0" />
  </div>
);
