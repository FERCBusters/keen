// The design system's toast(), as Keen's page tests see it.
//
// Page tests run against a stand-in for the design system, so this follows
// the contract of toast in mosp-design-system (src/js/130-toast.js) for the
// page's own status strip: toast(strip, message, kind, ttlMs) writes the
// message into the strip and shows it, clearing `hidden` and an inline
// display of none; the strip's alert-* class becomes the kind's (info when
// the kind is unknown) and its other classes stay. An empty message clears
// and hides the strip. dataset.alert names the kind the page asked for.
// The status dock, which repeats a message while its strip is out of sight,
// how long messages stay and what is announced have their own tests there.
const KINDS = ['info', 'secondary', 'success', 'warning', 'danger'];

export function toastStandIn() {
  return {
    toast(el, message, type = 'info') {
      if (!el) return;
      const text = String(message ?? '');
      if (!text.trim()) {
        el.textContent = '';
        el.style.display = 'none';
        return;
      }
      const kind = KINDS.includes(type) ? type : 'info';
      for (const name of KINDS) el.classList.remove(`alert-${name}`);
      el.classList.add('alert', `alert-${kind}`);
      el.textContent = text;
      el.dataset.alert = type;
      el.hidden = false;
      el.style.display = '';
    },
  };
}
