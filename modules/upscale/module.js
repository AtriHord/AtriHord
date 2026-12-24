// Manifest of the optional "upscale" module (live upscaling). Its scripts are not loaded through this file: the server
// puts them into the media, music and share pages (module.json "pages"). This entry only says that the module is there,
// for a page that wants to ask (AtriModuleLoader.use('upscale').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.upscale = {
  id: 'upscale',
  name: 'Live upscaling',
  version: '1.0.1',
  files: [],
  entry: null,
};
