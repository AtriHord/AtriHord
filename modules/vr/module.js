// Manifest of the optional "vr" module (the VR viewer). Its scripts are not loaded through this file: the server
// puts them into the media, watch and share pages (module.json "pages") and serves vr.html at /vr.html
// ("root_pages"). This entry only says that the module is there, for a page that wants to ask
// (AtriModuleLoader.use('vr').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.vr = {
  id: 'vr',
  name: 'VR viewer',
  version: '1.0.0',
  files: [],
  entry: null,
};
