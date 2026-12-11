// The administration page's Features tab: the design system's switches for
// the installation features (mountFeatureSettings), with Keen's navigation
// redrawn from each saved configuration.
import { applyFeatures } from '/pages/feature-availability.js';
import { mountFeatureSettings } from '/app.js';

export function mountFeatures(me) {
  const tab = document.getElementById('tab-features');
  if (!me?.is_admin) {
    tab.closest('li').hidden = true;
    return;
  }
  mountFeatureSettings({
    root: document.getElementById('feature-settings'),
    status: document.getElementById('feature-status'),
    tab,
    reload: document.getElementById('features-reload'),
    version: document.getElementById('feature-version'),
    onSaved: (config) =>
      applyFeatures({ ...me, features: { version: config.version, enabled: config.enabled } }),
  });
}
