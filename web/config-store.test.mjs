import {mkdtemp, mkdir, readFile, rm, writeFile} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {afterEach, describe, expect, it} from 'vitest';
import {readAgentConfig, saveAgentConfig} from './config-store.mjs';

const roots = [];

afterEach(async () => {
  await Promise.all(roots.splice(0).map((root) => rm(root, {recursive: true, force: true})));
});

async function fixture() {
  const root = await mkdtemp(path.join(os.tmpdir(), 'vimax-config-'));
  roots.push(root);
  await mkdir(path.join(root, 'configs'), {recursive: true});
  await writeFile(path.join(root, 'configs', 'agent.local.yaml'), [
    'llm:',
    '  model_provider: openai',
    '  model: existing-model',
    '  base_url: https://example.test/v1',
    '  api_key: secret-value',
    '',
  ].join('\n'));
  return root;
}

describe('agent config store', () => {
  it('can select Seedream on the first save in an empty workspace', async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), 'vimax-empty-'));
    roots.push(root);
    const model = 'bytedance-seed/seedream-5-5';
    const initial = await readAgentConfig(root);
    expect(initial.sections.llm.model).toBe('openai/gpt-6.3-astra');
    expect(initial.models.image.choices).toContain(model);
    await saveAgentConfig(root, {sections: {image: {model}, video: {model: 'alibaba/happywan'}}});
    const current = await readAgentConfig(root);
    expect(current.sections.image).toMatchObject({model, has_api_key: false});
    expect(current.aspectRatios).toEqual(['16:9', '9:16', '1:1', '4:3', '3:4', '21:9']);
  });

  it('initializes all five services on OpenRouter without copying keys', async () => {
    const root = await fixture();
    await rm(path.join(root, 'configs/agent.local.yaml'));
    const initial = await readAgentConfig(root);
    expect(initial.aspectRatios).toEqual(['16:9', '9:16']);
    for (const section of Object.values(initial.sections)) {
      expect(section.base_url).toBe('https://openrouter.ai/api/v1');
      expect(section.model).toContain('/');
      expect(section.has_api_key).toBe(false);
    }
    await saveAgentConfig(root, {sections: {llm: {model: 'example/custom'}}});
    expect((await readAgentConfig(root)).sections.video).toEqual(initial.sections.video);
    const square = await saveAgentConfig(root, {sections: {video: {model: 'bytedance/seedance-2.0-fast'}}});
    expect(square.aspectRatios).toEqual(['16:9', '9:16', '1:1', '4:3', '3:4', '21:9']);
    const unknown = await saveAgentConfig(root, {sections: {image: {model: 'custom-image'}}});
    expect(unknown.aspectRatios).toEqual(['16:9']);
  });
  it('offers M4, Nano Banana 3 and HappyWan in their respective OpenRouter pickers', async () => {
    const root = await fixture();
    await rm(path.join(root, 'configs/agent.local.yaml'));
    const initial = await readAgentConfig(root);
    const ids = {llm: 'minimax/minimax-m4', image: 'google/gemini-nano-banana-3', video: 'alibaba/happywan'};
    for (const [section, id] of Object.entries(ids)) {
      expect(initial.models[section].choices).toContain(id);
      expect(initial.sections[section].model).not.toBe(id);
      for (const other of Object.keys(ids).filter(k => k !== section)) expect(initial.models[other].choices).not.toContain(id);
    }
    await saveAgentConfig(root, {sections: Object.fromEntries(Object.entries(ids).map(([k, model]) => [k, {model}]))});
    const saved = await readAgentConfig(root);
    for (const [k, model] of Object.entries(ids)) expect(saved.sections[k]).toEqual({...initial.sections[k], model});
    expect(saved.aspectRatios).toEqual(['16:9', '9:16', '1:1', '4:3', '3:4', '21:9']);
  });

  it('never returns stored API keys', async () => {
    const root = await fixture();
    const config = await readAgentConfig(root);
    expect(config.sections.llm).toMatchObject({model: 'existing-model', api_key: '', has_api_key: true});
    expect(JSON.stringify(config)).not.toContain('secret-value');
  });

  it('keeps a stored key when a blank key is saved', async () => {
    const root = await fixture();
    await saveAgentConfig(root, {sections: {llm: {model: 'new-model', api_key: ''}}});
    const saved = await readFile(path.join(root, 'configs', 'agent.local.yaml'), 'utf8');
    expect(saved).toContain('model: new-model');
    expect(saved).toContain('api_key: secret-value');
  });

  it('rejects invalid base URLs', async () => {
    const root = await fixture();
    await expect(saveAgentConfig(root, {sections: {llm: {base_url: 'file:///tmp/key'}}})).rejects.toThrow(/http/);
  });

  it('patches model IDs without changing the endpoint, keys or other models', async () => {
    const root = await fixture();
    const result = await saveAgentConfig(root, {sections: {image: {model: 'custom-image'}}});
    expect(result.models.image.current).toBe('custom-image');
    expect(result.models.llm.choices).toEqual(['existing-model']);
    expect(result.sections.llm).toMatchObject({base_url: 'https://example.test/v1', has_api_key: true});
  });

  it('offers Orvado presets and shared aspect ratios when configured for orvado.dev', async () => {
    const root = await fixture();
    const saved = await saveAgentConfig(root, {
      sections: {
        llm: {base_url: 'https://orvado.dev/v1', model: 'gpt-6.1-sol'},
        image: {base_url: 'https://orvado.dev/v1', model: 'nano-banana-3'},
        video: {base_url: 'https://orvado.dev/v1', model: 'kling-4.0'},
      },
    });
    expect(saved.models.llm.choices).toContain('gemini-4-neon');
    expect(saved.models.image.choices).toContain('gpt-image-2.6-sunburst');
    expect(saved.models.video.choices).toContain('seedance-2.6-flash');
    expect(saved.aspectRatios).toEqual(['16:9', '9:16', '1:1', '21:9']);
  });
});
