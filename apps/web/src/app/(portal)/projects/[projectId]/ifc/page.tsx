import { redirect } from 'next/navigation';

/** Старые ссылки на очередь и получение файла ведут в режимы одного здания. */
export default async function PreviousIfcPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const [{ projectId }, old] = await Promise.all([params, searchParams]);
  const query = new URLSearchParams(old.check === '1' ? 'check=1' : 'download=ifc');
  for (const key of ['volume', 'frame', 'status', 'filter', 'q', 'limit']) {
    const value = old[key];
    if (typeof value === 'string' && value) query.set(key, value);
  }
  redirect('/projects/' + encodeURIComponent(projectId) + '/building3d?' + query.toString());
}
