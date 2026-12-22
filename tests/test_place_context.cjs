// Execute the real page scripts with a small DOM/fetch harness. No network/model.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = require('node:path').resolve(__dirname, '..');
function element() {
  return {value: '', textContent: '', style: {}, children: [], scrollHeight: 0,
    setAttribute(k,v) {this[k] = v;}, getAttribute(k) {return this[k];},
    classList: {add() {}, remove() {}, toggle() {}}, addEventListener() {}, focus() {},
    appendChild(child) {this.children.push(child);}, replaceChildren() {this.children = [];},
    querySelector() {return null;}};
}
function browser(url, storage = new Map()) {
  const elements = new Map(), listeners = {};
  const ctx = {URL, URLSearchParams, console, setTimeout, clearTimeout, tailwind: {},
    location: Object.fromEntries(['href','search','protocol','origin','pathname','port'].map(k => [k, new URL(url)[k]])), navigator: {}, lucide: {createIcons() {}},
    document: {getElementById(id) {if (!elements.has(id)) elements.set(id, element()); return elements.get(id);},
      createElement: element, querySelectorAll() {return [];}, addEventListener() {}},
    history: {replaceState(_a, _b, url) {for (const k of Object.keys(ctx.location)) ctx.location[k] = new URL(url, ctx.location.href)[k];}},
    window: {addEventListener(event, callback) {listeners[event] = callback;}}};
  ctx.sessionStorage = {
    getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
    removeItem: key => storage.delete(key)
  };
  ctx.window.location = ctx.location;
  vm.createContext(ctx);
  return {ctx, elements, listeners, run: code => vm.runInContext(code, ctx)};
}
function script(file) {
  return [...fs.readFileSync(root + '/' + file, 'utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n');
}
(async () => {
  const map = browser('http://127.0.0.1:8000/explore');
  map.run(script('explore.html').split('/* ---------- boot ---------- */')[0]);
  map.run("showDetail({place_id:'branch_b', id:'legacy_different', name_en:'Same Name', district:'Sha Tin', category:'malls', source_url:'https://example.org'}); document.getElementById('detail-ask').onclick();");
  const destination = new URL(map.ctx.location.href, 'http://127.0.0.1:8000');
  assert.equal(destination.searchParams.get('place_id'), 'branch_b');
  assert.equal(map.elements.get('detail-place-id').textContent, '地点 ID：branch_b');

  const chat = browser(destination.href), requests = [];
  chat.ctx.fetch = async (url, options) => {
    if (!options) return {ok: true, json: async () => ({place_id:'branch_b', name_en:'Same Name', address:'2 Main Street'})};
    const body = JSON.parse(options.body); requests.push(body);
    if (body.selected_place_id === 'missing') return {ok:false, status:404};
    return {ok:true, status:200, json:async () => ({reply:'已按 ID 查询', mode:'location',
      selected_place_id:body.selected_place_id, places:body.selected_place_id ? [{place_id:body.selected_place_id, name_en:'Same Name'}] : [], tool_trace:[]})};
  };
  chat.run(script('main_page.html'));
  await chat.listeners.DOMContentLoaded();
  assert.match(chat.elements.get('place-context-label').textContent, /branch_b/);
  chat.elements.get('user-input').value = '这里允许大型犬吗？'; await chat.run('sendMessage()');
  chat.elements.get('user-input').value = '营业时间？'; await chat.run('sendMessage()');
  assert.equal(requests[0].selected_place_id, 'branch_b');
  assert.equal(requests[1].selected_place_id, 'branch_b');
  const originalChat = chat.run('chatState.activeChatId');
  await new Promise(resolve => setTimeout(resolve, 2));
  chat.run('createNewChat()');
  chat.elements.get('user-input').value = '沙田有哪些商场？'; await chat.run('sendMessage()');
  assert.equal(requests[2].selected_place_id, null, 'new chat must not inherit URL place ID');
  chat.run(`selectChat(${JSON.stringify(originalChat)})`);
  assert.match(chat.elements.get('place-context-label').textContent, /branch_b/);
  chat.run('clearSelectedPlace()');
  chat.elements.get('user-input').value = '同名分店呢？'; await chat.run('sendMessage()');
  assert.equal(requests[3].selected_place_id, null);
  chat.run("chatState.chats.find(c=>c.id===chatState.activeChatId).selectedPlace={place_id:'missing'}");
  chat.elements.get('user-input').value = 'Same Name'; await chat.run('sendMessage()');
  assert.match(chat.run('chatState.chats.find(c=>c.id===chatState.activeChatId).messages.at(-1).text'), /所选地点已不存在/);
  assert.equal(requests.length, 5, 'invalid ID must not retry by venue name');
  const storage = new Map();
  const list = browser('http://127.0.0.1:8000/', storage);
  list.run(script('main_page.html'));
  const places = [{place_id:'branch_b',name_en:'<test>',precision:'missing'},
                  {place_id:'branch_a',name_en:'Same Name',precision:'building',building:'Mall'}];
  list.ctx.fetch = async () => ({ok:true,json:async () => ({reply:'Matches',places,tool_trace:[]})});
  list.run("document.getElementById('user-input').value='restaurants'");
  await list.run('sendMessage()');
  const html = list.run('cardsHtml(chatState.chats[0].messages.at(-1).places)');
  assert.match(html, /Show All on Map/);
  assert.match(html, /ids=branch_b%2Cbranch_a/);
  assert.match(html, /ids=branch_a"/);
  assert.doesNotMatch(html, /<test>/);
  list.ctx.nearby = {center_id:'original_id',center_name:'Selected cafe',radius_km:3,total_count:2};
  const nearbyHTML = list.run('cardsHtml(chatState.chats[0].messages.at(-1).places,nearby)');
  assert.match(nearbyHTML, /Show Nearby on Map/);
  assert.match(nearbyHTML, /ids=branch_b%2Cbranch_a&center_id=original_id/);
  assert.doesNotMatch(nearbyHTML, /Show All on Map/);
  assert.match(nearbyHTML, /步行或驾车距离可能不同/);
  console.log('PASS: nearby map preserves center and result order');
  list.listeners.pagehide();
  for (const selected of places) {
    const back = browser('http://127.0.0.1:8000/?place_id=' + selected.place_id, storage);
    back.ctx.fetch = async () => ({ok:true,json:async () => selected});
    back.run(script('main_page.html'));
    await back.listeners.DOMContentLoaded();
    assert.equal(back.run('chatState.chats.length'), 1);
    assert.equal(back.run('chatState.chats[0].selectedPlace.place_id'),selected.place_id);
    assert.equal(back.run('chatState.chats[0].messages.at(-1).places.length'),2);
    assert.equal(back.ctx.location.search,'');
    back.listeners.pagehide();
  }
  console.log('PASS: ordered card links, escaping, session round trip, switching selected place');
  console.log('PASS: map canonical ID, chat ID payload, follow-ups, isolated chats, clearing, invalid ID');
})().catch(error => {console.error(error); process.exitCode = 1;});
