// Exercise the actual inline script with fake controls, deterministic timers and no sockets.
// This does not model browser focus, CSS layout or screen-reader announcements.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');
const source = html.match(/<script>([\s\S]+?)<\/script>/)[1];
class Element {
  constructor(tag) {
    this.tag = tag;
    this.attrs = {};
    this.children = [];
    this.textContent = '';
    this.valid = true;
    this.events = {};
  }
  addEventListener(type, callback) { this.events[type] = callback; }
  fire(type) { return this.events[type]({preventDefault() {}}); }
  setAttribute(name, value) { this.attrs[name] = value; }
  append(...children) { this.children.push(...children); }
  replaceChildren() { this.children = []; this.textContent = ''; }
  reportValidity() { return this.valid; }
  get text() { return [this.textContent, ...this.children.map(child => child.text)].join(' '); }
}

const elements = new Map();
for (const match of html.matchAll(/<(\w+)[^>]* id="([^"]+)"[^>]*>/g)) {
  const el = new Element(match[1]);
  el.value = match[0].match(/value="([^"]+)"/)?.[1];
  elements.set(match[2], el);
}
const get = id => elements.get(id);
get('unit').value = 'EA';
get('ndc').value = '00000000001';
const calls = [], timers = new Set();
function mockFetch(url, options) {
  return new Promise((resolve, reject) => {
    const complete = (data, status=200) => resolve({ok:status === 200, status, json:async () => data});
    options.signal.addEventListener('abort', () => reject(new Error('Timeout')));
    calls.push({url, options, complete, reject});
  });
}
vm.runInNewContext(source, {
  document:{getElementById:get, createElement:tag => new Element(tag)},
  fetch:mockFetch, AbortController,
  setTimeout(callback) { timers.add(callback); return callback; },
  clearTimeout(callback) { timers.delete(callback); }
}, {filename:'index.html'});

const provenance = {snapshot_as_of:'2026-01-07', effective_date:'2026-01-01',
  source_sha256:'b'.repeat(64), source_publication_date:null, observed_on:'2026-12-30',
  revision:2, record_index:42, record_count:50, page_offset:0, reported_count:50,
  source_kind:'synthetic', source_url:null};
const ok = {...provenance,status:'ok',ndc:'00000000001',complete_source:true,unit:'EA',nadac_per_unit:'2.10'};
const partial = {...provenance,status:'partial_evidence',ndc:ok.ndc,complete_source:false,candidate_price:'3.60',candidate_unit:'EA'};

const single = () => get('form').fire('submit');
const pair = () => get('comparison').fire('submit');
const text = () => get('result').text;
const state = () => get('status').text;
const compare = () => get('compare-output').text;
async function run() {
  get('form').valid = false;
  await single();
  await pair();
  get('form').valid = true;
  get('comparison').valid = false;
  await pair();
  get('comparison').valid = true;
  assert.equal(calls.length, 0);

  let pending = single();
  const first = calls[0];
  assert.equal(first.url, '/lookup');
  assert.equal(first.options.method, 'POST');
  assert.deepEqual(JSON.parse(first.options.body), {ndc:ok.ndc, unit:'EA',
    knowledge_date:'2026-12-30', effective_date:'2026-01-07'});
  assert.equal(first.options.headers['X-Demo-Role'], 'analyst');
  assert.equal(get('result').attrs['aria-busy'], 'true');
  first.complete(ok);
  await pending;
  assert.equal(get('result').attrs['aria-busy'], 'false');
  assert.match(text(), /Synthetic reference 2\.10 per EA/);
  assert.match(text(), /Published on Unknown/);
  assert.match(text(), /Revision 2.*Source row 42/);
  assert.ok(text().includes(provenance.source_sha256));

  pending = pair();
  assert.equal(get('compare-output').attrs['aria-busy'], 'true');
  assert.equal(JSON.parse(calls.at(-1).options.body).effective_date, '2026-01-08');
  calls.at(-1).complete({status:'stale',snapshot_as_of:'2026-01-07',nadac_per_unit:'888'});
  calls.at(-2).complete(partial);
  await pending;
  assert.match(compare(), /Unverified candidate 3\.60 per EA.*Stale snapshot/);
  assert.doesNotMatch(compare(), /888|Reference 3\.60/);
  assert.equal(get('compare-output').attrs['aria-busy'], 'false');

  get('comparison').fire('input');
  assert.equal(compare(), '');
  assert.match(text(), /2\.10/);
  pending = pair();
  calls.at(-2).complete(ok);
  calls.at(-1).reject(new Error('internal message'));
  await pending;
  assert.match(compare(), /2\.10.*Lookup failed/);
  assert.doesNotMatch(compare(), /internal message/);

  pending = single();
  assert.equal(text(), '');
  get('form').fire('input');
  calls.at(-1).complete(ok);
  await pending;
  assert.equal(compare(), '');
  assert.equal(text(), '');
  assert.match(state(), /Inputs changed/);

  const old = single();
  pending = single();
  calls.at(-1).complete({status:'conflict',snapshot_as_of:'2026-01-07',count:2,nadac_per_unit:'888'});
  await pending;
  calls.at(-2).complete(ok);
  await old;
  assert.match(text(), /Conflicting records.*Matching rows 2/);
  assert.doesNotMatch(text(), /2\.10|888/);

  pending = single();
  calls.at(-1).complete({status:'conflict',snapshot_as_of:'2026-01-07',
    count:2, source_hashes:['a'.repeat(64),'b'.repeat(64)]});
  await pending;
  assert.match(text(), /Conflicting file versions.*File versions 2.*a{64}.*b{64}/);
  assert.doesNotMatch(text(), /Matching rows/);

  const annual = {...partial, source_kind:'cms', annual_sha256:'c'.repeat(64),
    source_record_count:52, held_count:2, record_index:52, page_offset:80, csv_record_number:132,
    reported_count:200, source_url:'https://example.invalid/fictional.csv',
    reason:'Annual file observed later. Historical publication and interval coverage unverified.'};
  pending = single();
  calls.at(-1).complete(annual);
  await pending;
  assert.match(text(), /Unverified candidate 3\.60 per EA.*Annual file observed later/);
  assert.match(text(), /Rows retained 50.*Rows in weekly slice 52.*Rows held 2/);
  assert.match(text(), /Weekly row 52.*Annual CSV row after header 132.*Weekly SHA-256 b{64}.*Annual SHA-256 c{64}/);
  assert.match(state(), /Unverified candidate 3\.60 per EA.*Annual file observed later/);
  for (const bad of [{...annual,source_record_count:51},{...annual,record_index:53},
    {...annual,held_count:-1},{...annual,annual_sha256:'bad'},{...annual,reason:null},
    {...annual,csv_record_number:0},{...annual,csv_record_number:131},{...annual,source_kind:'synthetic'},
    {...annual,source_url:null},{...annual,reported_count:131},{...annual,page_offset:-1},
    {...partial,source_kind:'unknown'}, {...ok,source_kind:'unverified'},{...ok,source_url:'wrong'},
    {...ok,candidate_price:'1.50'}, {...partial,ndc:undefined},{...partial,complete_source:true}, {...partial,nadac_per_unit:'2.10'},
    {...ok,record_index:51}, {...ok,reported_count:51}, {...ok,revision:0},
    {...partial,source_publication_date:'2026-01-06'}, {...ok,source_publication_date:'2026-12-31'}, null, {}, {...ok,ndc:'00000000002'}, {...ok,unit:'ML'}, {...ok,complete_source:false},
    {...ok,nadac_per_unit:'-20'}, {...ok,nadac_per_unit:'<tag>'}, {...partial,source_sha256:'bad'},
    {...partial,observed_on:'2026-12-31'}, {...ok,effective_date:'2026-01-08'},
    {...ok,snapshot_as_of:'2026-01-06'}, {...partial,observed_on:'2026-02-30'}]) {
    pending = single();
    calls.at(-1).complete(bad);
    await pending;
    assert.match(state(), /Incomplete response/);
    assert.doesNotMatch(text(), /2\.10|3\.60|<tag>|-20/);
  }
  for (const [status,message] of [[400,/Request rejected/],[403,/Access denied/],[503,/Service unavailable/]]) {
    pending = single();
    calls.at(-1).complete(ok,status);
    await pending;
    assert.match(state(), message);
    assert.doesNotMatch(text(), /2\.10/);
  }
  pending = single();
  assert.equal(timers.size, 1);
  for (const timer of timers) timer();
  await pending;
  assert.match(state(), /Lookup failed/);
  assert.equal(timers.size, 0);
  assert.equal(get('result').attrs['aria-busy'], 'false');
  console.log('Dashboard script passed with ' + calls.length + ' simulated requests and no browser.');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
