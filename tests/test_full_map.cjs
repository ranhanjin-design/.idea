const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const page = fs.readFileSync(require('node:path').join(__dirname, '..', 'explore.html'), 'utf8');
const script = page.slice(page.indexOf('const HK_CENTER'), page.indexOf('/* ---------- boot ---------- */'));
const elements = {};
function element() {
  return {classList: {add(){}, remove(){}, toggle(){}}, style: {}, children: [],
    appendChild(el){ this.children.push(el); }, addEventListener(){}, replaceChildren(){},
    querySelectorAll(){ return []; }};
}
let popup;
const pins = [];
const context = vm.createContext({
  document: {getElementById(id) { return elements[id] ??= element(); }, createElement: element,
    querySelectorAll(){ return []; }, querySelector(){ return null; }},
  CSS: {escape: s => s}, lucide: {createIcons(){}}, URL, URLSearchParams,
  L: {divIcon: x => x, DomEvent: {stopPropagation(){}},
    marker(xy, options) { return {xy, options, on(name, fn){ this[name] = fn; },
      setIcon(icon){ this.options.icon = icon; }, getLatLng(){ return xy; }, addTo(){ pins.push(this); }}; },
    popup(){ return {setLatLng(){return this;}, setContent(el){popup = el; return this;}, openOn(){}}; }},
  map: {closePopup(){}, setView(){}, getZoom(){ return 14; }, fitBounds(){}, panBy(){},
    latLngToContainerPoint(){ return {x: 20, y: 20}; }},
  layer: {clearLayers(){pins.length = 0;}},
});
const run = code => vm.runInContext(code, context);
run(script);
context.rows = Array.from({length: 104}, (_, i) => ({
  phone: i === 102 ? '9035 4105' : null, place_id: 'p' + i, category: 'malls', name_en: 'Venue ' + i,
  map_latitude: i === 0 ? null : 22.3, map_longitude: i === 0 ? null : i === 103 ? 114.1 : 114.2
}));
run('state.map = map; state.layer = layer; renderMarkers(rows); renderMarkers(rows);');
assert.equal(pins.length, 2);
assert.equal(run('Object.keys(state.markers).length'), 103);
assert.equal(run('state.markers.p0'), undefined);
assert.match(pins[0].options.icon.html, /pin-count">102</);
pins[0].click({});
assert.equal(popup.children.length, 103);
popup.children[102].onclick();
assert.equal(run('state.selected'), 'p102');
assert.equal(run('state.page'), 1);
assert.match(elements.list.innerHTML, /Venue 102/);
assert.equal(elements['detail-place-id'].textContent, '地点 ID：p102');
assert.match(elements.list.innerHTML, /电话：9035 4105/);
assert.equal(elements['detail-phone'].textContent, '电话：9035 4105');
run("selectPlace('p101')");
assert.equal(elements['detail-phone'].textContent, '电话资料不足');
run('closeDetail(); state.focused = true; renderMarkers(rows.slice(1, 3));');
assert.equal(pins.length, 1);
assert.equal(run('state.markers.p1 === state.markers.p2'), true);
assert.deepEqual([...pins[0].xy], [22.3, 114.2]);
run('renderMarkers(rows.slice(0, 1));');
assert.equal(pins.length, 0);
console.log('PASS: shared coordinates, selection, pagination, redraw and address-only results');
