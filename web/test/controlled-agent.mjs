// A deterministic, offline worker for bridge integration tests.
import {existsSync} from 'node:fs';
import {appendFile, writeFile} from 'node:fs/promises';
import readline from 'node:readline';
import {setTimeout as delay} from 'node:timers/promises';

const sessionId = process.argv[process.argv.indexOf('--session') + 1];
const emit = (event) => console.log(JSON.stringify(event));
emit({type: 'workspace_opened', sessionId});
for await (const text of readline.createInterface({input: process.stdin})) {
  const turn_id = 'test-turn';
  emit({type: 'turn', turn_id});
  emit({type: 'tool_start', turn_id, tool: {id: 'p', name: 'planning'}});
  emit({type: 'tool_progress', turn_id, tool: {name: 'planning'}, progress: {stage: 'storyboard', message: 'Planning shots'}});
  await writeFile(`.working_dir/${sessionId}/storyboard.json`, '{}');
  while (!existsSync('finish-turn')) await delay(10);
  const record = {session_id: sessionId, turn_id, raw_user_input: text, final_assistant_text: 'planned'};
  await appendFile('.vimax/logs/loop_history.jsonl', JSON.stringify(record) + '\n');
  emit({type: 'done', turn_id, assistant: 'planned'});
  emit({type: 'session', session: {active_session_id: sessionId}});
}
