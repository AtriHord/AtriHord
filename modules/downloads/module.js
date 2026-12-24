// Manifest of the optional "downloads" module. Its scripts are not loaded through this file: the server puts them into
// the media and music pages (module.json "pages"). This entry only says that the module is there, for a page that wants
// to ask (AtriModuleLoader.use('downloads').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.downloads = {
  id: 'downloads',
  name: 'Downloads',
  version: '1.0.1',
  files: [],
  entry: null,
};
