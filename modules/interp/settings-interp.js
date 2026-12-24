"use strict";

/* The "Smooth motion" section of the settings page. It hands itself to web_files/js/next-settings.js, which loads after
 * this script and calls render(view, kit) with its own helpers when the section is opened. */
(window.AtriSettingsSections = window.AtriSettingsSections || []).push({
  id: 'smooth-motion', title: 'Smooth motion', group: 'AI and GPU', about: 'Frame rates, bandwidth', after: 'live-upscaling',
  render: (view, kit) => view.append(kit.schemaForm('interpolation')),
});
