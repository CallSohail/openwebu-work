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
// The model's answers: streamed, not a background task (Legacy's own tool selection is a separate, non-streamed call)
const answers = (requests) => requests.filter(r => !r.task && r.stream);

const browser = await chromium.launch();
const errors = [];

async function open(model, theme = 'light', width = 1280) {
  const context = await browser.newContext({ viewport: { width, height: 950 }, colorScheme: theme, deviceScaleFactor: shots ? 2 : 1 });
  await context.addInitScript(([token, theme]) => { try { localStorage.token = token; localStorage.theme = theme; } catch {} }, [seed.user, theme]);
  const page = await context.newPage();
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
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
  await page.waitForTimeout(3000);
  return page.url().split('/c/')[1];
}
const lastAssistant = (chat) => chat?.chat?.history?.messages?.[chat?.chat?.history?.currentId];
const frameOf = (page) => page.frameLocator('[data-visualization-call] iframe').first();
const sections = (page) => page.locator('[data-visualization-call]');

/* ---- a Legacy model with a knowledge base: Legacy RAG, then the real built-in tool ---- */
{
  const before = (await log()).length;
  const { context, page } = await open('eve-legacy');
  const chatId = await send(page, 'How do I register at the university?');
  const requests = answers((await log()).slice(before));
  check(requests[0]?.sources, 'Legacy RAG ran: the documents are in the prompt');
  check(requests[0]?.tool_names?.includes('render_visualization') && requests[0]?.viz_desc, "the model is offered Open WebUI's real render_visualization tool, with Open WebUI's own description");
  check(requests.length >= 2 && requests[1].tool_messages === 1, "Open WebUI's native tool loop ran the call and sent its result back to the model");
  await sections(page).first().waitFor({ timeout: 30000 }).catch(() => {});
  check(await sections(page).count() === 1, "the visual appears in Open WebUI's built-in Visualization frame");
  await frameOf(page).locator('#state').filter({ hasText: '4 steps' }).waitFor({ timeout: 15000 }).catch(() => {});
  check((await frameOf(page).locator('#state').innerText().catch(() => '')) === '4 steps', "the model's HTML and script ran in the frame");
  const saved = lastAssistant(await api('/api/v1/chats/' + chatId));
  const call = (saved?.output || []).find(i => i.type === 'function_call');
  const result = (saved?.output || []).find(i => i.type === 'function_call_output');
  check(call?.name === 'render_visualization' && call?.tool_id === 'builtin:render_visualization' && result?.status === 'completed', 'it is saved as a completed built-in render_visualization call');
  check(Array.isArray(saved?.sources) && saved.sources.length > 0, 'the citations (sources) are saved with the answer');
  check(/\[1\]/.test(JSON.stringify(saved?.output || []) + (saved?.content || '')), 'the answer text keeps its citation marker');
  if (shots) await page.screenshot({ path: path.join(shots, 'steps-light.png') });

  await page.reload({ waitUntil: 'domcontentloaded' });
  await sections(page).first().waitFor({ timeout: 30000 }).catch(() => {});
  check(await sections(page).count() === 1, 'after a reload the visual is still there');

  const mark = (await log()).length;
  await send(page, 'And a follow up: how much is the CVEC?');
  const next = answers((await log()).slice(mark));
  check(next[0]?.sources && next[0]?.tool_names?.includes('render_visualization'), 'on the next turn: RAG again, and the tool again');
  check(!/error|failed/i.test(await page.locator('#messages-container').innerText()), 'no error is shown in the chat');
  await context.close();
}

/* ---- a Chart.js chart, on a phone-sized screen ---- */
{
  const { context, page } = await open('eve-legacy', 'light', 420);
  await send(page, 'What are the fees?');
  await frameOf(page).locator('canvas').first().waitFor({ timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(1200);
  const drawn = await frameOf(page).locator('canvas').evaluate(c => c.width > 0 && c.getContext('2d').getImageData(0, 0, c.width, c.height).data.some(v => v)).catch(() => false);
  check(drawn, "a chart is drawn with Open WebUI's bundled Chart.js");
  if (shots) await page.screenshot({ path: path.join(shots, 'chart-mobile.png') });
  await context.close();
}

/* ---- a Native model is left to Open WebUI ---- */
{
  const before = (await log()).length;
  const { context, page } = await open('eve-native');
  await send(page, 'How do I register at the university?');
  const requests = answers((await log()).slice(before));
  check(requests.length >= 1 && !requests[0].tool_names?.includes('render_visualization'), 'a Native model is left to Open WebUI (its Visualizations switch decides)');
  await context.close();
}

/* ---- the Legacy model also has an ordinary tool attached ---- */
{
  const admin = { Authorization: 'Bearer ' + seed.admin, 'Content-Type': 'application/json' };
  const code = [
    '"""', 'title: Clock', '"""', 'class Tools:', '    def get_time(self) -> str:',
    '        """Get the current time."""', '        return "12:00"', '',
  ].join('\n');
  await fetch(seed.base + '/api/v1/tools/create', { method: 'POST', headers: admin, body: JSON.stringify({ id: 'clock', name: 'Clock', content: code, meta: { description: 'time' }, access_grants: [{ principal_type: 'user', principal_id: '*', permission: 'read' }] }) });
  const m = await (await fetch(seed.base + '/api/v1/models/model?id=eve-legacy', { headers: admin })).json();
  m.meta.toolIds = ['clock'];
  await fetch(seed.base + '/api/v1/models/model/update', { method: 'POST', headers: admin, body: JSON.stringify({ id: m.id, base_model_id: m.base_model_id, name: m.name, meta: m.meta, params: m.params, access_grants: m.access_grants || [] }) });
  const before = (await log()).length;
  const { context, page } = await open('eve-legacy');
  await send(page, 'How do I register at the university?');
  const requests = answers((await log()).slice(before));
  check(requests[0]?.sources && requests[0]?.tool_names?.includes('render_visualization') && requests[1]?.tool_messages === 1, 'with another tool attached: RAG, the built-in tool and its result all still reach the model');
  await frameOf(page).locator('#state').filter({ hasText: '4 steps' }).waitFor({ timeout: 15000 }).catch(() => {});
  check((await frameOf(page).locator('#state').innerText().catch(() => '')) === '4 steps', 'and the visual is drawn');
  await context.close();
}

// A normal user's page also asks for /channels, which Open WebUI refuses with 403; that is not ours
const real = errors.filter(e => !/favicon|manifest|status of 403/i.test(e));
check(!real.length, 'no script errors' + (real.length ? ': ' + real[0] : ''));
await browser.close();
console.log(`\n${passes} passed, ${failures} failed`);
process.exit(failures ? 1 : 0);
