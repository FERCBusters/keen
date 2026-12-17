// The licence register, a tab of the ISMS page: every licence with its term,
// whether a code is recorded and how many assets name it, filtered by name and
// by where its term stands, as the address first asks (?q= and ?term=). ISMS
// managers add licences here and change them on each licence's own page.
import { apiGet, apiPost, debounce, errorText, node, shorten, toast } from '/app.js';
import { licenseHref, licensePayload, termBadge, termText } from '/pages/license-common.js';

const TERMS = ['', 'attention', 'due', 'expired'];

function row(item, framework) {
  const name = node(
    'td',
    {},
    node('a', { class: 'fw-semibold', href: licenseHref(item.id, framework) }, item.name),
  );
  if (item.description)
    name.append(node('div', { class: 'small-muted wrap' }, shorten(item.description, 160)));
  const term = node('td', {}, termText(item));
  if (item.auto_renews) term.append(node('span', { class: 'small-muted' }, ' · renews'));
  term.append(...[termBadge(item.term)].filter(Boolean));
  return node(
    'tr',
    { 'data-license-row': item.id },
    name,
    term,
    node(
      'td',
      {},
      item.has_code ? 'Recorded' : node('span', { class: 'small-muted' }, 'Not recorded'),
    ),
    node('td', {}, String(item.asset_count)),
  );
}

// Wires the register's elements on the page and returns `load`, which the page
// calls each time the register's tab opens.
export function createLicenseRegister({ me, framework, status }) {
  const $ = (id) => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const canManage = !!(me?.is_admin || me?.can_manage_isms || me?.can_manage_risks);
  const fields = {
    name: $('licenseName'),
    description: $('licenseDescription'),
    starts: $('licenseStarts'),
    ends: $('licenseEnds'),
    notice: $('licenseNotice'),
    autoRenews: $('licenseAutoRenews'),
    code: $('licenseCode'),
  };

  $('licenseTerm').value = TERMS.includes(params.get('term')) ? params.get('term') : '';
  $('licenseSearch').value = params.get('q') || '';
  $('addLicense').hidden = !canManage;

  let loadToken = 0;
  async function load() {
    const token = ++loadToken;
    const query = new URLSearchParams({
      framework,
      q: $('licenseSearch').value.trim(),
      term: $('licenseTerm').value,
      limit: '1000',
    });
    try {
      const data = await apiGet(`/api/v1/isms/licenses?${query}`);
      // A later filter has asked again; its answer is the one to show.
      if (token !== loadToken) return;
      $('licensesCount').textContent = String(data.total);
      $('licensesRows').replaceChildren(
        ...(data.items.length
          ? data.items.map((item) => row(item, framework))
          : [
              node(
                'tr',
                {},
                node('td', { colspan: '4', class: 'small-muted' }, 'No licences match.'),
              ),
            ]),
      );
    } catch (e) {
      toast(status, `Failed to load licences: ${errorText(e)}`, 'danger');
    }
  }

  function showForm(visible) {
    $('licenseFormCard').hidden = !visible;
    if (visible) {
      $('licenseForm').reset();
      fields.name.focus();
    }
  }

  $('addLicense').addEventListener('click', () => showForm($('licenseFormCard').hidden));
  $('cancelLicense').addEventListener('click', () => showForm(false));
  $('licenseForm').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    $('saveLicense').disabled = true;
    try {
      const made = await apiPost(
        `/api/v1/isms/licenses?framework=${encodeURIComponent(framework)}`,
        licensePayload(fields),
      );
      showForm(false);
      toast(status, `Licence ${made.name} added.`, 'success');
      await load();
    } catch (e) {
      toast(status, errorText(e), 'danger');
    } finally {
      $('saveLicense').disabled = false;
    }
  });

  const refilter = debounce(load, 250);
  $('licenseSearch').addEventListener('input', refilter);
  $('licenseTerm').addEventListener('change', load);
  $('licenseFilters').addEventListener('submit', (ev) => ev.preventDefault());
  $('licenseFilters').addEventListener('reset', () => {
    // The form clears its fields once this event is done.
    setTimeout(load, 0);
  });

  return { load };
}
