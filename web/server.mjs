import {constants as fsConstants, createReadStream, existsSync, lstatSync, realpathSync} from 'node:fs';
import {mkdir, open, readFile, rename, writeFile} from 'node:fs/promises';
import {pipeline} from 'node:stream/promises';
import {createServer} from 'node:http';
import {randomUUID} from 'node:crypto';
import path from 'node:path';
import {execFile, spawn} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';
import {readAgentConfig, saveAgentConfig} from './config-store.mjs';
import {
  appRoot,
  artifactContentType,
  deleteSession,
  isEditableShotPath,
  readSessionArtifacts,
  nextGenerating,
  readSessionHistory,
  readSessionState,
  resolveArtifactPath,
  storeWorkspaceUpload,
} from './server-lib.mjs';

const webRoot = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(process.env.VIMAX_WORKSPACE_ROOT || path.resolve(webRoot, '..'));
const skillPreference = path.join(repoRoot, '.vimax', 'web-skills.json');
const execFileAsync = promisify(execFile);
const cliEntry = path.join(appRoot, 'main_cli.py');
const pythonPath = [appRoot, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter);

async function skillsEnabled() {
  try { return JSON.parse(await readFile(skillPreference, 'utf8')).enabled === true; }
  catch (err) { if (err.code === 'ENOENT') return false; throw err; }
}
const isDev = process.argv.includes('--dev');
const host = process.env.VIMAX_WEB_HOST || '127.0.0.1';
const port = Number(process.env.VIMAX_WEB_PORT || 4173);
const publicOrigin = process.env.VIMAX_WEB_ORIGIN ? new URL(process.env.VIMAX_WEB_ORIGIN).origin : null;
const configuredUploadLimit = Number(process.env.VIMAX_WEB_UPLOAD_MAX_BYTES || 100 * 1024 * 1024);
const uploadMaxBytes = Number.isFinite(configuredUploadLimit) && configuredUploadLimit > 0
  ? configuredUploadLimit
  : 100 * 1024 * 1024;
const subscribers = new Set();
let agentProcess = null;
let activeSessionId = '';
let activeMode = 'chat';
let opening = null;
let pending = null;
let turnVersion = 0;
let configVersion = 0;
let savingConfig = false;
let shotAction = null;
let shotWorker = null;
const steerReplies = new Map();

let vite = null;

const server = createServer(async (request, response) => {
  let url;
  try {
    const base = new URL(`http://${request.headers.host || `${host}:${port}`}`);
    url = new URL(request.url || '/', base);
    if (url.origin !== base.origin) return sendJson(response, 400, {error: 'Invalid request target.'});
  } catch {
    return sendJson(response, 400, {error: 'Invalid request URL.'});
  }
  try {
    if (url.pathname.startsWith('/api/') && !['GET', 'HEAD'].includes(request.method || 'GET') && isCrossOriginRequest(request, url)) {
      return sendJson(response, 403, {error: 'Cross-origin requests are not allowed.'});
    }
    const isJson = request.headers['content-type']?.split(';', 1)[0].trim().toLowerCase() === 'application/json';
    if (url.pathname === '/api/events' && request.method === 'GET') {
      return await openEventStream(request, response, url.searchParams.get('session') || '');
    }
    if (url.pathname === '/api/sessions' && request.method === 'GET') {
      return sendJson(response, 200, await readSessionState(repoRoot));
    }
    if (url.pathname === '/api/skills' && request.method === 'GET') {
      const enabled = await skillsEnabled();
      if (!url.searchParams.has('catalog')) return sendJson(response, 200, {enabled});
      const {command, args} = pythonCommand();
      const {stdout} = await execFileAsync(command, [...args, cliEntry, '--workspace', repoRoot, 'skills'], {
        cwd: repoRoot, timeout: 15_000, maxBuffer: 1024 * 1024,
      });
      return sendJson(response, 200, {enabled, ...JSON.parse(stdout)});
    }
    if (url.pathname === '/api/skills' && request.method === 'PUT') {
      if (!isJson) return sendJson(response, 403, {error: 'Expected same-origin JSON.'});
      const {enabled} = await readJsonBody(request, 1024);
      if (typeof enabled !== 'boolean') return sendJson(response, 400, {error: 'Expected enabled to be true or false.'});
      await mkdir(path.dirname(skillPreference), {recursive: true});
      const temp = skillPreference + '.' + randomUUID() + '.tmp';
      await writeFile(temp, JSON.stringify({enabled}), {mode: 0o600, flag: 'wx'});
      await rename(temp, skillPreference);
      return sendJson(response, 200, {enabled});
    }
    if (url.pathname === '/api/config' && request.method === 'GET') {
      return sendJson(response, 200, await readAgentConfig(repoRoot));
    }
    if (url.pathname === '/api/config' && request.method === 'PUT') {
      const body = await readJsonBody(request);
      if (savingConfig || pending || opening || shotAction) return sendJson(response, 409, {error: 'Wait for the active project before changing settings'});
      savingConfig = true;
      try {
        const config = await saveAgentConfig(repoRoot, body);
        configVersion++;
        return sendJson(response, 200, config);
      } finally { savingConfig = false; }
    }
    if (url.pathname === '/api/sessions' && request.method === 'DELETE') {
      const sessionId = url.searchParams.get('session') || '';
      const current = await readSessionState(repoRoot);
      if (!current.sessions.some((session) => session.sessionId === sessionId)) {
        return sendJson(response, 404, {error: 'Project not found'});
      }
      if (opening || pending || shotAction) return sendJson(response, 409, {error: 'Wait for the active project before deleting a project'});
      if (sessionId === activeSessionId) stopAgent('delete');
      const state = await deleteSession(repoRoot, sessionId);
      broadcast({type: 'sessions_changed', ...state, deletedSessionId: sessionId});
      return sendJson(response, 200, state);
    }
    if (url.pathname === '/api/history' && request.method === 'GET') {
      return sendJson(response, 200, {messages: await readSessionHistory(repoRoot, url.searchParams.get('session') || '')});
    }
    if (url.pathname === '/api/artifacts' && request.method === 'GET') {
      return sendJson(response, 200, await readSessionArtifacts(repoRoot, url.searchParams.get('session') || ''));
    }
    if (url.pathname === '/api/artifact' && request.method === 'GET') {
      return await streamArtifact(request, response, url.searchParams.get('session') || '', url.searchParams.get('path') || '');
    }
    if (url.pathname === '/api/adaptive' && request.method === 'POST') {
      if (!isJson) return sendJson(response, 403, {error: 'Expected same-origin JSON.'});
      const body = await readJsonBody(request);
      const {sessionId, action} = body;
      if (!['state', 'confirm', 'compose', 'lock', 'select', 'dismiss'].includes(action)) return sendJson(response, 400, {error: 'Unknown action.'});
      await requireProjectMode(sessionId, 'adaptive');
      if (pending?.sessionId === sessionId && action !== 'state') return sendJson(response, 409, {error: 'Wait for the active turn.'});
      const {command, args} = pythonCommand();
      const job = execFileAsync(command, [...args, '-m', 'agent_runtime.experimental'], {
        cwd: repoRoot, env: {...process.env, PYTHONPATH: pythonPath}, timeout: 300_000, maxBuffer: 16 << 20,
      });
      job.child.stdin.on('error', () => {});
      job.child.stdin.end(JSON.stringify({name: 'adaptive_ui', mode: 'adaptive', sessionId, args: body}));
      const result = JSON.parse((await job).stdout);
      return sendJson(response, result.error ? 422 : 200, result);
    }
    if (url.pathname === '/api/shot-actions' && request.method === 'POST') {
      if (!isJson) return sendJson(response, 403, {error: 'Expected same-origin JSON.'});
      const body = await readJsonBody(request, 512_000);
      const {sessionId, shot, action} = body;
      if (!isEditableShotPath(shot) || !['edit', 'image', 'video'].includes(action)) {
        return sendJson(response, 400, {error: 'Invalid shot action.'});
      }
      await requireProjectMode(sessionId, 'chat');
      if (pending || opening || savingConfig || shotAction) return sendJson(response, 409, {error: 'Wait for the current operation to finish.'});
      shotAction = {sessionId, shot, action};
      const notify = () => broadcast({type: 'shot_action', shotAction}, sessionId);
      notify();
      try {
        await runShotAction(body);
        return sendJson(response, 200, {ok: true});
      } finally { shotAction = null; notify(); }
    }
    if (url.pathname === '/api/uploads' && request.method === 'POST') {
      const sessionId = url.searchParams.get('session') || '';
      const fileName = url.searchParams.get('name') || '';
      const current = await readSessionState(repoRoot);
      if (!current.sessions.some((session) => session.sessionId === sessionId)) {
        return sendJson(response, 404, {error: 'Project not found'});
      }
      const declaredSize = Number(request.headers['content-length'] || 0);
      if (declaredSize > uploadMaxBytes) {
        return sendJson(response, 413, {error: `File exceeds the ${formatByteLimit(uploadMaxBytes)} upload limit`});
      }
      const data = await readBinaryBody(request, uploadMaxBytes);
      const file = await storeWorkspaceUpload(repoRoot, sessionId, fileName, data);
      return sendJson(response, 201, {file});
    }
    if (url.pathname === '/api/agent/start' && request.method === 'POST') {
      const body = await readJsonBody(request);
      const mode = body.mode ?? 'chat';
      if (!['chat', 'experimental', 'adaptive'].includes(mode)) return sendJson(response, 400, {error: 'Invalid creation mode.'});
      if (mode !== 'chat') {
        if (!isJson) return sendJson(response, 403, {error: 'Expected same-origin JSON.'});
        const [major, minor] = process.versions.node.split('.').map(Number);
        if (major < 22 || (major === 22 && minor < 19)) return sendJson(response, 409, {error: 'Code to Video and Adaptive Mode require Node.js 22.19 or newer.'});
        if (!existsSync(path.join(webRoot, 'node_modules/@earendil-works/pi-coding-agent/package.json'))) {
          return sendJson(response, 409, {error: 'Install Pi in web with npm install --include=optional.'});
        }
      }
      const sessionId = typeof body.sessionId === 'string' ? body.sessionId : '';
      const projectName = typeof body.projectName === 'string' ? body.projectName.trim() : '';
      if (projectName.length > 64) {
        return sendJson(response, 400, {error: 'Project name must be 64 characters or fewer'});
      }
      const id = await startAgent({newSession: body.newSession === true, sessionId, projectName, mode});
      return sendJson(response, 200, {ok: true, sessionId: id});
    }
    if (url.pathname === '/api/messages' && request.method === 'POST') {
      const body = await readJsonBody(request);
      if ((body.mode ?? 'chat') !== activeMode) return sendJson(response, 409, {error: 'Creation mode changed. Reconnect to the project.'});
      if (activeMode !== 'chat' && !isJson) return sendJson(response, 403, {error: 'Expected same-origin JSON.'});
      const text = String(body.text || '').trim();
      if (!text) return sendJson(response, 400, {error: 'Message text is required'});
      if (/[\r\n]/.test(text)) return sendJson(response, 400, {error: 'Expected a single prompt line'});
      if (body.steerTurnId) {
        if (!pending || pending.sessionId !== body.sessionId || pending.turnId !== body.steerTurnId || !agentProcess?.stdin.writable) {
          return sendJson(response, 409, {error: 'That turn has ended. Send your message as a new turn.'});
        }
        const id = randomUUID();
        const accepted = new Promise((resolve) => steerReplies.set(id, {resolve, message: String(body.displayText || text)}));
        agentProcess.stdin.write(JSON.stringify({kind: 'steer', id, turnId: pending.turnId, text}) + '\n');
        if (!await accepted) return sendJson(response, 409, {error: 'The agent can no longer accept guidance for this turn.'});
        return sendJson(response, 202, {ok: true});
      }
      const skills = await skillsEnabled();
      if (!body.sessionId || body.sessionId !== activeSessionId || savingConfig || opening || shotAction || !agentProcess?.stdin.writable || pending) {
        return sendJson(response, 409, {error: 'The project is busy or not connected'});
      }
      pending = {sessionId: activeSessionId, mode: activeMode, text: String(body.displayText || text), events: []};
      turnVersion++;
      broadcast({type: 'user_message', message: pending.text});
      agentProcess.stdin.write(JSON.stringify({kind: 'prompt', text, configVersion, sessionId: activeSessionId,
        aspectRatio: body.aspectRatio, skills, policy: activeMode === 'adaptive' ? body.policy : undefined}) + '\n');
      return sendJson(response, 202, {ok: true});
    }
    if (url.pathname === '/api/agent/stop' && request.method === 'POST') {
      const body = await readJsonBody(request);
      if (!pending || body.sessionId !== activeSessionId || (body.turnId && body.turnId !== pending.turnId)) return sendJson(response, 409, {error: 'Not the running turn'});
      stopAgent('user');
      return sendJson(response, 200, {ok: true});
    }
    if (url.pathname === '/api/health' && request.method === 'GET') {
      return sendJson(response, 200, {ok: true, agentRunning: Boolean(agentProcess), activeSessionId});
    }
    if (url.pathname === '/assets/vimax.png' && request.method === 'GET') {
      response.writeHead(200, {'Content-Type': 'image/png', 'Cache-Control': 'public, max-age=3600'});
      await pipeline(createReadStream(process.env.VIMAX_LOGO_PATH || path.join(repoRoot, 'assets', 'vimax.png')), response);
      return;
    }
    if (vite) {
      vite.middlewares(request, response, () => sendJson(response, 404, {error: 'Not found'}));
      return;
    }
    return await serveProductionApp(response, url.pathname);
  } catch (error) {
    if (response.destroyed) return;
    if (response.headersSent) return response.destroy();
    const status = Number(error?.statusCode) || 500;
    if (status === 413) response.setHeader('Connection', 'close');
    sendJson(response, status, {error: error instanceof Error ? error.message : String(error)});
  }
});

if (isDev) {
  vite = await (await import('vite')).createServer({
    root: webRoot,
    server: {middlewareMode: true, hmr: {server}},
    appType: 'spa',
  });
}

server.listen(port, host, () => {
  console.log(`ViMax Web: http://${host}:${server.address().port}`);
});

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

async function requireProjectMode(sessionId, mode) {
  const {sessions} = await readSessionState(repoRoot);
  const project = sessions.find(s => s.sessionId === sessionId);
  if (!project) throw Object.assign(new Error('Project not found.'), {statusCode: 404});
  if (project.creationMode !== mode) {
    throw Object.assign(new Error('This project belongs to a different creation mode.'), {statusCode: 409});
  }
}

async function startAgent({newSession, sessionId, projectName = '', mode}) {
  if (shotAction) throw Object.assign(new Error('Wait for the shot action to finish.'), {statusCode: 409});
  if (savingConfig) throw Object.assign(new Error('Settings are being saved'), {statusCode: 409});
  if (newSession && sessionId) throw new Error('Choose either a new or existing session');
  if (!newSession && !sessionId) throw Object.assign(new Error('A project is required'), {statusCode: 400});
  if (!newSession && agentProcess && activeSessionId === sessionId && mode === activeMode) return opening?.promise ?? sessionId;
  if (!newSession) await requireProjectMode(sessionId, mode);
  if (pending || opening) throw Object.assign(new Error('Another project is running. Wait for it to finish or stop it first.'), {statusCode: 409});
  stopAgent('switch');
  const {command, args} = agentCommand();
  const sessionArgs = newSession
    ? ['--new-session', ...(projectName ? ['--new-session-name', projectName] : [])]
    : sessionId
      ? ['--session', sessionId]
      : [];
  activeSessionId = sessionId;
  activeMode = mode;
  const agentEntry = process.env.VIMAX_AGENT_ENTRY || 'main_agent.py';
  const experiment = mode !== 'chat';
  const workerArgs = experiment
    ? [path.join(webRoot, 'experimental.mjs'), JSON.stringify({sessionId, projectName, mode, python: pythonCommand()})]
    : [...args, agentEntry, '--jsonl', '--stdin-repl', '--web-bridge', ...sessionArgs];
  const child = spawn(experiment ? process.execPath : command, workerArgs, {
    cwd: repoRoot,
    env: experiment ? {...process.env, PYTHONPATH: pythonPath} : process.env,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  agentProcess = child;
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  opening = {promise, resolve, reject};
  const timeout = setTimeout(() => {
    if (child === agentProcess && opening) stopAgent('timeout');
  }, 30_000);
  child.stdin.on('error', (error) => {
    if (agentProcess === child) stopAgent(error.message);
  });
  let childStdoutBuffer = '';
  broadcast({type: 'bridge_status', status: 'starting', message: newSession ? 'Creating workspace' : 'Opening workspace'});
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', (chunk) => {
    if (agentProcess !== child) return;
    childStdoutBuffer += String(chunk);
    const lines = childStdoutBuffer.split(/\r?\n/);
    childStdoutBuffer = lines.pop() || '';
    for (const line of lines) consumeAgentLine(line);
  });
  child.stderr.setEncoding('utf8');
  child.stderr.on('data', (chunk) => {
    if (agentProcess !== child || experiment) return;
    for (const line of String(chunk).split(/\r?\n/)) {
      if (line.trim()) broadcast({type: 'terminal', stream: 'stderr', line});
    }
  });
  child.on('error', (error) => {
    if (agentProcess !== child) return;
    broadcast({type: 'error', message: `Agent process error: ${error.message}`});
    stopAgent(error.message);
  });
  child.on('exit', (code, signal) => {
    if (agentProcess !== child) return;
    agentProcess = null;
    opening?.reject(new Error('Agent exited before opening the workspace'));
    opening = pending = null;
    rejectUnacknowledgedSteers();
    broadcast({
      type: 'bridge_status',
      status: code === 0 || signal === 'SIGTERM' ? 'stopped' : 'error',
      message: signal ? `Agent stopped by ${signal}` : `Agent exited with code ${code ?? 0}`,
    });
  });
  return promise.finally(() => clearTimeout(timeout));
}

function consumeAgentLine(line) {
  if (!line.trim()) return;
  try {
    const event = JSON.parse(line);
    if (event.type === 'workspace_opened') {
      if (!opening || !event.sessionId) return;
      activeSessionId = event.sessionId;
      opening.resolve(activeSessionId);
      opening = null;
      broadcast({type: 'bridge_status', status: 'ready'});
      void readSessionState(repoRoot).then((state) => broadcast({type: 'sessions_changed', ...state}));
      return;
    }
    if (event.type === 'steer_ack') {
      const reply = steerReplies.get(event.id);
      if (!reply) return;
      steerReplies.delete(event.id);
      if (event.accepted && pending) {
        const update = {type: 'user_steered', turn_id: pending.turnId, message: reply.message, id: event.id};
        rememberEvent(pending, update);
        broadcast(update);
      }
      reply.resolve(Boolean(event.accepted && pending));
      return;
    }
    if (event.type === 'done') {
      pending = null;
      rejectUnacknowledgedSteers();
    }
    if (pending) {
      const current = pending.generating || [];
      const next = nextGenerating(current, event, pending.sessionId);
      if (next !== current) pending.generating = event.generating = next;
      rememberEvent(pending, event);
    }
    broadcast(event);
    if (event.type === 'session') {
      activeSessionId = event.session?.active_session_id || activeSessionId;
      readSessionState(repoRoot).then((state) => broadcast({type: 'sessions_changed', ...state}));
    }
  } catch {
    broadcast({type: 'terminal', stream: 'stdout', line});
  }
}

// Only keep the current turn and only the fields used by the chat UI.
function rememberEvent(turn, event) {
  const {type, turn_id} = event;
  if (type === 'turn') turn.turnId = turn_id;
  let entry;
  if (type === 'turn') entry = {type, turn_id};
  if (type === 'user_steered') entry = event;
  if (type === 'token') entry = {type, turn_id, delta: event.delta};
  if (type === 'tool_start') entry = {type, turn_id, tool: {id: event.tool?.id, name: event.tool?.name}};
  if (type === 'tool_result') {
    const {id, name, ok, content} = event.tool_result || {};
    entry = {type, turn_id, tool_result: {id, name, ok, content: ok ? '' : String(content || '').slice(0, 512)}};
  }
  if (type === 'tool_progress') {
    entry = {type, turn_id, tool: {id: event.tool?.id, name: event.tool?.name}, progress: {stage: event.progress?.stage, message: event.progress?.message}};
    const last = turn.events.at(-1);
    if (last?.type === type && last.tool.name === entry.tool.name && last.tool.id === entry.tool.id) turn.events.pop();
  }
  if (type === 'prompt_trace') entry = {type, turn_id, prompt_trace: {totals: event.prompt_trace?.totals}};
  if (type === 'error') entry = {type, turn_id, message: event.message};
  if (!entry) return;
  turn.events.push(entry);
  if (turn.events.length > 512) turn.events.shift();
}

async function openEventStream(request, response, sessionId) {
  if (!/^[A-Za-z0-9][A-Za-z0-9-]{0,95}$/.test(sessionId)) return sendJson(response, 400, {error: 'Invalid session id'});
  // A turn can finish (and reach the history log) while the disk read is pending.
  let version, turn, messages;
  do {
    version = turnVersion;
    turn = pending;
    messages = await readSessionHistory(repoRoot, sessionId);
    if (response.destroyed) return;
  } while (turn !== pending || version !== turnVersion);
  const live = turn?.sessionId === sessionId ? turn : null;
  if (live?.turnId) messages = messages.filter((m) => !m.id.startsWith(live.turnId + '-'));
  response.writeHead(200, {
    'Content-Type': 'text/event-stream',
    'Cache-Control': 'no-cache, no-transform',
    Connection: 'keep-alive',
    'X-Accel-Buffering': 'no',
  });
  response.write(`data: ${JSON.stringify({type: 'workspace_snapshot', messages, live, shotAction: shotAction?.sessionId === sessionId ? shotAction : null})}\n\n`);
  const subscriber = {response, sessionId};
  subscribers.add(subscriber);
  const heartbeat = setInterval(() => response.write(': keepalive\n\n'), 15_000);
  response.on('close', () => {
    clearInterval(heartbeat);
    subscribers.delete(subscriber);
  });
}

function broadcast(event, targetSession = activeSessionId) {
  const payload = `data: ${JSON.stringify(event)}\n\n`;
  for (const {sessionId, response} of subscribers) {
    if (event.type === 'sessions_changed' || sessionId === targetSession) response.write(payload);
  }
}

function rejectUnacknowledgedSteers() {
  for (const reply of steerReplies.values()) reply.resolve(false);
  steerReplies.clear();
}

function stopAgent(reason) {
  if (!agentProcess) return;
  const child = agentProcess;
  agentProcess = null;
  opening?.reject(new Error(`Agent stopped: ${reason}`));
  opening = pending = null;
  rejectUnacknowledgedSteers();
  child.stdin.end();
  // asyncio.run handles SIGINT by cancelling tasks so the Bash tool can reap its process group.
  child.kill(process.platform !== 'win32' && process.env.VIMAX_ENABLE_BASH === '1' ? 'SIGINT' : 'SIGTERM');
  const message = reason === 'switch'
    ? 'Switching workspace'
    : reason === 'config'
      ? 'Configuration updated'
      : 'Generation stopped';
  broadcast({type: 'bridge_status', status: 'stopped', message});
}

function agentCommand() {
  if (process.env.VIMAX_AGENT_COMMAND) {
    return {command: process.env.VIMAX_AGENT_COMMAND, args: splitArgs(process.env.VIMAX_AGENT_ARGS || '')};
  }
  return pythonCommand();
}

function runShotAction(body) {
  const {command, args} = pythonCommand();
  return new Promise((resolve, reject) => {
    const worker = spawn(command, [...args, '-m', 'agent_runtime.shot_actions'], {
      cwd: repoRoot, env: {...process.env, PYTHONPATH: pythonPath},
      stdio: ['pipe', 'pipe', 'ignore'], timeout: 30 * 60_000,
    });
    shotWorker = worker;
    let tail = '';
    worker.stdout.setEncoding('utf8').on('data', chunk => { tail = (tail + chunk).slice(-2048); });
    worker.stdin.on('error', () => {});
    worker.once('error', () => reject(new Error('Could not start the ViMax Python runtime.')));
    worker.once('close', code => {
      if (shotWorker === worker) shotWorker = null;
      if (code === 0) return resolve();
      const error = tail.match(/^SHOT_ACTION_ERROR (".*")$/m);
      reject(Object.assign(new Error(code === 2 && error ? JSON.parse(error[1]) : 'Shot action failed. Check model settings and shot inputs. The previous file was kept.'), {statusCode: 422}));
    });
    worker.stdin.end(JSON.stringify(body));
  });
}

function pythonCommand() {
  const configuredPython = process.env.VIMAX_PYTHON_CMD;
  if (configuredPython) return {command: configuredPython, args: []};
  const bundledUv = process.env.VIMAX_UV_CMD || path.join(process.env.HOME || '', '.local', 'bin', 'uv');
  if (bundledUv && existsSync(bundledUv)) return {command: bundledUv, args: ['run', 'python']};
  const venvPython = path.join(repoRoot, '.venv', 'bin', 'python3');
  if (existsSync(venvPython)) return {command: venvPython, args: []};
  return {command: 'uv', args: ['run', 'python']};
}

function splitArgs(value) {
  return value.split(/\s+/).map((part) => part.trim()).filter(Boolean);
}

function isCrossOriginRequest(request, url) {
  const origin = request.headers.origin;
  if (origin !== undefined && (origin === 'null' || origin !== (publicOrigin ?? url.origin))) return true;
  const fetchSite = request.headers['sec-fetch-site'];
  if (fetchSite && fetchSite !== 'same-origin' && fetchSite !== 'none') return true;
  return false;
}

const JSON_MAX_BYTES = 1_000_000;

async function readJsonBody(request, maxBytes = JSON_MAX_BYTES) {
  const declaredSize = Number(request.headers['content-length'] || 0);
  if (Number.isFinite(declaredSize) && declaredSize > maxBytes) {
    throw Object.assign(new Error('Request body is too large'), {statusCode: 413});
  }
  const raw = await readBinaryBody(request, maxBytes, 'Request body is too large');
  if (!raw.byteLength) return {};
  try {
    const body = JSON.parse(raw.toString('utf8'));
    if (body && typeof body === 'object' && !Array.isArray(body)) return body;
  } catch {
    throw Object.assign(new Error('Invalid JSON request body'), {statusCode: 400});
  }
  throw Object.assign(new Error('Expected a JSON object'), {statusCode: 400});
}

async function readBinaryBody(request, maxBytes, limitMessage = `File exceeds the ${formatByteLimit(maxBytes)} upload limit`) {
  const chunks = [];
  let size = 0;
  // Preserve the socket long enough to send a 413 for an oversized chunked body.
  for await (const chunk of request.iterator({destroyOnReturn: false})) {
    size += chunk.length;
    if (size > maxBytes) {
      const error = new Error(limitMessage);
      error.statusCode = 413;
      throw error;
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks, size);
}

function formatByteLimit(bytes) {
  return `${Math.max(1, Math.round(bytes / (1024 * 1024)))} MB`;
}

function sendJson(response, status, payload) {
  if (response.writableEnded) return;
  response.writeHead(status, {'Content-Type': 'application/json; charset=utf-8'});
  response.end(JSON.stringify(payload));
}

async function streamArtifact(request, response, sessionId, relativePath) {
  const filePath = resolveArtifactPath(repoRoot, sessionId, relativePath);
  let handle;
  try {
    handle = await open(filePath, fsConstants.O_RDONLY | (fsConstants.O_NOFOLLOW ?? 0));
    const info = await handle.stat();
    if (!info.isFile()) return sendJson(response, 404, {error: 'Artifact not found'});
    // Project source files are not trusted site assets.
    const contentType = /\.(svg|html|js|css)$/i.test(filePath) ? 'text/plain; charset=utf-8' : artifactContentType(filePath);
    const headers = {'Content-Type': contentType, 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, max-age=60', 'Accept-Ranges': 'bytes'};
    const range = request.headers.range;
    let start = 0, end = info.size - 1;
    if (range) {
      const match = /^bytes=(\d*)-(\d*)$/.exec(range);
      if (match && (match[1] || match[2])) {
        start = match[1] ? Number(match[1]) : Math.max(0, info.size - Number(match[2]));
        if (match[1] && match[2]) end = Math.min(end, Number(match[2]));
      } else start = info.size;
      if (start > end) {
        response.writeHead(416, {...headers, 'Content-Range': `bytes */${info.size}`});
        return response.end();
      }
      headers['Content-Range'] = `bytes ${start}-${end}/${info.size}`;
    }
    response.writeHead(range ? 206 : 200, {...headers, 'Content-Length': end - start + 1});
    if (!info.size) return response.end();
    await pipeline(handle.createReadStream({start, end}), response);
  } catch (error) {
    if (response.destroyed) return;
    if (response.headersSent) return response.destroy();
    if (error.code === 'ENOENT' || error.code === 'ENOTDIR') return sendJson(response, 404, {error: 'Artifact not found'});
    if (error.code === 'ELOOP') return sendJson(response, 403, {error: 'Artifact path escapes the active session'});
    throw error;
  } finally {
    await handle?.close();
  }
}

async function serveProductionApp(response, pathname) {
  const requested = pathname === '/' ? 'index.html' : pathname.replace(/^\/+/, '');
  const distRoot = path.resolve(webRoot, 'dist');
  const candidate = path.resolve(distRoot, requested);
  const filePath = candidate.startsWith(`${distRoot}${path.sep}`) && existsSync(candidate)
    ? candidate : path.join(distRoot, 'index.html');
  if (!lstatSync(filePath, {throwIfNoEntry: false})?.isFile() ||
      !realpathSync(filePath).startsWith(`${realpathSync(distRoot)}${path.sep}`)) {
    return sendJson(response, 404, {error: 'Not found'});
  }
  const body = await readFile(filePath);
  response.writeHead(200, {'Content-Type': artifactContentType(filePath)});
  response.end(body);
}

function shutdown() {
  shotWorker?.kill('SIGTERM');
  stopAgent('shutdown');
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1_000).unref();
}
