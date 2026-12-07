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

/* ---- a procedure question on the Legacy knowledge model: the model's own HTML in the built-in frame ---- */
let chatId;
{
  const before = (await log()).length;
  const { context, page } = await open('eve-legacy');
  const streamed = [];
  // Watch the answer while it streams: the tag and its HTML must never appear on screen
  const watcher = setInterval(async () => { try { streamed.push(await page.locator('#messages-container').innerText()); } catch {} }, 60);
  chatId = await send(page, 'How do I register at the university?');
  clearInterval(watcher);
  const requests = answers((await log()).slice(before));
  check(requests[0]?.rules && !requests[0]?.tools, 'Legacy model: the instructions reach it and no tools are sent');
  check(requests[0]?.builtin_prompt, "the instructions are Open WebUI's own render_visualization description");
  check(requests[0]?.sources, 'the RAG pipeline still ran: the model received <source> context');
  check(streamed.length > 3 && streamed.every(t => !/render_visualization|<li>|<style|<script/.test(t)), 'the tag never appears while streaming (' + streamed.length + ' snapshots)');
  await sections(page).first().waitFor({ timeout: 30000 }).catch(() => {});
  check(await sections(page).count() === 1, "the visual is shown in Open WebUI's built-in Visualization frame");
  const frame = frameOf(page);
  await frame.locator('#steps li').first().waitFor({ timeout: 20000 }).catch(() => {});
  check(await frame.locator('#steps li').count() === 4, "the frame shows the model's own HTML (four steps)");
  await frame.locator('#state').filter({ hasText: '4 steps' }).waitFor({ timeout: 10000 }).catch(() => {});
  check((await frame.locator('#state').innerText().catch(() => '')) === '4 steps', "the model's script ran in the frame");
  check(/Registration steps/.test(await sections(page).first().innerText()), 'the title from the tag is shown');
  check(!/incomplete|invalid|could not/i.test(await sections(page).first().innerText()), 'no visualization error is shown');
  if (shots) await page.screenshot({ path: path.join(shots, 'steps-light.png') });
  const saved = lastAssistant(await api('/api/v1/chats/' + chatId));
  const output = saved?.output || [];
  const call = output.find(i => i.type === 'function_call');
  const result = output.find(i => i.type === 'function_call_output');
  check(call?.name === 'render_visualization' && call?.tool_id === 'builtin:render_visualization' && call?.tool_type === 'builtin' && result?.status === 'completed', 'it is saved as a built-in render_visualization call with its result');
  const savedText = JSON.stringify(output.filter(i => i.type === 'message')) + String(saved?.content || '');
  check(!/render_visualization/.test(savedText) && /\[1\]/.test(savedText), 'the saved text keeps its citation and has no tag');
  check(Array.isArray(saved?.sources) && saved.sources.length > 0, 'the citations (sources) are saved with the answer');
  check(await page.locator('#messages-container').getByText('student-guide', { exact: false }).count() > 0, 'the citation chip is shown under the answer');
  const own = (saved?.statusHistory || []).filter(s => /visuali/i.test(s.description || ''));
  check(own.length >= 2 && own.at(-1).done === true && own.at(-1).hidden === true, 'the status line is closed and hidden once the visual is ready');

  await page.reload({ waitUntil: 'domcontentloaded' });
  await sections(page).first().waitFor({ timeout: 30000 }).catch(() => {});
  await frameOf(page).locator('#steps li').first().waitFor({ timeout: 20000 }).catch(() => {});
  check(await frameOf(page).locator('#steps li').count() === 4, 'after a reload the visual is still there');

  const mark = (await log()).length;
  await send(page, 'And a follow up: how much is the CVEC?');
  const next = answers((await log()).slice(mark));
  check(next[0] && next[0].tool_messages === 0 && next[0].tool_calls === 0, 'on the next turn, no tool call or tool message reaches the Legacy model');
  check(await sections(page).count() === 1, 'a text-only answer adds no visual');
  await context.close();
}

/* ---- HTML wrapped in a code fence, in dark mode ---- */
{
  const { context, page } = await open('eve-legacy', 'dark');
  await send(page, 'Which documents do I need?');
  const frame = frameOf(page);
  await frame.locator('#docs input').first().waitFor({ timeout: 20000 }).catch(() => {});
  check(await frame.locator('#docs input').count() === 3, 'a fenced HTML body is unwrapped and rendered');
  check(await frame.locator('text=```').count() === 0, 'no fence characters are shown');
  if (shots) await page.screenshot({ path: path.join(shots, 'checklist-dark.png') });
  await context.close();
}

/* ---- a Chart.js chart, on a phone-sized screen ---- */
{
  const { context, page } = await open('eve-legacy', 'light', 420);
  await send(page, 'What are the fees?');
  const frame = frameOf(page);
  await frame.locator('canvas').first().waitFor({ timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(1200);
  const drawn = await frame.locator('canvas').evaluate(c => c.width > 0 && !!c.getContext('2d').getImageData(0, 0, c.width, c.height).data.some(v => v)).catch(() => false);
  check(drawn, "libraries=\"chartjs\" gives the model Open WebUI's bundled Chart.js and the chart is drawn");
  if (shots) await page.screenshot({ path: path.join(shots, 'chart-mobile.png') });
  await context.close();
}

/* ---- an invalid visual falls back to plain text ---- */
{
  const { context, page } = await open('eve-legacy');
  const id = await send(page, 'Show the broken example please');
  check(await sections(page).count() === 0, 'an empty visual is rejected by the built-in validator: no frame');
  const saved = lastAssistant(await api('/api/v1/chats/' + id));
  check(/answer in text \[1\]/.test(saved?.content || '') && !/render_visualization/.test(saved?.content || ''), 'and the answer stays clean plain text');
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
