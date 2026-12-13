// Structure-only form field extractor. NEVER returns field values (PII-safe).
// Used via chrome-devtools evaluate_script now; later via Playwright page.evaluate(src, rootSelector).
(rootSel) => {
  const root = (rootSel && document.querySelector(rootSel)) || document;
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);

  const labelFor = (el) => {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) return clean(l.textContent);
    }
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    const wrapLabel = el.closest('label');
    if (wrapLabel) return clean(wrapLabel.textContent);
    let p = el.parentElement;
    for (let i = 0; p && i < 6; i++, p = p.parentElement) {
      const l = p.querySelector('label, legend, .form-label, .col-form-label, .vs-input__label, .vs-select__label');
      if (l && !l.contains(el)) return clean(l.textContent);
    }
    return null;
  };

  const kindOf = (el) => {
    if (el.matches('select')) return 'select';
    if (el.matches('textarea')) return 'textarea';
    if (el.matches('[role=combobox], .multiselect, .vs-select, .v-select')) return 'custom-select';
    return 'input';
  };

  const sel = 'input:not([type=hidden]), select, textarea, [role=combobox], .multiselect, .v-select, .vs-select';
  const seen = new Set();
  const fields = [];
  root.querySelectorAll(sel).forEach((el) => {
    const wrapper = el.closest('.multiselect, .v-select, .vs-select, [role=combobox]');
    const node = wrapper && wrapper !== el ? wrapper : el;
    if (seen.has(node)) return;
    seen.add(node);
    const inner = node.matches('input,select,textarea') ? node : node.querySelector('input,select,textarea');
    const label = labelFor(inner || node);
    const isCheck = inner && (inner.type === 'checkbox' || inner.type === 'radio');
    const val = inner && !isCheck && 'value' in inner ? inner.value : '';
    const f = {
      label,
      kind: kindOf(node),
      tag: (inner || node).tagName.toLowerCase(),
      type: inner ? inner.getAttribute('type') : null,
      name: inner ? inner.getAttribute('name') : null,
      id: inner ? inner.id || null : null,
      classes: typeof node.className === 'string' ? clean(node.className) : null,
      placeholder: inner ? inner.getAttribute('placeholder') : null,
      required: !!(inner && (inner.required || inner.getAttribute('aria-required') === 'true')) || /\*/.test(label || ''),
      disabled: !!(inner && (inner.disabled || inner.readOnly)),
      visible: visible(node),
      has_value: isCheck ? null : !!clean(val),
      value_shape: !val ? null : /^\d+$/.test(val) ? 'digits' : /^\d{4}-\d{2}-\d{2}|^\d{2}\.\d{2}\.\d{4}/.test(val) ? 'date' : 'text',
    };
    if (node.matches('select')) {
      f.options = [...node.options].map((o) => ({ label: clean(o.textContent), value: o.value, disabled: o.disabled }));
    }
    if (inner && inner.type === 'radio') f.radio_value = inner.value;
    fields.push(f);
  });
  const headings = [...root.querySelectorAll('h1,h2,h3,h4,h5,h6,.modal-title,.card-header,legend')]
    .filter(visible).map((h) => clean(h.textContent)).filter((t) => t && t.length < 80).slice(0, 40);
  const buttons = [...root.querySelectorAll('button, [role=button], a.btn')]
    .filter(visible).map((b) => clean(b.textContent) || b.getAttribute('title') || b.getAttribute('aria-label') || '(icon)')
    .filter((t) => t.length < 60).slice(0, 60);
  return { url_path: location.pathname, headings, buttons, field_count: fields.length, fields };
}
