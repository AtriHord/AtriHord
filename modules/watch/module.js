// Manifest of the optional "watch" module (the watch site). Its scripts are not loaded through this file: the server
// puts them into its page and into the settings page (module.json "pages"). This entry only says that the module is
// there, for a page that wants to ask (AtriModuleLoader.use('watch').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.watch = {
  id: 'watch',
  name: 'Watch site',
  version: '1.0.0',
  files: [],
  entry: null,
};
