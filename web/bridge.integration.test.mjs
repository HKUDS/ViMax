import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdir, mkdtemp, readFile, rm, symlink, writeFile} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {afterAll, beforeAll, expect, it} from 'vitest';

let root, server, base;
const here = path.dirname(fileURLToPath(import.meta.url));
const post = (route, body) => fetch(base + route, {method: 'POST', body: JSON.stringify(body)});
async function snapshot(id) {
  const response = await fetch(base + '/api/events?session=' + id);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let text = '';
  try {
    while (!text.includes('\n\n')) {
      const {value, done} = await reader.read();
      if (done) throw new Error('Stream closed before snapshot');
      text += decoder.decode(value, {stream: true});
    }
    return JSON.parse(text.split('\n')[0].slice(6));
  } finally { await reader.cancel(); }
}

beforeAll(async () => {
  root = await mkdtemp(path.join(os.tmpdir(), 'vimax-bridge-'));
  await mkdir(path.join(root, '.vimax/logs'), {recursive: true});
  for (const id of ['alpha', 'beta']) await mkdir(path.join(root, '.working_dir', id), {recursive: true});
  await writeFile(path.join(root, '.working_dir/beta/clip.mp4'), Buffer.alloc(1024 * 1024, 7));
  await writeFile(path.join(root, '.vimax/sessions.json'), JSON.stringify({sessions: {
    alpha: {session_id: 'alpha', creation_mode: 'chat'}, beta: {session_id: 'beta'},
    adaptive: {session_id: 'adaptive', creation_mode: 'adaptive'},
    code: {session_id: 'code', creation_mode: 'experimental'},
  }}));
  server = spawn(process.execPath, [path.join(here, 'server.mjs')], {env: {
    ...process.env, VIMAX_WORKSPACE_ROOT: root, VIMAX_WEB_PORT: '0', VIMAX_WEB_HOST: '127.0.0.1', VIMAX_WEB_ORIGIN: '',
    VIMAX_AGENT_COMMAND: process.execPath, VIMAX_AGENT_ARGS: '', VIMAX_AGENT_ENTRY: path.join(here, 'test/controlled-agent.mjs'),
    VIMAX_PYTHON_CMD: process.env.VIMAX_PYTHON_CMD || 'python3',
  }, stdio: ['ignore', 'pipe', 'inherit']});
  const [line] = await once(server.stdout, 'data');
  base = String(line).trim().split(' ').at(-1);
});
afterAll(async () => {
  if (server && server.exitCode === null) {
    const exited = once(server, 'exit');
    server.kill();
    await exited;
  }
  if (root) await rm(root, {recursive: true, force: true});
});

it('blocks reopening projects or using editing tools in another mode', async () => {
  const request = (route, body) => fetch(base + '/api/' + route, {
    method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(body),
  });
  for (const sessionId of ['adaptive', 'code']) {
    expect((await request('agent/start', {sessionId, mode: 'chat'})).status).toBe(409);
    expect((await shotAction({sessionId, shot: 'script2video/shots/0', action: 'image'})).status).toBe(409);
  }
  for (const sessionId of ['alpha', 'beta', 'code']) {
    expect((await request('adaptive', {sessionId, action: 'state'})).status).toBe(409);
  }
});

it('keeps a live turn across reconnect, project inspection and interrupted media requests', async () => {
  const a = {sessionId: 'alpha'};
  expect((await post('/api/agent/start', a)).status).toBe(200);
  expect((await post('/api/messages', {...a, text: 'plan a film'})).status).toBe(202);
  await expect.poll(async () => (await snapshot('alpha')).live?.events.at(-1)?.type).toBe('tool_progress');
  expect(await readFile(path.join(root,'.working_dir/alpha/skills-flag'),'utf8')).toBe('false');
  const other = await snapshot('beta');
  expect(other.live).toBeNull();
  expect(other.messages).toEqual([]);
  expect((await post('/api/agent/stop', {sessionId: 'beta'})).status).toBe(409);
  expect((await post('/api/agent/start', {sessionId: 'beta'})).status).toBe(409);
  expect((await post('/api/messages', {sessionId: 'beta', text: 'wrong project'})).status).toBe(409);
  expect((await post('/api/agent/start', a)).status).toBe(200);
  expect((await post('/api/messages', {...a, text: 'duplicate'})).status).toBe(409);
  expect((await shotAction({sessionId: 'beta', shot: 'script2video/shots/0', action: 'video'})).status).toBe(409);

  const url = base + '/api/artifact?session=beta&path=clip.mp4';
  const full = await fetch(url);
  expect(full.status).toBe(200);
  await full.body.cancel();
  for (const [range, expected] of [['bytes=10-19', '10-19'], ['bytes=-8', '1048568-1048575'], ['bytes=1048570-', '1048570-1048575']]) {
    const partial = await fetch(url, {headers: {Range: range}});
    expect(partial.status).toBe(206);
    expect(partial.headers.get('content-range')).toBe('bytes ' + expected + '/1048576');
    expect((await partial.arrayBuffer()).byteLength).toBe(Number(partial.headers.get('content-length')));
  }
  expect((await fetch(url, {headers: {Range: 'bytes=2000000-'}})).status).toBe(416);
  expect((await fetch(url.replace('clip.mp4', 'missing.mp4'))).status).toBe(404);

  const live = (await snapshot('alpha')).live;
  expect(live.text).toBe('plan a film');
  expect(live.events.at(-1).progress.stage).toBe('storyboard');
  const guidance = {...a, steerTurnId: live.turnId, text: 'Use a wide shot'};
  expect((await post('/api/messages', {...guidance, sessionId: 'beta'})).status).toBe(409);
  expect((await post('/api/messages', {...guidance, steerTurnId: 'old-turn'})).status).toBe(409);
  expect((await post('/api/messages', guidance)).status).toBe(202);
  expect((await snapshot('alpha')).live.events.at(-1)).toMatchObject({type: 'user_steered', message: guidance.text});
  expect((await (await fetch(base + '/api/artifacts?session=alpha')).json()).artifacts.map(x => x.name)).toContain('storyboard.json');
  await writeFile(path.join(root, 'finish-turn'), 'ok');
  await expect.poll(async () => (await snapshot('alpha')).live).toBeNull();
  expect((await snapshot('alpha')).messages.map(m => m.text)).toEqual(['plan a film', guidance.text, 'planned']);
  expect((await post('/api/messages', guidance)).status).toBe(409);
  expect((await post('/api/agent/start', {sessionId: 'beta'})).status).toBe(200);
});

function shotAction(body, headers = {}) {
  return fetch(base + '/api/shot-actions', {method: 'POST', headers: {'content-type': 'application/json', ...headers}, body: JSON.stringify(body)});
}

it('saves edited shot prose, rejects stale and cross-origin writes', async () => {
  const shot = 'script2video/shots/0';
  await mkdir(path.join(root, '.working_dir/beta', shot), {recursive: true});
  const file = 'shot_description.json';
  await writeFile(path.join(root, '.working_dir/beta', shot, file), '{"motion_desc":"Pan"}');
  const edit = {sessionId: 'beta', shot, action: 'edit', file, original: {motion_desc: 'Pan'}, changes: {motion_desc: 'Hold'}};
  expect((await shotAction(edit, {origin: 'https://other.invalid'})).status).toBe(403);
  expect((await shotAction({...edit, sessionId: 'missing'})).status).toBe(404);
  expect((await shotAction(edit)).status).toBe(200);
  expect(await (await fetch(base + '/api/artifact?session=beta&path=' + shot + '/' + file)).json()).toEqual({motion_desc: 'Hold'});
  expect((await shotAction(edit)).status).toBe(422);
});

it('applies the shared skills preference to the next prompt, not to the preceding turn', async () => {
  const set = (enabled) => fetch(base + '/api/skills', {method: 'PUT', headers: {'content-type':'application/json'}, body: JSON.stringify({enabled})});
  expect(await (await fetch(base + '/api/skills')).json()).toEqual({enabled:false});
  expect((await set(true)).status).toBe(200);
  expect((await post('/api/agent/start',{sessionId:'beta'})).status).toBe(200);
  expect((await post('/api/messages',{sessionId:'beta',text:'Draft lighting cues'})).status).toBe(202);
  await expect.poll(async () => readFile(path.join(root,'.working_dir/beta/skills-flag'),'utf8').catch(()=>null)).toBe('true');
  expect(await readFile(path.join(root,'.working_dir/alpha/skills-flag'),'utf8')).toBe('false');
  expect((await set(false)).status).toBe(200);
});

it('accepts same-origin requests and rejects cross-origin mutations', async () => {
  const local = {origin: new URL(base).origin, 'sec-fetch-site': 'same-origin', 'content-type': 'application/json'};
  expect((await fetch(base + '/api/skills', {method: 'PUT', headers: local, body: '{"enabled":false}'})).status).toBe(200);
  const cross = {origin: 'https://evil.invalid'};
  const crossSite = {'sec-fetch-site': 'cross-site'};
  for (const headers of [cross, crossSite, {origin: 'null'}]) {
    expect((await fetch(base + '/api/agent/start', {method: 'POST', headers, body: JSON.stringify({sessionId: 'beta'})})).status).toBe(403);
    expect((await fetch(base + '/api/messages', {method: 'POST', headers, body: JSON.stringify({sessionId: 'beta', text: 'hi'})})).status).toBe(403);
    expect((await fetch(base + '/api/agent/stop', {method: 'POST', headers, body: JSON.stringify({sessionId: 'beta'})})).status).toBe(403);
    expect((await fetch(base + '/api/uploads?session=beta&name=x.txt', {method: 'POST', headers, body: 'hi'})).status).toBe(403);
    expect((await fetch(base + '/api/config', {method: 'PUT', headers, body: JSON.stringify({sections: {}})})).status).toBe(403);
    expect((await fetch(base + '/api/sessions?session=beta', {method: 'DELETE', headers})).status).toBe(403);
  }
});

it('checks the configured HTTPS origin behind a proxy', async () => {
  const origin = 'https://vimax.example.org';
  const proxy = spawn(process.execPath, [path.join(here, 'server.mjs')], {env: {
    ...process.env, VIMAX_WORKSPACE_ROOT: root, VIMAX_WEB_PORT: '0', VIMAX_WEB_HOST: '127.0.0.1', VIMAX_WEB_ORIGIN: origin,
  }, stdio: ['ignore', 'pipe', 'inherit']});
  try {
    const [line] = await once(proxy.stdout, 'data');
    const endpoint = String(line).trim().split(' ').at(-1) + '/api/skills';
    const put = value => fetch(endpoint, {
      method: 'PUT', headers: {origin: value, 'content-type': 'application/json'}, body: '{"enabled":false}',
    });
    expect((await put(origin)).status).toBe(200);
    expect((await put(new URL(endpoint).origin)).status).toBe(403);
  } finally {
    const exited = once(proxy, 'exit');
    proxy.kill();
    await exited;
  }
});

it('distinguishes missing artifacts from disallowed links', async () => {
  expect((await fetch(base + '/api/artifact?session=beta&path=missing.mp4')).status).toBe(404);
  await mkdir(path.join(root, 'configs'), {recursive: true});
  const secret = path.join(root, 'configs/agent.local.yaml');
  await writeFile(secret, 'llm:\n  api_key: sk-live-secret\n');
  await symlink(secret, path.join(root, '.working_dir/beta/leak.yaml'));
  expect((await fetch(base + '/api/artifact?session=beta&path=leak.yaml')).status).toBe(403);
  expect((await fetch(base + '/api/artifact?session=beta&path=../../configs/agent.local.yaml')).status).toBe(403);
});

it('bounds declared and chunked JSON bodies and rejects malformed requests', async () => {
  const body = (async function* () { yield 'x'.repeat(600_000); yield 'x'.repeat(500_000); })();
  expect((await fetch(base + '/api/messages', {method: 'POST', body, duplex: 'half'})).status).toBe(413);
  expect((await post('/api/messages', null)).status).toBe(400);

  const huge = JSON.stringify({sessionId: 'beta', text: 'x'.repeat(1_050_000)});
  expect((await fetch(base + '/api/messages', {method: 'POST', body: huge})).status).toBe(413);
  expect((await fetch(base + '/api/messages', {method: 'POST', body: '{bad-json'})).status).toBe(400);
});
