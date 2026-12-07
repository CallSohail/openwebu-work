// Browser test for Knowledge Visuals against a real Open WebUI 0.13.4 with a real RAG pipeline (see seed.py, fake_model.py).
//
//   node tests/e2e.mjs seed.json http://127.0.0.1:9995 [screenshot-dir]
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';

const seed = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const fake = process.argv[3];
const shots = process.argv[4] || '';
if (shots) fs.mkdirSync(shots, { recursive: true });
let passes = 0, failures = 0;
const check = (ok, label) => { ok ? passes++ : failures++; console.log((ok ? 'ok   ' : 'FAIL ') + label); };
const log = async () => (await fetch(fake + '/log')).json();
const api = async (url) => (await fetch(seed.base + url, { headers: { Authorization: 'Bearer ' + seed.user } })).json();
const answers = (requests) => requests.filter(r => !r.task);

const browser = await chromium.launch();
const errors = [];

async function open(model, theme = 'light', width = 1280) {
  const context = await browser.newContext({ viewport: { width, height: 950 }, colorScheme: theme, deviceScaleFactor: shots ? 2 : 1 });
  await context.addInitScript(([token, theme]) => { try { localStorage.token = token; localStorage.theme = theme; } catch {} }, [seed.user, theme]);
  const page = await context.newPage();
  page.on('console', m => { if (m.type() === 'error' && /Visualization|SyntaxError|ReferenceError|TypeError/.test(m.text())) errors.push(m.text()); });
  await page.goto(seed.base + '/?models=' + model, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#chat-input', { timeout: 60000 });
  await page.waitForTimeout(1500);
  return { context, page };
}
async function send(page, text) {
  await page.click('#chat-input');
  await page.keyboard.type(text);
  await page.keyboard.press('Enter');
  await page.waitForURL(/\/c\//, { timeout: 30000 });
  await page.waitForTimeout(800);
  await page.waitForFunction(() => !document.querySelector('button[aria-label="Stop"], #stop-response-button'), null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(2500);
  return page.url().split('/c/')[1];
}
const lastAssistant = (chat) => {
  const messages = chat?.chat?.history?.messages || {};
  return messages[chat?.chat?.history?.currentId];
};
const frameOf = (page, n = 0) => page.frameLocator('[data-visualization-call] iframe').nth(n);
const sections = (page) => page.locator('[data-visualization-call]');

/* ---- a procedure question on the Legacy knowledge model: an interactive step-by-step guide ---- */
let chatId;
{
  const before = (await log()).length;
  const { context, page } = await open('eve-legacy');
  const streamed = [];
  // Watch the answer while it streams: the JSON must never appear on screen
  const watcher = setInterval(async () => { try { streamed.push(await page.locator('#messages-container').innerText()); } catch {} }, 60);
  chatId = await send(page, 'How do I register at the university?');
  clearInterval(watcher);
  const requests = answers((await log()).slice(before));
  check(requests[0]?.rules && !requests[0]?.tools, 'Legacy model: the rules reach it and no tools are sent');
  check(requests[0]?.sources, 'the RAG pipeline still ran: the model received <source> context');
  check(streamed.length > 3 && streamed.every(t => !/```|"type"\s*:|"items"/.test(t)), 'the visual JSON never appears while streaming (' + streamed.length + ' snapshots)');
  await sections(page).first().waitFor({ timeout: 30000 }).catch(() => {});
  check(await sections(page).count() === 1, "the visual is shown in Open WebUI's built-in Visualization frame");
  const frame = frameOf(page);
  await frame.locator('.kv-step').first().waitFor({ timeout: 20000 }).catch(() => {});
  check(await frame.locator('.kv-step').count() === 4, 'it is a guide with the four steps');
  check(await frame.locator('.kv-js').count() === 1, 'its script ran (guided mode)');
  const visible = async () => frame.locator('.kv-step:not([hidden])').count();
  check(await visible() === 1 && (await frame.locator('.kv-count').innerText()) === 'Step 1 of 4', 'it shows one step at a time: Step 1 of 4');
  await frame.locator('[data-kv=next]').click();
  check((await frame.locator('.kv-count').innerText()) === 'Step 2 of 4' && /Pay the CVEC/.test(await frame.locator('.kv-step:not([hidden])').innerText()), 'Next moves to step 2');
  await frame.locator('[data-kv=all]').click();
  check(await visible() === 4, 'Show all shows every step');
  check(await frame.locator('sup.kv-cite').count() >= 1, 'citation markers are kept inside the visual');
  check(/student-guide/.test(await frame.locator('.kv-sources').innerText().catch(() => '')), 'the visual names the cited source document');
  check(await frame.locator('.kv-ask button').count() === 1, 'a follow-up question is offered as a button');
  const sectionText = await sections(page).first().innerText();
  check(!/incomplete|invalid|could not/i.test(sectionText), 'no visualization error is shown');
  if (shots) {
    await frame.locator('[data-kv=all]').click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: path.join(shots, 'steps-light.png') });
    await frame.locator('[data-kv=all]').click();
  }
  const saved = lastAssistant(await api('/api/v1/chats/' + chatId));
  const output = saved?.output || [];
  const call = output.find(i => i.type === 'function_call');
  const result = output.find(i => i.type === 'function_call_output');
  check(call?.tool_id === 'builtin:render_visualization' && call?.tool_type === 'builtin' && result?.status === 'completed', 'the visual is saved as a native render_visualization call with its result');
  const savedText = JSON.stringify(output.filter(i => i.type === 'message')) + String(saved?.content || '');
  check(!/```visual|"type":\s*"steps"/.test(savedText) && /\[1\]/.test(savedText), 'the saved text keeps its citation and has no visual block');
  check(Array.isArray(saved?.sources) && saved.sources.length > 0, 'the citations (sources) are saved with the answer');
  check(await page.locator('#messages-container').getByText('student-guide', { exact: false }).count() > 0, 'the citation chip is shown under the answer');
  const status = saved?.statusHistory || [];
  const own = status.filter(s => /visual/i.test(s.description || ''));
  check(own.length >= 2 && own.at(-1).done === true && own.at(-1).hidden === true, 'the "Preparing a visual" status is closed and hidden once the visual is ready');

  // Reload: the visual comes back from the database
  await page.reload({ waitUntil: 'domcontentloaded' });
  await sections(page).first().waitFor({ timeout: 30000 }).catch(() => {});
  await frameOf(page).locator('.kv-step').first().waitFor({ timeout: 20000 }).catch(() => {});
  check(await frameOf(page).locator('.kv-step').count() === 4, 'after a reload the visual is still there');

  // A second turn: the model sees the earlier answer as plain text, never as a tool call
  const mark = (await log()).length;
  await send(page, 'And a follow up: how much is the CVEC?');
  const next = answers((await log()).slice(mark));
  check(next[0] && next[0].tool_messages === 0 && next[0].tool_calls === 0, 'on the next turn, no tool call or tool message reaches the Legacy model');
  check(await sections(page).count() === 1, 'a short follow-up answer adds no visual');
  await context.close();
}

/* ---- a checklist that can be ticked ---- */
{
  const { context, page } = await open('eve-legacy');
  await send(page, 'Which documents do I need?');
  const frame = frameOf(page);
  await frame.locator('.kv-check-list input').first().waitFor({ timeout: 20000 }).catch(() => {});
  check(await frame.locator('.kv-check-list input').count() === 4, 'a checklist with four items');
  await frame.locator('.kv-check-list label').nth(0).click();
  await frame.locator('.kv-check-list label').nth(2).click();
  check((await frame.locator('.kv-check-head .kv-count').innerText()) === '2 of 4 done', 'ticking items updates the progress');
  if (shots) await page.screenshot({ path: path.join(shots, 'checklist-light.png') });
  await context.close();
}

/* ---- a flowchart, in dark mode ---- */
{
  const { context, page } = await open('eve-legacy', 'dark');
  await send(page, 'Help me decide how to apply');
  const frame = frameOf(page);
  await frame.locator('.kv-fc svg').first().waitFor({ timeout: 20000 }).catch(() => {});
  check(await frame.locator('.kv-fc rect.kv-node, .kv-fc polygon.kv-node').count() === 5, 'a flowchart with five nodes');
  check(await frame.locator('polygon.kv-decision').count() === 1 && await frame.locator('.kv-elabel').count() === 2, 'the decision is a diamond with Yes / No branches');
  const fill = await frame.locator('rect.kv-node').first().evaluate(n => getComputedStyle(n).fill).catch(() => '');
  const text = await frame.locator('.kv-fc text').first().evaluate(n => getComputedStyle(n).fill).catch(() => '');
  check(fill && text && fill !== text && !/rgb\(0, 0, 0\)/.test(text), 'dark mode: light text on dark nodes (' + text + ' on ' + fill + ')');
  if (shots) await page.screenshot({ path: path.join(shots, 'flowchart-dark.png') });
  await context.close();
}

/* ---- a chart, on a phone-sized screen ---- */
{
  const { context, page } = await open('eve-legacy', 'light', 420);
  await send(page, 'What are the fees?');
  const frame = frameOf(page);
  await frame.locator('canvas').first().waitFor({ timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(1200);
  const drawn = await frame.locator('canvas').evaluate(c => c.width > 0 && !!c.getContext('2d').getImageData(0, 0, c.width, c.height).data.some(v => v)).catch(() => false);
  check(drawn, 'the chart is drawn with the Chart.js bundled by Open WebUI');
  check(await frame.locator('details.kv-data').evaluate(d => !d.open).catch(() => false), 'its data table is folded away once the chart is drawn');
  const width = await frame.locator('.kv').evaluate(n => n.scrollWidth <= n.clientWidth + 1).catch(() => false);
  check(width, 'nothing overflows on a narrow screen');
  if (shots) await page.screenshot({ path: path.join(shots, 'chart-mobile.png') });
  await context.close();
}

/* ---- French: the visual speaks the answer's language ---- */
{
  const { context, page } = await open('eve-legacy');
  await send(page, "Comment faire mon inscription à l'université ?");
  const frame = frameOf(page);
  await frame.locator('.kv-count').first().waitFor({ timeout: 20000 }).catch(() => {});
  check((await frame.locator('.kv-count').innerText().catch(() => '')) === 'Étape 1 sur 3' && (await frame.locator('[data-kv=next]').innerText()) === 'Suivant', 'a French answer gets French controls');
  await context.close();
}

/* ---- greetings, and a Native model, are left alone ---- */
{
  let before = (await log()).length;
  let { context, page } = await open('eve-legacy');
  await send(page, 'Bonjour !');
  let requests = answers((await log()).slice(before));
  check(requests.length >= 1 && requests.every(r => !r.rules), 'a greeting reaches the model untouched');
  check(await sections(page).count() === 0, 'and gets no visual');
  await context.close();

  before = (await log()).length;
  ({ context, page } = await open('eve-native'));
  await send(page, 'How do I register at the university?');
  requests = answers((await log()).slice(before));
  check(requests.length >= 1 && requests.every(r => !r.rules), 'a Native-mode model is left alone (legacy_only)');
  check(await sections(page).count() === 0, 'and its answer is unchanged');
  await context.close();
}

check(!errors.length, 'no script errors in any visual' + (errors.length ? ': ' + errors[0] : ''));
await browser.close();
console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
