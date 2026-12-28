// Manifest of the optional "replica" module (secondary servers). Its script is not loaded through this file: the server puts
// it into the media page (module.json "pages").
window.AtriModules = window.AtriModules || {};
window.AtriModules.replica = {
  id: 'replica',
  name: 'Secondary servers',
  version: '1.0.0',
  files: [],
  entry: null,
};
