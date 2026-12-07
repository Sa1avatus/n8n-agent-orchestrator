/* board-scope-wrapped */
(function () {
/* Board providers form (T023): the add or edit form of one provider, its key
 * field and its models table, rendered by board_providers_view.js.
 *
 * build(provider, ui) returns the form element; provider is null for a new one.
 * ui comes from the view: L, el, keyText, write(method, url, body) (sends with the
 * dashboard header, "X-AHAWR-Dashboard": "1" in providerWrite of board_providers_view.js),
 * notify(text) (showNotice of board_dnd.js), reload(), edit(name) and close().
 *
 * The engine select is built from the engine list of the provider answer (ui.engines), and
 * the cli spec block is shown only when the selected engine is the cli engine. The note next
 * to the Engine select names an engine a template asks for that the runner's list does not
 * have, and when the engine list did not load (ui.enginesError) it states the reason, so an
 * empty select is never read as "no engines exist". The save sends
 * the engine and, for the cli engine, the cli spec inside the config fields; the server
 * refuses an engine the registry does not have with the registered names and an invalid spec
 * with the reason of cli_engine_spec.py; those messages go to notify, the form's error place.
 * Opening a provider reads the spec fields back into the block.
 *
 * A save shows what changes and asks for confirmation before it writes: a provider
 * save sends dry_run first and takes the diff from the server, a model save compares
 * the fields with its row. Each write carries expected_version; a 409 conflict goes
 * to notify and the page reloads.
 * The key is write-only: its input is read once for the request and cleared right
 * after the request is sent; no response value is put into a field.
 */
"use strict";

function keyBody(value) {
  return value.trim() ? { key: value } : null;
}

function numberOrText(text) {
  if (text.trim() === "") return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : text;
}

function modelFieldsFrom(raw) {
  let capabilities = null;
  if (raw.capabilities.trim() !== "") {
    try {
      capabilities = JSON.parse(raw.capabilities);
    } catch (err) {
      return { error: err.message };
    }
  }
  return {
    fields: {
      alias: raw.alias,
      price_input_per_mtok_usd: numberOrText(raw.price_input),
      price_output_per_mtok_usd: numberOrText(raw.price_output),
      supports_thinking: raw.supports_thinking,
      api_type: raw.api_type || null,
      capability_overrides: capabilities,
    },
  };
}

// shortcut: an unknown api_type in the stored data throws here and blanks the page, the server validates it on save, upgrade: catch per model
function modelNotes(provider, model) {
  const apiType = model.api_type || provider.api_type;
  const capabilities = BoardProviders.effectiveCapabilities(apiType, model.capability_overrides);
  return {
    noWorker: BoardProviders.workerWarning(capabilities) !== null ||
      Boolean(model.probe_result && model.probe_result.worker_warning),
    notSynced: BoardProviders.routeNote(apiType) === "litellm",
  };
}

function modelChanges(row, fields) {
  const changed = {};
  for (const [key, after] of Object.entries(fields)) {
    const before = row[key] ?? null;
    if (JSON.stringify(before) !== JSON.stringify(after ?? null)) changed[key] = { before, after };
  }
  return changed;
}

function templateFields(template) {
  return { name: template.name, label: template.name, base_url: template.base_url, api_type: template.api_type };
}

function diffText(diff) {
  return Object.entries(diff)
    .map(([key, change]) => key + ": " + JSON.stringify(change.before) + " -> " + JSON.stringify(change.after))
    .join("\n");
}

function providerUrl(name) {
  return "/api/board/providers/" + encodeURIComponent(name);
}

function labelled(ui, key, en, control, extra) {
  return ui.el("label", { className: extra || "" }, [ui.el("span", { textContent: ui.L(key, en) }, []), control]);
}

function header(ui, key, en) {
  return ui.el("th", { textContent: ui.L(key, en) }, []);
}

function yesNo(flag, ui) {
  return flag ? ui.L("prov.yes", "yes") : ui.L("prov.no", "no");
}

function failed(err, ui) {
  if (err.status !== 409) return ui.notify(err.message);
  ui.notify(ui.L("prov.conflict", "Version conflict: the row was changed since it was read. The page is reloaded; check the values and save again."));
  return ui.reload();
}

function apiSelect(current, ui, withInherit) {
  const options = BoardProviders.API_TYPES.map((row) =>
    ui.el("option", { value: row.id, textContent: row.label, selected: row.id === current }, []));
  if (withInherit) {
    options.unshift(ui.el("option", {
      value: "",
      textContent: ui.L("prov.models.inherit", "provider default"),
      selected: !current,
    }, []));
  }
  return ui.el("select", {}, options);
}

// One option per engine the provider answer registered (ui.engines); with no engine list in the
// answer the options are just the engine of the row, the same as before. The engine of the row is
// added as well when the registry does not have it, so the select can carry it and the server
// refuses the save with the registered names (the unknown-engine path); a template engine the
// list does not have is not added: applyTemplate names the compatibility error instead.
// the engine of a row that names none (config.py DEFAULT_ENGINE); the runner's engine list omits it
const DEFAULT_ENGINE = "claude";

function engineSelect(current, ui) {
  const engines = ui.engines || [];
  const names = current && !engines.includes(current) ? engines.concat(current) : engines;
  // a row that names no engine keeps the default one: without this empty option the select
  // showed the first registered engine (cli) for every plain HTTP provider
  const options = names.map((name) => ui.el("option", {
    value: name,
    textContent: name,
    selected: name === current,
  }, []));
  if (engines.length && !current && !engines.includes(DEFAULT_ENGINE)) {
    options.unshift(ui.el("option", {
      value: "",
      textContent: ui.L("prov.engine.default", "default"),
      selected: true,
    }, []));
  }
  return ui.el("select", { id: "prov-engine", className: "bvprov-engine" }, options);
}

// The cli spec as the save sends it: the flat shape validate_cli_spec of cli_engine_spec.py
// reads. argv is one item per line of the textarea, the exit-code table one row "code: class"
// per line; the mapper name goes in only for jsonl output (cli_engine_spec.py rejects it when
// the output mode is text).
function readCliSpec(controls) {
  const exitCodes = {};
  for (const line of controls.exit_codes.value.split("\n")) {
    const code = line.split(":")[0].trim();
    const failureClass = line.split(":").slice(1).join(":").trim();
    if (code && failureClass) exitCodes[Number(code)] = failureClass;
  }
  const spec = {
    argv: controls.argv.value.split("\n").map((line) => line.trim()).filter(Boolean),
    prompt_mode: controls.prompt_mode.value,
    resume_flag: controls.resume_flag.value.trim(),
    stop_signal: controls.stop_signal.value.trim(),
    grace_seconds: numberOrText(controls.grace_seconds.value),
    exit_codes: exitCodes,
    output_mode: controls.output_mode.value,
  };
  if (spec.output_mode === "jsonl") spec.jsonl_mapper = controls.jsonl_mapper.value.trim();
  return spec;
}

// The cli spec of the engine contract (cli_engine_spec.py), shown only for the cli engine:
// cliSpecPanel renders the block (argv and the exit-code table one row per line, prompt mode
// and output mode as selects of the allowed values, the mapper field only while the output
// mode is jsonl) and readCliSpec reads it back for the save.
function cliSpecPanel(engine, ui) {
  const controls = {};
  for (const field of BoardProviders.CLI_SPEC_FIELDS) {
    const id = "prov-cli-" + field.key;
    if (field.kind === "select") {
      controls[field.key] = ui.el("select", { id }, field.options.map((option) =>
        ui.el("option", { value: option, textContent: option }, [])));
    } else if (field.kind === "list") {
      controls[field.key] = ui.el("textarea", { id }, []);
    } else {
      controls[field.key] = ui.el("input", { id, type: "text" }, []);
    }
  }
  // the mapper name exists only for jsonl output: its field is hidden for the other modes
  const mapperField = ui.el("label", { hidden: true }, [
    ui.el("span", { textContent: ui.L("prov.cli.mapper", "mapper") }, []),
    controls.jsonl_mapper,
  ]);
  const showMapper = () => { mapperField.hidden = controls.output_mode.value !== "jsonl"; };
  controls.output_mode.addEventListener("change", showMapper);
  const fill = (row) => {
    for (const [key, value] of Object.entries(BoardProviders.cliSpecOf(row))) {
      controls[key].value = value;
    }
    showMapper();
  };
  const heading = ui.el("h4", { className: "bvprov-cli-note", textContent: ui.L(
    "prov.cli.note",
    "The cli engine runs the command of the engine itself, built from the argv template here.",
  ) }, []);
  const fields = BoardProviders.CLI_SPEC_FIELDS.map((field) =>
    field.key === "jsonl_mapper"
      ? mapperField
      : labelled(ui, field.label_key, field.label, controls[field.key]));
  const container = ui.el("div", {
    id: "prov-cli-spec",
    className: "bvprov-cli-spec",
    hidden: engine !== BoardProviders.CLI_ENGINE,
  }, [heading, ...fields]);
  return { container, fill, read: () => readCliSpec(controls) };
}

function fillTypeNotes(node, apiType, ui) {
  node.textContent = "";
  if (BoardProviders.routeNote(apiType) === "litellm") {
    node.appendChild(ui.el("p", { textContent: ui.L("prov.form.litellm", "This type goes through LiteLLM. Its models are not synced from the database: add them to litellm/config.yaml by hand (LiteLLM steps).") }, []));
  }
  const extra = BoardProviders.fieldsForType(apiType);
  if (extra.length) {
    node.appendChild(ui.el("p", { className: "mono", textContent: ui.L("prov.form.extra", "Sent with each request: {fields}", { fields: extra.join(", ") }) }, []));
  }
}

async function saveProvider(provider, inputs, ui) {
  const isNew = provider === null;
  const name = isNew ? inputs.name.value : provider.name;
  // shortcut: the providers row stores no engine or cli spec (no such columns in board.py
  // _PROVIDER_FIELDS), so the server validates the engine against the registry and the cli
  // spec with validate_cli_spec of cli_engine_spec.py, then drops both before the write;
  // upgrade when the row gains an engine column and the spec is saved with it.
  const fields = {
    label: inputs.label.value,
    api_type: inputs.api_type.value,
    engine: inputs.engine.value,
    base_url: inputs.base_url.value,
    enabled: inputs.enabled.checked,
    notes: inputs.notes.value,
  };
  const error = BoardProviders.validateProviderForm(fields, { isNew, name });
  if (error) return ui.notify(error);
  // only the cli engine has a spec: the read of the cli block goes into the save as it is
  if (fields.engine === BoardProviders.CLI_ENGINE) Object.assign(fields, inputs.cli.read());
  const saved = ui.L("prov.form.saved", "Provider {name} saved.", { name });
  try {
    if (isNew) {
      await ui.write("POST", "/api/board/providers", BoardProviders.buildSavePayload(fields, { isNew, name }));
      ui.notify(saved);
      if (inputs.icon) {
        // the provider exists now: a refused icon is reported, the form moves on to the saved row
        await inputs.icon.saveNew(name).catch((err) => ui.notify(
          ui.L("prov.icon.failed", "Provider created, but the icon was not saved: {error}", { error: err.message })));
      }
      return ui.edit(name);
    }
    const body = BoardProviders.buildSavePayload(fields, { isNew, name, expectedVersion: provider.version });
    const preview = await ui.write("PUT", providerUrl(name), { ...body, dry_run: true });
    if (!preview.changed) return ui.notify(ui.L("prov.form.nothing", "No changes to save."));
    const question = ui.L("prov.form.diff", "Save these changes to {name}?\n{diff}", { name, diff: diffText(preview.diff) });
    if (!globalThis.confirm(question)) return undefined;
    await ui.write("PUT", providerUrl(name), body);
    ui.notify(saved);
    return ui.reload();
  } catch (err) {
    return failed(err, ui);
  }
}

async function saveKey(name, input, ui) {
  const body = keyBody(input.value);
  if (!body) return ui.notify(ui.L("prov.key.required", "Enter a key first."));
  const sent = ui.write("PUT", providerUrl(name) + "/key", body);
  input.value = "";
  try {
    await sent;
    ui.notify(ui.L("prov.key.saved", "Key of {name} saved. The value is not shown again.", { name }));
    return ui.reload();
  } catch (err) {
    return failed(err, ui);
  }
}

function keySection(provider, ui) {
  const input = ui.el("input", { type: "password", autocomplete: "off" }, []);
  const save = ui.el("button", { type: "button", textContent: ui.L("prov.key.save", "Save key") }, []);
  save.addEventListener("click", () => saveKey(provider.name, input, ui));
  return ui.el("div", { className: "bvprov-key bvprov-card glass" }, [
    ui.el("h4", { textContent: ui.L("prov.key.title", "API key") }, []),
    ui.el("p", { textContent: ui.keyText(provider.key_state) }, []),
    labelled(ui, "prov.key.field", "New key", input),
    save,
  ]);
}

function modelInputs(model, ui) {
  return {
    alias: ui.el("input", { type: "text", value: model.alias ?? "" }, []),
    price_input: ui.el("input", { type: "text", value: String(model.price_input_per_mtok_usd ?? "") }, []),
    price_output: ui.el("input", { type: "text", value: String(model.price_output_per_mtok_usd ?? "") }, []),
    supports_thinking: ui.el("input", { type: "checkbox", checked: Boolean(model.supports_thinking) }, []),
    api_type: apiSelect(model.api_type ?? "", ui, true),
    capabilities: ui.el("textarea", {
      value: model.capability_overrides ? JSON.stringify(model.capability_overrides) : "",
    }, []),
  };
}

function cellNodes(cells, ui) {
  return [
    ui.el("td", {}, [cells.alias]),
    ui.el("td", {}, [cells.price_input]),
    ui.el("td", {}, [cells.price_output]),
    ui.el("td", {}, [cells.supports_thinking]),
    ui.el("td", {}, [cells.api_type]),
    ui.el("td", {}, [cells.capabilities]),
  ];
}

function readModel(cells) {
  return {
    alias: cells.alias.value,
    price_input: cells.price_input.value,
    price_output: cells.price_output.value,
    supports_thinking: cells.supports_thinking.checked,
    api_type: cells.api_type.value,
    capabilities: cells.capabilities.value,
  };
}

async function saveModel(provider, model, cells, ui) {
  const parsed = modelFieldsFrom(readModel(cells));
  if (parsed.error) return ui.notify(ui.L("prov.models.caps_bad", "Capability overrides must be a JSON object: {error}", { error: parsed.error }));
  const changed = modelChanges(model, parsed.fields);
  if (!Object.keys(changed).length) return ui.notify(ui.L("prov.form.nothing", "No changes to save."));
  const question = ui.L("prov.models.diff", "Save these changes to model {model}?\n{diff}", { model: model.model, diff: diffText(changed) });
  if (!globalThis.confirm(question)) return undefined;
  const url = providerUrl(provider.name) + "/models/" + encodeURIComponent(model.model);
  try {
    await ui.write("PUT", url, { expected_version: model.version, ...parsed.fields });
    ui.notify(ui.L("prov.models.saved", "Model {model} saved.", { model: model.model }));
    return ui.reload();
  } catch (err) {
    return failed(err, ui);
  }
}

async function addModel(provider, nameInput, cells, ui) {
  const parsed = modelFieldsFrom(readModel(cells));
  if (parsed.error) return ui.notify(ui.L("prov.models.caps_bad", "Capability overrides must be a JSON object: {error}", { error: parsed.error }));
  const fields = Object.fromEntries(Object.entries(parsed.fields).filter(([, value]) => value !== null));
  const model = nameInput.value;
  try {
    await ui.write("POST", providerUrl(provider.name) + "/models", { model, ...fields });
    ui.notify(ui.L("prov.models.added", "Model {model} added.", { model }));
    return ui.reload();
  } catch (err) {
    return failed(err, ui);
  }
}

function probeText(model, ui) {
  const probe = model.probe_result;
  if (!probe) return "";
  return ui.L("prov.probe_row", "tools {tools}, streaming {streaming}, system {system}", {
    tools: yesNo(probe.tools, ui),
    streaming: yesNo(probe.streaming, ui),
    system: yesNo(probe.system, ui),
  });
}

function warningNodes(notes, ui) {
  const nodes = [];
  if (notes.noWorker) {
    nodes.push(ui.el("p", { className: "bad", textContent: ui.L("prov.models.worker_no", "not usable as a Worker") }, []));
  }
  if (notes.notSynced) {
    nodes.push(ui.el("p", { textContent: ui.L("prov.models.not_synced", "not synced, apply the LiteLLM steps") }, []));
  }
  return nodes;
}

function modelRow(provider, model, ui) {
  const cells = modelInputs(model, ui);
  const save = ui.el("button", { type: "button", textContent: ui.L("prov.models.save", "Save model") }, []);
  save.addEventListener("click", () => saveModel(provider, model, cells, ui));
  return ui.el("tr", {}, [
    ui.el("td", { className: "mono", textContent: model.model }, []),
    ...cellNodes(cells, ui),
    ui.el("td", { textContent: probeText(model, ui) }, []),
    ui.el("td", {}, warningNodes(modelNotes(provider, model), ui)),
    ui.el("td", {}, [save]),
  ]);
}

function newModelRow(provider, ui) {
  const nameInput = ui.el("input", { type: "text" }, []);
  const cells = modelInputs({}, ui);
  const add = ui.el("button", { type: "button", textContent: ui.L("prov.models.add", "Add model") }, []);
  add.addEventListener("click", () => addModel(provider, nameInput, cells, ui));
  return ui.el("tr", {}, [
    ui.el("td", {}, [nameInput]),
    ...cellNodes(cells, ui),
    ui.el("td", {}, []),
    ui.el("td", {}, []),
    ui.el("td", {}, [add]),
  ]);
}

const MAX_LISTED_MODELS = 300;

function listedPrice(model, ui) {
  if (model.free === true) return ui.L("prov.free", "free");
  if (model.price_in == null && model.price_out == null) return "";
  return String(model.price_in ?? "-") + " / " + String(model.price_out ?? "-");
}

async function addPicked(provider, chosen, ui) {
  let added = 0;
  let skipped = 0;
  for (const model of chosen) {
    const fields = { model: model.id };
    if (model.price_in != null) fields.price_input_per_mtok_usd = model.price_in;
    if (model.price_out != null) fields.price_output_per_mtok_usd = model.price_out;
    try {
      await ui.write("POST", providerUrl(provider.name) + "/models", fields);
      added += 1;
    } catch (err) {
      if (err.status === 409) throw err;
      skipped += 1;
    }
  }
  ui.notify(ui.L("prov.fetch.added", "{added} models added, {skipped} skipped.", { added, skipped }));
}

function listedRow(model, picked, redraw, ui) {
  const box = ui.el("input", { type: "checkbox", checked: picked.has(model.id) }, []);
  box.addEventListener("change", () => {
    if (box.checked) picked.add(model.id);
    else picked.delete(model.id);
    redraw();
  });
  return ui.el("label", { className: "bvprov-listed" }, [
    box,
    ui.el("span", { className: "mono", textContent: model.id }, []),
    ui.el("small", { textContent: listedPrice(model, ui) }, []),
  ]);
}

function showListed(panel, provider, body, ui) {
  panel.textContent = "";
  if (body.status !== 200) {
    const status = body.status == null ? "-" : String(body.status);
    panel.appendChild(ui.el("p", { className: "bad", textContent: ui.L("prov.fetch.failed", "The provider did not return a model list (status {status}).", { status }) }, []));
    return;
  }
  const have = new Set((provider.models || []).map((m) => m.model));
  const models = body.models.filter((m) => !have.has(m.id));
  const picked = new Set();
  const filter = ui.el("input", { type: "text", placeholder: ui.L("prov.fetch.filter", "Filter by name") }, []);
  const freeOnly = ui.el("input", { type: "checkbox" }, []);
  const count = ui.el("small", {}, []);
  const list = ui.el("div", { className: "bvprov-listing" }, []);
  const add = ui.el("button", { type: "button", className: "pri" }, []);
  const all = ui.el("button", { type: "button", textContent: ui.L("prov.fetch.all", "Select shown") }, []);
  const shown = () => models.filter((m) => (!freeOnly.checked || m.free === true)
    && m.id.toLowerCase().includes(filter.value.trim().toLowerCase()));
  const redraw = () => {
    const rows = shown();
    list.textContent = "";
    for (const model of rows.slice(0, MAX_LISTED_MODELS)) list.appendChild(listedRow(model, picked, redraw, ui));
    count.textContent = ui.L("prov.fetch.count", "{shown} of {total} models", { shown: rows.length, total: models.length });
    add.textContent = ui.L("prov.fetch.add", "Add selected ({n})", { n: picked.size });
  };
  filter.addEventListener("input", redraw);
  freeOnly.addEventListener("change", redraw);
  all.addEventListener("click", () => {
    for (const model of shown().slice(0, MAX_LISTED_MODELS)) picked.add(model.id);
    redraw();
  });
  add.addEventListener("click", async () => {
    if (!picked.size) return;
    try {
      await addPicked(provider, models.filter((m) => picked.has(m.id)), ui);
      await ui.reload();
    } catch (err) {
      await failed(err, ui);
    }
  });
  const free = ui.el("label", {}, [freeOnly, ui.el("span", { textContent: ui.L("prov.fetch.free", "Free only") }, [])]);
  panel.appendChild(ui.el("div", { className: "bvprov-fetchbar" }, [filter, free, all, add]));
  panel.appendChild(count);
  panel.appendChild(list);
  redraw();
}

function fetchControls(provider, ui) {
  const panel = ui.el("div", { className: "bvprov-fetch" }, []);
  const button = ui.el("button", { type: "button", textContent: ui.L("prov.fetch", "Fetch models") }, []);
  button.addEventListener("click", async () => {
    try {
      showListed(panel, provider, await ui.read(providerUrl(provider.name) + "/available-models"), ui);
    } catch (err) {
      await failed(err, ui);
    }
  });
  return { button, panel };
}

function modelsSection(provider, ui) {
  const models = provider.models || [];
  const head = ui.el("tr", {}, [
    header(ui, "prov.form.name", "Name"),
    header(ui, "prov.models.col.alias", "Alias"),
    header(ui, "prov.models.col.in", "Price in, USD per 1M tokens"),
    header(ui, "prov.models.col.out", "Price out, USD per 1M tokens"),
    header(ui, "prov.models.col.thinking", "Thinking"),
    header(ui, "prov.models.col.type", "API type override"),
    header(ui, "prov.models.col.caps", "Capability overrides"),
    header(ui, "prov.probe", "Probe"),
    header(ui, "prov.col.note", "Note"),
    header(ui, "prov.col.apply", "Apply"),
  ]);
  const rows = models.map((model) => modelRow(provider, model, ui));
  const fetcher = fetchControls(provider, ui);
  return ui.el("div", { className: "bvprov-card glass" }, [
    ui.el("div", { className: "bvprov-sechead" }, [
      ui.el("h4", { textContent: ui.L("prov.models.title", "Models") }, []),
      isAccount(provider) ? null : fetcher.button,
    ].filter(Boolean)),
    fetcher.panel,
    models.length ? null : ui.el("p", { textContent: ui.L("prov.models.none", "No models yet.") }, []),
    ui.el("div", { className: "bvprov-tablewrap" }, [
      ui.el("table", { className: "t" }, [head, ...rows, newModelRow(provider, ui)]),
    ]),
    ui.el("p", { textContent: ui.L("prov.models.caps_note", "JSON object with only the values that differ from the API type, e.g. tools set to false.") }, []),
  ].filter(Boolean));
}

// The opencode row appears in ui.templates only while the opencode_engine flag is on
// (provider_registry.py available_templates); its label and hint come from the i18n keys.
const OPENCODE_TEMPLATE_NAME = "opencode";
const OPENCODE_STRATA_TEMPLATE_NAME = "opencodestrata";

// The strata hint and the model-format line are page text, so they go through L() like the hint
// of the opencode row; the strata text is the hint of provider_templates.json verbatim and the
// model-format line quotes the --model wording of the binary (docs/opencode-engine.md step 4).
function templateHintText(template, ui) {
  if (template.name === OPENCODE_TEMPLATE_NAME) {
    return ui.L("prov.opencode.hint", "Experimental: the opencode template runs the OpenCode CLI through the cli engine; the opencode_engine feature flag is off by default until the fixture recordings are checked.");
  }
  if (template.name === OPENCODE_STRATA_TEMPLATE_NAME) {
    const modelFormat = ui.L("prov.opencode.model_format", "the --model argument takes provider/model; the provider part comes from the operator's bare opencode run, see docs/opencode-engine.md step 4");
    return modelFormat + "; " + ui.L(
      "prov.opencode.strata.hint",
      "the same OpenCode CLI spec as the opencode row above, aimed at the local Strata gateway the HERMESSTRATA provider reaches: the base URL, the model and the key reference are read from the provider profile of the run, never from this row; the operator mirrors the row into the providers table and the fixture gap of the opencode row (run_cancelled.txt) applies here too",
    );
  }
  return template.hint;
}

function templateOptionLabel(template, ui) {
  if (template.name !== OPENCODE_TEMPLATE_NAME) return template.name;
  return ui.L("prov.opencode.label", "OpenCode (experimental)");
}

function templateRow(ui, inputs, typeNotes, cli, setEngine, engineMismatch) {
  const templates = ui.templates || [];
  const select = ui.el("select", {}, [
    ui.el("option", { value: "", textContent: ui.L("prov.form.template", "Add from template") }, []),
    ...templates.map((template) => ui.el("option", {
      value: template.name,
      textContent: templateOptionLabel(template, ui),
    }, [])),
  ]);
  const hint = ui.el("p", { className: "bvprov-template-hint" }, []);
  const applyTemplate = () => {
    const template = templates.find((row) => row.name === select.value);
    if (!template) return (hint.textContent = "");
    const fields = templateFields(template);
    inputs.name.value = fields.name;
    inputs.label.value = fields.label;
    inputs.base_url.value = fields.base_url;
    inputs.api_type.value = fields.api_type;
    // the engine of the template is applied only when it is among the options the Dashboard API
    // put into the Engine select (the same presence check setEngine uses): an engine the runner
    // does not list writes the compatibility error next to the select instead of being selected,
    // so the form never carries an engine the server refuses. With no engine list (an older
    // runner) there is nothing to check against, and setEngine keeps the old path.
    const engineName = template.engine ? String(template.engine) : "";
    const listed = Array.from(inputs.engine.options).some((option) => option.value === engineName);
    if (engineName && (ui.engines || []).length && !listed) engineMismatch(engineName);
    else setEngine(engineName);
    cli.fill(template);
    fillTypeNotes(typeNotes, fields.api_type, ui);
    const hintText = templateHintText(template, ui);
    hint.setAttribute("data-template", template.name);
    hint.textContent = hintText + (template.verified
      ? ""
      : " " + ui.L("prov.form.template_unverified", "unverified"));
  };
  const apply = ui.el("button", { type: "button", textContent: ui.L("prov.form.template_apply", "Apply") }, []);
  apply.addEventListener("click", applyTemplate);
  select.addEventListener("change", applyTemplate);
  if (ui.template) {
    select.value = ui.template;
    applyTemplate();
  }
  return ui.el("div", {}, [
    ui.el("label", {}, [ui.el("span", { textContent: ui.L("prov.form.template", "Add from template") }, []), select]),
    apply,
    hint,
  ]);
}

async function deleteProvider(provider, ui) {
  const question = ui.L("prov.delete_confirm", "Delete provider {name}? Its models and its stored key are removed. This cannot be undone.", { name: provider.name });
  if (!globalThis.confirm(question)) return undefined;
  const url = providerUrl(provider.name) + "?expected_version=" + encodeURIComponent(provider.version);
  try {
    await ui.write("DELETE", url);
  } catch (err) {
    return ui.notify(err.message);
  }
  ui.notify(ui.L("prov.deleted", "Provider {name} deleted.", { name: provider.name }));
  ui.close();
  return ui.reload();
}

function providerFields(provider, isNew, ui) {
  const values = provider || {
    label: "", api_type: BoardProviders.API_TYPES[0].id, base_url: "", enabled: true, notes: "",
  };
  const engine = provider && provider.engine ? String(provider.engine) : "";
  // ui.enginesError is the reason the view got from the API when the engine list did not
  // load (the runner-unavailable answer of board_providers_api.py): the note next to the
  // Engine select states it, instead of an empty select reading as "no engines exist".
  const engines = ui.engines || [];
  const enginesNotLoaded = !engines.length && Boolean(ui.enginesError);
  const engineNote = ui.el("p", { className: "bad bvprov-engine-note" }, []);
  if (enginesNotLoaded) {
    engineNote.textContent = ui.L(
      "prov.engine.load_error",
      "The engine list did not load: {reason}. The engine of the row stays; the save is refused until the runner answers.",
      { reason: ui.enginesError },
    );
  }
  // the text of the compatibility error of an engine the runner's list does not have: the guard
  // of applyTemplate and setEngine write the same note, so prov.engine.mismatch is read once
  const engineMismatch = (name) => {
    engineNote.textContent = ui.L(
      "prov.engine.mismatch",
      "Engine {engine} from the template is not in the engine list of the runner"
      + " ({known}); the save of {engine} is refused until the runner registers it.",
      { engine: name, known: engines.join(", ") },
    );
  };
  const inputs = {
    name: ui.el("input", { type: "text", value: isNew ? "" : provider.name, disabled: !isNew }, []),
    label: ui.el("input", { type: "text", value: values.label }, []),
    api_type: apiSelect(values.api_type, ui, false),
    engine: engineSelect(engine, ui),
    base_url: ui.el("input", { type: "text", value: values.base_url }, []),
    enabled: ui.el("input", { type: "checkbox", checked: values.enabled }, []),
    notes: ui.el("textarea", { value: values.notes }, []),
  };
  const cli = cliSpecPanel(engine, ui);
  cli.fill(values);
  inputs.cli = cli; // saveProvider reads the spec of the block with it
  // the cli spec fields are shown only for the cli engine (docs/engine-contract.md)
  const setEngine = (name) => {
    // an engine the runner's list does not have is named next to the select before the save: the
    // compatibility error is visible, not a silent pick of an option the server refuses
    if (name && engines.length && !engines.includes(name)) {
      engineMismatch(name);
    } else if (!enginesNotLoaded) {
      engineNote.textContent = "";
    }
    if (name && !Array.from(inputs.engine.options).some((option) => option.value === name)) {
      inputs.engine.appendChild(ui.el("option", { value: name, textContent: name }, []));
    }
    inputs.engine.value = name;
    cli.container.hidden = name !== BoardProviders.CLI_ENGINE;
  };
  inputs.engine.addEventListener("change", () => setEngine(inputs.engine.value));
  const typeNotes = ui.el("div", {}, []);
  const showTypeNotes = () => fillTypeNotes(typeNotes, inputs.api_type.value, ui);
  inputs.api_type.addEventListener("change", showTypeNotes);
  showTypeNotes();
  const save = ui.el("button", { type: "button", className: "pri", textContent: ui.L("prov.form.save", "Save") }, []);
  save.addEventListener("click", () => saveProvider(provider, inputs, ui));
  const close = ui.el("button", { type: "button", textContent: ui.L("prov.close", "Close") }, []);
  close.addEventListener("click", () => ui.close());
  const server = []; // the rows that describe a server: an account provider has none
  const serverRow = (node) => { server.push(node); return node; };
  const parts = [
    labelled(ui, "prov.form.name", "Name", inputs.name),
    labelled(ui, "prov.form.label", "Label", inputs.label),
    serverRow(labelled(ui, "prov.form.api", "API type", inputs.api_type)),
    serverRow(typeNotes),
    serverRow(labelled(ui, "prov.engine", "Engine", inputs.engine)),
    serverRow(engineNote),
    serverRow(cli.container),
    serverRow(labelled(ui, "prov.form.url", "Base URL", inputs.base_url)),
    labelled(ui, "prov.form.enabled", "Enabled", inputs.enabled, "check"),
    labelled(ui, "prov.form.notes", "Notes", inputs.notes, "wide"),
    ui.el("div", { className: "bvprov-actions wide" }, [save, close]),
  ];
  if (ui.cards) {
    inputs.icon = BoardProviderCards.iconField(provider, ui);
    parts.splice(2, 0, inputs.icon.node);
  }
  if (isNew) parts.unshift(templateRow(ui, inputs, typeNotes, cli, setEngine, engineMismatch));
  if (isAccount(provider)) server.forEach((node) => { node.hidden = true; });
  return ui.el("div", { className: "bvprov-card glass" }, [
    ui.el("h4", { textContent: ui.L("prov.connection", "Connection") }, []),
    ui.el("div", { className: "bvprov-fields" }, parts),
  ]);
}

function isAccount(provider) {
  return typeof BoardProviderCards !== "undefined" && BoardProviderCards.isAccount(provider);
}

function topRow(provider, title, ui) {
  const children = [ui.el("h3", { textContent: title }, [])];
  if (provider) {
    const off = !provider.enabled;
    children.push(ui.el("span", { className: "bvprov-pill" + (off ? " off" : ""), textContent: off ? ui.L("prov.off", "off") : ui.L("prov.on", "enabled") }, []));
    const remove = ui.el("button", { type: "button", className: "danger", textContent: ui.L("prov.delete", "Delete provider") }, []);
    remove.addEventListener("click", () => deleteProvider(provider, ui));
    children.push(ui.el("span", { className: "bvprov-danger-slot" }, [remove]));
  }
  return ui.el("div", { className: "bvprov-top" }, children);
}

function build(provider, ui) {
  const isNew = provider === null;
  const title = isNew
    ? ui.L("prov.form.new", "New provider")
    : ui.L("prov.form.edit", "Provider {name}", { name: provider.name });
  const parts = [topRow(provider, title, ui), providerFields(provider, isNew, ui)];
  if (!isNew && !isAccount(provider)) parts.push(keySection(provider, ui));
  if (!isNew) parts.push(modelsSection(provider, ui));
  return ui.el("section", { className: "bvprov-form glass" }, parts);
}

const BoardProvidersForm = {
  build,
  keyBody,
  numberOrText,
  readCliSpec,
  templateFields,
  modelFieldsFrom,
  modelNotes,
  modelChanges,
  diffText,
};
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardProvidersForm;
} else {
  globalThis.BoardProvidersForm = BoardProvidersForm;
}
})();
