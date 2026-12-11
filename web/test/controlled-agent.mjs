// A deterministic, offline worker for bridge integration tests.
import {existsSync} from 'node:fs';
import {appendFile, writeFile} from 'node:fs/promises';
import readline from 'node:readline';
import {setTimeout as delay} from 'node:timers/promises';

const sessionId = process.argv[process.argv.indexOf('--session') + 1];
const emit = (event) => console.log(JSON.stringify(event));
emit({type: 'workspace_opened', sessionId});
let running = false;
let steering = [];
const turn_id = 'test-turn';
readline.createInterface({input: process.stdin}).on('line', async (line) => {
  const {kind, id, turnId, text, skills} = JSON.parse(line);
  if (kind === 'steer') {
    const accepted = running && turnId === turn_id;
    if (accepted) steering.push(text);
    emit({type: 'steer_ack', id, accepted});
    return;
  }
  running = true;
  await writeFile('.working_dir/' + sessionId + '/skills-flag', JSON.stringify(skills === true));
  steering = [];
  emit({type: 'turn', turn_id});
  emit({type: 'tool_start', turn_id, tool: {id: 'p', name: 'planning'}});
  emit({type: 'tool_progress', turn_id, tool: {name: 'planning'}, progress: {stage: 'storyboard', message: 'Planning shots'}});
  await writeFile(`.working_dir/${sessionId}/storyboard.json`, '{}');
  while (!existsSync('finish-turn')) await delay(10);
  const record = {session_id: sessionId, turn_id, raw_user_input: text, steering_inputs: steering, final_assistant_text: 'planned'};
  await appendFile('.vimax/logs/loop_history.jsonl', JSON.stringify(record) + '\n');
  emit({type: 'done', turn_id, assistant: 'planned'});
  emit({type: 'session', session: {active_session_id: sessionId}});
  running = false;
});
