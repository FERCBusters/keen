import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';
import { settle } from './support/page-fixture.mjs';

test('a disabled child hides its tab and link without hiding sibling navigation', async () => {
  const ui = await loadUi('pages/feature-availability.js', {
    url: 'https://keen.example/admin.html',
    html: '<div id="navbar"><li class="nav-item dropdown"><ul><li><a href="/swot.html">SWOT</a></li><li><a href="/isms.html?tab=objectives">Objectives</a></li></ul></li></div><button id="tab" data-feature="swot" data-bs-target="#pane">SWOT</button><section id="pane"></section>',
  });
  try {
    ui.api.applyFeatures({ features: { enabled: { swot: false } } });
    const doc = ui.window.document;
    assert.ok(
      doc.querySelector('a[href="/swot.html"]').parentElement.hasAttribute('data-feature-hidden'),
    );
    assert.ok(!doc.querySelector('.nav-item').hasAttribute('data-feature-hidden'));
    assert.ok(
      !doc.querySelector('a[href*="objectives"]').parentElement.hasAttribute('data-feature-hidden'),
    );
    assert.ok(doc.getElementById('pane').hasAttribute('data-feature-hidden'));
    const link = doc.createElement('a');
    link.href = '/swot.html';
    doc.body.append(link);
    await settle(() => link.hasAttribute('data-feature-hidden'));
    ui.api.applyFeatures({ features: { enabled: { swot: true } } });
    assert.ok(!link.hasAttribute('data-feature-hidden'));
  } finally {
    ui.close();
  }
});

test('an ISMS link names only its own sections, never inherited object keys', async () => {
  const ui = await loadUi('pages/feature-availability.js', {
    url: 'https://keen.example/admin.html',
    html: '<a id="known" href="/isms.html?tab=objectives">Objectives</a><a id="odd" href="/isms.html?tab=constructor">Odd</a>',
  });
  try {
    assert.equal(ui.api.hrefFeature('/isms.html?tab=objectives'), 'objectives');
    assert.equal(ui.api.hrefFeature('/isms.html?tab=constructor'), 'isms');
    assert.equal(ui.api.hrefFeature('/isms.html?tab=__proto__'), 'isms');
    // The Map is a feature of its own, whichever record a link to it names.
    assert.equal(ui.api.hrefFeature('/map.html?focus=risk:1'), 'map');
    // The server reports a disabled parent's children as disabled too.
    ui.api.applyFeatures({ features: { enabled: { isms: false, objectives: false } } });
    const doc = ui.window.document;
    assert.ok(doc.getElementById('odd').hasAttribute('data-feature-hidden'));
    assert.ok(doc.getElementById('known').hasAttribute('data-feature-hidden'));
  } finally {
    ui.close();
  }
});

test('direct disabled pages stop before feature page initialisation', async () => {
  const ui = await loadUi('pages/feature-availability.js', {
    url: 'https://keen.example/swot.html?id=1',
    html: '<main><form>Editor</form></main>',
  });
  try {
    assert.throws(
      () => ui.api.applyFeatures({ features: { enabled: { swot: false } } }),
      /Feature disabled/,
    );
    assert.equal(ui.window.document.querySelector('form'), null);
    assert.match(ui.window.document.querySelector('main').textContent, /records are retained/);
  } finally {
    ui.close();
  }
});

// The switches themselves, their saving, loading and messages, are the design
// system's (mountFeatureSettings), tested there; Keen hands them its Features
// tab and redraws its navigation from each saved configuration.
const featuresTab =
  '<ul><li><button id="tab-features"></button></li></ul><button id="features-reload"></button><span id="feature-version"></span><div id="feature-status" hidden></div><div id="feature-settings"></div><a id="swot" href="/swot.html">SWOT</a>';

test("administrators get the shared switches on Keen's Features tab", async () => {
  const ui = await loadUi('pages/admin-features.js', {
    url: 'https://keen.example/admin.html#features',
    html: featuresTab,
  });
  try {
    const doc = ui.window.document;
    ui.api.mountFeatures({ is_admin: true, user: 'admin' });
    const [mounted] = ui.window.mospFeatureSettings;
    for (const [option, id] of [
      ['root', 'feature-settings'],
      ['status', 'feature-status'],
      ['tab', 'tab-features'],
      ['reload', 'features-reload'],
      ['version', 'feature-version'],
    ]) {
      assert.equal(mounted[option], doc.getElementById(id), option);
    }
    // The page reaches mosp's settings route, the design system's default.
    assert.equal(mounted.load, undefined);
    assert.equal(mounted.save, undefined);
    assert.equal(doc.querySelector('li').hidden, false);
    // A save redraws the navigation from what now applies.
    mounted.onSaved({ version: 4, enabled: { swot: false } });
    assert.ok(doc.getElementById('swot').hasAttribute('data-feature-hidden'));
    mounted.onSaved({ version: 5, enabled: { swot: true } });
    assert.ok(!doc.getElementById('swot').hasAttribute('data-feature-hidden'));
  } finally {
    ui.close();
  }
});

test('non-administrators never fetch configuration or receive switches', async () => {
  const ui = await loadUi('pages/admin-features.js', {
    html: '<li><button id="tab-features"></button></li><div id="feature-settings"></div>',
  });
  try {
    ui.api.mountFeatures({ is_admin: false });
    assert.equal(ui.window.document.querySelector('li').hidden, true);
    assert.deepEqual(ui.window.mospFeatureSettings, []);
  } finally {
    ui.close();
  }
});

test('disabled visualisation tabs hide their panes and reject saved-link activation', async () => {
  const ui = await loadUi('pages/feature-availability.js', {
    url: 'https://keen.example/events.html?tab=visualisations&framework=A',
    html: '<ul role="tablist"><li><button id="events" data-bs-toggle="tab">Events</button></li><li><button id="charts" data-feature="visualisations" data-bs-toggle="tab" data-bs-target="#pane">Visualisations</button></li></ul><section id="pane"></section>',
  });
  try {
    ui.api.applyFeatures({ features: { enabled: { visualisations: false } } });
    const doc = ui.document;
    const tab = doc.getElementById('charts');
    assert.ok(tab.parentElement.hasAttribute('data-feature-hidden'));
    assert.ok(doc.getElementById('pane').hasAttribute('data-feature-hidden'));
    assert.ok(!doc.getElementById('events').parentElement.hasAttribute('data-feature-hidden'));
    assert.equal(new URL(ui.window.location.href).searchParams.get('tab'), null);
    assert.equal(new URL(ui.window.location.href).searchParams.get('framework'), 'A');
    assert.equal(
      tab.dispatchEvent(new ui.window.Event('show.bs.tab', { bubbles: true, cancelable: true })),
      false,
    );
    ui.api.applyFeatures({ features: { enabled: { visualisations: true } } });
    assert.ok(!tab.parentElement.hasAttribute('data-feature-hidden'));
    assert.equal(
      tab.dispatchEvent(new ui.window.Event('show.bs.tab', { bubbles: true, cancelable: true })),
      true,
    );
  } finally {
    ui.close();
  }
});

test('a page can hide the switched-off features and their pages before its first paint', async () => {
  const ui = await loadUi('pages/feature-availability.js', {
    url: 'https://keen.example/controls.html',
  });
  try {
    const hidden = ui.api.hiddenBeforeNavigation({
      features: { enabled: { swot: false, audits: false, comments: true } },
    });
    assert.deepEqual(JSON.parse(JSON.stringify(hidden)), {
      features: ['audits', 'swot'],
      paths: ['/swot.html', '/audits.html', '/audit-wizard.html', '/audit.html'],
    });
    assert.deepEqual(JSON.parse(JSON.stringify(ui.api.hiddenBeforeNavigation({}))), {
      features: [],
      paths: [],
    });
  } finally {
    ui.close();
  }
});
