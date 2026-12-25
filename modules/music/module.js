// Manifest of the optional "music" module (the music site). Its scripts are not loaded through this file: the server
// puts them into its pages, the media page and the settings page (module.json "pages"). This entry only says that the
// module is there, for a page that wants to ask (AtriModuleLoader.use('music').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.music = {
  id: 'music',
  name: 'Music',
  version: '1.0.1',
  files: [],
  entry: null,
};
