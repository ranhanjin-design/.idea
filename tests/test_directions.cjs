// Exercise the actual URL builder shared by the map and chat.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const ctx = {window:{}, document:{addEventListener() {}}, URL};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/directions.js'), 'utf8'), ctx);
const {mapsUrl} = ctx.window.PawDirections;
const address = '2+2 Cafe & Bar, 沙田 #101, Hong Kong';
for (const mode of ['walking', 'driving', 'transit']) {
  const origin = '沙田站 A & B + Exit#1';
  const url = new URL(mapsUrl(address, origin, mode));
  assert.equal(url.origin + url.pathname, 'https://www.google.com/maps/dir/');
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    api:'1', destination:address, origin, travelmode:mode
  });
}
const current = new URL(mapsUrl('22.38074,114.18817', '  ', 'walking'));
assert.equal(current.searchParams.has('origin'), false);
assert.equal(current.searchParams.get('destination'), '22.38074,114.18817');
assert.equal(mapsUrl(null, '', 'walking'), null);
assert.equal(mapsUrl(address, '', 'invalid'), null);
assert.equal(mapsUrl(address, '沙'.repeat(250), 'walking'), null);
console.log('PASS: directions URL, origin, coordinates, encoding, travel modes and invalid input');
