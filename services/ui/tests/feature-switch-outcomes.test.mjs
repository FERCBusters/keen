// The navigation a disabled feature leaves behind. The switches that save
// each feature are the design system's (mountFeatureSettings), tested there.
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadUi } from './support/load-ui.mjs';

test('the comment bell is hidden while comments are switched off', async () => {
  // The navigation bar's bell opens a menu and links nowhere itself.
  const ui = await loadUi('pages/feature-availability.js', {
    url: 'https://keen.example/admin.html',
    html: '<div id="navBellWrap"><button id="navBell" type="button" data-bs-toggle="dropdown">Comments</button></div>',
  });
  try {
    const bell = ui.document.getElementById('navBell');
    ui.api.applyFeatures({ features: { enabled: { comments: false } } });
    assert.equal(bell.dataset.feature, 'comments');
    assert.ok(bell.hasAttribute('data-feature-hidden'));
    ui.api.applyFeatures({ features: { enabled: { comments: true } } });
    assert.ok(!bell.hasAttribute('data-feature-hidden'));
  } finally {
    ui.close();
  }
});

async function tabs(html) {
  const shown = [];
  const ui = await loadUi('pages/feature-availability.js', {
    url: 'https://keen.example/events.html?framework=A',
    html,
    setup(window) {
      window.bootstrap = {
        Tab: { getOrCreateInstance: (el) => ({ show: () => shown.push(el.id) }) },
      };
    },
  });
  return { ui, shown };
}

test('an open visualisations tab gives way to the first available tab beside it', async () => {
  const { ui, shown } = await tabs(
    '<ul class="nav nav-tabs" role="tablist"><li><button id="charts" class="active" data-feature="visualisations" data-bs-toggle="tab">Visualisations</button></li><li><button id="comments" data-feature="comments" data-bs-toggle="tab">Comments</button></li><li><button id="events" data-bs-toggle="tab">Events</button></li></ul>',
  );
  try {
    ui.api.applyFeatures({ features: { enabled: { visualisations: false, comments: false } } });
    // Hidden tabs are passed over.
    assert.deepEqual(shown, ['events']);
  } finally {
    ui.close();
  }
});

test('an open visualisations tab stays put when every tab beside it is switched off', async () => {
  const { ui, shown } = await tabs(
    '<ul class="nav nav-tabs" role="tablist"><li><button id="charts" class="active" data-feature="visualisations" data-bs-toggle="tab">Visualisations</button></li><li><button id="comments" data-feature="comments" data-bs-toggle="tab">Comments</button></li></ul>',
  );
  try {
    ui.api.applyFeatures({ features: { enabled: { visualisations: false, comments: false } } });
    assert.deepEqual(shown, []);
    assert.ok(
      ui.document.getElementById('charts').parentElement.hasAttribute('data-feature-hidden'),
    );
  } finally {
    ui.close();
  }
});
