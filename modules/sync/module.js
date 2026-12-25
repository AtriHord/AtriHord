// Manifest of the optional "sync" module (the library's sync with pixiv). Its script is not loaded through this file:
// the server puts it into the media page (module.json "pages"). This entry only says that the module is there, for a
// page that wants to ask (AtriModuleLoader.use('sync').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.sync = {
  id: 'sync',
  name: 'Pixiv sync',
  version: '1.0.0',
  files: [],
  entry: null,
};
