import {expect, it} from 'vitest';
import {narrativeLabel, narrativeSections} from './narrative';
import type {Artifact} from './types';

it('recognizes workflow narratives without listing prompts, shot files or uploads', () => {
  const label = (path: string) => narrativeLabel({path, kind: 'document'} as Artifact);
  expect(label('idea2video/script.json')).toBe('Screenplay');
  expect(label('experimental/script.json')).toBe('Code to Video screenplay');
  expect(label('experimental/story.md')).toBe('Code to Video story');
  expect(label('experimental/draft_script.json')).toBe('First draft');
  expect(label('experimental/revision_notes.md')).toBe('Revision notes');
  expect(label('adaptive/novels/123abc/outline.md')).toBe('Novel outline');
  expect(label('adaptive/plans/123abc/outline.md')).toBe('Narrative draft');
  expect(label('adaptive/plans/123abc/scene_2.json')).toBe('Draft · Scene 2');
  expect(label('adaptive/novels/123abc/event_4.json')).toBe('Novel draft · Event 4');
  expect(label('adaptive/novels/123abc/synopsis.txt')).toBe('Novel synopsis');
  expect(label('experimental/scene_0/shots/1/first_frame_selector_output.json')).toBeUndefined();
  expect(label('novel2video/scenes/event_2/scene_0.json')).toBe('Event 3 · Scene 1');
  for (const p of ['uploads/script.json','idea2video/scene_0/storyboard.json','idea2video/characters.json']) expect(label(p)).toBeUndefined();
});

it('renders prose and screenplay dialogue without JSON or production metadata', () => {
  expect(narrativeSections(['Line one.', 'Line two.']).map(s => s.text)).toEqual(['Line one.', 'Line two.']);
  expect(narrativeSections({idx: 2, script: '<Pilot>: Ready.', characters: ['X']})).toEqual([{heading: 'Scene 3', text:'<Pilot>: Ready.'}]);
  expect(narrativeSections({description:'Departure',process_chain:['Board.','Leave.']})[0].text).toBe('Departure\n\nBoard.\n\nLeave.');
});
