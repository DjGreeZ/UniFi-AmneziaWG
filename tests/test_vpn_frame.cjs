const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');

const source = readFileSync(join(__dirname, '../package/vpn-frame.js'), 'utf8');
const loader = Object.assign(() => ({}), {d() {}});
const draw = runInNewContext(source + '\ndrawConnector', {i: loader, t: {}});
const box = rect => ({getBoundingClientRect: () => rect});
const shape = () => ({attrs: {}, setAttribute(name, value) { this.attrs[name] = String(value); }});

function fixture() {
  const path = shape(), dot = shape();
  const group = Object.assign(shape(), {firstElementChild: path, lastElementChild: dot});
  const svg = Object.assign(box({left: 271, top: 50, height: 727}), {firstElementChild: group});
  const column = box({top: 50, bottom: 777, width: 548});
  function paint(cardCenter, height, scroll = 0, left = 583) {
    const card = box({right: 567, top: cardCenter - 25, height: 50});
    const panel = Object.assign(box({left, top: 58 - scroll, height}), {parentElement: column});
    draw(card, panel, svg);
  }
  return {paint, path: path.attrs, dot: dot.attrs, group: group.attrs};
}

test('one visible terminal at the header throughout route loading and independent scrolling', () => {
  const {paint, path, dot, group} = fixture();
  for (const center of [93, 171, 259, 341, 439]) {
    let first;
    for (const [height, scroll] of [[60, 0], [1650, 0], [1650, 600], [190, 0]]) {
      paint(center, height, scroll);
      assert.equal(group.visibility, 'visible');
      assert.deepEqual(dot, {cx: '312.5', cy: '37'});
      assert.match(path.d, /^M296 /);
      assert.equal((path.d.match(/Q/g) || []).length, 2);
      assert.ok(path.d.endsWith('H312.5'));
      first ??= path.d;
      assert.equal(path.d, first);
    }
  }
});

test('aligned anchors use a straight line and a hidden card hides both marks', () => {
  const {paint, path, group} = fixture();
  paint(87, 190);
  assert.equal(path.d, 'M296 37 H312.5');
  paint(-10, 190);
  assert.equal(group.visibility, 'hidden');
  paint(93, 190, 0, 550);
  assert.equal(group.visibility, 'hidden');
  paint(93, 190);
  assert.equal(group.visibility, 'visible');
});
