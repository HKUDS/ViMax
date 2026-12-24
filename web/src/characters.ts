import {isJsonObject} from './artifactPresentation';
import type {Artifact, JsonValue} from './types';

type CastGroup = {scope: string; document?: Artifact; portraits: Artifact[]};

export function castGroups(files: Artifact[]): CastGroup[] {
  const groups: CastGroup[] = [];
  for (const workflow of ['idea2video', 'script2video', 'novel2video', 'experimental', 'adaptive']) {
    const items = files.filter(f => f.path.startsWith(workflow + '/'));
    const portraits = items.filter(f => f.kind === 'image' && f.path.includes('/character_portraits/'));
    const docs = items.filter(f => f.name === 'characters.json');
    const primary = docs.find(f => f.path === workflow + '/characters.json') || items.filter(f =>
      /\/novel_level\/novel_characters_after_event_\d+\.json$/.test(f.path)).sort((a, b) =>
      b.name.localeCompare(a.name, undefined, {numeric: true}))[0];
    if (primary) {
      groups.push({scope: workflow, document: primary, portraits});
    } else {
      const remaining = new Set(portraits);
      for (const file of docs) {
        const scope = file.path.slice(0, -'/characters.json'.length);
        const local = portraits.filter(f => f.path.startsWith(scope + '/character_portraits/'));
        local.forEach(f => remaining.delete(f));
        groups.push({scope, document: file, portraits: local});
      }
      if (remaining.size) groups.push({scope: workflow, portraits: [...remaining]});
    }
  }
  return groups;
}

export function castMembers(document: JsonValue, portraits: Artifact[]) {
  const rows = Array.isArray(document) ? document : isJsonObject(document) && Array.isArray(document.characters) ? document.characters : [];
  return rows.filter(isJsonObject).map((row, i) => {
    const name = [row.identifier_in_scene, row.identifier_in_novel, row.name, row.character_name]
      .find((s): s is string => typeof s === 'string' && !!s.trim()) || 'Character ' + (i + 1);
    const notes = [row.description, row.static_features, row.dynamic_features].filter((s): s is string => typeof s === 'string' && !!s.trim());
    const index = row.idx ?? row.index ?? i;
    const safe = name.replace(/[^\p{L}\p{N}_ .-]/gu, '_').trim().replace(/^\.+/, '') || 'unnamed';
    const images = portraits.filter(f => {
      const suffix = f.path.split('/character_portraits/')[1];
      if (/^(experimental|adaptive)\//.test(f.path)) return suffix?.startsWith(index + '/') || false;
      return suffix?.startsWith(index + '_' + safe + '/') || suffix?.startsWith(name + '/') ||
        suffix?.replace(/\.[^.]+$/, '') === 'base/character_' + index + '_' + safe;
    });
    return {name, notes, images};
  });
}
