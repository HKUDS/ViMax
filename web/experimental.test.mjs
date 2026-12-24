import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createServer} from 'node:http';
import {existsSync} from 'node:fs';
import {copyFile, mkdir, mkdtemp, readFile, rm, symlink} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {expect, it} from 'vitest';

// Real Pi SDK and Web/Python bridge, deterministic OpenAI-compatible chat endpoint.
const [major, minor] = process.versions.node.split('.').map(Number);
const piAvailable = (major > 22 || (major === 22 && minor >= 19)) &&
  existsSync(new URL('./node_modules/@earendil-works/pi-coding-agent/package.json', import.meta.url));
it.runIf(piAvailable).each([
  ['source', undefined, 'experimental'],
  ['installed', '2', 'experimental'],
  ['source', '0', 'experimental'],
  ['source', '0', 'adaptive'],
  ['installed', '1', 'adaptive'],
])('uses project tools and resumes the same project (%s, image limit %s, %s)', async (layout, imageLimit, mode) => {
  const requests = [];
  const auth = [];
  const provider = createServer(async (req, res) => {
    let body = '';
    for await (const chunk of req) body += chunk;
    auth.push(req.headers.authorization);
    requests.push(JSON.parse(body));
    res.writeHead(200, {'Content-Type': 'text/event-stream'});
    const write = (delta, finish_reason = null) => res.write('data: ' + JSON.stringify({
      id: 'test', object: 'chat.completion.chunk', model: 'test-model', created: 1,
      choices: [{index: 0, delta, finish_reason}],
    }) + '\n\n');
    if (requests.length === 1) {
      write({role: 'assistant', tool_calls: [{index: 0, id: 'call_1', type: 'function', function: {
        name: 'write_file', arguments: JSON.stringify({path: mode + '/script.md', content: 'The lighthouse'}),
      }}]});
      write({}, 'tool_calls');
    } else {
      write({role: 'assistant', content: 'Saved the script.'});
      write({}, 'stop');
    }
    res.end('data: [DONE]\n\n');
  });
  provider.listen(0, '127.0.0.1');
  await once(provider, 'listening');
  const root = await mkdtemp(path.join(os.tmpdir(), 'vimax-pi-test-'));
  const source = path.dirname(fileURLToPath(import.meta.url));
  const client = layout === 'installed' ? path.join(root, '.vimax/clients/test/web') : source;
  if (layout === 'installed') {
    await mkdir(client, {recursive: true});
    for (const file of ['server.mjs', 'server-lib.mjs', 'config-store.mjs', 'experimental.mjs']) {
      await copyFile(path.join(source, file), path.join(client, file));
    }
    await symlink(path.join(source, 'node_modules'), path.join(client, 'node_modules'), 'junction');
  }
  const server = spawn(process.execPath, [path.join(client, 'server.mjs')], {
    env: {...process.env, VIMAX_WORKSPACE_ROOT: root, VIMAX_WEB_PORT: '0', VIMAX_WEB_HOST: '127.0.0.1',
      VIMAX_AGENT_ENTRY: layout === 'installed' ? path.resolve(source, '../main_agent.py') : undefined,
      VIMAX_EXPERIMENTAL_MAX_IMAGES: imageLimit,
      VIMAX_ADAPTIVE_MAX_IMAGES: '2', VIMAX_ADAPTIVE_MAX_VIDEOS: '1',
      VIMAX_VIDEO_BASE_URL: 'https://openrouter.ai/api/v1', VIMAX_VIDEO_MODEL: 'google/veo-3.1-lite',
      PYTHONPATH: '',
      VIMAX_PYTHON_CMD: process.env.VIMAX_PYTHON_CMD || 'python3',
      VIMAX_LLM_BASE_URL: 'http://127.0.0.1:' + provider.address().port + '/v1',
      VIMAX_LLM_API_KEY: 'test-only', VIMAX_LLM_MODEL: 'test-model'},
  });
  try {
    const [line] = await once(server.stdout, 'data');
    const url = String(line).trim().split(' ').at(-1);
    expect((await (await fetch(url + '/api/config')).json()).aspectRatios).toContain('16:9');
    const post = (route, body) => fetch(url + '/api/' + route, {method: 'POST',
      headers: {'content-type': 'application/json'}, body: JSON.stringify(body)});
    const {sessionId} = await (await post('agent/start', {mode, newSession: true})).json();
    expect(sessionId).toBeTruthy();
    expect((await (await fetch(url + '/api/sessions')).json()).sessions[0].creationMode).toBe(mode);
    const policy = {images: Number(imageLimit || 0), videos: 1};
    if (mode === 'adaptive') {
      const state = await (await post('adaptive', {sessionId, action: 'state'})).json();
      expect(state.caps.modes).toEqual(['text', 'frames']);
      expect((await post('adaptive', {sessionId, action: 'generate_video'})).status).toBe(400);
    }
    expect((await post('messages', {sessionId, text: 'wrong runtime'})).status).toBe(409);
    expect((await post('messages', {sessionId, mode, policy, text: 'Write the script'})).status).toBe(202);
    // History is persisted just before "done". Wait for the same idle snapshot as the UI.
    async function history() {
      const {body} = await fetch(url + '/api/events?session=' + sessionId);
      let text = '';
      const decoder = new TextDecoder();
      for await (const chunk of body) {
        text += decoder.decode(chunk, {stream: true});
        if (text.includes('\n\n')) break;
      }
      const snapshot = JSON.parse(text.split('\n')[0].slice(6));
      return snapshot.live ? [] : snapshot.messages;
    }
    await expect.poll(async () => (await history()).at(-1)?.text, {timeout: 15000}).toBe('Saved the script.');
    expect(await readFile(path.join(root, '.working_dir', sessionId, mode + '/script.md'), 'utf8')).toBe('The lighthouse');
    const system = requests[0].messages.find(m => m.role === 'system').content;
    if (mode === 'adaptive') {
      expect(system).toContain('adaptive/scene_N/storyboard.json');
      expect(system).not.toContain('Never invoke a video model');
    } else {
      expect(system).toContain(imageLimit === '0' ? 'Image generation is disabled' : `Image generation limit this turn: ${imageLimit ?? 4}`);
      expect(system).toContain('Never invoke a video model');
    }
    expect(requests[0].tools.map(t => t.function.name).sort()).toEqual([
      'design_characters', ...(imageLimit === '0' ? [] : ['generate_image']), 'generate_script', 'generate_storyboard', 'list_files',
      'preview_render', 'read_file', 'render_code', 'render_image', 'view_image', 'write_file',
      ...(mode === 'adaptive' ? ['generate_video', 'inspect_video', 'compose_video', 'list_assets', 'resume_video', 'save_decision', 'import_video'] : []),
    ].sort());
    expect(requests[1].messages.some(m => m.role === 'tool' && JSON.stringify(m).includes('The lighthouse'))).toBe(true);
    expect(auth[0]).toBe('Bearer test-only');
    expect(JSON.stringify(requests)).not.toContain('test-only');
    expect((await (await post('agent/start', {mode, sessionId})).json()).sessionId).toBe(sessionId);
    expect((await post('messages', {mode, sessionId, text: 'Continue'})).status).toBe(202);
    await expect.poll(async () => (await history()).length, {timeout: 10000}).toBe(5);
    expect(JSON.stringify(requests[2].messages)).toContain('Write the script');
    if (mode === 'adaptive') expect(requests[2].tools.map(t => t.function.name)).not.toContain('generate_video');
  } finally {
    server.kill();
    provider.close();
    await rm(root, {recursive: true, force: true});
  }
}, 35000);
