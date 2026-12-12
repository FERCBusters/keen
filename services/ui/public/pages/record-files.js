// Files kept with a record, such as an incident's screenshots or an asset's
// receipts: one way to list them and to send new ones, shared by every page
// that keeps them. The server checks every file again.
import { fmtTs, icon, localPath, node } from '/app.js';

// The most files one upload takes; the server checks it too.
export const MAX_FILES = 10;

export function sizeText(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

function fileItem(file, canEdit) {
  // A download link only to a path on this Keen; the name is shown as text.
  const href = localPath(file.download_url);
  const name = file.filename || 'attachment';
  return node(
    'li',
    { class: 'list-group-item d-flex justify-content-between align-items-center gap-2' },
    node(
      'div',
      { class: 'text-break' },
      href
        ? node('a', { class: 'mono', href }, icon('bi-paperclip'), ` ${name}`)
        : node('span', { class: 'mono' }, name),
      node(
        'div',
        { class: 'small-muted' },
        `${sizeText(file.size_bytes)} · added by ${file.uploaded_by || 'a removed account'} · ${fmtTs(file.uploaded_at)}`,
      ),
    ),
    canEdit
      ? node(
          'button',
          {
            class: 'btn btn-sm btn-outline-danger',
            type: 'button',
            'data-remove-attachment': file.id,
            'data-attachment-name': name,
            'aria-label': `Remove ${name}`,
          },
          'Remove',
        )
      : null,
  );
}

// Show the record's files in ``host``, each with a Remove button for those
// who may remove it.
export function renderFiles(host, files, { canEdit }) {
  host.replaceChildren(
    files.length
      ? node('ul', { class: 'list-group' }, ...files.map((file) => fileItem(file, canEdit)))
      : node('p', { class: 'small-muted mb-0' }, 'No files attached.'),
  );
}

// The files chosen in ``input`` as the form a record's attachments route
// takes, or null when none is chosen; more than MAX_FILES are refused.
export function chosenFiles(input) {
  const chosen = [...input.files];
  if (!chosen.length) return null;
  if (chosen.length > MAX_FILES) throw new Error(`Attach up to ${MAX_FILES} files at a time.`);
  const data = new FormData();
  for (const file of chosen) data.append('attachments', file, file.name);
  return data;
}
