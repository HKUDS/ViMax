import {mkdir, readFile, rename, writeFile} from 'node:fs/promises';
import path from 'node:path';
import {parse, stringify} from 'yaml';
import {appRoot, frameFormats as formats} from './server-lib.mjs';

const SECTION_FIELDS = {
  llm: ['model_provider', 'model', 'base_url'],
  image: ['model', 'base_url'],
  video: ['model', 'base_url'],
  embedding: ['model_provider', 'model', 'base_url'],
  reranker: ['model', 'base_url'],
};

export async function readAgentConfig(repoRoot) {
  const {payload} = await loadConfig(repoRoot);
  return publicConfig(payload);
}

export async function saveAgentConfig(repoRoot, input) {
  if (!input || typeof input !== 'object' || !input.sections || typeof input.sections !== 'object') {
    throw new Error('Configuration sections are required');
  }
  const {configPath, payload} = await loadConfig(repoRoot);
  for (const [section, fields] of Object.entries(SECTION_FIELDS)) {
    const update = input.sections[section];
    if (!update || typeof update !== 'object') continue;
    const current = payload[section] && typeof payload[section] === 'object' ? payload[section] : {};
    for (const field of fields) {
      if (!(field in update)) continue;
      current[field] = validatedValue(update[field], `${section}.${field}`, 2_048);
    }
    if (typeof update.api_key === 'string' && update.api_key.trim()) {
      current.api_key = validatedValue(update.api_key, `${section}.api_key`, 8_192);
    }
    payload[section] = current;
  }
  const temporaryPath = `${configPath}.${process.pid}.tmp`;
  await mkdir(path.dirname(configPath), {recursive: true, mode: 0o700});
  await writeFile(temporaryPath, stringify(payload, {lineWidth: 0}), {mode: 0o600});
  await rename(temporaryPath, configPath);
  return publicConfig(payload);
}

async function loadConfig(repoRoot) {
  const configPath = path.join(repoRoot, 'configs', 'agent.local.yaml');
  let text = '';
  try {
    text = await readFile(configPath, 'utf8');
  } catch (error) {
    if (error?.code !== 'ENOENT') throw error;
    text = await readFile(path.join(appRoot, 'configs/agent.example.yaml'), 'utf8');
  }
  const payload = text ? parse(text) : {};
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    throw new Error('configs/agent.local.yaml must be a YAML mapping');
  }
  return {configPath, payload};
}

function publicConfig(payload) {
  const sections = {};
  for (const [section, fields] of Object.entries(SECTION_FIELDS)) {
    const source = payload[section] && typeof payload[section] === 'object' ? payload[section] : {};
    const result = {};
    for (const field of fields) result[field] = typeof source[field] === 'string' ? source[field] : '';
    result.api_key = '';
    result.has_api_key = Boolean(typeof source.api_key === 'string' && source.api_key.trim());
    sections[section] = result;
  }
  const models = composerModels(sections);
  const choices = (kind) => {
    const base = process.env['VIMAX_' + kind.toUpperCase() + '_BASE_URL'] || sections[kind].base_url || MODEL_DEFAULTS[kind][1];
    let host;
    try { host = new URL(base).hostname; } catch { /* custom endpoint */ }
    return formats.profiles[formats[kind][host + '/' + models[kind].current]] || ['16:9'];
  };
  const video = choices('video');
  return {sections, models, aspectRatios: choices('image').filter((ratio) => video.includes(ratio))};
}

// Presets are scoped to the existing endpoint; selecting a model never moves a key.
const MODEL_PRESETS = {
  'yunwu.ai': {llm: ['gpt-6.3-astra', 'gpt-5.5', 'gpt-4o'], image: ['gemini-3.1-flash-image-preview', 'gemini-2.5-flash-image'], video: ['veo3.1-fast']},
  'openrouter.ai': {
    llm: ['openai/gpt-6.3-astra', 'openai/gpt-4o', 'google/gemini-2.5-flash', 'minimax/minimax-m4', 'deepseek/deepseek-v4.1-flash-1214'],
    image: ['openai/gpt-image-2', 'google/gemini-nano-banana-3', 'bytedance-seed/seedream-5-5', 'black-forest-labs/flux.2-klein-4b'],
    video: ['google/veo-3.1-lite', 'bytedance/seedance-2.0-fast', 'minimax/hailuo-3-max', 'alibaba/happywan'],
  },
  'orvado.dev': {
    llm: ['gpt-6.1-sol', 'gemini-4-neon', 'claude-sonnet-5-5', 'gpt-6.3-astra'],
    image: ['nano-banana-3', 'gpt-image-2.6-sunburst', 'nano-banana-pro', 'gpt-image-2.6-flare'],
    video: ['kling-4.0', 'seedance-2.6-flash', 'seedance-2.6', 'magi-2', 'runway-gen-4.5'],
  },
  'generativelanguage.googleapis.com': {llm: ['gemini-2.5-flash', 'gemini-2.5-pro'], image: ['gemini-2.5-flash-image'], video: ['gemini-omni-1.2-flash', 'veo-3.1-fast-generate-preview']},
  'api.openai.com': {llm: ['gpt-6.3-astra', 'gpt-5.5', 'gpt-4o']},
  'api.minimax.io': {llm: ['MiniMax-M3', 'MiniMax-M2.7', 'MiniMax-M2.7-highspeed']},
};
const MODEL_DEFAULTS = {
  llm: ['gpt-6.3-astra', 'https://yunwu.ai'],
  image: ['gemini-3.1-flash-image-preview', 'https://yunwu.ai'],
  video: ['veo3.1-fast', 'https://openrouter.ai'],
};

function composerModels(sections) {
  const models = {};
  for (const [kind, [fallbackModel, fallbackUrl]] of Object.entries(MODEL_DEFAULTS)) {
    const prefix = 'VIMAX_' + kind.toUpperCase();
    const override = process.env[prefix + '_MODEL'];
    const base = process.env[prefix + '_BASE_URL'] || sections[kind].base_url || fallbackUrl;
    let host;
    try { host = new URL(base).hostname; } catch { /* custom endpoint without presets */ }
    const current = override || sections[kind].model ||
      (kind === 'llm' && host === 'openrouter.ai' ? 'openai/' + fallbackModel : fallbackModel);
    models[kind] = {current, locked: Boolean(override), choices: [...new Set([current, ...(MODEL_PRESETS[host]?.[kind] || [])])]};
  }
  return models;
}

function validatedValue(value, label, maxLength) {
  if (typeof value !== 'string') throw new Error(`${label} must be a string`);
  const normalized = value.trim();
  if (normalized.length > maxLength) throw new Error(`${label} is too long`);
  if (label.endsWith('.base_url') && normalized && !/^https?:\/\//i.test(normalized)) {
    throw new Error(`${label} must use http:// or https://`);
  }
  return normalized;
}
