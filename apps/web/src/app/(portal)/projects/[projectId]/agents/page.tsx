'use client';

import { use } from 'react';

import { ProjectAgents } from '@/components/projects/ai-pipeline/ProjectAgents';

export default function AgentsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  return <ProjectAgents key={projectId} projectId={projectId} />;
}
