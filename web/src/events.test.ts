import {describe, expect, it} from 'vitest';
import {applyAgentEvent, appendLocalUser, composeAgentPrompt, createChatState, humanize} from './events';

describe('agent event mapping', () => {
  it('tracks simultaneous calls to the same tool by id, including replay', () => {
    const live = {text: 'render', turnId: 't', events: [
      {type: 'tool_start', tool: {id: 'a', name: 'bash'}},
      {type: 'tool_start', tool: {id: 'b', name: 'bash'}},
      {type: 'tool_result', tool_result: {id: 'a', name: 'bash', ok: false, content: 'Bad source'}},
    ], generating: ['b']};
    const state = applyAgentEvent(createChatState(), {type: 'workspace_snapshot', live});
    expect(state.messages.slice(1).map(m => m.status)).toEqual(['error', 'running']);
    expect(state.generating).toEqual(['b']);
    const done = applyAgentEvent(state, {type: 'tool_result', tool_result: {id: 'b', name: 'bash', ok: true}});
    expect(done.messages.slice(1).map(m => m.status)).toEqual(['error', 'done']);
  });
  it('restores active shot slots independently of replay and clears them on stop or completion', () => {
    const live = {text: 'render', events: [], generating: ['a', 'b']};
    const s = applyAgentEvent(createChatState(), {type: 'workspace_snapshot', live});
    expect(s.generating).toEqual(['a', 'b']);
    for (const event of [{type: 'bridge_status', status: 'stopped'}, {type: 'error'}, {type: 'done'}]) {
      expect(applyAgentEvent(s, event).generating).toEqual([]);
    }
  });
  it('replaces stale UI with history and one live turn on every reconnect', () => {
    const snapshot = {type: 'workspace_snapshot', messages: [], live: {
      text: 'plan a scene',
      events: [{type: 'turn', turn_id: 't1'}, {type: 'tool_start', tool: {id: 'a', name: 'planning'}},
        {type: 'tool_progress', tool: {name: 'planning'}, progress: {stage: 'shots', message: 'Reading shots'}}],
    }};
    const first = applyAgentEvent(createChatState(), snapshot);
    const again = applyAgentEvent(first, snapshot);
    expect(again.busy).toBe(true);
    expect(again.messages.map(m => m.text)).toEqual(['plan a scene', 'Reading shots']);
    expect(applyAgentEvent(again, {type: 'workspace_snapshot', live: null, messages: []})).toEqual(createChatState());
  });
  it('streams assistant text into one message', () => {
    let state = appendLocalUser(createChatState(), 'Make a short film');
    state = applyAgentEvent(state, {type: 'turn', turn_id: 'turn-1'});
    state = applyAgentEvent(state, {type: 'token', turn_id: 'turn-1', delta: 'Planning'});
    state = applyAgentEvent(state, {type: 'token', turn_id: 'turn-1', delta: ' ready'});
    state = applyAgentEvent(state, {type: 'done', turn_id: 'turn-1'});
    expect(state.messages.at(-1)).toMatchObject({role: 'assistant', text: 'Planning ready'});
    expect(state.busy).toBe(false);
  });

  it('updates a running tool instead of appending every progress event', () => {
    let state = createChatState();
    state = applyAgentEvent(state, {type: 'tool_start', turn_id: 'turn-1', tool: {id: 'tool-1', name: 'vimax_render_video'}});
    state = applyAgentEvent(state, {type: 'tool_progress', turn_id: 'turn-1', tool: {name: 'vimax_render_video'}, progress: {stage: 'generate_frames', message: 'Generating frames'}});
    state = applyAgentEvent(state, {type: 'tool_result', turn_id: 'turn-1', tool_result: {name: 'vimax_render_video', ok: true}});
    expect(state.messages).toHaveLength(1);
    expect(state.messages[0]).toMatchObject({tool: 'vimax_render_video', status: 'done', text: 'Completed'});
  });

  it('keeps each composer submission on one stdin line', () => {
    expect(composeAgentPrompt('first line\nsecond line')).toBe('first line second line');
    expect(composeAgentPrompt('Use these references', ['uploads/script.txt', 'uploads/look.png']))
      .toBe('Use these references <workspace_uploads>["uploads/script.txt","uploads/look.png"]</workspace_uploads>');
    expect(humanize('vimax_narrative_planning')).toBe('ViMax Narrative Planning');
  });

  it('ends running tools when the agent process stops', () => {
    let state = applyAgentEvent(createChatState(), {
      type: 'tool_start',
      turn_id: 'turn-1',
      tool: {id: 'tool-1', name: 'vimax_render_video'},
    });
    state = applyAgentEvent(state, {
      type: 'bridge_status',
      status: 'stopped',
      message: 'Configuration updated',
    });
    expect(state.busy).toBe(false);
    expect(state.messages[0]).toMatchObject({
      tool: 'vimax_render_video',
      status: 'error',
      stage: 'interrupted',
      text: 'Configuration updated',
    });
  });
});
