// PostScope test recorder: runs inside the page (main frame only) and reports user actions
// to the core through the CDP binding window.__psRec. No timing/mouse data is recorded.
(() => {
  if (window.top !== window || window.__psRecInstalled) return;
  window.__psRecInstalled = true;

  const send = (step) => {
    if (window.__psRecStopped) return;
    try {
      window.__psRec(JSON.stringify(step));
    } catch (e) {
      /* binding removed */
    }
  };
  const esc = (s) => CSS.escape(s);
  const unique = (sel) => {
    try {
      return document.querySelectorAll(sel).length === 1;
    } catch (e) {
      return false;
    }
  };
  const xUnique = (xp) => {
    try {
      return document.evaluate(`count(${xp})`, document, null, XPathResult.NUMBER_TYPE, null).numberValue === 1;
    } catch (e) {
      return false;
    }
  };
  const xQuote = (s) => (!s.includes('"') ? `"${s}"` : !s.includes("'") ? `'${s}'` : null);
  // generated ids (react-123, ember456, a1b2c3d4…) change between page loads
  const stableId = (id) => id && !/\d{3,}|[0-9a-f]{8,}|^:r|^ember|^react/i.test(id);

  function cssPath(el) {
    const parts = [];
    while (el && el.nodeType === 1 && el !== document.documentElement) {
      if (stableId(el.id) && unique("#" + esc(el.id))) {
        parts.unshift("#" + esc(el.id));
        break;
      }
      let p = el.tagName.toLowerCase();
      const parent = el.parentElement;
      if (parent) {
        const same = [...parent.children].filter((c) => c.tagName === el.tagName);
        if (same.length > 1) p += `:nth-of-type(${same.indexOf(el) + 1})`;
      }
      parts.unshift(p);
      el = parent;
    }
    return parts.join(" > ");
  }

  // most stable first: id, test attributes, name/aria/placeholder, XPath by text, CSS path
  function selectors(el) {
    const out = [];
    const tag = el.tagName.toLowerCase();
    if (stableId(el.id) && unique("#" + esc(el.id))) out.push("#" + esc(el.id));
    for (const a of ["data-testid", "data-test", "data-qa", "data-cy", "name", "aria-label", "placeholder", "title"]) {
      const v = el.getAttribute(a);
      if (v && v.length <= 80) {
        const s = `${tag}[${a}="${v.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"]`;
        if (unique(s)) out.push(s);
      }
    }
    const text = (el.innerText || "").trim().replace(/\s+/g, " ");
    if (text && text.length <= 60 && ["a", "button", "label", "summary", "option", "span", "li", "td", "th", "h1", "h2", "h3", "h4"].includes(tag)) {
      const q = xQuote(text);
      if (q) {
        const xp = `//${tag}[normalize-space()=${q}]`;
        if (xUnique(xp)) out.push(xp);
      }
    }
    const cp = cssPath(el);
    if (cp && !out.includes(cp)) out.push(cp);
    return out.slice(0, 4);
  }

  const INTERACTIVE =
    "a,button,input,select,textarea,label,summary,[role=button],[role=link],[role=checkbox],[role=radio],[role=tab],[role=menuitem],[role=option],[onclick]";
  const describe = (el) =>
    (el.innerText || el.value || el.getAttribute("aria-label") || el.getAttribute("title") || "").trim().replace(/\s+/g, " ").slice(0, 60);
  const NON_TEXT = ["checkbox", "radio", "submit", "button", "file", "image", "reset", "range", "color"];
  const isText = (el) =>
    el instanceof Element &&
    (el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && !NON_TEXT.includes(el.type)) || el.isContentEditable);

  // typing: keep the latest value per field, emit it before any other step
  let pending = null;
  const flush = () => {
    if (pending) {
      const p = pending;
      pending = null;
      send(p);
    }
  };

  document.addEventListener(
    "input",
    (e) => {
      const el = e.target;
      if (!isText(el)) return;
      const sels = selectors(el);
      if (pending && pending.selectors[0] !== sels[0]) flush();
      pending = {
        action: "type",
        selectors: sels,
        text: el.isContentEditable ? el.innerText : el.value,
        secret: el.type === "password",
        label: el.getAttribute("name") || el.getAttribute("placeholder") || el.getAttribute("aria-label") || "",
      };
    },
    true,
  );

  document.addEventListener(
    "change",
    (e) => {
      const el = e.target;
      if (el instanceof HTMLSelectElement) {
        flush();
        send({ action: "select", selectors: selectors(el), value: el.value, label: el.selectedOptions[0] ? el.selectedOptions[0].text : "" });
      } else if (isText(el)) flush();
    },
    true,
  );

  document.addEventListener(
    "click",
    (e) => {
      if (!e.isTrusted || !(e.target instanceof Element)) return;
      if (e.target.closest("select")) return; // recorded as "select"
      const el = e.target.closest(INTERACTIVE) || e.target;
      if (isText(el)) return; // focusing a field; the typing is recorded separately
      flush();
      send({ action: "click", selectors: selectors(el), label: describe(el) });
    },
    true,
  );

  const SPECIAL = ["Enter", "Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "PageUp", "PageDown", "Home", "End", "Backspace", "Delete"];
  document.addEventListener(
    "keydown",
    (e) => {
      if (!e.isTrusted) return;
      const combo = (e.ctrlKey || e.metaKey || e.altKey) && e.key.length === 1;
      if (!SPECIAL.includes(e.key) && !combo) return;
      if (["Backspace", "Delete"].includes(e.key) && isText(e.target) && !combo) return; // part of typing
      const mods = [];
      if (e.ctrlKey) mods.push("ctrl");
      if (e.altKey) mods.push("alt");
      if (e.shiftKey) mods.push("shift");
      if (e.metaKey) mods.push("meta");
      flush();
      send({ action: "press", key: e.key.length === 1 ? e.key.toLowerCase() : e.key, mods });
    },
    true,
  );

  let scrollTimer = null;
  let lastY = Math.round(window.scrollY);
  window.addEventListener(
    "scroll",
    (e) => {
      if (e.target !== document) return; // only the page itself, not inner scroll areas
      clearTimeout(scrollTimer);
      scrollTimer = setTimeout(() => {
        const y = Math.round(window.scrollY);
        if (y === lastY) return;
        lastY = y;
        flush();
        send({ action: "scroll", y });
      }, 600);
    },
    true,
  );

  window.addEventListener("pagehide", flush, true);
  window.addEventListener("beforeunload", flush, true);
})();
