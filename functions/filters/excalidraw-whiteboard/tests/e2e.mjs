// Browser tests for the Excalidraw Whiteboard against a real Open WebUI.
//
//   node tests/e2e.mjs seed.json [screenshot-folder]
//
// See tests/seed.py for the setup. Every check prints PASS or FAIL; the exit code is the number
// of failures.
import { createRequire } from "node:module";
import { mkdirSync, readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const seed = JSON.parse(readFileSync(process.argv[2], "utf8"));
const shots = process.argv[3] || "";
if (shots) mkdirSync(shots, { recursive: true });
const BASE = seed.base;
const P = "/excalidraw-whiteboard";

let failures = 0, passes = 0;
function check(name, ok, detail = "") {
  if (ok) { passes++; console.log(`  PASS ${name}`); }
  else { failures++; console.log(`  FAIL ${name}${detail ? " — " + detail : ""}`); }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms = 15000, every = 250) {
  const end = Date.now() + ms;
  let last;
  while (Date.now() < end) { try { last = await fn(); if (last) return last; } catch (e) { last = undefined; } await sleep(every); }
  return last;
}
async function api(token, method, path, body, raw = false) {
  const r = await fetch(BASE + path, {
    method, headers: { ...(token ? { Authorization: "Bearer " + token } : {}), ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
    body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
  });
  if (raw) return r;
  let data = null; try { data = await r.json(); } catch (e) {}
  return { status: r.status, data };
}
const tokenFor = async (who, chat) => (await api(seed[who].token, "GET", `${P}/token/${chat}`)).data;
async function scene(who, chat) {
  const t = await tokenFor(who, chat);
  return (await api(null, "GET", `${P}/api/scene/${chat}?t=${encodeURIComponent(t.token)}`)).data.scene;
}
const texts = (s) => s.elements.filter((e) => e.type === "text").map((e) => e.text).sort();

const browser = await chromium.launch();
async function signedIn(who, { theme = "light" } = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 880 }, deviceScaleFactor: shots ? 2 : 1 });
  await ctx.addInitScript(([t, th]) => { try { localStorage.setItem("token", t); localStorage.setItem("theme", th); } catch (e) {} }, [seed[who].token, theme]);
  await ctx.addCookies([{ name: "token", value: seed[who].token, url: BASE }]);
  // Record CSP violations in every frame, the whiteboard's included.
  await ctx.addInitScript(() => {
    window.__csp = [];
    document.addEventListener("securitypolicyviolation", (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`));
  });
  return ctx;
}
async function newChat(page) {
  await page.goto(BASE + "/", { waitUntil: "load" });
  await page.waitForSelector("#chat-input");
  await sleep(800);
}
async function ask(page, text) {
  const before = await page.locator("text=Done. RESULT").count();
  await page.click("#chat-input");
  await page.keyboard.insertText(text);
  await page.keyboard.press("Enter");
  await until(async () => (await page.locator("text=Done. RESULT").count()) > before, 30000);
  await sleep(700);
}
const chatOf = (page) => (page.url().match(/\/c\/([0-9a-f-]{36})/) || [])[1];
const board = (page) => page.frames().find((f) => f.url().includes(`${P}/view/`));
async function editor(page) {
  const f = await until(() => board(page), 20000);
  if (!f) return null;
  await f.waitForFunction(() => window.__whiteboard && window.__whiteboard.api, null, { timeout: 25000 }).catch(() => {});
  return f;
}
const shown = (f) => f.evaluate(() => window.__whiteboard.api.getSceneElements().map((e) => ({ id: e.id, type: e.type, text: e.text, bg: e.backgroundColor, fileId: e.fileId })));
const call = (name, args) => `CALL ${name} ${JSON.stringify(args)}`;

const DIAGRAM = [
  { type: "rectangle", id: "api", x: 0, y: 0, width: 180, height: 80, label: { text: "API" }, backgroundColor: "#a5d8ff", fillStyle: "solid" },
  { type: "rectangle", id: "db", x: 360, y: 0, width: 180, height: 80, label: { text: "Database" }, backgroundColor: "#b2f2bb", fillStyle: "solid" },
  { type: "arrow", id: "a1", x: 180, y: 40, points: [[0, 0], [180, 0]], start: { id: "api" }, end: { id: "db" }, label: { text: "reads" } },
  { type: "text", id: "title", x: 0, y: -70, text: "Service map", fontSize: 28 },
];

// ------------------------------------------------------------------------------------------
console.log("\nSetup");
await api(seed.owner.token, "POST", "/api/v1/users/user/settings/update", { ui: { iframeSandboxAllowSameOrigin: true, models: ["fake-draw-agent"] } });
await api(seed.admin.token, "POST", "/api/v1/users/user/settings/update", { ui: { iframeSandboxAllowSameOrigin: true, models: ["fake-draw-agent"] } });
const tools = await api(seed.owner.token, "GET", "/api/v1/tools/");
check("the companion tool is installed and every user can use it", (tools.data || []).some((t) => t.id === "excalidraw_whiteboard"));

// ------------------------------------------------------------------------------------------
console.log("\nThe model draws, the editor opens");
const ctx = await signedIn("owner");
const page = await ctx.newPage();
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(e.message));
await newChat(page);
await ask(page, call("show_whiteboard", { elements: DIAGRAM }));
const chat = chatOf(page);
check("a chat was created", !!chat);
let f = await editor(page);
check("the whiteboard opens in the Artifacts panel", !!f);
let els = f ? await until(async () => { const e = await shown(f); return e.length >= 7 ? e : null; }, 15000) : [];
check("the model's shapes, arrow and title are drawn", els && els.filter((e) => e.type === "rectangle").length === 2 && els.some((e) => e.type === "arrow"),
  JSON.stringify(els && els.map((e) => e.type)));
check("labels became real text", els && ["API", "Database", "reads", "Service map"].every((t) => els.some((e) => e.text === t)));
let s = await until(async () => { const x = await scene("owner", chat); return x.elements.every((e) => "seed" in e) ? x : null; }, 10000);
check("the editor saved Excalidraw's own elements back (no skeletons left)", !!s, s ? "" : "still skeletons");
const status = f && await f.evaluate(() => document.getElementById("wb-status").textContent);
check("the status pill says it saved", /Saved|Merged/.test(status || ""), status);
check("no CSP violation in the editor", f && (await f.evaluate(() => window.__csp)).length === 0, f && JSON.stringify(await f.evaluate(() => window.__csp)));
check("the editor makes no esm.sh request when self-hosted", f && !(await f.evaluate(() => performance.getEntriesByType("resource").some((r) => r.name.includes("esm.sh")))));
if (shots) await page.screenshot({ path: `${shots}/01-drawn.png` });

// ------------------------------------------------------------------------------------------
console.log("\nThe model changes the drawing while it's open");
await ask(page, call("update_whiteboard", { elements: [
  { id: "api", backgroundColor: "#ffc9c9" },
  { type: "ellipse", id: "cache", x: 360, y: 180, width: 180, height: 80, label: { text: "Cache" } },
] }));
f = await editor(page);
els = await until(async () => { const e = await shown(f); return e.some((x) => x.text === "Cache") && e.find((x) => x.id === "api")?.bg === "#ffc9c9" ? e : null; }, 12000);
check("the new shape appears in the open editor", els && els.some((e) => e.type === "ellipse"));
check("the changed colour is redrawn (version bumped)", els && els.find((e) => e.id === "api")?.bg === "#ffc9c9");
check("the user's elements weren't disturbed", els && els.some((e) => e.text === "Service map"));
check("only one editor was added to the chat", page.frames().filter((x) => x.url().includes(`${P}/view/`)).length === 1);

// ------------------------------------------------------------------------------------------
console.log("\nThe user draws; the model reads it");
await f.evaluate(() => {
  const { api } = window.__whiteboard;
  const r = { id: "user-box", type: "rectangle", x: -260, y: 0, width: 160, height: 70, strokeColor: "#1e1e1e", backgroundColor: "transparent", fillStyle: "solid",
    strokeWidth: 2, strokeStyle: "solid", roughness: 1, opacity: 100, angle: 0, groupIds: [], frameId: null, roundness: null, seed: 42, version: 1, versionNonce: 1,
    isDeleted: false, boundElements: null, updated: Date.now(), link: null, locked: false };
  api.updateScene({ elements: [...api.getSceneElements(), r] });
});
s = await until(async () => { const x = await scene("owner", chat); return x.elements.some((e) => e.id === "user-box") ? x : null; }, 8000);
check("the user's drawing is saved", !!s);
await ask(page, call("read_whiteboard", {}));
const reply = await page.locator("text=Done. RESULT").last().textContent();
check("read_whiteboard shows the model the user's shape", reply.includes("user-box") || reply.includes("element_count"), reply.slice(0, 200));

// ------------------------------------------------------------------------------------------
console.log("\nTwo writers at once keep both changes");
{
  const t = (await tokenFor("owner", chat)).token;
  const now = await scene("owner", chat);
  const staleBase = now.version;
  await ask(page, call("update_whiteboard", { elements: [{ type: "text", id: "model-note", x: 0, y: 140, text: "added by the model" }] }));
  const mine = now.elements.map((e) => (e.id === "user-box" ? { ...e, backgroundColor: "#ffec99", version: e.version + 1 } : e));
  const r = await api(null, "POST", `${P}/api/scene/${chat}?t=${encodeURIComponent(t)}`, { client: "test", base: staleBase, elements: mine });
  check("a save from an older version is merged, not refused", r.status === 200 && r.data.merged === true, JSON.stringify(r.data).slice(0, 120));
  const after = await scene("owner", chat);
  check("the model's change survived the stale save", after.elements.some((e) => e.id === "model-note"));
  check("and the user's change landed", after.elements.find((e) => e.id === "user-box")?.backgroundColor === "#ffec99");
  const many = await Promise.all(Array.from({ length: 12 }, (_, i) =>
    api(null, "POST", `${P}/api/scene/${chat}?t=${encodeURIComponent(t)}`, { client: `c${i}`, base: after.version, elements: [...after.elements, { ...after.elements[0], id: `burst-${i}` }] })));
  check("12 simultaneous saves all succeed", many.every((x) => x.status === 200), many.map((x) => x.status).join(","));
  const burst = await scene("owner", chat);
  check("every simultaneous save kept its element", Array.from({ length: 12 }, (_, i) => `burst-${i}`).every((id) => burst.elements.some((e) => e.id === id)));
  check("the version counted every save", burst.version >= after.version + 12, `${after.version} -> ${burst.version}`);
}

// ------------------------------------------------------------------------------------------
console.log("\nReplace, undo and delete");
{
  const before = await scene("owner", chat);
  await ask(page, call("replace_whiteboard", { elements: [{ type: "text", id: "only", x: 0, y: 0, text: "Fresh start" }] }));
  let x = await scene("owner", chat);
  check("replace_whiteboard starts over", x.elements.filter((e) => e.type !== "text" || !e.containerId).length <= 2 && x.elements.some((e) => e.text === "Fresh start" || e.id === "only"));
  await ask(page, call("undo_whiteboard", {}));
  x = await scene("owner", chat);
  check("undo_whiteboard brings the user's work back", x.elements.some((e) => e.id === "user-box") && x.elements.length >= before.elements.length - 1, `${x.elements.length} vs ${before.elements.length}`);
  await ask(page, call("delete_from_whiteboard", { ids: ["db"] }));
  x = await until(async () => { const y = await scene("owner", chat); return y.elements.some((e) => e.id === "db") ? null : y; }, 8000);
  check("delete_from_whiteboard removes the shape and its text", x && !x.elements.some((e) => e.id === "db" || e.text === "Database"));
  const arrow = x && x.elements.find((e) => e.id === "a1");
  check("the arrow that pointed at it is unhooked", arrow && (!arrow.endBinding || arrow.endBinding.elementId !== "db"));
  await ask(page, call("delete_from_whiteboard", { ids: ["no-such-id"] }));
  const r = await page.locator("text=Done. RESULT").last().textContent();
  check("deleting an unknown id tells the model what to do", r.includes("read_whiteboard"));
}

// ------------------------------------------------------------------------------------------
console.log("\nMermaid");
{
  await ask(page, call("add_mermaid_diagram", { mermaid: "flowchart LR\n  A[Login] --> B{Valid?}\n  B -->|yes| C[Home]\n  B -->|no| D[Retry]" }));
  const x = await until(async () => { const y = await scene("owner", chat); return y.pending.length === 0 && y.elements.some((e) => e.text === "Home") ? y : null; }, 25000);
  check("a Mermaid flowchart becomes editable shapes", x && ["Login", "Valid?", "Home", "Retry"].every((t) => x.elements.some((e) => e.text === t)),
    x ? "" : JSON.stringify((await scene("owner", chat)).pending));
  await ask(page, call("add_mermaid_diagram", { mermaid: "flowchart LR\n  A[Open --> " }));
  const bad = await until(async () => { const y = await scene("owner", chat); return y.pending.find((p) => p.error) ? y : null; }, 25000);
  check("broken Mermaid is reported back with its error", !!bad, JSON.stringify((await scene("owner", chat)).pending));
  await ask(page, call("read_whiteboard", {}));
  const r = await page.locator("text=Done. RESULT").last().textContent();
  check("read_whiteboard shows the model that error", r.includes("mermaid") && r.includes("error"), r.slice(0, 160));
  if (shots) { f = await editor(page); await f.evaluate(() => window.__whiteboard.api.scrollToContent(undefined, { fitToViewport: true })); await sleep(600); await page.screenshot({ path: `${shots}/02-mermaid.png` }); }
}

// ------------------------------------------------------------------------------------------
console.log("\nImages");
let imageOwuiId = null;
{
  f = await editor(page);
  const png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAGklEQVR4nGP8z8DAQApgIkn1qIZRDaMahqoGAIbXAR9GWZVkAAAAAElFTkSuQmCC";
  await f.evaluate((dataURL) => {
    const { api } = window.__whiteboard;
    api.addFiles([{ id: "testimage1", dataURL, mimeType: "image/png", created: Date.now() }]);
    const img = { id: "img-el", type: "image", fileId: "testimage1", status: "saved", scale: [1, 1], x: -260, y: 160, width: 64, height: 64, strokeColor: "transparent",
      backgroundColor: "transparent", fillStyle: "solid", strokeWidth: 1, strokeStyle: "solid", roughness: 0, opacity: 100, angle: 0, groupIds: [], frameId: null,
      roundness: null, seed: 7, version: 1, versionNonce: 3, isDeleted: false, boundElements: null, updated: Date.now(), link: null, locked: false };
    api.updateScene({ elements: [...api.getSceneElements(), img] });
  }, png);
  const x = await until(async () => { const y = await scene("owner", chat); return y.files && y.files.testimage1 && y.elements.some((e) => e.id === "img-el") ? y : null; }, 10000);
  check("a pasted image is uploaded and the drawing points to it", !!x);
  const t = (await tokenFor("owner", chat)).token;
  const got = await api(null, "GET", `${P}/api/files/${chat}?file=testimage1&t=${encodeURIComponent(t)}`, undefined, true);
  check("the image is served back with a locked-down policy", got.status === 200 && got.headers.get("content-type") === "image/png" && /sandbox/.test(got.headers.get("content-security-policy") || ""));
  const files = await api(seed.owner.token, "GET", "/api/v1/files/");
  const list = Array.isArray(files.data) ? files.data : files.data?.items || [];
  imageOwuiId = (list.find((fl) => (fl.meta || {}).whiteboard_chat === chat) || {}).id;
  check("the image is in Open WebUI's file storage, not in the chat", !!imageOwuiId && !JSON.stringify((await api(seed.owner.token, "GET", `/api/v1/chats/${chat}`)).data).includes("iVBORw0KGgo"));
  const page2 = await ctx.newPage();
  await page2.goto(`${BASE}${P}/view/${chat}`, { waitUntil: "load" });
  await page2.waitForFunction(() => window.__whiteboard && window.__whiteboard.api, null, { timeout: 20000 }).catch(() => {});
  const loaded = await until(() => page2.evaluate(() => !!window.__whiteboard.api.getFiles().testimage1), 10000);
  check("after a reload the editor fetches the image again", !!loaded);
  const fake = "data:image/png;base64," + Buffer.from("<html><script>alert(1)</script></html>").toString("base64");
  const r = await api(null, "POST", `${P}/api/files/${chat}?t=${encodeURIComponent(t)}`, { id: "evil", mimeType: "image/png", dataURL: fake });
  check("a script renamed to .png is refused", r.status === 415, String(r.status));
  await page2.close();
}

// ------------------------------------------------------------------------------------------
console.log("\nWho can see and change it");
{
  const outsider = await signedIn("outsider");
  const op = await outsider.newPage();
  const resp = await op.goto(`${BASE}${P}/view/${chat}`);
  check("someone else's chat shows 'not available' (404)", resp.status() === 404 && (await op.content()).includes("isn't available"));
  const ownerToken = (await tokenFor("owner", chat)).token;
  const other = await api(seed.outsider.token, "GET", `${P}/token/${chat}`);
  check("an outsider can't get a token for it", other.status === 404);
  await outsider.close();

  const anon = await browser.newContext();
  const ap = await anon.newPage();
  const ar = await ap.goto(`${BASE}${P}/view/${chat}`);
  check("without a session the panel explains the iframe setting (401)", ar.status() === 401 && (await ap.content()).includes("iframe Sandbox Allow Same Origin"));
  await anon.close();

  const forged = ownerToken.replace(".w.", ".r.");
  check("a tampered token is refused", (await api(null, "GET", `${P}/api/scene/${chat}?t=${encodeURIComponent(forged)}`)).status === 401);
  check("a token for one chat doesn't open another", (await api(null, "GET", `${P}/api/scene/00000000-0000-0000-0000-000000000000?t=${encodeURIComponent(ownerToken)}`)).status === 401);

  const adminCtx = await signedIn("admin", { theme: "dark" });
  const adp = await adminCtx.newPage();
  await adp.goto(`${BASE}${P}/view/${chat}`, { waitUntil: "load" });
  await adp.waitForFunction(() => window.__whiteboard && window.__whiteboard.api, null, { timeout: 20000 }).catch(() => {});
  const ro = await adp.evaluate(() => ({ view: window.__whiteboard.api.getAppState().viewModeEnabled, status: document.getElementById("wb-status").textContent, dark: document.documentElement.classList.contains("wb-dark") }));
  check("an admin who may only read gets a read-only board", ro.view === true && /Read only/.test(ro.status), JSON.stringify(ro));
  check("the editor follows Open WebUI's dark theme", ro.dark === true);
  const adminTok = (await tokenFor("admin", chat));
  const post = await api(null, "POST", `${P}/api/scene/${chat}?t=${encodeURIComponent(adminTok.token)}`, { client: "x", base: null, elements: [] });
  check("a read-only token can't save (403)", adminTok.mode === "r" && post.status === 403, `${adminTok.mode} ${post.status}`);
  if (shots) { await sleep(800); await adp.screenshot({ path: `${shots}/03-read-only-dark.png` }); }
  await adminCtx.close();
}

// ------------------------------------------------------------------------------------------
console.log("\nUnsafe content and limits");
{
  const t = (await tokenFor("owner", chat)).token;
  const now = await scene("owner", chat);
  const bad = [...now.elements,
    { ...now.elements[0], id: "js-link", link: "javascript:alert(document.cookie)" },
    { ...now.elements[0], id: "embed", type: "embeddable", link: "https://evil.example/" },
    { ...now.elements[0], id: "weird", type: "script" }];
  await api(null, "POST", `${P}/api/scene/${chat}?t=${encodeURIComponent(t)}`, { client: "x", base: now.version, elements: bad });
  const x = await scene("owner", chat);
  check("javascript: links are stripped", x.elements.find((e) => e.id === "js-link")?.link === null);
  check("embeds and unknown types are dropped", !x.elements.some((e) => e.id === "embed" || e.id === "weird"));
  const huge = { client: "x", base: x.version, elements: [{ ...x.elements[0], id: "huge", text: "x".repeat(5 * 1024 * 1024) }] };
  const big = await api(null, "POST", `${P}/api/scene/${chat}?t=${encodeURIComponent(t)}`, huge);
  check("an oversized save is refused with 413", big.status === 413, String(big.status));
  check("the drawing is untouched by the refused save", (await scene("owner", chat)).version === x.version);
  // fetch() normalises "../" and "%2e%2e" away, so these go out as raw paths.
  const http = require("node:http");
  const raw = (path) => new Promise((ok) => {
    const u = new URL(BASE);
    http.get({ host: u.hostname, port: u.port, path: `${P}/assets/${path}` }, (r) => { r.resume(); ok(r.statusCode); }).on("error", () => ok(0));
  });
  for (const path of ["../../../etc/passwd", "%2e%2e/%2e%2e/%2e%2e/etc/passwd", "fonts/../../../../webui.db", "..%2f..%2fwebui.db", "fonts/%2e%2e/%2e%2e/index.css"]) {
    const code = await raw(path);
    check(`assets can't escape their folder (${path})`, code === 404, String(code));
  }
  check("a real asset is served", (await raw("index.css")) === 200);
  const viewHeaders = (await (await fetch(`${BASE}${P}/view/${chat}`, { headers: { Authorization: "Bearer " + seed.owner.token } })).headers);
  check("the editor page has a strict CSP", /default-src 'none'/.test(viewHeaders.get("content-security-policy") || "") && viewHeaders.get("cache-control") === "no-store");
}

// ------------------------------------------------------------------------------------------
console.log("\nThe editor survives problems");
{
  f = await editor(page);
  await ctx.setOffline(true);
  await f.evaluate(() => {
    const { api } = window.__whiteboard;
    const e = api.getSceneElements()[0];
    api.updateScene({ elements: [...api.getSceneElements(), { ...e, id: "offline-edit", x: e.x + 500, version: 1, versionNonce: 9 }] });
  });
  const offline = await until(() => f.evaluate(() => /Offline/.test(document.getElementById("wb-status").textContent)), 8000);
  check("going offline is shown, and the edit is kept", !!offline);
  await ctx.setOffline(false);
  const back = await until(async () => (await scene("owner", chat)).elements.some((e) => e.id === "offline-edit"), 40000, 500);
  check("the edit is saved once the connection is back", !!back);
  check("no uncaught errors in Open WebUI's page", pageErrors.length === 0, pageErrors.slice(0, 3).join(" | "));
}

// ------------------------------------------------------------------------------------------
console.log("\nTurning the function off");
{
  await api(seed.admin.token, "POST", "/api/v1/functions/id/excalidraw_whiteboard/toggle");
  const gone = await until(async () => (await api(seed.admin.token, "GET", "/api/v1/tools/id/excalidraw_whiteboard")).status !== 200, 10000);
  check("turning the function off removes its tool", !!gone);
  const r = await api(seed.owner.token, "GET", `${P}/view/${chat}`);
  check("and its pages answer 404", r.status === 404, String(r.status));
  await api(seed.admin.token, "POST", "/api/v1/functions/id/excalidraw_whiteboard/toggle");
  const back = await until(async () => (await api(seed.admin.token, "GET", "/api/v1/tools/id/excalidraw_whiteboard")).status === 200, 15000);
  check("turning it back on reinstalls the tool", !!back);
}

// ------------------------------------------------------------------------------------------
console.log("\nDeleting the chat deletes its images");
{
  await page.close();
  const del = await api(seed.owner.token, "DELETE", `/api/v1/chats/${chat}`);
  check("the chat is deleted", del.status === 200);
  const fileGone = await until(async () => (await api(seed.owner.token, "GET", `/api/v1/files/${imageOwuiId}`)).status === 404, 10000);
  check("its whiteboard image is deleted with it", !!fileGone || !imageOwuiId);
}

await browser.close();
console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures);
