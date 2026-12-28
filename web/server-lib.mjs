import {existsSync, lstatSync, realpathSync} from 'node:fs';
import {lstat, mkdir, readFile, readdir, rename, rm, stat, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

// Installed clients live in the workspace; their runtime and defaults stay in the wheel.
const entry = process.env.VIMAX_AGENT_ENTRY || '';
export const appRoot = path.isAbsolute(entry) && existsSync(path.join(path.dirname(entry), 'main_cli.py'))
  ? path.dirname(entry) : path.resolve(fileURLToPath(new URL('..', import.meta.url)));

export const frameFormats = JSON.parse(await readFile(path.join(appRoot, 'agent_runtime/frame_formats.json'), 'utf8'));
const WORKFLOWS = new Set(frameFormats.renderedMedia.workflows);
const IMAGE_EXTENSIONS = new Set(frameFormats.renderedMedia.image);
const VIDEO_EXTENSIONS = new Set(frameFormats.renderedMedia.video);
const TEXT_EXTENSIONS = new Set(['.txt', '.md', '.json', '.cpp', '.py', '.sh', '.glsl', '.h', '.svg']);

// Pi waits for each batch. Reserve its outputs before queuing so a later job
// in the same batch cannot silently replace (or charge for) an earlier shot.
export function createShotQueue(limit = Number(process.env.VIMAX_ADAPTIVE_RENDER_CONCURRENCY ?? 2)) {
  const capacity = Number.isSafeInteger(limit) ? Math.max(1, Math.min(4, limit)) : 2;
  const claimed = new Set();
  const waiting = [];
  let running = 0;
  return {
    nextBatch() { claimed.clear(); },
    async run(outputs, signal, task) {
      if (outputs.some(output => claimed.has(output))) throw new Error('Overlapping shots. Review the first result before a retake.');
      for (const output of outputs) claimed.add(output);
      if (running < capacity) running++;
      else await new Promise(resolve => waiting.push(resolve));
      try {
        signal?.throwIfAborted();
        return await task();
      } finally {
        if (waiting.length) waiting.shift()();
        else running--;
      }
    },
  };
}

// Keep active slots separately from the bounded chat replay, which coalesces progress messages.
export function nextGenerating(current, event, sessionId) {
  if (Array.isArray(event.generating)) return event.generating;
  if (event.type === 'tool_start' && /^(adaptive|experimental)\/scene_\d+\/shots\/\d+\/(first_frame\.png|video\.mp4)$/.test(event.tool?.output)) {
    return [event.tool.output];
  }
  if (event.type === 'tool_result' && /^(adaptive|experimental)\//.test(current[0])) return [];
  if (event.type === 'error' || (event.type === 'tool_result' && event.tool_result?.name === 'vimax_render_video')) {
    return current.length ? [] : current;
  }
  if (event.type !== 'tool_progress' || event.tool?.name !== 'vimax_render_video') return current;
  const m = event.progress?.metadata;
  const index = n => Number.isSafeInteger(n) && n >= 0;
  if (m?.session_id !== sessionId || !index(m.shot_idx)) return current;
  let dir;
  if (m.workflow === 'script2video') dir = 'script2video';
  else if (m.workflow === 'idea2video' && index(m.scene_idx)) dir = 'idea2video/scene_' + m.scene_idx;
  else if (m.workflow === 'novel2video' && index(m.event_idx) && index(m.scene_idx)) dir = 'novel2video/videos/event_' + m.event_idx + '/scene_' + m.scene_idx;
  else return current;
  const stage = event.progress.stage;
  let file;
  if (m.frame_type === 'first_frame' && ['frame_start', 'frame_done', 'frame_exists'].includes(stage)) file = 'first_frame.png';
  else if (['video_clip_start', 'video_clip_done', 'video_clip_exists'].includes(stage)) file = 'video.mp4';
  else return current;
  const key = dir + '/shots/' + m.shot_idx + '/' + file;
  const started = stage.endsWith('_start');
  if (started === current.includes(key)) return current;
  return started ? [...current, key] : current.filter(path => path !== key);
}

export async function readSessionState(repoRoot) {
  const fallback = {activeSessionId: '', sessions: []};
  try {
    const payload = JSON.parse(await readFile(path.join(repoRoot, '.vimax', 'sessions.json'), 'utf8'));
    const records = Object.values(payload.sessions ?? {})
      .filter((record) => record && typeof record === 'object')
      .map(record => sanitizeSession(repoRoot, record));
    records.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
    return {
      activeSessionId: String(payload.active_session_id ?? ''),
      sessions: records,
    };
  } catch {
    return fallback;
  }
}

export async function deleteSession(repoRoot, sessionId) {
  assertSessionId(sessionId);
  const statePath = path.join(repoRoot, '.vimax', 'sessions.json');
  const payload = JSON.parse(await readFile(statePath, 'utf8'));
  const sessions = payload.sessions && typeof payload.sessions === 'object' ? payload.sessions : {};
  if (!sessions[sessionId]) throw new Error('Project not found');

  delete sessions[sessionId];
  const remaining = Object.values(sessions)
    .filter((record) => record && typeof record === 'object')
    .sort((left, right) => String(right.updated_at ?? right.created_at ?? '').localeCompare(String(left.updated_at ?? left.created_at ?? '')));
  if (payload.active_session_id === sessionId || !sessions[payload.active_session_id]) {
    payload.active_session_id = String(remaining[0]?.session_id ?? '');
  }
  payload.sessions = sessions;

  const temporaryPath = `${statePath}.${process.pid}.tmp`;
  await writeFile(temporaryPath, `${JSON.stringify(payload, null, 2)}\n`, {mode: 0o600});
  await rename(temporaryPath, statePath);
  await rm(resolveSessionRoot(repoRoot, sessionId), {recursive: true, force: true});
  await removeSessionLogRecords(repoRoot, sessionId);
  return readSessionState(repoRoot);
}

export async function readSessionHistory(repoRoot, sessionId) {
  assertSessionId(sessionId);
  const logPath = path.join(repoRoot, '.vimax', 'logs', 'loop_history.jsonl');
  try {
    const lines = (await readFile(logPath, 'utf8')).split(/\r?\n/).filter(Boolean);
    const messages = [];
    for (const line of lines) {
      let record;
      try {
        record = JSON.parse(line);
      } catch {
        continue;
      }
      if (record.session_id !== sessionId || !record.raw_user_input) continue;
      const turnId = String(record.turn_id || `turn-${messages.length}`);
      messages.push({
        id: `${turnId}-user`,
        role: 'user',
        text: displayUserInput(record.raw_user_input),
        createdAt: String(record.created_at || record.timestamp || ''),
      });
      for (const round of Array.isArray(record.tool_rounds) ? record.tool_rounds : []) {
        for (const result of Array.isArray(round.tool_results) ? round.tool_results : []) {
          messages.push({
            id: `${turnId}-tool-${messages.length}`,
            role: 'activity',
            text: historyToolResultText(result),
            tool: String(result.name || 'tool'),
            status: result.ok === false ? 'error' : 'done',
            stage: result.ok === false ? 'failed' : 'completed',
            createdAt: String(record.created_at || record.timestamp || ''),
          });
        }
      }
      for (const [i, text] of (Array.isArray(record.steering_inputs) ? record.steering_inputs : []).entries()) {
        messages.push({id: `${turnId}-steer-${i}`, role: 'user', text: displayUserInput(text)});
      }
      if (record.final_assistant_text) {
        messages.push({
          id: `${turnId}-assistant`,
          role: record.status === 'failed' ? 'error' : 'assistant',
          text: String(record.final_assistant_text),
          createdAt: String(record.created_at || record.timestamp || ''),
        });
      }
    }
    return messages.slice(-120);
  } catch {
    return [];
  }
}

export async function storeWorkspaceUpload(repoRoot, sessionId, fileName, data) {
  const sessionRoot = resolveSessionRoot(repoRoot, sessionId);
  const sessionInfo = await stat(sessionRoot);
  if (!sessionInfo.isDirectory()) throw new Error('Session workspace is not a directory');

  const safeName = validateUploadName(fileName);
  const uploadRoot = path.join(sessionRoot, 'uploads');
  await mkdir(uploadRoot, {recursive: true, mode: 0o700});
  const uploadRootInfo = await lstat(uploadRoot);
  if (!uploadRootInfo.isDirectory() || uploadRootInfo.isSymbolicLink()) {
    throw new Error('Workspace upload directory is not safe');
  }

  const extension = path.extname(safeName);
  const stem = safeName.slice(0, safeName.length - extension.length);
  const payload = Buffer.isBuffer(data) ? data : Buffer.from(data);
  for (let attempt = 1; attempt <= 1_000; attempt += 1) {
    const storedName = attempt === 1 ? safeName : `${stem} (${attempt})${extension}`;
    const destination = path.join(uploadRoot, storedName);
    try {
      await writeFile(destination, payload, {flag: 'wx', mode: 0o600});
      return {
        name: storedName,
        path: path.relative(sessionRoot, destination).split(path.sep).join('/'),
        size: payload.byteLength,
      };
    } catch (error) {
      if (error?.code === 'EEXIST') continue;
      throw error;
    }
  }
  throw new Error('Could not allocate a unique upload filename');
}

function historyToolResultText(result) {
  if (result.ok !== false) return 'Completed';
  const content = String(result.content || 'Tool failed').trim();
  try {
    const payload = JSON.parse(content);
    const detail = payload?.error ?? payload?.message;
    if (detail) return conciseText(detail);
  } catch {
    // The provider may return a plain-text error.
  }
  return conciseText(content);
}

function conciseText(value) {
  const text = String(value || 'Tool failed').replace(/\s+/g, ' ').trim();
  return text.length > 280 ? `${text.slice(0, 277)}…` : text;
}

function displayUserInput(value) {
  return String(value || '')
    .replace(/\s*<workspace_uploads>.*<\/workspace_uploads>\s*$/s, '')
    .trim();
}

export function isEditableShotPath(shot) {
  return typeof shot === 'string' &&
    /^(script2video|idea2video\/scene_\d+|novel2video\/videos\/event_\d+\/scene_\d+)\/shots\/\d+$/.test(shot);
}

export async function listSessionArtifacts(repoRoot, sessionId) {
  return (await readSessionArtifacts(repoRoot, sessionId)).artifacts;
}

export async function readSessionArtifacts(repoRoot, sessionId) {
  const sessionRoot = resolveSessionRoot(repoRoot, sessionId);
  const artifacts = [];
  let ratioLocked = false;
  let otherFiles = 0;

  async function walk(directory) {
    let entries;
    try {
      entries = await readdir(directory, {withFileTypes: true});
    } catch {
      return;
    }
    const thumbnails = new Set(entries.filter(e => e.isFile() && e.name.endsWith('.thumb.jpg')).map(e => e.name));
    for (const entry of entries) {
      if (entry.name.startsWith('.')) continue;
      const absolute = path.join(directory, entry.name);
      const relativePath = path.relative(sessionRoot, absolute).split(path.sep).join('/');
      const workflow = WORKFLOWS.has(relativePath.split('/', 1)[0]);
      if (entry.isDirectory()) {
        if (relativePath === 'adaptive/takes') continue;
        if (workflow || otherFiles < 400) await walk(absolute);
        continue;
      }
      if (!entry.isFile()) continue;
      const extension = path.extname(entry.name).toLowerCase();
      const kind = IMAGE_EXTENSIONS.has(extension)
        ? 'image'
        : VIDEO_EXTENSIONS.has(extension)
          ? 'video'
          : TEXT_EXTENSIONS.has(extension)
            ? 'document'
            : null;
      if (!kind) continue;
      // A render locks the format even when it falls outside the display limit.
      if (workflow && kind !== 'document') ratioLocked = true;
      // Keep previews and the descriptions needed to edit or regenerate their shots together.
      const libraryFile = workflow && (
        /^adaptive\/plans\/[a-f0-9]+\/(outline\.md|cast\.json|scene_\d+\.json)$/.test(relativePath) ||
        /^adaptive\/novels\/[a-f0-9]+\/(outline\.md|cast\.json|synopsis\.txt|event_\d+\.json)$/.test(relativePath) ||
        /^(adaptive|experimental)\/(script\.(md|txt|json)|draft_script\.json|revision_notes\.md|story\.(md|txt)|final_video\.mp4|scene_\d+\/shots\/\d+\/preview\.png)$/.test(relativePath) ||
        /^(idea2video\/(story\.txt|script\.json)|script2video\/script\.txt|novel2video\/(novel\/novel(?:_compressed)?\.txt|events\/event_\d+\.json|scenes\/event_\d+\/scene_\d+\.json))$/.test(relativePath) ||
        /^(storyboard|camera_tree|characters|novel_characters_after_event_\d+|(?:first|last)_frame_selector_output)\.json$/.test(entry.name)
        || (entry.name === 'shot_description.json' && isEditableShotPath(path.posix.dirname(relativePath)))
        || (kind === 'image' && relativePath.includes('/character_portraits/'))
        || (kind !== 'document' && /\/shots\/\d+\/(first_frame|video)\.[^.]+$/i.test(relativePath))
      );
      if (!libraryFile && otherFiles >= 400) continue;
      const info = await stat(absolute);
      if (!libraryFile) otherFiles++;
      const thumb = '.' + entry.name + '.thumb.jpg';
      const poster = relativePath.startsWith('adaptive/') && entry.name === 'video.mp4' &&
        entries.some(e => e.name === 'preview.png' && e.isFile()) ? 'preview.png' : undefined;
      const preview = thumbnails.has(thumb) ? thumb : poster;
      const previewUrl = /^(adaptive|experimental)\//.test(relativePath) && preview
        ? '/api/artifact?session=' + encodeURIComponent(sessionId) + '&path=' + encodeURIComponent(path.posix.join(path.posix.dirname(relativePath), preview))
        : undefined;
      artifacts.push({
        previewUrl,
        path: relativePath,
        name: entry.name,
        kind,
        size: info.size,
        updatedAt: info.mtime.toISOString(),
        url: `/api/artifact?session=${encodeURIComponent(sessionId)}&path=${encodeURIComponent(relativePath)}`,
      });
    }
  }

  await walk(sessionRoot);
  artifacts.sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
  return {artifacts, ratioLocked};
}

function forbiddenArtifactPath() {
  return Object.assign(new Error('Artifact path escapes the active session'), {statusCode: 403});
}

function realPathOrAncestor(target) {
  let current = path.resolve(target);
  const rest = [];
  for (;;) {
    try {
      const real = realpathSync(current);
      return rest.length ? path.join(real, ...rest.reverse()) : real;
    } catch (error) {
      if (error?.code === 'ENOENT' || error?.code === 'ENOTDIR') {
        try {
          if (lstatSync(current).isSymbolicLink()) return null;
        } catch {
          // Path component does not exist; walk up to its parent.
        }
        const parent = path.dirname(current);
        if (parent === current) return current;
        rest.push(path.basename(current));
        current = parent;
        continue;
      }
      return null;
    }
  }
}

export function resolveArtifactPath(repoRoot, sessionId, relativePath) {
  const raw = String(relativePath || '');
  if (raw.includes('\0')) throw forbiddenArtifactPath();
  const sessionRoot = resolveSessionRoot(repoRoot, sessionId);
  const candidate = path.resolve(sessionRoot, raw);
  if (candidate === sessionRoot || !candidate.startsWith(`${sessionRoot}${path.sep}`)) {
    throw forbiddenArtifactPath();
  }
  if (existsSync(sessionRoot)) {
    if (lstatSync(sessionRoot).isSymbolicLink()) throw forbiddenArtifactPath();
    const realRoot = realpathSync(sessionRoot);
    try {
      if (lstatSync(candidate).isSymbolicLink()) throw forbiddenArtifactPath();
    } catch (error) {
      if (error?.statusCode === 403) throw error;
      if (error?.code !== 'ENOENT' && error?.code !== 'ENOTDIR') throw forbiddenArtifactPath();
    }
    const realCandidate = realPathOrAncestor(candidate);
    if (!realCandidate || realCandidate === realRoot || !realCandidate.startsWith(`${realRoot}${path.sep}`)) {
      throw forbiddenArtifactPath();
    }
  }
  return candidate;
}

export function artifactContentType(filePath) {
  const extension = path.extname(filePath).toLowerCase();
  return {
    '.html': 'text/html; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.woff': 'font/woff',
    '.woff2': 'font/woff2',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.mp4': 'video/mp4',
    '.webm': 'video/webm',
    '.mov': 'video/quicktime',
    '.json': 'application/json; charset=utf-8',
    '.txt': 'text/plain; charset=utf-8',
    '.md': 'text/markdown; charset=utf-8',
  }[extension] ?? 'application/octet-stream';
}

function resolveSessionRoot(repoRoot, sessionId) {
  assertSessionId(sessionId);
  const workingRoot = path.resolve(repoRoot, '.working_dir');
  const candidate = path.resolve(workingRoot, sessionId);
  if (!candidate.startsWith(`${workingRoot}${path.sep}`)) {
    throw new Error('Session path escapes .working_dir');
  }
  return candidate;
}

function assertSessionId(sessionId) {
  if (!/^[A-Za-z0-9][A-Za-z0-9-]{0,95}$/.test(String(sessionId || ''))) {
    throw new Error('Invalid session id');
  }
}

function validateUploadName(fileName) {
  const value = String(fileName || '').normalize('NFC').trim();
  if (!value || value === '.' || value === '..') throw new Error('A valid filename is required');
  if (value.length > 180) throw new Error('Filename must be 180 characters or fewer');
  if (/[\\/\u0000-\u001f\u007f]/.test(value)) throw new Error('Filename contains unsupported characters');
  return value;
}

async function removeSessionLogRecords(repoRoot, sessionId) {
  const logsRoot = path.join(repoRoot, '.vimax', 'logs');
  let entries;
  try {
    entries = await readdir(logsRoot, {withFileTypes: true});
  } catch {
    return;
  }
  for (const entry of entries) {
    if (!entry.isFile() || path.extname(entry.name) !== '.jsonl') continue;
    const logPath = path.join(logsRoot, entry.name);
    const lines = (await readFile(logPath, 'utf8')).split(/\r?\n/).filter(Boolean);
    const retained = lines.filter((line) => {
      try {
        const record = JSON.parse(line);
        const recordSessionId = record.session_id
          ?? record.sessionId
          ?? record.session?.session_id
          ?? record.context?.session_id
          ?? record.metadata?.session_id;
        return recordSessionId !== sessionId;
      } catch {
        return true;
      }
    });
    if (retained.length === lines.length) continue;
    const temporaryPath = `${logPath}.${process.pid}.tmp`;
    await writeFile(temporaryPath, retained.length ? `${retained.join('\n')}\n` : '', {mode: 0o600});
    await rename(temporaryPath, logPath);
  }
}

function creationMode(repoRoot, record) {
  if (['chat', 'adaptive', 'experimental'].includes(record.creation_mode)) return record.creation_mode;
  // Older sessions predate creation_mode. Empty native workflow folders exist in every project.
  if (record.summary === 'Experimental' || record.summary === 'Code to Video') return 'experimental';
  if (record.summary === 'Adaptive Mode') return 'adaptive';
  if (typeof record.session_id === 'string' && /^[A-Za-z0-9][A-Za-z0-9-]{0,95}$/.test(record.session_id)) {
    const dir = resolveSessionRoot(repoRoot, record.session_id);
    const present = file => existsSync(path.join(dir, file));
    if (present('adaptive') || present('experimental')) {
      if (['idea2video/story.txt', 'idea2video/script.json', 'script2video/script.txt', 'novel2video/novel'].some(present)) return 'chat';
      return present('adaptive') ? 'adaptive' : 'experimental';
    }
  }
  return 'chat';
}

function sanitizeSession(repoRoot, record) {
  return {
    sessionId: String(record.session_id ?? ''),
    creationMode: creationMode(repoRoot, record),
    projectName: String(record.project_name ?? ''),
    aspectRatio: String(record.aspect_ratio ?? '16:9'),
    workingDir: String(record.working_dir ?? ''),
    stage: String(record.stage ?? 'created'),
    summary: String(record.summary ?? ''),
    idea: String(record.idea ?? ''),
    updatedAt: String(record.updated_at ?? record.created_at ?? ''),
    createdAt: String(record.created_at ?? ''),
    compactionTurns: Number(record.compacted_turns ?? 0),
  };
}
