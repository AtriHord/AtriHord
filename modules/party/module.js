// Manifest of the optional "party" module (watch together). Its scripts and styles are not loaded through this
// file: the server puts them into the watch, music and media pages (module.json "pages"), in the order those pages
// expect, and serves the view-only page for guests itself (server/__init__.py). This entry only says that the
// module is there, for a page that wants to ask (AtriModuleLoader.use('party').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.party = {
  id: 'party',
  name: 'Watch together',
  version: '1.0.0',
  files: [],
  entry: null,
};
