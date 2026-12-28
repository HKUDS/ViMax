import {expect, it} from 'vitest';
import {conversationTurns} from './TurnRail';

it('pairs prompts with readable replies, omitting tools and leaving the pending turn open', () => {
  expect(conversationTurns([
    {id: 'a', role: 'user', text: 'First'},
    {id: 'b', role: 'activity', text: 'internal tool payload'},
    {id: 'c', role: 'assistant', text: '**First** [reply](example.com)'},
    {id: 'd', role: 'user', text: 'Next'},
    {id: 'e', role: 'error', text: 'Interrupted'},
    {id: 'f', role: 'user', text: 'Pending'},
  ])).toEqual([
    {id: 'a', prompt: 'First', answer: 'First reply'},
    {id: 'd', prompt: 'Next', answer: 'Interrupted'},
    {id: 'f', prompt: 'Pending', answer: ''},
  ]);
});
