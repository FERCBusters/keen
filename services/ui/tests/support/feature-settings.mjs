// The design system's feature switches, as Keen's page tests see them.
//
// Page tests run against a stand-in for the design system, so this follows
// the contract of mountFeatureSettings in mosp-design-system
// (src/js/210-feature-settings.js): the same options, the same refusal when
// the page gives nowhere to draw, and the returned load(). The switches,
// their saving, loading and messages have their own tests there; this keeps
// what the page handed over (`window.mospFeatureSettings`) so a page test can
// check it and call its onSaved as a save would.
export function featureSettingsStandIn(window) {
  const mounted = [];
  window.mospFeatureSettings = mounted;
  function mountFeatureSettings(options = {}) {
    if (!options.root || !options.status) {
      throw new Error('mountFeatureSettings needs a root and a status element');
    }
    mounted.push({ ...options });
    return { load: async () => {} };
  }
  return { mountFeatureSettings };
}
