import {mkdtemp, mkdir, readFile, stat, symlink, writeFile} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {afterEach, describe, expect, it} from 'vitest';
import {createShotQueue, deleteSession, listSessionArtifacts, nextGenerating, readSessionArtifacts, readSessionHistory, readSessionState, resolveArtifactPath, storeWorkspaceUpload} from './server-lib.mjs';

const roots = [];

it('bounds shot concurrency, blocks overlaps, skips cancelled jobs and releases slots on failure', async () => {
  const queue = createShotQueue(2);
  const started = [];
  let resolveFirst, rejectSecond;
  const first = queue.run(['a', 'b'], null, () => new Promise(resolve => {started.push(1); resolveFirst = resolve;}));
  const second = queue.run(['c'], null, () => new Promise((_, reject) => {started.push(2); rejectSecond = reject;}));
  const stop = new AbortController();
  const third = queue.run(['d'], stop.signal, () => started.push(3));
  const fourth = queue.run(['e'], null, () => started.push(4));
  await expect(queue.run(['b'], null, () => started.push(5))).rejects.toThrow('Overlapping');
  expect(started).toEqual([1, 2]);
  stop.abort();
  rejectSecond(new Error('failed'));
  await expect(second).rejects.toThrow('failed');
  await expect(third).rejects.toThrow();
  await fourth;
  expect(started).toEqual([1, 2, 4]);
  resolveFirst();
  await first;
  queue.nextBatch();
  await expect(queue.run(['a'], null, () => 'retake')).resolves.toBe('retake');
});

it('marks only Pi shot outputs as in progress, including code-only shots', () => {
  const output = 'experimental/scene_1/shots/3/video.mp4';
  const start = path => nextGenerating([], {type: 'tool_start', tool: {name: 'bash', output: path}}, 'p');
  expect(start(output)).toEqual([output]);
  expect(start('experimental/final_video.mp4')).toEqual([]);
  expect(nextGenerating([output], {type: 'tool_result', tool_result: {name: 'bash', ok: false}}, 'p')).toEqual([]);
});

it('tracks concurrent generation by workflow, scene, shot and media type', () => {
  const step = (current, stage, m = {}) => nextGenerating(current, {type: 'tool_progress', tool: {name: 'vimax_render_video'},
    progress: {stage, metadata: {session_id: 'p', workflow: 'idea2video', scene_idx: 1, shot_idx: 0, frame_type: 'first_frame', ...m}}}, 'p');
  const frames = step([], 'frame_start');
  expect(step(frames, 'video_clip_waiting_for_frames')).toBe(frames);
  expect(step(frames, 'frame_start', {frame_type: 'last_frame'})).toBe(frames);
  expect(step(frames, 'frame_start', {session_id: 'other'})).toBe(frames);
  const both = step(frames, 'video_clip_start', {scene_idx: 2});
  expect(both).toEqual(['idea2video/scene_1/shots/0/first_frame.png', 'idea2video/scene_2/shots/0/video.mp4']);
  expect(step(both, 'frame_done')).toEqual([both[1]]);
  expect(step([], 'video_clip_start', {workflow: 'novel2video', event_idx: 3})).toEqual(['novel2video/videos/event_3/scene_1/shots/0/video.mp4']);
  expect(nextGenerating(both, {type: 'tool_result', tool_result: {name: 'vimax_render_video', ok: false}}, 'p')).toEqual([]);
});

afterEach(async () => {
  const {rm} = await import('node:fs/promises');
  await Promise.all(roots.splice(0).map((root) => rm(root, {recursive: true, force: true})));
});

async function fixture() {
  const root = await mkdtemp(path.join(os.tmpdir(), 'vimax-web-'));
  roots.push(root);
  await mkdir(path.join(root, '.vimax', 'logs'), {recursive: true});
  await mkdir(path.join(root, '.working_dir', 'session-1', 'script2video', 'shots', '0'), {recursive: true});
  await writeFile(path.join(root, '.vimax', 'sessions.json'), JSON.stringify({
    active_session_id: 'session-1',
    sessions: {
      'session-1': {session_id: 'session-1', project_name: 'Ocean campaign', working_dir: '.working_dir/session-1', stage: 'rendering', updated_at: '2026-07-17T10:00:00'},
    },
  }));
  return root;
}

describe('web bridge state', () => {
  it('keeps the ratio editable for scripts, uploads and render scratch files', async () => {
    const root = await fixture();
    const dir = path.join(root, '.working_dir', 'session-1');
    await mkdir(path.join(dir, 'experimental/.render-stopped'), {recursive: true});
    await writeFile(path.join(dir, 'experimental/script.md'), 'Sunrise');
    await writeFile(path.join(dir, 'experimental/.render-stopped/video.mp4'), 'partial');
    await writeFile(path.join(dir, 'experimental/.cover.png.thumb.jpg'), 'thumbnail');
    await storeWorkspaceUpload(root, 'session-1', 'ref.png', Buffer.from('reference'));
    expect((await readSessionArtifacts(root, 'session-1')).ratioLocked).toBe(false);
  });

  it.each(['first_frame.png', 'video.mp4', 'still.JPEG', 'animation.gif', 'clip.webm', 'clip.mov'])(
    'locks the ratio for Code to Video media: %s', async name => {
      const root = await fixture();
      const dir = path.join(root, '.working_dir', 'session-1', 'experimental', 'scene_0', 'shots', '0');
      await mkdir(dir, {recursive: true});
      await writeFile(path.join(dir, name), 'media');
      expect((await readSessionArtifacts(root, 'session-1')).ratioLocked).toBe(true);
    },
  );

  it('locks the ratio even when the render is beyond the artifact list limit', async () => {
    const root = await fixture();
    const dir = path.join(root, '.working_dir', 'session-1', 'experimental');
    await mkdir(dir);
    await Promise.all(Array.from({length: 400}, (_, i) => writeFile(path.join(dir, i + '.md'), 'notes')));
    await writeFile(path.join(dir, 'z.png'), 'render');
    const {artifacts, ratioLocked} = await readSessionArtifacts(root, 'session-1');
    expect(artifacts).toHaveLength(400);
    expect(artifacts.every(a => a.kind === 'document')).toBe(true);
    expect(ratioLocked).toBe(true);
  });

  it('links experimental thumbnails without exposing them as separate artifacts', async () => {
    const root = await fixture();
    const dir = path.join(root, '.working_dir', 'session-1', 'experimental');
    await mkdir(dir);
    await writeFile(path.join(dir, 'day.png'), 'image');
    await writeFile(path.join(dir, '.day.png.thumb.jpg'), 'thumbnail');
    const files = await listSessionArtifacts(root, 'session-1');
    expect(files).toHaveLength(1);
    expect(files[0].previewUrl).toContain('experimental%2F.day.png.thumb.jpg');
    expect(files[0].url).toContain('experimental%2Fday.png');
  });
  it('returns sanitized session records', async () => {
    const root = await fixture();
    const state = await readSessionState(root);
    expect(state.activeSessionId).toBe('session-1');
    expect(state.sessions[0]).toMatchObject({sessionId: 'session-1', projectName: 'Ocean campaign', stage: 'rendering', creationMode: 'chat'});
  });

  it('recognizes older projects by their work and gives explicit modes priority', async () => {
    const root = await fixture();
    const sessions = {};
    for (const id of ['legacy', 'adaptive', 'explicit', 'mixed']) {
      sessions[id] = {session_id: id};
      const dir = path.join(root, '.working_dir', id);
      await mkdir(path.join(dir, id === 'adaptive' ? 'adaptive' : 'experimental'), {recursive: true});
      await mkdir(path.join(dir, 'idea2video'));
      if (id === 'mixed') await writeFile(path.join(dir, 'idea2video/story.txt'), 'Story');
    }
    sessions.explicit.creation_mode = 'chat';
    await writeFile(path.join(root, '.vimax/sessions.json'), JSON.stringify({sessions}));
    const state = await readSessionState(root);
    expect(Object.fromEntries(state.sessions.map(s => [s.sessionId, s.creationMode]))).toEqual({
      legacy: 'experimental', adaptive: 'adaptive', explicit: 'chat', mixed: 'chat',
    });
  });

  it('restores persisted turn history', async () => {
    const root = await fixture();
    await writeFile(path.join(root, '.vimax', 'logs', 'loop_history.jsonl'), `${JSON.stringify({
      session_id: 'session-1', turn_id: 'turn-1', raw_user_input: 'Make a film', final_assistant_text: 'Planning is ready', status: 'completed', tool_rounds: [],
    })}\n`);
    const history = await readSessionHistory(root, 'session-1');
    expect(history.map((message) => message.role)).toEqual(['user', 'assistant']);
  });

  it('hides workspace upload metadata from restored user messages', async () => {
    const root = await fixture();
    await writeFile(path.join(root, '.vimax', 'logs', 'loop_history.jsonl'), `${JSON.stringify({
      session_id: 'session-1',
      turn_id: 'turn-upload',
      raw_user_input: 'Use this script <workspace_uploads>["uploads/script.txt"]</workspace_uploads>',
    })}\n`);
    const history = await readSessionHistory(root, 'session-1');
    expect(history[0].text).toBe('Use this script');
  });

  it('does not expose successful tool result payloads in restored history', async () => {
    const root = await fixture();
    await writeFile(path.join(root, '.vimax', 'logs', 'loop_history.jsonl'), `${JSON.stringify({
      session_id: 'session-1',
      turn_id: 'turn-tool',
      raw_user_input: 'Plan a video',
      tool_rounds: [{tool_results: [{
        name: 'vimax_narrative_planning',
        ok: true,
        content: JSON.stringify({session_id: 'session-1', working_dir: '.working_dir/session-1', generated: ['script.json']}),
      }]}],
    })}\n`);
    const history = await readSessionHistory(root, 'session-1');
    const activity = history.find((message) => message.role === 'activity');
    expect(activity).toMatchObject({text: 'Completed', status: 'done', stage: 'completed'});
    expect(JSON.stringify(activity)).not.toContain('working_dir');
  });

  it('lists media artifacts and blocks lexical and symlink path traversal', async () => {
    const root = await fixture();
    const sessionDir = path.join(root, '.working_dir', 'session-1');
    await writeFile(path.join(sessionDir, 'script2video', 'shots', '0', 'first_frame.png'), 'image');
    const outsideDir = path.join(root, 'configs');
    await mkdir(outsideDir, {recursive: true});
    const secretFile = path.join(outsideDir, 'agent.local.yaml');
    await writeFile(secretFile, 'llm:\n  api_key: sk-secret\n');
    await symlink(secretFile, path.join(sessionDir, 'secret-link.yaml'));
    await symlink(outsideDir, path.join(sessionDir, 'dir-link'), 'dir');
    await symlink(path.join(sessionDir, 'script2video'), path.join(sessionDir, 'internal-dir'), 'dir');
    await symlink(path.join(outsideDir, 'dangling.txt'), path.join(sessionDir, 'dangling-link.txt'));
    await symlink(path.join(sessionDir, 'script2video', 'shots', '0', 'first_frame.png'), path.join(sessionDir, 'inner-link.png'));

    const artifacts = await listSessionArtifacts(root, 'session-1');
    expect(artifacts[0]).toMatchObject({kind: 'image', name: 'first_frame.png'});
    expect(() => resolveArtifactPath(root, 'session-1', '../../secrets')).toThrow(/escapes/);
    expect(() => resolveArtifactPath(root, 'session-1', 'secret-link.yaml')).toThrow(/escapes/);
    expect(() => resolveArtifactPath(root, 'session-1', 'dir-link/agent.local.yaml')).toThrow(/escapes/);
    expect(() => resolveArtifactPath(root, 'session-1', 'dir-link/missing.txt')).toThrow(/escapes/);
    expect(() => resolveArtifactPath(root, 'session-1', 'internal-dir/shots/0/first_frame.png')).toThrow(/escapes/);
    expect(() => resolveArtifactPath(root, 'session-1', 'dangling-link.txt')).toThrow(/escapes/);
    expect(() => resolveArtifactPath(root, 'session-1', 'inner-link.png')).toThrow(/escapes/);
    expect(() => resolveArtifactPath(root, 'session-1', 'missing\0.png')).toThrow(/escapes/);
    // Missing regular paths still resolve so the HTTP handler can return 404.
    expect(resolveArtifactPath(root, 'session-1', 'missing.mp4')).toBe(path.join(sessionDir, 'missing.mp4'));
  });

  it('rejects linked project directories for reads, listings and uploads', async () => {
    const root = await fixture();
    await symlink(path.join(root, '.working_dir/session-1'), path.join(root, '.working_dir/linked'), 'dir');
    expect(() => resolveArtifactPath(root, 'linked', 'script.txt')).toThrow(/escapes/);
    await expect(readSessionArtifacts(root, 'linked')).rejects.toMatchObject({statusCode: 403});
    await expect(storeWorkspaceUpload(root, 'linked', 'test.txt', Buffer.from('test'))).rejects.toMatchObject({statusCode: 403});
  });

  it('keeps storyboard previews and editable shot descriptions beyond the listing limit', async () => {
    const root = await fixture();
    const dir = path.join(root, '.working_dir', 'session-1');
    const scratch = path.join(dir, 'candidates');
    await mkdir(scratch);
    await Promise.all(Array.from({length: 402}, (_, i) => writeFile(path.join(scratch, i + '.png'), 'x')));
    const shots = ['script2video/shots/0', 'idea2video/scene_2/shots/0', 'novel2video/videos/event_1/scene_3/shots/12'];
    const scratchShot = 'idea2video/scene_2/drafts/shots/0';
    for (const shot of [...shots, scratchShot]) {
      await mkdir(path.join(dir, shot), {recursive: true});
      await writeFile(path.join(dir, shot, 'shot_description.json'), '{"visual_desc":"Ocean"}');
    }
    const scene = path.join(dir, 'idea2video', 'scene_2');
    await writeFile(path.join(scene, 'storyboard.json'), '[]');
    await writeFile(path.join(scene, 'shots', '0', 'first_frame.png'), 'x');
    const artifacts = await listSessionArtifacts(root, 'session-1');
    expect(artifacts.filter(a => a.path.startsWith('candidates/'))).toHaveLength(400);
    expect(artifacts.map(a => a.path)).toEqual(expect.arrayContaining([
      'idea2video/scene_2/storyboard.json', 'idea2video/scene_2/shots/0/first_frame.png',
    ]));
    const descriptions = artifacts.filter(a => a.name === 'shot_description.json');
    expect(descriptions.map(a => a.path).sort()).toEqual(shots.map(shot => shot + '/shot_description.json').sort());
  });

  it('stores uploads inside the session without overwriting matching names', async () => {
    const root = await fixture();
    const first = await storeWorkspaceUpload(root, 'session-1', 'script.txt', Buffer.from('first'));
    const second = await storeWorkspaceUpload(root, 'session-1', 'script.txt', Buffer.from('second'));
    expect(first).toMatchObject({name: 'script.txt', path: 'uploads/script.txt', size: 5});
    expect(second).toMatchObject({name: 'script (2).txt', path: 'uploads/script (2).txt', size: 6});
    expect(await readFile(path.join(root, '.working_dir', 'session-1', second.path), 'utf8')).toBe('second');
    await expect(storeWorkspaceUpload(root, 'session-1', '../escape.txt', Buffer.from('no'))).rejects.toThrow(/unsupported/);
  });

  it('deletes project state, artifacts, and matching log records', async () => {
    const root = await fixture();
    const logPath = path.join(root, '.vimax', 'logs', 'loop_history.jsonl');
    await writeFile(logPath, [
      JSON.stringify({session_id: 'session-1', raw_user_input: 'Delete me'}),
      JSON.stringify({session_id: 'session-2', raw_user_input: 'Keep me'}),
      '',
    ].join('\n'));

    const state = await deleteSession(root, 'session-1');
    expect(state).toEqual({activeSessionId: '', sessions: []});
    await expect(stat(path.join(root, '.working_dir', 'session-1'))).rejects.toThrow();
    expect(await readFile(logPath, 'utf8')).toContain('session-2');
    expect(await readFile(logPath, 'utf8')).not.toContain('session-1');
  });
});
