/* board-scope-wrapped */
(function () {
/* Provider tiles (flag provider_cards): the tile grid of the Providers page, the icon of each
 * provider and the icon field of the provider form. The custom icon comes with the providers
 * answer (provider.icon, a data URL); every icon is shown through <img>.
 */
"use strict";

const ICON_MAX_KB = 128; // provider_icons.py: ICON_MAX_BYTES
const ICON_TYPES = ["image/png", "image/jpeg", "image/webp", "image/svg+xml"];
// a tile with a sign-in is titled by its engine; the provider keeps its own name in settings
const ENGINE_TITLES = { claude: "claudecode" };
// the provider record that holds the settings of an engine's own account (engine_route.CHATGPT_ACCOUNT_URL)
const ACCOUNT_PROVIDERS = {
  codex: { name: "codex", label: "ChatGPT account", api_type: "openai-responses", base_url: "https://chatgpt.com/backend-api/codex" },
};

function isAccount(provider) {
  return Boolean(provider) && Object.values(ACCOUNT_PROVIDERS).some((a) => a.base_url === provider.base_url);
}

function svg(color, body) {
  return "data:image/svg+xml," + encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="' + color +
    '" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + body + "</svg>");
}

// Claude, OpenAI and OpenCode: the simple-icons paths the dashboard header draws (SOURCE_CLIENTS in
// dashboard.html; a test keeps the two equal). shortcut: two copies, move both to one script when
// dashboard.html loads shared marks.
function brand(color, d) {
  return "data:image/svg+xml," + encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="' + color + '"><path d="' + d + '"/></svg>');
}

const BRAND_PATHS = {
  claude: "m4.7144 15.9555 4.7174-2.6471.079-.2307-.079-.1275h-.2307l-.7893-.0486-2.6956-.0729-2.3375-.0971-2.2646-.1214-.5707-.1215-.5343-.7042.0546-.3522.4797-.3218.686.0608 1.5179.1032 2.2767.1578 1.6514.0972 2.4468.255h.3886l.0546-.1579-.1336-.0971-.1032-.0972L6.973 9.8356l-2.55-1.6879-1.3356-.9714-.7225-.4918-.3643-.4614-.1578-1.0078.6557-.7225.8803.0607.2246.0607.8925.686 1.9064 1.4754 2.4893 1.8336.3643.3035.1457-.1032.0182-.0728-.164-.2733-1.3539-2.4467-1.445-2.4893-.6435-1.032-.17-.6194c-.0607-.255-.1032-.4674-.1032-.7285L6.287.1335 6.6997 0l.9957.1336.419.3642.6192 1.4147 1.0018 2.2282 1.5543 3.0296.4553.8985.2429.8318.091.255h.1579v-.1457l.1275-1.706.2368-2.0947.2307-2.6957.0789-.7589.3764-.9107.7468-.4918.5828.2793.4797.686-.0668.4433-.2853 1.8517-.5586 2.9021-.3643 1.9429h.2125l.2429-.2429.9835-1.3053 1.6514-2.0643.7286-.8196.85-.9046.5464-.4311h1.0321l.759 1.1293-.34 1.1657-1.0625 1.3478-.8804 1.1414-1.2628 1.7-.7893 1.36.0729.1093.1882-.0183 2.8535-.607 1.5421-.2794 1.8396-.3157.8318.3886.091.3946-.3278.8075-1.967.4857-2.3072.4614-3.4364.8136-.0425.0304.0486.0607 1.5482.1457.6618.0364h1.621l3.0175.2247.7892.522.4736.6376-.079.4857-1.2142.6193-1.6393-.3886-3.825-.9107-1.3113-.3279h-.1822v.1093l1.0929 1.0686 2.0035 1.8092 2.5075 2.3314.1275.5768-.3218.4554-.34-.0486-2.2039-1.6575-.85-.7468-1.9246-1.621h-.1275v.17l.4432.6496 2.3436 3.5214.1214 1.0807-.17.3521-.6071.2125-.6679-.1214-1.3721-1.9246L14.38 17.959l-1.1414-1.9428-.1397.079-.674 7.2552-.3156.3703-.7286.2793-.6071-.4614-.3218-.7468.3218-1.4753.3886-1.9246.3157-1.53.2853-1.9004.17-.6314-.0121-.0425-.1397.0182-1.4328 1.9672-2.1796 2.9446-1.7243 1.8456-.4128.164-.7164-.3704.0667-.6618.4008-.5889 2.386-3.0357 1.4389-1.882.929-1.0868-.0062-.1579h-.0546l-6.3385 4.1164-1.1293.1457-.4857-.4554.0608-.7467.2307-.2429 1.9064-1.3114Z",
  openai: "M22.2819 9.8211a5.9847 5.9847 0 0 0-.5157-4.9108 6.0462 6.0462 0 0 0-6.5098-2.9A6.0651 6.0651 0 0 0 4.9807 4.1818a5.9847 5.9847 0 0 0-3.9977 2.9 6.0462 6.0462 0 0 0 .7427 7.0966 5.98 5.98 0 0 0 .511 4.9107 6.051 6.051 0 0 0 6.5146 2.9001A5.9847 5.9847 0 0 0 13.2599 24a6.0557 6.0557 0 0 0 5.7718-4.2058 5.9894 5.9894 0 0 0 3.9977-2.9001 6.0557 6.0557 0 0 0-.7475-7.0729zm-9.022 12.6081a4.4755 4.4755 0 0 1-2.8764-1.0408l.1419-.0804 4.7783-2.7582a.7948.7948 0 0 0 .3927-.6813v-6.7369l2.02 1.1686a.071.071 0 0 1 .038.052v5.5826a4.504 4.504 0 0 1-4.4945 4.4944zm-9.6607-4.1254a4.4708 4.4708 0 0 1-.5346-3.0137l.142.0852 4.783 2.7582a.7712.7712 0 0 0 .7806 0l5.8428-3.3685v2.3324a.0804.0804 0 0 1-.0332.0615L9.74 19.9502a4.4992 4.4992 0 0 1-6.1408-1.6464zM2.3408 7.8956a4.485 4.485 0 0 1 2.3655-1.9728V11.6a.7664.7664 0 0 0 .3879.6765l5.8144 3.3543-2.0201 1.1685a.0757.0757 0 0 1-.071 0l-4.8303-2.7865A4.504 4.504 0 0 1 2.3408 7.872zm16.5963 3.8558L13.1038 8.364 15.1192 7.2a.0757.0757 0 0 1 .071 0l4.8303 2.7913a4.4944 4.4944 0 0 1-.6765 8.1042v-5.6772a.79.79 0 0 0-.407-.667zm2.0107-3.0231l-.142-.0852-4.7735-2.7818a.7759.7759 0 0 0-.7854 0L9.409 9.2297V6.8974a.0662.0662 0 0 1 .0284-.0615l4.8303-2.7866a4.4992 4.4992 0 0 1 6.6802 4.66zM8.3065 12.863l-2.02-1.1638a.0804.0804 0 0 1-.038-.0567V6.0742a4.4992 4.4992 0 0 1 7.3757-3.4537l-.142.0805L8.704 5.459a.7948.7948 0 0 0-.3927.6813zm1.0976-2.3654l2.602-1.4998 2.6069 1.4998v2.9994l-2.5974 1.4997-2.6067-1.4997Z",
  opencode: "M22 24H2V0h20zM17 4.8H7v14.4h10z",
};

// the other two are simple marks of our own; any provider can take its own icon
const MARKS = {
  claude: brand("#e8896b", BRAND_PATHS.claude),
  openai: brand("#19c37d", BRAND_PATHS.openai),
  opencode: brand("#4a9eff", BRAND_PATHS.opencode),
  openrouter: svg("#9d95f0", '<circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="6" r="2.5"/><path d="M8.5 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.5"/>'),
  strata: svg("#6fb1ee", '<path d="M12 4l9 5-9 5-9-5zM3 14l9 5 9-5"/>'),
};

function hostOf(provider) {
  try {
    return new URL(provider.base_url).hostname;
  } catch {
    return "";
  }
}

function markOf(provider) {
  const name = String(provider.name || "");
  const host = hostOf(provider);
  if (name === "claude" || host === "api.anthropic.com") return "claude";
  if (name === "codex" || name.startsWith("openai") || host === "api.openai.com") return "openai";
  if (name.startsWith("openrouter") || host === "openrouter.ai") return "openrouter";
  if (name.startsWith("opencode")) return "opencode";
  if (name.startsWith("strata")) return "strata";
  return "";
}

function iconNode(provider, el) {
  const src = provider.icon || MARKS[markOf(provider)];
  const child = src
    ? el("img", { src, alt: "" }, [])
    : el("span", { textContent: String(provider.name || "?").slice(0, 1).toUpperCase() }, []);
  return el("span", { className: "bvprov-ic" }, [child]);
}

/* The sign-in of an engine sits in the tile of the provider it belongs to. */
function engineOf(provider) {
  const mark = markOf(provider);
  if (mark === "claude" && provider.api_type === "anthropic") return "claude";
  return mark === "openai" ? "codex" : "";
}

function tileHead(provider, pill, el, title) {
  const parts = [iconNode(provider, el), el("span", { className: "mono bvprov-tilename", textContent: title || provider.name }, [])];
  if (pill) parts.push(pill);
  return el("div", { className: "bvprov-tilehead" }, parts);
}

function providerTile(provider, slot, deps) {
  const { L, el } = deps;
  const off = !provider.enabled;
  const pill = el("span", { className: "bvprov-pill" + (off ? " off" : ""), textContent: off ? L("prov.off", "off") : L("prov.on", "enabled") }, []);
  const parts = [tileHead(provider, pill, el, slot && ENGINE_TITLES[engineOf(provider)])];
  const key = provider.key_state.has_key ? L("prov.key_short", "key set") : L("prov.key_no", "no key");
  // a signed-in subscription needs no key: "no key" would read as a fault there
  if (provider.key_state.has_key || !slot) parts.push(el("small", { textContent: key }, []));
  if (slot) parts.push(slot);
  const settings = el("button", { type: "button", className: "bvprov-settings", textContent: L("prov.cards.settings", "Settings") }, []);
  settings.addEventListener("click", () => deps.open(provider.name));
  parts.push(settings);
  return el("article", { className: "bvprov-tile glass" }, parts);
}

/* deps: L, el, providers, slots (engine -> sign-in node), open(name), add(), setup(account). */
function grid(deps) {
  const { L, el } = deps;
  const free = { ...deps.slots };
  const signIn = []; // sign-in tiles come first: providers with one, then engines without a provider
  const keyed = [];
  for (const provider of deps.providers) {
    const engine = engineOf(provider);
    const slot = free[engine];
    delete free[engine];
    (slot ? signIn : keyed).push(providerTile(provider, slot, deps));
  }
  for (const [engine, slot] of Object.entries(free)) {
    const parts = [tileHead({ name: engine }, null, el, ENGINE_TITLES[engine]), slot];
    const account = ACCOUNT_PROVIDERS[engine];
    if (account) { // no record yet: Settings makes it and opens it
      const settings = el("button", { type: "button", className: "bvprov-settings", textContent: L("prov.cards.settings", "Settings") }, []);
      settings.addEventListener("click", () => deps.setup({ ...account }));
      parts.push(settings);
    }
    signIn.push(el("article", { className: "bvprov-tile glass" }, parts));
  }
  const tiles = [...signIn, ...keyed];
  const add = el("button", { type: "button", className: "bvprov-tile bvprov-add", textContent: "+ " + L("prov.form.new", "New provider") }, []);
  add.addEventListener("click", () => deps.add());
  return el("div", { className: "bvprov-tiles" }, [...tiles, add]);
}

function iconProblem(file, ui) {
  if (ICON_TYPES.includes(file.type) && file.size <= ICON_MAX_KB * 1024) return "";
  return ui.L("prov.icon.bad", "The icon must be a PNG, JPEG, WebP or SVG file of at most {kb} KB.", { kb: ICON_MAX_KB });
}

function readDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function iconUrl(name) {
  return "/api/board/providers/" + encodeURIComponent(name) + "/icon";
}

async function changeIcon(request, notice, ui) {
  try {
    await request;
    ui.notify(notice);
    await ui.reload();
  } catch (err) {
    ui.notify(err.message);
  }
}

/* The icon of the form. A saved provider takes the file at once; a new one keeps it until
 * saveNew(name), which the form calls after the provider is created. */
function iconField(provider, ui) {
  let pending = "";
  const preview = ui.el("span", {}, [iconNode(provider || { name: "?" }, ui.el)]);
  const input = ui.el("input", { type: "file", accept: ICON_TYPES.join(",") }, []);
  input.addEventListener("change", async () => {
    const file = input.files && input.files[0];
    if (!file) return;
    const problem = iconProblem(file, ui);
    if (problem) {
      input.value = "";
      ui.notify(problem);
      return;
    }
    const dataUrl = await readDataUrl(file);
    if (provider) {
      await changeIcon(ui.write("PUT", iconUrl(provider.name), { data_url: dataUrl }), ui.L("prov.icon.saved", "Icon saved."), ui);
      return;
    }
    pending = dataUrl;
    preview.textContent = "";
    preview.appendChild(iconNode({ name: "?", icon: dataUrl }, ui.el));
  });
  const parts = [ui.el("span", { textContent: ui.L("prov.icon", "Icon") }, []), preview, input];
  if (provider && provider.icon) {
    const remove = ui.el("button", { type: "button", textContent: ui.L("prov.icon.remove", "Remove icon") }, []);
    remove.addEventListener("click", () => changeIcon(ui.write("DELETE", iconUrl(provider.name)), ui.L("prov.icon.removed", "Icon removed."), ui));
    parts.push(remove);
  }
  const saveNew = async (name) => {
    if (pending) await ui.write("PUT", iconUrl(name), { data_url: pending });
  };
  return { node: ui.el("div", { className: "bvprov-iconfield wide" }, parts), saveNew };
}

const BoardProviderCards = { ACCOUNT_PROVIDERS, BRAND_PATHS, isAccount, grid, iconField, iconNode, markOf, engineOf, iconProblem };
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardProviderCards;
} else {
  globalThis.BoardProviderCards = BoardProviderCards;
}
})();
