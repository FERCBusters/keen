// The design system's pager, as Keen's page tests see it.
//
// Page tests run against a stand-in for the design system, so this follows
// the contract of createPager and pagerState in mosp-design-system
// (src/js/230-pager.js): createPager needs a host above the list and another
// below it, fills each with First, Previous, a "Page n of m" note, Next and
// Last (buttons marked data-pager="first|prev|next|last"), and calls
// onPage(offset, name, end) when an enabled button is pressed and the pager
// is not busy, end saying whether it was the lower pager.
// update({ total, offset, limit }) hides both hosts while the list fits on one
// page and is shown from its start, and switches off First and Previous on the
// first page, Next and Last on the last. focus(name, end) focuses that button
// in the upper or lower pager, or its counterpart when it is switched off.
// Keeping focus through update has its own tests there. Each pager a page
// creates is listed in `window.mospPagers` with its label and hosts.
export function pagerStandIn(window) {
  const { document } = window;
  const pagers = [];
  window.mospPagers = pagers;

  function pagerState({ total = 0, offset = 0, limit = 50 } = {}) {
    const safeTotal = Math.max(0, Math.floor(Number(total) || 0));
    const safeLimit = Math.max(1, Math.floor(Number(limit) || 50));
    const safeOffset = Math.max(0, Math.floor(Number(offset) || 0));
    const pages = Math.max(1, Math.ceil(safeTotal / safeLimit));
    return {
      total: safeTotal,
      limit: safeLimit,
      offset: safeOffset,
      start: safeTotal ? Math.min(safeOffset + 1, safeTotal) : 0,
      end: Math.min(safeTotal, safeOffset + safeLimit),
      page: Math.min(pages, Math.floor(safeOffset / safeLimit) + 1),
      pages,
      prevOffset: Math.max(0, safeOffset - safeLimit),
      nextOffset: safeOffset + safeLimit,
      lastOffset: (pages - 1) * safeLimit,
      atStart: safeOffset <= 0,
      atEnd: safeOffset + safeLimit >= safeTotal,
    };
  }

  function createPager({ top, bottom, label = 'Pages', onPage } = {}) {
    if (!(top instanceof window.Element) || !(bottom instanceof window.Element) || top === bottom)
      throw new TypeError('A pager needs one host above its list and another below it');
    if (typeof onPage !== 'function') throw new TypeError('A pager needs an onPage callback');
    let current = pagerState();
    let busy = false;
    const fallback = { first: 'next', prev: 'next', next: 'prev', last: 'prev' };
    const parts = [top, bottom].map((host, i) => {
      host.replaceChildren();
      host.classList.add('mosp-pager');
      host.setAttribute('role', 'group');
      host.setAttribute('aria-label', i ? `${label}, end of list` : label);
      host.hidden = true;
      const buttons = {};
      const page = document.createElement('span');
      page.className = 'mosp-pager-page';
      for (const [name, text] of [
        ['first', 'First'],
        ['prev', 'Previous'],
        ['next', 'Next'],
        ['last', 'Last'],
      ]) {
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.pager = name;
        button.textContent = text;
        button.disabled = true;
        buttons[name] = button;
        host.append(button);
        if (name === 'prev') host.append(page);
      }
      host.addEventListener('click', (event) => {
        const button = event.target.closest('[data-pager]');
        if (!button || button.disabled || busy) return;
        const name = button.dataset.pager;
        onPage(
          {
            first: 0,
            prev: current.prevOffset,
            next: current.nextOffset,
            last: current.lastOffset,
          }[name],
          name,
          host === bottom,
        );
      });
      return { host, buttons, page };
    });
    const pager = {
      label,
      top,
      bottom,
      update(state = {}) {
        current = pagerState(state);
        busy = false;
        for (const { host, buttons, page } of parts) {
          host.hidden = current.pages <= 1 && current.atStart;
          page.textContent = `Page ${current.page} of ${current.pages}`;
          buttons.first.disabled = buttons.prev.disabled = current.atStart;
          buttons.next.disabled = buttons.last.disabled = current.atEnd;
        }
        return current;
      },
      focus(name, end = false) {
        const { host, buttons } = parts[end ? 1 : 0];
        const button = buttons[name];
        if (!button || host.hidden) return;
        (button.disabled ? buttons[fallback[name]] : button).focus();
      },
      setBusy(on = true) {
        busy = !!on;
      },
      get state() {
        return current;
      },
    };
    pagers.push(pager);
    return pager;
  }

  return { createPager, pagerState };
}

// A pager button in a page's host, by the host's id and the button's name
// (first, prev, next or last).
export const pagerButton = (document, host, name) =>
  document.getElementById(host).querySelector(`[data-pager="${name}"]`);
