import type {
  CadMaskSiteRead,
  CadMaskSourceRead,
  CadVolumeAssemblyRead,
  CadVolumeViewRead,
} from '@quantor/api-client';

/** Номер листа локален для PDF. Короткий ключ сцены однозначно возвращается к публикации. */
export function volumeAssembly(assembly: CadVolumeAssemblyRead, sources: CadMaskSourceRead[]) {
  const origins = new Map<string, CadVolumeViewRead>();
  const names = new Map<string, string>();
  const reference = assembly.views[assembly.reference];
  if (!reference) return;
  for (const [key, view] of Object.entries(assembly.views)) {
    const index = sources.findIndex(
      (s) =>
        s.job_id === view.job_id &&
        s.revision_id === view.revision_id &&
        s.sha256 === view.masks_sha256,
    );
    if (index < 0 || key !== `${view.job_id}:${view.view}`) return;
    const name = `${view.view} · том ${index + 1}`;
    if (origins.has(name)) return;
    names.set(key, name);
    origins.set(name, view);
  }
  const site: CadMaskSiteRead = {
    revision_id: reference.revision_id,
    job_id: reference.job_id,
    masks_sha256: reference.masks_sha256,
    reference: names.get(assembly.reference) ?? '',
    views: Object.fromEntries([...origins].map(([name, v]) => [name, v.geometry])),
    levels: [],
    accepted: false,
  };
  for (const level of assembly.levels) {
    const name = names.get(level.view);
    if (!name || level.grid !== assembly.grid) return;
    site.levels.push({
      grid: level.grid,
      label: `К${level.grid} · этаж ${level.floor}`,
      zone: 'tower',
      slab_view: name,
      vertical_view: site.views[name]?.verticals_m.length ? name : null,
      top_mm: level.top_mm,
      thickness_mm: level.thickness_mm,
      vertical_top_mm: level.vertical_top_mm,
      note: level.contact_hold
        ? `Высота снята. ${level.contact_hold}`
        : 'Межтомовая проба. Высоты условные, примыкания требуют проверки.',
    });
  }
  return { site, origins };
}
