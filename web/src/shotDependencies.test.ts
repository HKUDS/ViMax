import {describe, expect, it} from 'vitest';
import {shotDependencies} from './shotDependencies';
import {castGroups, castMembers} from './characters';
import type {Artifact} from './types';

it('pairs experimental character views by index even if the cast is renamed', () => {
  const front = {kind: 'image', path: 'experimental/character_portraits/1/front.png'} as Artifact;
  const groups = castGroups([{name: 'characters.json', path: 'experimental/characters.json'} as Artifact, front]);
  const members = castMembers([{idx: 0, name: 'Kai'}, {idx: 1, name: 'Mira'}], groups[0].portraits);
  expect(members.map(m => m.images)).toEqual([[], [front]]);
});

describe('shot graph', () => {
  it('links camera parents and same-camera references, not chronological neighbors', () => {
    const root = 'idea2video/scene_1/';
    const graph = shotDependencies({
      [root + 'storyboard.json']: [0, 2, 3, 5].map(idx => ({idx, visual_desc: 'Frame'})),
      [root + 'camera_tree.json']: [{idx: 0, active_shot_idxs: [0, 2]}, {idx: 1, parent_cam_idx: 0, parent_shot_idx: 2, active_shot_idxs: [5]}],
      [root + 'shots/5/first_frame_selector_output.json']: {reference_image_path_and_text_pairs: [
        ['.working_dir/p/' + root + 'shots/2/first_frame.png', 'reference'],
        ['.working_dir/other/' + root + 'shots/3/first_frame.png', 'not here'],
        ['shots/5/first_frame.png', 'same shot'],
      ]},
    }, 'p');
    expect(graph.shots).toHaveLength(4);
    expect(graph.edges.map(e => [e.source.split('/').pop(), e.target.split('/').pop(), ...e.reasons])).toEqual([
      ['0', '2', 'Shared camera reference'], ['2', '5', 'Parent camera', 'Selected keyframe'],
    ]);
  });
});

it('prefers the project cast, pairing portraits only with their character', () => {
  const artifact = (path: string): Artifact => ({name: path.split('/').at(-1)!, path, url: path, updatedAt: '', size: 1, kind: path.endsWith('.png') ? 'image' : 'document'});
  const photo = artifact('idea2video/character_portraits/0_Mira/front.png');
  const inputs = ['idea2video/characters.json', 'idea2video/scene_0/characters.json'].map(artifact);
  const groups = castGroups([...inputs, photo]);
  expect(groups).toHaveLength(1);
  expect(groups[0].document).toBe(inputs[0]);
  const members = castMembers([{idx: 0, identifier_in_scene: 'Mira', static_features: 'Blue cap'}, {name:'Lee'}], groups[0].portraits);
  expect(members[0]).toMatchObject({name: 'Mira', notes: ['Blue cap'], images: [photo]});
  expect(members[1].images).toEqual([]);
});
