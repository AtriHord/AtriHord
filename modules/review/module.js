// Manifest of the optional "review" module (the review queue, its rules and the automatic trash pass). Its script and styles are not
// loaded through this file: the server puts them into the media page (module.json "pages"). This entry only says that the
// module is there, for a page that wants to ask (AtriModuleLoader.use('review').probe()).
window.AtriModules = window.AtriModules || {};
window.AtriModules.review = {
  id: 'review',
  name: 'Review queue',
  version: '1.1.0',
  files: [],
  entry: null,
};
