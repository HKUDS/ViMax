import type {Artifact, JsonValue} from './types';
import {isJsonObject} from './artifactPresentation';

export function narrativeLabel(file: Artifact) {
  if (file.kind !== 'document') return;
  const path = file.path;
  if (/^experimental\/script\.(md|json|txt)$/.test(path)) return 'Code to Video screenplay';
  if (/^adaptive\/script\.(md|json|txt)$/.test(path)) return 'Screenplay';
  if (/^adaptive\/story\.(md|txt)$/.test(path)) return 'Story';
  if (/^adaptive\/plans\/[a-f0-9]+\/outline\.md$/.test(path)) return 'Narrative draft';
  const planScene = path.match(/^adaptive\/plans\/[a-f0-9]+\/scene_(\d+)\.json$/);
  if (planScene) return 'Draft · Scene ' + planScene[1];
  if (/^adaptive\/novels\/[a-f0-9]+\/outline\.md$/.test(path)) return 'Novel outline';
  if (/^adaptive\/novels\/[a-f0-9]+\/synopsis\.txt$/.test(path)) return 'Novel synopsis';
  const draft = path.match(/^adaptive\/novels\/[a-f0-9]+\/event_(\d+)\.json$/);
  if (draft) return 'Novel draft · Event ' + draft[1];
  if (/^(adaptive|experimental)\/(?:draft_script|script_draft)\.(md|json|txt)$/.test(path)) return 'First draft';
  if (/^(adaptive|experimental)\/revision_notes\.(md|txt)$/.test(path)) return 'Revision notes';
  if (/^experimental\/story\.(md|txt)$/.test(path)) return 'Code to Video story';
  if (path === 'idea2video/story.txt') return 'Story';
  if (/^(idea2video\/script\.json|script2video\/script\.txt)$/.test(path)) return 'Screenplay';
  if (path === 'novel2video/novel/novel_compressed.txt') return 'Synopsis';
  if (path === 'novel2video/novel/novel.txt') return 'Novel';
  const event = path.match(/^novel2video\/events\/event_(\d+)\.json$/);
  if (event) return 'Event ' + (Number(event[1]) + 1);
  const scene = path.match(/^novel2video\/scenes\/event_(\d+)\/scene_(\d+)\.json$/);
  if (scene) return 'Event ' + (Number(scene[1]) + 1) + ' · Scene ' + (Number(scene[2]) + 1);
}

export function narrativeSections(value: JsonValue): {heading?: string; text: string}[] {
  if (typeof value === 'string') return [{text: value}];
  if (Array.isArray(value)) return value.flatMap(narrativeSections);
  if (!isJsonObject(value)) return [];
  if (Array.isArray(value.scenes)) return narrativeSections(value.scenes);
  const heading = typeof value.scene_title === 'string' ? value.scene_title : typeof value.idx === 'number' ? 'Scene ' + (value.idx + 1) : undefined;
  const lines = [value.script ?? value.description, ...(Array.isArray(value.process_chain) ? value.process_chain : [])]
    .filter((s): s is string => typeof s === 'string' && !!s.trim());
  return lines.length ? [{heading, text: lines.join('\n\n')}] : [];
}
