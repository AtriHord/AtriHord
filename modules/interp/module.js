// Manifest of the optional "interp" module (Smooth motion in the video player). Its scripts are not loaded through this
// file: the server puts them into the media, music, watch and share pages (module.json "pages"). This entry only says
// that the module is there, for a page that wants to ask (AtriModuleLoader.use('interp').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.interp = {
  id: 'interp',
  name: 'Smooth motion',
  version: '1.0.0',
  files: [],
  entry: null,
};
