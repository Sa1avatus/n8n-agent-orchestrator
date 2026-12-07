/* board-scope-wrapped */
(function () {
"use strict";

const API_TYPES = [
  {
    id: "anthropic",
    label: "Anthropic Messages",
    endpoint_path: "/v1/messages",
    auth_style: "x-api-key",
    needs_translator: false,
    litellm_prefix: "anthropic/",
    extra_fields: ["anthropic-version"],
    capabilities: {
      tools: null,
      parallel_tools: null,
      streaming: null,
      system_message_position: "top-level system",
      prompt_caching: null,
      reasoning_or_thinking: null,
      max_tokens_field: "max_tokens",
      usage_in_stream: null,
      known_quirks: "anthropic-version header; fetched summary called it optional",
    },
    verified: true,
  },
  {
    id: "openai-chat",
    label: "OpenAI Chat Completions",
    endpoint_path: "/chat/completions",
    auth_style: "bearer",
    needs_translator: true,
    litellm_prefix: "openai/",
    extra_fields: [],
    capabilities: {
      tools: null,
      parallel_tools: null,
      streaming: null,
      system_message_position: null,
      prompt_caching: null,
      reasoning_or_thinking: null,
      max_tokens_field: "max_tokens",
      usage_in_stream: null,
      known_quirks: "many local servers implement only part of the spec; " +
        "LiteLLM drops unsupported fields",
    },
    verified: true,
  },
  {
    id: "openai-responses",
    label: "OpenAI Responses",
    endpoint_path: "/responses",
    auth_style: "bearer",
    needs_translator: true,
    litellm_prefix: "openai/",
    extra_fields: [],
    capabilities: {
      tools: null,
      parallel_tools: null,
      streaming: null,
      system_message_position: null,
      prompt_caching: null,
      reasoning_or_thinking: null,
      max_tokens_field: null,
      usage_in_stream: null,
      known_quirks: "off by default",
    },
    verified: false,
  },
];

const CAPABILITY_KEYS = [
  "tools",
  "parallel_tools",
  "streaming",
  "system_message_position",
  "prompt_caching",
  "reasoning_or_thinking",
  "max_tokens_field",
  "usage_in_stream",
  "known_quirks",
];
// The engine of the engine contract whose spec the provider form shows (cli_engine.py:
// CLI_ENGINE_NAME, provider_registry.py:CLI_ENGINE) and the spec fields of cli_engine_spec.py
// in the order the form lists them. A provider row names three of them with the words of the
// template (cli_engine.py:TEMPLATE_KEY_ALIASES), so a field reads its spec name or its alias.
const CLI_ENGINE = "cli";
// kind: "list" renders a textarea with one row per line, "select" one choice from the options
// of cli_engine_spec.py (PROMPT_MODES, OUTPUT_MODES); without kind the field is a text input.
const CLI_SPEC_FIELDS = [
  { key: "argv", kind: "list", label_key: "prov.cli.argv", label: "argv template" },
  {
    key: "prompt_mode", alias: "prompt_pass", kind: "select",
    options: ["stdin", "file", "argument"], // cli_engine_spec.py: PROMPT_MODES
    label_key: "prov.cli.prompt_mode", label: "prompt mode",
  },
  { key: "resume_flag", label_key: "prov.cli.resume_flag", label: "resume flag" },
  { key: "stop_signal", label_key: "prov.cli.stop_signal", label: "stop signal" },
  {
    key: "grace_seconds", alias: "stop_grace_seconds",
    label_key: "prov.cli.grace_seconds", label: "grace seconds",
  },
  { key: "exit_codes", kind: "list", label_key: "prov.cli.exit_codes", label: "exit-code table" },
  {
    key: "output_mode", kind: "select",
    options: ["text", "jsonl"], // cli_engine_spec.py: OUTPUT_MODES
    label_key: "prov.cli.output_mode", label: "output mode",
  },
  { key: "jsonl_mapper", alias: "mapper", label_key: "prov.cli.mapper", label: "mapper" },
];

// Spec values for the form: argv one item per line, the exit-code table one row "code: class"
// per line (read back by readCliSpec in board_providers_form.js); the rest plain text.
function specValue(row, field) {
  const raw = Object.hasOwn(row, field.key)
    ? row[field.key]
    : (field.alias && Object.hasOwn(row, field.alias) ? row[field.alias] : undefined);
  if (raw === undefined || raw === null) return "";
  if (Array.isArray(raw)) return raw.map(String).join("\n");
  if (typeof raw === "object") {
    return Object.entries(raw).map(([code, failureClass]) => `${code}: ${failureClass}`).join("\n");
  }
  return String(raw);
}

function cliSpecOf(row) {
  const source = row || {};
  const spec = {};
  for (const field of CLI_SPEC_FIELDS) spec[field.key] = specValue(source, field);
  return spec;
}

const NO_TOOLS_WARNING = "no_tools";
const PROVIDER_NAME_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
const PROVIDER_NON_NULL = ["enabled", "api_type", "base_url"];
const PROVIDER_REQUIRED = ["api_type", "base_url"];
const LIMITS = (typeof BoardDefaults !== "undefined" ? BoardDefaults : require("./board_defaults.js")).provider_limits;
const BASE_URL_MAX_CHARS = LIMITS.base_url_max_chars;

function getApiType(apiType) {
  const row = API_TYPES.find((candidate) => candidate.id === apiType);
  if (!row) throw new Error(`unknown api_type: ${apiType}`);
  return row;
}

function fieldsForType(apiType) {
  return [...getApiType(apiType).extra_fields];
}

function routeNote(apiType) {
  return getApiType(apiType).needs_translator ? "litellm" : "direct";
}

function effectiveType(provider, model) {
  const models = provider.models || {};
  const override = Object.hasOwn(models, model) ? models[model] : {};
  const apiType = Object.hasOwn(override, "api_type") ? override.api_type : provider.api_type;
  return getApiType(apiType).id;
}

function effectiveCapabilities(apiType, modelOverrides) {
  const capabilities = { ...getApiType(apiType).capabilities };
  for (const [key, value] of Object.entries(modelOverrides || {})) {
    if (!CAPABILITY_KEYS.includes(key)) throw new Error(`unknown capability: ${key}`);
    capabilities[key] = value;
  }
  return capabilities;
}

function workerWarning(capabilities) {
  return capabilities.tools === false ? NO_TOOLS_WARNING : null;
}

function textCheck(maxChars) {
  return (key, value) => (typeof value === "string" && Array.from(value).length <= maxChars
    ? null
    : `${key} must be text of at most ${maxChars} characters`);
}

function numberCheck(low, high, whole) {
  return (key, value) => {
    const kind = whole ? "a whole number" : "a number";
    const isNumber = typeof value === "number" && Number.isFinite(value);
    if (!isNumber || (whole && !Number.isInteger(value))) return `${key} must be ${kind}`;
    if (value < low || value > high) return `${key} must be between ${low} and ${high}`;
    return null;
  };
}

function flagCheck(key, value) {
  return typeof value === "boolean" ? null : `${key} must be true or false`;
}

function apiTypeCheck(key, value) {
  if (typeof value !== "string") return `${key} must be text`;
  return API_TYPES.some((row) => row.id === value) ? null : `unknown api_type: ${value}`;
}

// The engine registry lives on the server: ui.engines is only the list of options, and the
// server refuses an engine it does not have with the registered names. Here the shape is
// checked so the request reaches the server and its message is the one shown.
function engineCheck(key, value) {
  return typeof value === "string" ? null : `${key} must be text`;
}

function isHttpUrlWithHost(value) {
  const match = /^([A-Za-z][A-Za-z0-9+.-]*):\/\/([^/?#]*)/.exec(value);
  if (!match || !["http", "https"].includes(match[1].toLowerCase()) || match[2].includes("@")) {
    return false;
  }
  try {
    return new URL(value).hostname !== "";
  } catch {
    return false;
  }
}

function baseUrlCheck(key, value) {
  if (typeof value !== "string" || value.length > BASE_URL_MAX_CHARS) {
    return `${key} must be text of at most ${BASE_URL_MAX_CHARS} characters`;
  }
  return isHttpUrlWithHost(value)
    ? null
    : `${key} must be an http or https URL with a host and no userinfo`;
}

const CLI_PROMPT_MODES = ["stdin", "file", "argument"];
const CLI_STOP_SIGNALS = ["SIGINT", "SIGTERM", "SIGQUIT"];
const CLI_OUTPUT_MODES = ["text", "jsonl"];

function cliArgvCheck(key, value) {
  if (!Array.isArray(value) || value.length === 0 || value.length > 32) {
    return `${key} must be a non-empty list of at most 32 arguments`;
  }

  if (value.some((item) =>
    typeof item !== "string" || !item.trim() || item.length > 2048
  )) {
    return `${key} must contain non-empty strings`;
  }

  return null;
}

function cliPromptModeCheck(key, value) {
  return CLI_PROMPT_MODES.includes(value)
    ? null
    : `${key} must be one of ${CLI_PROMPT_MODES.join(", ")}`;
}

function cliStopSignalCheck(key, value) {
  return CLI_STOP_SIGNALS.includes(value)
    ? null
    : `${key} must be one of ${CLI_STOP_SIGNALS.join(", ")}`;
}

function cliExitCodesCheck(key, value) {
  if (
    !value ||
    typeof value !== "object" ||
    Array.isArray(value) ||
    Object.keys(value).length === 0
  ) {
    return `${key} must be a non-empty exit-code mapping`;
  }

  for (const [code, failureClass] of Object.entries(value)) {
    if (!/^[1-9]\d*$/.test(code)) {
      return `${key} contains an invalid exit code: ${code}`;
    }

    if (typeof failureClass !== "string" || !failureClass.trim()) {
      return `${key}[${code}] must contain a failure class`;
    }
  }

  return null;
}

function cliResumeFlagCheck(key, value) {
  return typeof value === "string" && value.length > 0 && value.length <= 60
    ? null
    : `${key} must be text of 1 to 60 characters`;
}

function cliMapperCheck(key, value) {
  return typeof value === "string" && value.length <= 64
    ? null
    : `${key} must be text of at most 64 characters`;
}

const PROVIDER_CHECKS = {
  label: textCheck(LIMITS.label_max_chars),
  api_type: apiTypeCheck,
  engine: engineCheck,
  base_url: baseUrlCheck,

  enabled: flagCheck,
  context_tokens: numberCheck(...LIMITS.context_tokens, true),
  compact_pct: numberCheck(...LIMITS.compact_pct, false),
  compact_min_pct: numberCheck(...LIMITS.compact_min_pct, false),
  max_output_tokens: numberCheck(...LIMITS.max_output_tokens, true),

  tools: textCheck(LIMITS.tools_max_chars),
  search_first: flagCheck,
  retry_fresh_session: flagCheck,
  notes: textCheck(LIMITS.notes_max_chars),

  // CLI engine specification
  argv: cliArgvCheck,
  prompt_mode: cliPromptModeCheck,
  resume_flag: cliResumeFlagCheck,
  stop_signal: cliStopSignalCheck,
  grace_seconds: numberCheck(1, 60, true),
  exit_codes: cliExitCodesCheck,
  output_mode: (key, value) => CLI_OUTPUT_MODES.includes(value)
    ? null
    : `${key} must be one of ${CLI_OUTPUT_MODES.join(", ")}`,
  jsonl_mapper: cliMapperCheck,
};

function checkFields(fields, checks, nonNull, required = []) {
  const unknown = Object.keys(fields).filter((key) => !Object.hasOwn(checks, key)).sort();
  if (unknown.length) return `unknown field(s): ${unknown.join(", ")}`;
  const missing = required.filter((key) => !Object.hasOwn(fields, key)).sort();
  if (missing.length) return `missing field(s): ${missing.join(", ")}`;
  for (const [key, value] of Object.entries(fields)) {
    if (value === null && nonNull.includes(key)) return `${key} must not be null`;
    if (value !== null) {
      const error = checks[key](key, value);
      if (error) return error;
    }
  }
  return null;
}

function validateProviderForm(fields, { isNew, name }) {
  if (isNew && !(typeof name === "string" && PROVIDER_NAME_RE.test(name))) {
    return `name must match ${PROVIDER_NAME_RE.source}`;
  }
  if (!isNew && Object.keys(fields).length === 0) return "no fields to update";
  return checkFields(fields, PROVIDER_CHECKS, PROVIDER_NON_NULL, isNew ? PROVIDER_REQUIRED : []);
}

function buildSavePayload(fields, { isNew, name, expectedVersion }) {
  return isNew ? { name, ...fields } : { ...fields, expected_version: expectedVersion };
}

const BoardProviders = {
  API_TYPES,
  CAPABILITY_KEYS,
  CLI_ENGINE,
  CLI_SPEC_FIELDS,
  cliSpecOf,
  getApiType,
  fieldsForType,
  routeNote,
  effectiveType,
  effectiveCapabilities,
  workerWarning,
  validateProviderForm,
  buildSavePayload,
};
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardProviders;
} else {
  globalThis.BoardProviders = BoardProviders;
}
})();
