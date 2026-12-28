import type * as ApiClient from '@quantor/api-client';
import type { MetaResponse, SessionResponse } from '@quantor/api-client';
import { HydrationBoundary, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import type { FC } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ readMeta: vi.fn(), readSession: vi.fn() }));
vi.mock('@quantor/api-client', async (load) => ({
  ...(await load<typeof ApiClient>()),
  ...api,
}));
vi.mock('next/headers', () => ({
  cookies: () => Promise.resolve({ toString: () => 'sid=1' }),
}));

import { useFeatures } from './queries';
import { fetchServerMeta, shellState } from './server-shell';
import { useHasPermission } from './session';

const META: MetaResponse = {
  api_version: '1',
  schema_version: 1,
  environment: 'test',
  stage: 'stage-2b',
  features: { 'cad.export': true },
  auth_mode: 'local',
};
const SESSION: SessionResponse = {
  authenticated: true,
  auth_mode: 'local',
  permissions: ['cad:edit'],
  csrf_token: 'server-only',
};

const Probe: FC = () => {
  const features = useFeatures();
  const allowed = useHasPermission('cad:edit');
  return (
    <p>
      {features['cad.export'] ? 'cad' : 'нет'} {allowed ? 'можно' : 'нельзя'}
    </p>
  );
};

describe('возможности и сеанс в странице', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.readMeta.mockReturnValue(new Promise(() => undefined));
    api.readSession.mockReturnValue(new Promise(() => undefined));
  });

  const mount = (state: ReturnType<typeof shellState>) =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <HydrationBoundary state={state}>
          <Probe />
        </HydrationBoundary>
      </QueryClientProvider>,
    );

  it('видны без ответа API; meta не спрашивается, сеанс перечитывается ради cookie', async () => {
    mount(shellState(META, SESSION));
    expect(screen.getByText('cad можно')).toBeInTheDocument();
    await waitFor(() => expect(api.readSession).toHaveBeenCalledTimes(1));
    expect(api.readMeta).not.toHaveBeenCalled();
  });

  it('токен подтверждения в страницу не попадает', () => {
    expect(JSON.stringify(shellState(META, SESSION))).not.toContain('server-only');
  });

  it('сервер их не прочитал - браузер спрашивает сам', async () => {
    mount(shellState(null, null));
    expect(screen.getByText('нет нельзя')).toBeInTheDocument();
    await waitFor(() => expect(api.readMeta).toHaveBeenCalledTimes(1));
    expect(api.readSession).toHaveBeenCalledTimes(1);
  });

  it('cookie передаётся в API, отказ страницу не роняет', async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json(META));
    request.mockRejectedValueOnce(new Error('сеть'));
    vi.stubGlobal('fetch', request);
    await expect(fetchServerMeta()).resolves.toEqual(META);
    expect(request.mock.calls[0]?.[1]).toMatchObject({
      headers: { cookie: 'sid=1' },
      cache: 'no-store',
    });
    await expect(fetchServerMeta()).resolves.toBeNull();
    vi.unstubAllGlobals();
  });
});
