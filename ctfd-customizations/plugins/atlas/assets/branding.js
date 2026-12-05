// Text that scripts add after the page loaded (dialogs, tables, alerts) reads "CTF", never the
// platform's own name. Code, inputs and text areas are not touched. See branding.py.
(function () {
  var WORD = /\bCTFd\b(?![./:_\-\w])/g, SKIP = { SCRIPT: 1, STYLE: 1, TEXTAREA: 1, PRE: 1, CODE: 1, INPUT: 1, NOSCRIPT: 1 };
  var ATTRS = ["title", "placeholder", "alt", "aria-label"];
  function fixEl(el) {
    for (var i = 0; i < ATTRS.length; i++) {
      var v = el.getAttribute && el.getAttribute(ATTRS[i]);
      if (v && v.indexOf("CTFd") >= 0) el.setAttribute(ATTRS[i], v.replace(WORD, "CTF"));
    }
  }
  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      if (root.nodeValue.indexOf("CTFd") >= 0 && !(root.parentNode && SKIP[root.parentNode.nodeName]))
        root.nodeValue = root.nodeValue.replace(WORD, "CTF").replace(/Powered by CTF\b/g, "Powered by ShefLabs CTF");
      return;
    }
    if (root.nodeType !== 1 || SKIP[root.nodeName] || root.isContentEditable) return;
    fixEl(root);
    for (var c = root.firstChild; c; c = c.nextSibling) walk(c);
  }
  function start() {
    walk(document.body);
    if (document.title.indexOf("CTFd") >= 0) document.title = document.title.replace(WORD, "CTF");
    new MutationObserver(function (list) {
      list.forEach(function (m) {
        if (m.type === "characterData") walk(m.target);
        else if (m.type === "attributes") fixEl(m.target);
        else m.addedNodes.forEach(walk);
      });
    }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
