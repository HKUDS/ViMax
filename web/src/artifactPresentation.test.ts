import {describe, expect, it} from 'vitest';
import {extractStoryboardPreviews, formatStructuredValue, friendlyArtifactTitle, friendlyFieldLabel, isArtifactPathField, isJsonArtifact, relatedVisualArtifacts} from './artifactPresentation';
import type {Artifact} from './types';

const artifact: Artifact = {
  path: 'idea2video/scene_0/storyboard.json',
  name: 'storyboard.json',
  kind: 'document',
  size: 1200,
  updatedAt: '2026-07-19T00:00:00Z',
  url: '/api/artifact',
};

describe('artifact presentation', () => {
  it('extracts only storyboard descriptions', () => {
    const previews = extractStoryboardPreviews([
      {idx: 0, visual_desc: 'Wide beach shot', audio_desc: 'Waves'},
      {idx: 1, visual_desc: 'Close portrait', audio_desc: 'Dialogue'},
    ], artifact.path);
    expect(previews.map((preview) => preview.description)).toEqual(['Wide beach shot', 'Close portrait']);
  });

  it('creates readable artifact and field labels', () => {
    expect(friendlyArtifactTitle(artifact)).toBe('Scene 1 · Storyboard');
    expect(friendlyFieldLabel('motion_desc')).toBe('Motion');
    expect(friendlyFieldLabel('custom_camera_note')).toBe('Custom Camera Note');
  });

  it('presents indexes and booleans for non-technical readers', () => {
    expect(formatStructuredValue(0, 'cam_idx')).toBe('1');
    expect(formatStructuredValue([0, 2], 'ff_vis_char_idxs')).toBe('1, 3');
    expect(formatStructuredValue(false, 'is_last')).toBe('No');
  });

  it('identifies filesystem metadata that should stay hidden in artifacts', () => {
    expect(isArtifactPathField('path')).toBe(true);
    expect(isArtifactPathField('image_path')).toBe(true);
    expect(isArtifactPathField('working_dir')).toBe(true);
    expect(isArtifactPathField('reference_image_path_and_text_pairs')).toBe(true);
    expect(isArtifactPathField('visual_desc')).toBe(false);
  });

  it('keeps internal render status out of the artifact document list', () => {
    expect(isJsonArtifact(makeArtifact('render_status.json'))).toBe(false);
    expect(isJsonArtifact(makeArtifact('idea2video/script.json'))).toBe(true);
  });

  it('keeps sparse shot indices for matching files, with array order as a fallback', () => {
    expect(extractStoryboardPreviews({shots: [{idx: 4, description: 'Wide'}, {description: 'Close'}]}, artifact.path)
      .map((shot) => shot.shotIndex)).toEqual([4, 1]);
  });

  it('pairs shot documents with visual output from the same shot', () => {
    const shotDocument = makeArtifact('idea2video/scene_0/shots/1/shot_description.json');
    const visuals = relatedVisualArtifacts(shotDocument, [
      makeMediaArtifact('idea2video/scene_0/shots/0/first_frame.png', 'image'),
      makeMediaArtifact('idea2video/scene_0/shots/1/first_frame.png', 'image'),
      makeMediaArtifact('idea2video/scene_0/shots/1/video.mp4', 'video'),
      makeMediaArtifact('idea2video/scene_1/shots/1/first_frame.png', 'image'),
    ]);
    expect(visuals.map((item) => item.path)).toEqual([
      'idea2video/scene_0/shots/1/first_frame.png',
      'idea2video/scene_0/shots/1/video.mp4',
    ]);
  });

  it('pairs scene planning documents with every visual in that scene', () => {
    const visuals = relatedVisualArtifacts(artifact, [
      makeMediaArtifact('idea2video/scene_0/shots/0/first_frame.png', 'image'),
      makeMediaArtifact('idea2video/scene_0/shots/1/video.mp4', 'video'),
      makeMediaArtifact('idea2video/scene_1/shots/0/first_frame.png', 'image'),
    ]);
    expect(visuals).toHaveLength(2);
  });

  it('pairs character documents with generated portraits', () => {
    const visuals = relatedVisualArtifacts(makeArtifact('idea2video/characters.json'), [
      makeMediaArtifact('idea2video/character_portraits/alex/front.png', 'image'),
      makeMediaArtifact('idea2video/scene_0/shots/0/first_frame.png', 'image'),
    ]);
    expect(visuals.map((item) => item.path)).toEqual(['idea2video/character_portraits/alex/front.png']);
  });
});

function makeArtifact(path: string): Artifact {
  const name = path.split('/').at(-1) || path;
  return {...artifact, path, name};
}

function makeMediaArtifact(path: string, kind: 'image' | 'video'): Artifact {
  return {...makeArtifact(path), kind};
}
