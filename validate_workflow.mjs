// Прогон узлов Code из quote_n8n.json с подставными данными. Запуск: node validate_workflow.mjs
import { readFileSync } from 'node:fs';

const wf = JSON.parse(readFileSync(new URL('./quote_n8n.json', import.meta.url), 'utf8'));
const sql = readFileSync(new URL('./init.sql', import.meta.url), 'utf8');
const results = [];
const ok = (name, cond, extra = '') => { results.push(Boolean(cond)); console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : '  ' + JSON.stringify(extra))); };
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
const node = (name) => wf.nodes.find((n) => n.name === name);
const run = async (name, json) => new AsyncFunction('$json', node(name).parameters.jsCode)(json);

const names = wf.nodes.map((n) => n.name);
ok('все связи ведут на существующие узлы', Object.entries(wf.connections).every(([from, c]) => names.includes(from) && c.main.flat().every((l) => names.includes(l.node))));
ok('все узлы, кроме триггера, достижимы', names.slice(1).every((n) => Object.values(wf.connections).some((c) => c.main.flat().some((l) => l.node === n))));
ok('идентификаторы подключений пустые', wf.nodes.every((n) => Object.values(n.credentials || {}).every((c) => c.id === '' && c.name === '')));
ok('нет webhookId и instanceId', !JSON.stringify(wf).match(/webhookId|instanceId/));
ok('данные выполнений не сохраняются', wf.settings.saveDataSuccessExecution === 'none' && wf.settings.saveDataErrorExecution === 'none');
ok('ссылки $(...) указывают на существующие узлы', [...JSON.stringify(wf).matchAll(/\$\('([^']+)'\)/g)].every((m) => names.includes(m[1])));
const queries = wf.nodes.filter((n) => n.type.endsWith('postgres'));
ok('число параметров SQL совпадает', queries.every((n) => {
  const used = new Set(n.parameters.query.match(/\$\d/g));
  return used.size === (n.parameters.options.queryReplacement.match(/\[([\s\S]*)\]/)[1].split(/,(?![^(]*\))/).length);
}));
ok('все функции из запросов есть в init.sql', queries.every((n) => sql.includes('CREATE FUNCTION ' + n.parameters.query.match(/SELECT (\w+)\(/)[1] + '(')));

const msg = (extra, type = 'private') => ({ update_id: 5, message: { chat: { id: 7, type }, ...extra } });
const route = async (u) => (await run('Route', u))[0]?.json;
let r = await route(msg({ photo: [{ file_id: 'S', file_size: 10 }, { file_id: 'L', file_size: 1000 }] }));
ok('фото: берется самый крупный размер', r.kind === 'photo' && r.fileId === 'L', r);
r = await route(msg({ voice: { file_id: 'V', file_size: 1000, duration: 15 } }));
ok('голосовое', r.kind === 'voice' && r.fileId === 'V', r);
r = await route(msg({ voice: { file_id: 'V', file_size: 1000, duration: 900 } }));
ok('слишком длинное голосовое не берется', r.kind === 'help', r);
r = await route(msg({ photo: [{ file_id: 'B', file_size: 25000000 }] }));
ok('файл больше 20 МБ не берется', r.kind === 'help', r);
r = await route(msg({ text: '/start' }));
ok('/start это подсказка', r.kind === 'help', r);
r = await route(msg({ text: 'чистили  ванишем' }));
ok('обычный текст это дополнение клиента', r.kind === 'note' && r.text === 'чистили ванишем', r);
r = await route(msg({ text: '/done' }));
ok('команда /done', r.kind === 'done', r);
r = await route(msg({ text: '/item 12  S-100  2' }));
ok('команда /item', r.kind === 'item' && r.text === '12 S-100 2', r);
r = await route(msg({ text: '/fabric 12 F-VIS' }));
ok('команда /fabric', r.kind === 'fabric' && r.text === '12 F-VIS', r);
r = await route(msg({ text: '/chem 12 yes' }));
ok('команда /chem', r.kind === 'chem' && r.text === '12 yes', r);
r = await route(msg({ text: '/text 12 Пятно вина на диване' }));
ok('команда /text', r.kind === 'edit' && r.text === '12 Пятно вина на диване', r);
r = await route(msg({ document: { file_id: 'D' } }));
ok('документ не принимается', r.kind === 'help', r);
ok('групповой чат игнорируется', (await run('Route', msg({ text: 'x' }, 'group'))).length === 0);
const cb = (data, from = 7) => ({ update_id: 6, callback_query: { id: 'q', data, from: { id: from }, message: { chat: { id: 7, type: 'private' } } } });
r = await route(cb('m:send:12'));
ok('кнопка технолога', r.type === 'callback' && r.side === 'm' && r.action === 'send' && r.requestId === 12, r);
r = await route(cb('m:tag:12'));
ok('кнопка запроса бирки', r.action === 'tag', r);
r = await route(cb('c:yes:12'));
ok('кнопка клиента', r.side === 'c' && r.action === 'yes' && r.requestId === 12, r);
ok('чужая кнопка и мусор игнорируются', (await run('Route', cb('m:send:12', 8))).length === 0 && (await run('Route', cb('c:send:12'))).length === 0 && (await run('Route', cb('m:yes:1'))).length === 0);
r = await run('Split Messages', { messages: [{ method: 'sendPhoto', body: { chat_id: 1 } }, { method: 'sendMessage', body: { chat_id: 2 } }] });
ok('сообщения разложены по элементам по порядку', r.length === 2 && r[0].json.method === 'sendPhoto' && r[1].json.body.chat_id === 2, r);
ok('нет сообщений: ничего не отправляется', (await run('Split Messages', { messages: [] })).length === 0);

console.log('\n' + results.filter(Boolean).length + '/' + results.length);
process.exit(results.every(Boolean) ? 0 : 1);
