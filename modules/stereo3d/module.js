// Manifest of the optional "stereo3d" module (2D to 3D conversion). Its scripts are not loaded through this file: the
// server puts them into the media, VR, watch and share pages (module.json "pages"). This entry only says that the
// module is there, for a page that wants to ask (AtriModuleLoader.use('stereo3d').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.stereo3d = {
  id: 'stereo3d',
  name: '2D to 3D',
  version: '1.0.2',
  files: [],
  entry: null,
};
