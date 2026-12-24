import type {CreationMode} from './api';
import type {SessionSummary} from './types';

type Project = Pick<SessionSummary, 'sessionId' | 'creationMode'>;

export function projectForMode(sessions: Project[], mode: CreationMode, preferred?: string) {
  const matches = sessions.filter(s => s.creationMode === mode);
  return matches.find(s => s.sessionId === preferred)?.sessionId ?? matches[0]?.sessionId ?? '';
}

export function initialProject(sessions: Project[], activeId: string): {mode: CreationMode; id: string} {
  let preferred = '';
  try {
    const mode = sessionStorage.getItem('vimax.activeMode');
    if (mode === 'adaptive' || mode === 'chat' || mode === 'experimental') {
      return {mode, id: projectForMode(sessions, mode, sessionStorage.getItem('vimax.project.' + mode) ?? '')};
    }
    preferred = sessionStorage.getItem('vimax.project') ?? '';
  } catch { /* Storage may be disabled. */ }
  const current = sessions.find(s => s.sessionId === preferred) ?? sessions.find(s => s.sessionId === activeId);
  const mode = current?.creationMode ?? 'adaptive';
  return {mode, id: projectForMode(sessions, mode, current?.sessionId)};
}
