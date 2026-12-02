// How long Keen chat keeps conversations after their last message, under
// Administration, Retention. The API alone decides who may change it.
import { apiGet, apiPut, errorText } from '/app.js';

export function initChatRetention(isAdmin) {
  if (!isAdmin) return;
  const $ = (suffix) => document.getElementById(`chat-retention-${suffix}`);
  const endpoint = '/api/v1/admin/chat-retention';
  function show(policy) {
    $('mode').value = policy.retention_days === null ? 'keep' : 'days';
    $('days').value = policy.retention_days ?? '';
    shape();
    $('save').disabled = false;
  }
  function shape() {
    const days = $('mode').value === 'days';
    $('days-wrap').hidden = !days;
    $('days').required = days;
  }
  async function load() {
    try {
      show(await apiGet(endpoint));
      $('status').textContent = '';
    } catch (error) {
      $('status').textContent = `Chat retention could not be loaded: ${errorText(error)}`;
    }
  }
  async function save(event) {
    event.preventDefault();
    const days = $('mode').value === 'days' ? Number($('days').value) : null;
    if (days !== null && !(Number.isInteger(days) && days >= 1 && days <= 3650)) {
      $('status').textContent = 'Enter a whole number of days from 1 to 3650.';
      return;
    }
    $('save').disabled = true;
    try {
      show(await apiPut(endpoint, { retention_days: days }));
      $('status').textContent =
        days === null
          ? 'Conversations are kept until their owner deletes them.'
          : `Conversations are deleted ${days} days after their last message.`;
    } catch (error) {
      $('status').textContent = `Chat retention was not saved: ${errorText(error)}`;
      $('save').disabled = false;
    }
  }
  $('mode').addEventListener('change', shape);
  $('form').addEventListener('submit', save);
  document.getElementById('tab-retention').addEventListener('shown.bs.tab', load);
}
