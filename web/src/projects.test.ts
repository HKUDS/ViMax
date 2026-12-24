import {afterEach, expect, it, vi} from 'vitest';
import {initialProject, projectForMode} from './projects';

const sessions = [
  {sessionId: 'a', creationMode: 'adaptive' as const},
  {sessionId: 'b', creationMode: 'chat' as const},
  {sessionId: 'c', creationMode: 'chat' as const},
  {sessionId: 'd', creationMode: 'experimental' as const},
];

afterEach(() => vi.unstubAllGlobals());

it('keeps project selection and fallback in the selected mode', () => {
  expect(projectForMode(sessions, 'chat', 'c')).toBe('c');
  expect(projectForMode(sessions, 'chat', 'a')).toBe('b');
  expect(projectForMode(sessions, 'experimental', 'b')).toBe('d');
  expect(projectForMode(sessions.slice(1), 'adaptive', 'a')).toBe('');
});

it('restores a mode after refresh even when its last project has been deleted', () => {
  const storage = new Map([['vimax.activeMode', 'experimental'], ['vimax.project.experimental', 'd']]);
  vi.stubGlobal('sessionStorage', {getItem: (key: string) => storage.get(key)});
  expect(initialProject(sessions, 'a')).toEqual({mode: 'experimental', id: 'd'});
  expect(initialProject(sessions.slice(0, 3), 'a')).toEqual({mode: 'experimental', id: ''});
});

it('resolves the previous project by its original mode, not a browser override', () => {
  vi.stubGlobal('sessionStorage', {getItem: (key: string) => key === 'vimax.project' ? 'c' : null});
  expect(initialProject(sessions, 'a')).toEqual({mode: 'chat', id: 'c'});
  expect(initialProject([], '')).toEqual({mode: 'adaptive', id: ''});
});
