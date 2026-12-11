import {expect, it} from 'vitest';
import {narrativeLabel, narrativeSections} from './narrative';
import type {Artifact} from './types';

it('recognizes workflow narratives without listing prompts, shot files or uploads', () => {
  const label = (path: string) => narrativeLabel({path, kind: 'document'} as Artifact);
  expect(label('idea2video/script.json')).toBe('Screenplay');
  expect(label('novel2video/scenes/event_2/scene_0.json')).toBe('Event 3 · Scene 1');
  for (const p of ['uploads/script.json','idea2video/scene_0/storyboard.json','idea2video/characters.json']) expect(label(p)).toBeUndefined();
});

it('renders prose and screenplay dialogue without JSON or production metadata', () => {
  expect(narrativeSections(['Line one.', 'Line two.']).map(s => s.text)).toEqual(['Line one.', 'Line two.']);
  expect(narrativeSections({idx: 2, script: '<Pilot>: Ready.', characters: ['X']})).toEqual([{heading: 'Scene 3', text:'<Pilot>: Ready.'}]);
  expect(narrativeSections({description:'Departure',process_chain:['Board.','Leave.']})[0].text).toBe('Departure\n\nBoard.\n\nLeave.');
});
