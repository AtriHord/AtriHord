// The shared loader of optional modules (MODULE_SYSTEM_PLAN.md, SERVER_MODULES_PLAN.md).
//
// An installed module is a folder, <base><id>/, whose manifest module.js sets window.AtriModules[id] =
// { id, name, version, files, entry, server? }. A page asks once whether a module is there and shows its
// button only then; the module's files load on first use:
//
//   const vis = AtriModuleLoader.use('visualizer');            // or use(id, { base: '/api/public/assets/js/modules/' })
//   vis.probe().then((manifest) => { if (manifest) showButton(); });
//   await vis.load();  window[vis.manifest.entry].open(host);
//
// probe() resolves with the manifest, or null when the module is not installed. A module whose browser part talks
// to its own server part counts as installed only while that part is running: the server says which server parts
// run and which are in place but did not load (GET /api/modules/enabled), and a module of the second kind shows
// nothing, whatever its manifest says. (A module with server code is put in place, both halves together, when the
// server starts, so one installed a minute ago has no module.js yet.) A manifest may also say `server: true`; it
// is then shown only if its server part is known to run. Pages for signed-out visitors cannot ask the server and
// pass { signedOut: true }: they get browser-only modules.
(function () {
  'use strict';
  const DEFAULT_BASE = '/js/modules/';
  const handles = new Map();
  let enabled = null;

  function loadScript(src) {
    return new Promise((ok, fail) => {
      const sc = document.createElement('script');
      sc.src = src;
      sc.onload = ok;
      sc.onerror = () => fail(new Error(src));
      document.head.append(sc);
    });
  }

  // { modules: {id: version} running, off: [id] in place but not loaded }; asked once per page, empty when it
  // cannot be had
  function serverParts() {
    if (!enabled) {
      enabled = fetch('/api/modules/enabled', { credentials: 'same-origin' })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => ({ modules: (d && d.modules) || {}, off: (d && Array.isArray(d.off)) ? d.off : [] }),
          () => ({ modules: {}, off: [] }));
    }
    return enabled;
  }

  function use(id, opts) {
    const base = (opts && opts.base) || DEFAULT_BASE;
    const signedOut = !!(opts && opts.signedOut);
    const key = base + id;
    if (handles.has(key)) return handles.get(key);
    const dir = base + id + '/';
    const handle = { id, dir, manifest: null, probing: null, loading: null };
    handle.probe = () => {
      if (!handle.probing) {
        handle.probing = loadScript(dir + 'module.js').then(async () => {
          const m = (window.AtriModules && window.AtriModules[id]) || null;
          if (!m) return null;
          const parts = signedOut ? { modules: {}, off: [] } : await serverParts();
          if (parts.off.includes(id) || (m.server && !(id in parts.modules))) return null;
          handle.manifest = m;
          return m;
        }, () => null);                     // no module.js: not installed
      }
      return handle.probing;
    };
    handle.load = () => {
      if (!handle.loading) {
        handle.loading = handle.probe().then((m) => {
          if (!m) throw new Error('module ' + id + ' is not installed');
          const v = '?v=' + encodeURIComponent(m.version);
          return m.files.reduce((p, f) => p.then(() => loadScript(dir + f + v)), Promise.resolve());
        }).catch((e) => { handle.loading = null; throw e; });
      }
      return handle.loading;
    };
    handles.set(key, handle);
    return handle;
  }

  window.AtriModuleLoader = { use, serverParts };
})();
