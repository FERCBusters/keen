import {
  isoDateToDisplay,
  apiGet,
  createPager,
  esc,
  fmtTs,
  withFramework,
  getCurrentFramework,
} from '/app.js';

// The API pages both lists by fifty.
const PAGE_SIZE = 50;

export function personQuizzes(host, id) {
  let offset = 0,
    assignmentsOffset = 0,
    generation = 0,
    // The pager button last pressed, focused again once its list is redrawn.
    pressed = null;
  const href = (quiz) =>
    withFramework(
      `/quiz.html?id=${encodeURIComponent(quiz.id || quiz.quiz_id)}`,
      getCurrentFramework(),
    );
  async function load() {
    const request = ++generation;
    host.hidden = false;
    host.innerHTML = '<p role="status">Loading quiz assignments and results…</p>';
    try {
      const data = await apiGet(
        `/api/v1/isms/people/${encodeURIComponent(id)}/quizzes?offset=${offset}&assignments_offset=${assignmentsOffset}`,
      );
      if (request !== generation) return;
      const status = {
        not_started: 'Not started',
        in_progress: 'In progress',
        submitted: 'Awaiting grading',
        complete: 'Completed',
      };
      host.innerHTML = `<p class="small-muted">Named assignments and results are visible to quiz managers. ${data.eligible ? '' : 'This person has no active linked account to sit quizzes.'}</p><h3 class="h6">Current assignments (${Number(data.assignments_total)})</h3>${data.assignments.length ? `<div data-assignment-pages-top class="mb-2"></div><ul>${data.assignments.map((q) => `<li><a href="${esc(href(q))}">${esc(q.title)}</a></li>`).join('')}</ul>` : '<p class="small-muted">No current assignments.</p><div data-assignment-pages-top></div>'}<div data-assignment-pages-bottom class="mb-4"></div><h3 class="h6">Rounds and results (${Number(data.total)})</h3><div data-result-pages-top class="mb-2"></div><div class="table-responsive"><table class="table table-sm"><thead><tr><th>Quiz</th><th>Opens / due</th><th>Status</th><th>Completed</th><th>Result</th></tr></thead><tbody>${data.items.map((q) => `<tr><td><a href="${esc(href(q))}">${esc(q.title)}</a></td><td>${esc(isoDateToDisplay(q.opens_on))} / ${esc(isoDateToDisplay(q.due_on))}</td><td>${esc(status[q.status] || q.status)}<div class="small-muted">${esc(q.round_status)}</div></td><td>${q.completed_at ? esc(fmtTs(q.completed_at)) : '—'}</td><td>${q.score == null ? '—' : `${Number(q.score)}% · ${q.passed == null ? 'No pass mark' : q.passed ? 'Passed' : 'Below pass mark'}`}</td></tr>`).join('') || '<tr><td colspan="5" class="small-muted">No assigned rounds or completed attempts.</td></tr>'}</tbody></table></div><div data-result-pages-bottom></div>`;
      for (const [list, total, current, set, label] of [
        [
          'assignment',
          data.assignments_total,
          assignmentsOffset,
          (n) => {
            assignmentsOffset = n;
          },
          'Assignment pages',
        ],
        [
          'result',
          data.total,
          offset,
          (n) => {
            offset = n;
          },
          'Result pages',
        ],
      ]) {
        const pager = createPager({
          top: host.querySelector(`[data-${list}-pages-top]`),
          bottom: host.querySelector(`[data-${list}-pages-bottom]`),
          label,
          onPage: (n, name, end) => {
            set(n);
            pressed = { list, name, end };
            load();
          },
        });
        pager.update({ total, offset: current, limit: PAGE_SIZE });
        if (pressed?.list === list) pager.focus(pressed.name, pressed.end);
      }
      pressed = null;
    } catch {
      if (request !== generation) return;
      host.innerHTML =
        '<p role="status">Quiz assignments and results could not be loaded.</p><button type="button" class="btn btn-sm btn-outline-primary">Retry</button>';
      host.querySelector('button').onclick = load;
    }
  }
  return { load };
}
