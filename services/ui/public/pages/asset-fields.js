// The fields an asset is described with, shared by the asset wizard and the
// editors on an asset's page: the lists its owner, location, vendor, licence
// and category are chosen from, and the checks its numbers pass.
import { node } from '/app.js';

// Replace a select's options with `items`, after a blank option named
// `blank`, and choose `value` if it is still listed.
export function fillOptions(select, items, { label = (item) => item.name, blank, value = '' }) {
  select.replaceChildren(
    node('option', { value: '' }, blank),
    ...items.map((item) => node('option', { value: item.id }, label(item))),
  );
  select.value = items.some((item) => String(item.id) === String(value)) ? String(value) : '';
}

// An organisation chart node as an owner: its name and whether it is a role
// or a team.
export function ownerLabel(item) {
  return `${item.name} (${item.node_type})`;
}

// Fill the owner, location, vendor and licence lists from the asset section's
// meta; the vendor list shows only while the vendors register is on, which
// is when the meta names vendors. `current` is the asset being edited.
export function fillPlaces(meta, selects, current = {}) {
  if (selects.owner)
    fillOptions(selects.owner, meta.org_nodes, {
      label: ownerLabel,
      blank: '-',
      value: current.owner_org_node_id,
    });
  if (selects.location)
    fillOptions(selects.location, meta.asset_locations, {
      blank: '-',
      value: current.location_id,
    });
  if (selects.vendor) {
    const vendors = meta.vendors || [];
    fillOptions(selects.vendor, vendors, { blank: '-', value: current.vendor_id });
    selects.vendorField.hidden = !meta.vendors;
  }
  if (selects.license)
    fillOptions(selects.license, meta.licenses, { blank: '-', value: current.license_id });
}

// The category of `name` in the meta, matched as the API matches it,
// whatever its case.
export function categoryNamed(meta, name) {
  const wanted = String(name || '')
    .trim()
    .toLowerCase();
  return meta.asset_categories.find((category) => category.name.toLowerCase() === wanted) || null;
}

// Offer the existing categories, and the subcategories of the category typed.
export function fillCategoryLists(meta, categoryList, subcategoryList, categoryName) {
  categoryList.replaceChildren(
    ...meta.asset_categories.map((category) => node('option', { value: category.name })),
  );
  const category = categoryNamed(meta, categoryName);
  subcategoryList.replaceChildren(
    ...(category?.subcategories || []).map((sub) => node('option', { value: sub.name })),
  );
}

// A number field's value, or null when it is blank.
export function numberOrNull(value) {
  const text = String(value).trim();
  return text === '' ? null : Number(text);
}

// Why a quantity and threshold cannot be saved together, or null.
export function stockProblem(quantity, threshold) {
  if (threshold !== null && quantity === null)
    return 'Set the quantity held before a low-stock threshold.';
  return null;
}
