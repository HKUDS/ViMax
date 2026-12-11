import {extractStoryboardPreviews, isJsonObject} from './artifactPresentation';
import type {JsonValue} from './types';

export function sceneLabel(path: string) {
  const scene = path.match(/(?:^|\/)scene_(\d+)\//);
  const event = path.match(/(?:^|\/)event_(\d+)\//);
  return (event ? 'Event ' + (Number(event[1]) + 1) + ' · ' : '') + 'Scene ' + (scene ? Number(scene[1]) + 1 : 1);
}

export function shotDependencies(docs: Record<string, JsonValue>, session: string) {
  const shots = Object.entries(docs).filter(([p]) => p.endsWith('/storyboard.json')).flatMap(([path, doc]) =>
    extractStoryboardPreviews(doc, path).map(shot => ({
      id: path.slice(0, -'storyboard.json'.length) + 'shots/' + shot.shotIndex,
      scene: sceneLabel(path), title: 'Shot ' + String(shot.shotIndex + 1).padStart(2, '0'), description: shot.description,
    })));
  const ids = new Set(shots.map(s => s.id));
  const links = new Map<string, {source: string; target: string; reasons: string[]}>();
  function link(source: string, target: string, reason: string) {
    if (source === target || !ids.has(source) || !ids.has(target)) return;
    const id = source + '>' + target;
    const edge = links.get(id) || {source, target, reasons: []};
    if (!edge.reasons.includes(reason)) edge.reasons.push(reason);
    links.set(id, edge);
  }
  for (const [path, doc] of Object.entries(docs)) {
    if (path.endsWith('/camera_tree.json') && Array.isArray(doc)) {
      const prefix = path.slice(0, -'camera_tree.json'.length) + 'shots/';
      for (const cam of doc) {
        if (!isJsonObject(cam) || !Array.isArray(cam.active_shot_idxs)) continue;
        const [first, ...others] = cam.active_shot_idxs;
        if (typeof first !== 'number') continue;
        if (typeof cam.parent_cam_idx === 'number' && typeof cam.parent_shot_idx === 'number') {
          link(prefix + cam.parent_shot_idx, prefix + first, 'Parent camera');
        }
        for (const n of others) if (typeof n === 'number') link(prefix + first, prefix + n, 'Shared camera reference');
      }
    }
    const match = path.match(/^(.*)\/shots\/(\d+)\/(?:first|last)_frame_selector_output\.json$/);
    if (!match || !isJsonObject(doc) || !Array.isArray(doc.reference_image_path_and_text_pairs)) continue;
    for (const pair of doc.reference_image_path_and_text_pairs) {
      if (!Array.isArray(pair) || typeof pair[0] !== 'string') continue;
      const ref = pair[0].replaceAll('\\', '/').replace(/^\.\//, '');
      const workspace = ref.match(/(?:^|\/)\.working_dir\/([^/]+)\/(.+)$/);
      if (workspace && workspace[1] !== session) continue;
      const sourcePath = workspace ? workspace[2] : ref.startsWith('shots/') ? match[1] + '/' + ref : ref;
      const source = sourcePath.match(/^(.*\/shots\/\d+)\/(?:first|last)_frame\.[^/]+$/)?.[1];
      if (source) link(source, match[1] + '/shots/' + match[2], 'Selected keyframe');
    }
  }
  return {shots, edges: [...links.values()]};
}
