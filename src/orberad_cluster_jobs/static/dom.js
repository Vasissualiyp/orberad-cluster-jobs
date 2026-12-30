// The DOM helpers the page uses, between it and the sdk. Text becomes text nodes; there is no way
// to pass markup through here.

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (name.startsWith('on') && typeof value === 'function') {
      el.addEventListener(name.slice(2), value);
    } else if (value === false || value === null || value === undefined) continue;
    else if (name === 'class') el.className = value;
    else if (name === 'text') el.textContent = String(value);
    else if (name === 'value' || name === 'checked') el[name] = value;
    else el.setAttribute(name, value === true ? '' : String(value));
  }
  add(el, children);
  return el;
}

function add(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === '') continue;
    el.append(typeof child === 'object' ? child : String(child));
  }
}

export function clear(el, ...children) {
  el.replaceChildren();
  add(el, children);
  return el;
}

export async function copy(sdk, value) {
  if (await sdk.ui.copy(value)) sdk.ui.toast('Copied');
  else sdk.ui.toast('Copy is not available here', { tone: 'warn' });
}

/** The name of an agent's card, else the key of its ref. */
export function agentName(sdk, ref) {
  const card = sdk.state.get().fleet?.cards?.[ref];
  return card?.name || card?.title || card?.sid || String(ref).slice(String(ref).indexOf('/') + 1);
}

export const canAct = (sdk) => {
  const session = sdk.state.get().session || {};
  return session.role !== 'viewer' && !session.read_only;
};

/** A setting of this browser; storage that is full or refused only forgets. */
export function load(key, fallback) {
  try {
    const found = JSON.parse(localStorage.getItem('orberad.cluster-jobs.' + key));
    return found ?? fallback;
  } catch {
    return fallback;
  }
}
export function save(key, value) {
  try {
    localStorage.setItem('orberad.cluster-jobs.' + key, JSON.stringify(value));
  } catch {
    // not kept
  }
}
