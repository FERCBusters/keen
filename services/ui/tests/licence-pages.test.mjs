// The licence register, a tab of the ISMS page, and a licence's own page:
// filtering by term, adding a licence, its details and code, the assets naming
// it, its files, links, comments and history.
import test from 'node:test';
import assert from 'node:assert/strict';
import { page, settle } from './support/page-fixture.mjs';
import { licence, register as ismsPage } from './support/isms-register-fixture.mjs';

const hostile = '<img src=x onerror=alert(1)>';
const base = '/api/v1/isms/licenses/l1';

// --- The register -----------------------------------------------------------------

const listed = () => [
  licence('l1', 'Enterprise', {
    description: 'Per user, billed yearly',
    has_code: true,
    starts_on: '2026-01-01',
    ends_on: '2026-12-31',
    auto_renews: true,
    term: { status: 'due', days: 20, label: 'Renews in 20 days' },
    asset_count: 3,
  }),
  licence('l2', hostile + 'MIT'),
  licence('l3', 'Trial', { starts_on: '2026-02-01' }),
  licence('l4', 'Annual', {
    ends_on: '2027-02-01',
    term: { status: 'current', days: 400, label: 'Current' },
  }),
];

// The ISMS page opened on its Licences tab. `get` may answer the register's
// requests first; the page's other requests are the ISMS fixture's.
async function register(
  t,
  { items = listed(), me = { is_admin: true }, query = '', fail, post, get } = {},
) {
  return ismsPage(t, {
    tab: 'licenses',
    query,
    me,
    get: async (u) => {
      if (u.pathname !== '/api/v1/isms/licenses') return undefined;
      if (get) return get(u);
      if (fail) throw new Error(fail);
      const term = u.searchParams.get('term');
      const q = u.searchParams.get('q').toLowerCase();
      const found = items.filter(
        (item) =>
          (!term || item.term?.status === term) && (!q || item.name.toLowerCase().includes(q)),
      );
      return { items: structuredClone(found), total: found.length };
    },
    respond: (method, u, body) => (method === 'POST' ? post(u, body) : undefined),
  });
}

const rows = (ui) =>
  [...ui.el('licensesRows').querySelectorAll('tr')].map((row) =>
    [...row.querySelectorAll('td')].map((td) => td.textContent),
  );

test('the register lists each licence with its term, code and assets', async (t) => {
  const ui = await register(t);
  await settle(() => rows(ui).length === 4);
  assert.deepEqual(rows(ui), [
    [
      'EnterprisePer user, billed yearly',
      '2026-01-01 – 2026-12-31 · renewsRenews in 20 days',
      'Recorded',
      '3',
    ],
    [hostile + 'MIT', '-', 'Not recorded', '0'],
    ['Trial', 'From 2026-02-01', 'Not recorded', '0'],
    ['Annual', 'Until 2027-02-01', 'Not recorded', '0'],
  ]);
  assert.equal(ui.el('licensesRows').querySelector('img'), null);
  assert.equal(
    ui.el('licensesRows').querySelector('a').getAttribute('href'),
    '/license.html?id=l1&framework=A',
  );
  assert.equal(ui.el('licensesCount').textContent, '4');
  assert.equal(ui.el('addLicense').hidden, false);
  assert.equal(
    ui.calls.find((c) => c.url.startsWith('/api/v1/isms/licenses')).url,
    '/api/v1/isms/licenses?framework=A&q=&term=&limit=1000',
  );
});

test('the register filters by name and by where each term stands', async (t) => {
  const ui = await register(t, { query: '&term=due&q=ent' });
  await settle(() => rows(ui).length === 1);
  assert.equal(ui.el('licenseTerm').value, 'due');
  assert.equal(ui.el('licenseSearch').value, 'ent');
  ui.el('licenseTerm').value = 'expired';
  ui.el('licenseTerm').dispatchEvent(new ui.window.Event('change'));
  await settle(() => rows(ui)[0]?.[0] === 'No licences match.');
  ui.el('licenseSearch').value = 'mit';
  ui.el('licenseTerm').value = '';
  ui.el('licenseSearch').dispatchEvent(new ui.window.Event('input'));
  await settle(() => rows(ui).length === 1 && rows(ui)[0][0].endsWith('MIT'));
  // Reset shows every licence; a filter form never submits the page.
  ui.el('licenseFilters').reset();
  await settle(() => rows(ui).length === 4);
  const submitted = new ui.window.Event('submit', { cancelable: true });
  ui.el('licenseFilters').dispatchEvent(submitted);
  assert.equal(submitted.defaultPrevented, true);
  // An unknown term in the address shows every licence.
  const odd = await register(t, { query: '&term=soon' });
  await settle(() => rows(odd).length === 4);
  assert.equal(odd.el('licenseTerm').value, '');
});

test('a slower answer to an earlier filter is not shown over a later one', async (t) => {
  let release;
  const held = new Promise((resolve) => (release = resolve));
  let asked = 0;
  const ui = await register(t, {
    get: async () => {
      asked += 1;
      if (asked === 1) {
        await held;
        return { items: structuredClone(listed()), total: 2 };
      }
      return { items: [], total: 0 };
    },
  });
  ui.el('licenseTerm').value = 'expired';
  ui.el('licenseTerm').dispatchEvent(new ui.window.Event('change'));
  await settle(() => ui.el('licensesCount').textContent === '0');
  release();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(ui.el('licensesCount').textContent, '0');
});

test('managers add a licence, and readers only read', async (t) => {
  const sent = [];
  const ui = await register(t, {
    post: async (u, body) => {
      sent.push([u.pathname + u.search, JSON.parse(JSON.stringify(body))]);
      if (body.name === 'Taken') throw new Error('License already exists');
      return { id: 'l3', ...body };
    },
  });
  await settle(() => rows(ui).length === 4);
  ui.el('addLicense').click();
  assert.equal(ui.el('licenseFormCard').hidden, false);
  ui.el('licenseName').value = 'Office 365';
  ui.el('licenseDescription').value = 'E3';
  ui.el('licenseStarts').value = '2026-01-01';
  ui.el('licenseEnds').value = '2026-12-31';
  ui.el('licenseNotice').value = '45';
  ui.el('licenseAutoRenews').checked = true;
  ui.el('licenseCode').value = ' KEY-1 ';
  ui.el('licenseForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('status').textContent === 'Licence Office 365 added.');
  assert.equal(ui.el('licenseFormCard').hidden, true);
  ui.el('addLicense').click();
  ui.el('licenseName').value = 'Taken';
  ui.el('licenseNotice').value = '';
  ui.el('licenseForm').dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  await settle(() => ui.el('status').textContent === 'License already exists');
  assert.equal(ui.el('licenseFormCard').hidden, false);
  assert.equal(ui.el('saveLicense').disabled, false);
  ui.el('cancelLicense').click();
  assert.equal(ui.el('licenseFormCard').hidden, true);
  // The same button closes the form again.
  ui.el('addLicense').click();
  ui.el('addLicense').click();
  assert.equal(ui.el('licenseFormCard').hidden, true);
  assert.deepEqual(sent, [
    [
      '/api/v1/isms/licenses?framework=A',
      {
        name: 'Office 365',
        description: 'E3',
        starts_on: '2026-01-01',
        ends_on: '2026-12-31',
        auto_renews: true,
        renewal_notice_days: 45,
        code: ' KEY-1 ',
      },
    ],
    [
      '/api/v1/isms/licenses?framework=A',
      {
        name: 'Taken',
        description: '',
        starts_on: null,
        ends_on: null,
        auto_renews: false,
        renewal_notice_days: 0,
      },
    ],
  ]);

  const reader = await register(t, { me: { can_view_isms: true } });
  await settle(() => rows(reader).length === 4);
  assert.equal(reader.el('addLicense').hidden, true);
  const broken = await register(t, { fail: 'Register offline' });
  await settle(
    () => broken.el('status').textContent === 'Failed to load licences: Register offline',
  );
});

test('the register opens beside the ISMS menu, by its tab or by either spelling in the address', async (t) => {
  // Opened on the overview, the register waits for its tab.
  const ui = await ismsPage(t, {
    get: async (u) =>
      u.pathname === '/api/v1/isms/licenses' ? { items: [], total: 0 } : undefined,
  });
  await settle(() => ui.idle() && ui.requests('/api/v1/isms/summary').length > 0);
  await new Promise((r) => setTimeout(r, 20));
  const asked = () => ui.requests('/api/v1/isms/licenses').length;
  assert.equal(asked(), 0);
  ui.openTab('licenses');
  await settle(() => ui.el('licensesRows').textContent === 'No licences match.');
  assert.equal(asked(), 1);
  assert.match(ui.window.location.search, /[?&]tab=licenses(&|$)/);
  // Each opening of the tab reads the register again.
  ui.openTab('overview');
  ui.openTab('licenses');
  await settle(() => asked() === 2);
  const british = await register(t, { query: '&tab=licences' });
  await settle(() => rows(british).length === 4);
  assert.equal(british.el('licensesTab').classList.contains('active'), true);
});

test('without asset management the register is neither offered nor opened', async (t) => {
  const ui = await ismsPage(t, {
    tab: 'licenses',
    me: { is_admin: true, features: { enabled: { assets: false } } },
  });
  await settle(() => ui.el('overviewTab').classList.contains('active'));
  assert.equal(
    ui.sent.some((call) => call.url.startsWith('/api/v1/isms/licenses')),
    false,
  );
  assert.equal(ui.el('licensesTab').closest('li').hasAttribute('data-feature-hidden'), true);
  assert.equal(ui.el('licensesPane').hasAttribute('data-feature-hidden'), true);
});

// --- A licence's page ---------------------------------------------------------------

function detail(fields = {}) {
  return licence('l1', 'Enterprise', {
    description: 'Per user',
    has_code: true,
    starts_on: '2026-01-01',
    ends_on: '2026-12-31',
    auto_renews: true,
    renewal_notice_days: 60,
    term: { status: 'due', days: 20, label: 'Renews in 20 days' },
    asset_count: 2,
    assets: [
      {
        id: 'a1',
        name: hostile + 'Laptops',
        status: 'active',
        status_label: 'Active',
        owner_org_node: { id: 'n1', name: 'IT lead' },
      },
      {
        id: 'a2',
        name: 'Spares',
        status: 'retired',
        status_label: 'Retired',
        owner_org_node: null,
      },
    ],
    links: [{ id: 'u1', title: 'Portal', url: 'https://portal.example' }],
    attachments: [
      {
        id: 'f1',
        filename: 'contract.pdf',
        content_type: 'application/pdf',
        size_bytes: 2048,
        sha256: '0',
        uploaded_by: 'alice',
        uploaded_at: '2026-01-05T10:00:00',
        download_url: `${base}/attachments/f1/download`,
      },
    ],
    ...fields,
  });
}

async function licencePage(
  t,
  {
    row = detail(),
    me = { is_admin: true },
    respond,
    fail,
    query = '&id=l1',
    globals = {},
    confirm = true,
    setup,
  } = {},
) {
  const sent = [];
  let current = structuredClone(row);
  const record = (method) => async (u, body) => {
    sent.push({
      method,
      url: u.pathname + u.search,
      body:
        body instanceof FormData
          ? { files: body.getAll('attachments').map((f) => f.name) }
          : body === undefined
            ? undefined
            : JSON.parse(JSON.stringify(body)),
    });
    if (u.pathname.startsWith('/api/v1/me/inbox/')) return { marked: 0 };
    const answer = respond?.(method, u, body);
    if (answer instanceof Error) throw answer;
    return answer ?? current;
  };
  const ui = await page(t, 'license', {
    query,
    me,
    confirm,
    globals,
    setup,
    get: async (u) => {
      if (u.pathname === base) {
        if (fail) throw new Error(fail);
        return structuredClone(current);
      }
      if (u.pathname === '/api/v1/isms/license/l1/changelog')
        return { items: [{ summary: 'Licence updated', changes: [] }] };
      if (u.pathname === '/api/v1/comments/entities/isms_license/l1')
        return { can_comment: false, threads: [] };
      throw new Error('Unexpected GET ' + u);
    },
    post: record('POST'),
    patch: record('PATCH'),
    remove: record('DELETE'),
  });
  if (!fail && query.includes('id='))
    await settle(() => ui.el('licenseTitle').textContent === row.name);
  await new Promise((r) => setTimeout(r, 20));
  const writes = () => sent.filter((s) => !s.url.startsWith('/api/v1/me/inbox/'));
  const submit = (id) =>
    ui.el(id).dispatchEvent(new ui.window.Event('submit', { cancelable: true }));
  const statusIs = (text) => settle(() => ui.el('status').textContent === text);
  // A save is done once the page has read its answer and its history again.
  const saved = (count) =>
    settle(() => writes().length === count && ui.idle() && ui.el('licenseFormCard').hidden);
  return { ...ui, sent, writes, submit, statusIs, saved };
}

test('a licence page shows its term, assets, files, links and history', async (t) => {
  const ui = await licencePage(t);
  const text = (id) => ui.el(id).textContent;
  assert.match(text('licenseMeta'), /^2026-01-01 – 2026-12-31 · updated /);
  assert.equal(text('licenseDescriptionText'), 'Per user');
  assert.deepEqual(
    [
      'licenseTerm',
      'licenseStartsText',
      'licenseEndsText',
      'licenseRenews',
      'licenseNoticeText',
      'licenseCodeState',
    ].map(text),
    [
      'Renews in 20 daysRenews in 20 days',
      '2026-01-01',
      '2026-12-31',
      'Yes',
      '60 days before it ends',
      'Recorded',
    ],
  );
  assert.deepEqual(
    [...ui.el('licenseAlerts').querySelectorAll('.alert')].map((a) => [a.className, a.textContent]),
    [
      [
        'alert alert-warning py-2',
        'Renews in 20 days: the owners of the active assets below are told.',
      ],
    ],
  );
  assert.deepEqual(
    [...ui.el('licenseAssets').querySelectorAll('tr')].map((row) => row.textContent),
    [hostile + 'LaptopsActiveIT lead', 'SparesRetired-'],
  );
  assert.equal(ui.el('licenseAssets').querySelector('img'), null);
  assert.equal(
    ui.el('licenseAssets').querySelector('a').getAttribute('href'),
    '/isms-asset.html?id=a1&framework=A',
  );
  assert.equal(text('licenseAssetCount'), '2');
  assert.match(ui.el('licenseFiles').textContent, /contract\.pdf/);
  assert.equal(
    ui.el('licenseLinks').querySelector('a').getAttribute('href'),
    'https://portal.example/',
  );
  await settle(() => /Licence updated/.test(text('licenseChangelog')));
  // Assets name the licence, so it cannot be deleted yet.
  assert.equal(ui.el('deleteLicense').disabled, true);
  assert.match(ui.el('deleteLicense').title, /Assets name this licence/);
  assert.equal(ui.el('showLicenseCode').hidden, false);
  // The page marks its notifications read.
  assert.deepEqual(
    ui.sent.filter((s) => s.url.startsWith('/api/v1/me/inbox/')).map((s) => s.url),
    ['/api/v1/me/inbox/records/license/l1/read'],
  );
});

test('a licence without a term, code or assets, as a reader sees it', async (t) => {
  const ui = await licencePage(t, {
    me: { can_view_isms: true },
    row: licence('l1', 'MIT', {
      assets: [],
      links: [],
      attachments: [],
      renewal_notice_days: 30,
      updated_at: '2026-03-01T09:00:00',
    }),
  });
  const text = (id) => ui.el(id).textContent;
  assert.match(text('licenseMeta'), /^updated /);
  assert.equal(text('licenseDescriptionText'), 'No description recorded.');
  assert.equal(text('licenseTerm'), 'No end date');
  assert.deepEqual(
    ['licenseStartsText', 'licenseEndsText', 'licenseRenews', 'licenseCodeState'].map(text),
    ['-', '-', 'No', 'Not recorded'],
  );
  assert.equal(text('licenseAlerts'), '');
  assert.equal(text('licenseAssets'), 'No asset names this licence.');
  for (const id of [
    'editLicense',
    'deleteLicense',
    'showLicenseCode',
    'licenseFileForm',
    'editLicenseLinks',
  ])
    assert.equal(ui.el(id).hidden, true, id);
  // A manager edits a licence without dates from blank fields.
  const bare = await licencePage(t, {
    row: licence('l1', 'MIT', { assets: [], links: [], attachments: [] }),
  });
  bare.el('editLicense').click();
  assert.deepEqual(
    ['licenseStarts', 'licenseEnds', 'licenseNotice'].map((id) => bare.el(id).value),
    ['', '', '30'],
  );
  // An expired licence warns in red; a current one does not warn.
  const expired = await licencePage(t, {
    row: detail({ term: { status: 'expired', days: -1, label: 'Expired' }, assets: [] }),
  });
  assert.equal(
    expired.el('licenseAlerts').querySelector('.alert').className,
    'alert alert-danger py-2',
  );
  assert.equal(expired.el('deleteLicense').disabled, false);
  assert.equal(expired.el('deleteLicense').title, '');
  const current = await licencePage(t, {
    row: detail({ term: { status: 'current', days: 200, label: 'Current' } }),
  });
  assert.equal(current.el('licenseAlerts').textContent, '');
  assert.equal(current.el('licenseTerm').textContent, 'Current');
});

test('a licence that cannot be read, or has no id, is said', async (t) => {
  const missing = await licencePage(t, { query: '' });
  await missing.statusIs('Missing licence id.');
  const broken = await licencePage(t, { fail: 'License not found' });
  await broken.statusIs('Failed to load licence: License not found');
});

test('managers edit a licence, keep or remove its code, and say what was refused', async (t) => {
  const ui = await licencePage(t, {
    respond: (method, u, body) =>
      method === 'PATCH' && body.name === 'Taken' ? new Error('License already exists') : undefined,
  });
  ui.el('editLicense').click();
  assert.equal(ui.el('licenseFormCard').hidden, false);
  assert.deepEqual(
    [
      'licenseName',
      'licenseDescription',
      'licenseStarts',
      'licenseEnds',
      'licenseNotice',
      'licenseCode',
    ].map((id) => ui.el(id).value),
    ['Enterprise', 'Per user', '2026-01-01', '2026-12-31', '60', ''],
  );
  assert.equal(ui.el('licenseAutoRenews').checked, true);
  ui.el('licenseEnds').value = '';
  ui.submit('licenseForm');
  await ui.saved(1);
  assert.equal(ui.el('status').textContent, 'Licence saved.');
  ui.el('editLicense').click();
  ui.el('licenseClearCode').checked = true;
  ui.el('licenseCode').value = 'IGNORED';
  ui.submit('licenseForm');
  await ui.saved(2);
  ui.el('editLicense').click();
  ui.el('licenseName').value = 'Taken';
  ui.submit('licenseForm');
  await ui.statusIs('License already exists');
  assert.equal(ui.el('licenseFormCard').hidden, false);
  ui.el('cancelLicense').click();
  assert.equal(ui.el('licenseFormCard').hidden, true);
  ui.el('editLicense').click();
  ui.el('editLicense').click();
  assert.equal(ui.el('licenseFormCard').hidden, true);
  const bodies = ui.writes().map((w) => w.body);
  assert.deepEqual(bodies[0], {
    name: 'Enterprise',
    description: 'Per user',
    starts_on: '2026-01-01',
    ends_on: null,
    auto_renews: true,
    renewal_notice_days: 60,
  });
  assert.equal(bodies[1].code, '');
  assert.equal(ui.writes()[0].url, `${base}?framework=A`);
});

test('a manager shows the code on request, and hides it again', async (t) => {
  const ui = await licencePage(t, {
    respond: (method, u) => (u.pathname.endsWith('/code') ? { code: 'KEY-<123>' } : undefined),
  });
  const shown = ui.el('licenseCodeValue');
  ui.el('showLicenseCode').click();
  await settle(() => !shown.hidden);
  assert.equal(shown.querySelector('code').textContent, 'KEY-<123>');
  assert.equal(shown.querySelector('img'), null);
  assert.equal(ui.el('showLicenseCode').textContent, 'Hide');
  ui.el('showLicenseCode').click();
  assert.equal(shown.hidden, true);
  assert.equal(shown.querySelector('code').textContent, '');
  assert.equal(ui.el('showLicenseCode').textContent, 'Show');
  assert.deepEqual(ui.writes(), [{ method: 'POST', url: `${base}/code`, body: {} }]);
  const refused = await licencePage(t, {
    respond: (method, u) =>
      u.pathname.endsWith('/code')
        ? new Error('The licence code cannot be read with the current key; enter it again')
        : undefined,
  });
  refused.el('showLicenseCode').click();
  await refused.statusIs('The licence code cannot be read with the current key; enter it again');
  assert.equal(refused.el('licenseCodeValue').hidden, true);
});

test('managers attach and remove files, and edit links', async (t) => {
  const ui = await licencePage(t, {
    confirm: (asked) => asked.title === 'Remove this file',
  });
  const input = ui.el('licenseFileInput');
  Object.defineProperty(input, 'files', {
    value: [new File(['%PDF-1.7'], 'certificate.pdf', { type: 'application/pdf' })],
    configurable: true,
  });
  ui.submit('licenseFileForm');
  await ui.statusIs('Files attached.');
  assert.equal(input.value, '');
  ui.el('licenseFiles').querySelector('[data-remove-attachment="f1"]').click();
  await ui.statusIs('File removed.');
  ui.el('editLicenseLinks').click();
  assert.equal(ui.el('licenseLinksForm').hidden, false);
  ui.el('addLicenseLink').click();
  const rows = () => [...ui.el('licenseLinkRows').querySelectorAll('[data-link-row]')];
  rows()[1].querySelector('[data-link-title]').value = 'Invoices';
  ui.submit('licenseLinksForm');
  await ui.statusIs('Each link needs an address.');
  rows()[1].querySelector('[data-link-url]').value = 'https://billing.example';
  ui.submit('licenseLinksForm');
  await ui.statusIs('Links saved.');
  assert.equal(ui.el('licenseLinksForm').hidden, true);
  ui.el('editLicenseLinks').click();
  ui.el('cancelLicenseLinks').click();
  assert.equal(ui.el('licenseLinks').hidden, false);
  assert.deepEqual(ui.writes(), [
    { method: 'POST', url: `${base}/attachments`, body: { files: ['certificate.pdf'] } },
    { method: 'DELETE', url: `${base}/attachments/f1`, body: undefined },
    {
      method: 'PATCH',
      url: `${base}?framework=A`,
      body: {
        links: [
          { title: 'Portal', url: 'https://portal.example' },
          { title: 'Invoices', url: 'https://billing.example' },
        ],
      },
    },
  ]);
  // Too many files, no file, a declined removal and a refused upload send nothing more.
  Object.defineProperty(input, 'files', {
    value: Array.from({ length: 11 }, (_, i) => new File(['x'], `f${i}.pdf`)),
    configurable: true,
  });
  ui.submit('licenseFileForm');
  await ui.statusIs('Attach up to 10 files at a time.');
  Object.defineProperty(input, 'files', { value: [], configurable: true });
  ui.submit('licenseFileForm');
  const declined = await licencePage(t, { confirm: false });
  declined.el('licenseFiles').querySelector('[data-remove-attachment="f1"]').click();
  await settle(() => declined.confirmations.length === 1);
  declined.el('licenseFiles').click();
  const refused = await licencePage(t, {
    respond: (method) =>
      method === 'POST' ? new Error('Licence attachment is too large') : undefined,
  });
  const big = refused.el('licenseFileInput');
  Object.defineProperty(big, 'files', {
    value: [new File(['x'], 'big.pdf')],
    configurable: true,
  });
  refused.submit('licenseFileForm');
  await refused.statusIs('Licence attachment is too large');
  assert.equal(big.files.length, 1);
  assert.equal(refused.el('licenseFileSubmit').disabled, false);
  assert.equal(ui.writes().length, 3);
  assert.deepEqual(declined.writes(), []);
});

test('deleting asks first, then returns to the register', async (t) => {
  const assigned = [];
  const location = {
    origin: 'https://keen.example',
    href: 'https://keen.example/license.html?framework=A&id=l1',
    search: '?framework=A&id=l1',
    assign: (u) => assigned.push(u),
  };
  const row = detail({ assets: [] });
  const declined = await licencePage(t, { row, confirm: false, globals: { location } });
  declined.el('deleteLicense').click();
  await settle(() => declined.confirmations.length === 1);
  assert.equal(declined.confirmations[0].danger, true);
  assert.deepEqual(declined.writes(), []);
  const failed = await licencePage(t, {
    row,
    globals: { location },
    respond: (method) =>
      method === 'DELETE'
        ? new Error('Cannot delete a license that is related to one or more assets')
        : undefined,
  });
  failed.el('deleteLicense').click();
  await failed.statusIs('Cannot delete a license that is related to one or more assets');
  const ui = await licencePage(t, { row, globals: { location } });
  ui.el('deleteLicense').click();
  await settle(() => assigned.length === 1);
  assert.deepEqual(ui.writes(), [
    { method: 'DELETE', url: `${base}?framework=A`, body: undefined },
  ]);
  assert.deepEqual(assigned, ['/isms.html?tab=licenses&framework=A']);
});

test('the Comments and Changelog tabs open from the address', async (t) => {
  const shown = [];
  const ui = await licencePage(t, {
    query: '&id=l1&tab=changelog',
    setup: (window) => {
      window.bootstrap = {
        Tab: { getOrCreateInstance: (el) => ({ show: () => shown.push(el.id) }) },
      };
    },
  });
  await settle(() => shown.length === 1);
  ui.window.dispatchEvent(new ui.window.HashChangeEvent('hashchange'));
  assert.deepEqual(shown, ['licenseChangelogTab', 'licenseChangelogTab']);
  // The licence's threads load when its Comments tab opens.
  const comments = (c) => c.url.startsWith('/api/v1/comments/entities/');
  assert.equal(ui.calls.filter(comments).length, 0);
  ui.el('licenseCommentsPane').classList.add('active');
  ui.el('licenseCommentsTab').dispatchEvent(new ui.window.Event('shown.bs.tab'));
  await settle(() => ui.calls.some(comments));
  assert.equal(ui.calls.find(comments).url, '/api/v1/comments/entities/isms_license/l1');
  await settle(() => /No comments yet/.test(ui.el('licenseComments').textContent));
});
