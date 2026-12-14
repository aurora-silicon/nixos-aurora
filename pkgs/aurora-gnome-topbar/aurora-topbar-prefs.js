// SPDX-License-Identifier: GPL-2.0-or-later

import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

const LAYOUT_OPTIONS = [
    {id: 'split', label: 'Split around cutout (Default)'},
    {id: 'right', label: 'Right of system icons'},
];

export default class AuroraTopBarPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        window._settings = settings;

        const page = new Adw.PreferencesPage({
            title: 'General',
            icon_name: 'preferences-system-symbolic',
        });

        const layoutGroup = new Adw.PreferencesGroup({
            title: 'Clock Layout',
            description: 'Choose where the top-bar date and time sit on displays with a camera notch or cutout.',
        });

        const layoutModel = Gtk.StringList.new(LAYOUT_OPTIONS.map(o => o.label));
        const layoutRow = new Adw.ComboRow({
            title: 'Cutout clock layout',
            subtitle: 'Split places date and time around the cutout; Right keeps the clock next to the system icons.',
            model: layoutModel,
        });

        const syncRowFromSettings = () => {
            const current = settings.get_string('layout');
            const idx = LAYOUT_OPTIONS.findIndex(o => o.id === current);
            const target = idx >= 0 ? idx : 0;
            if (layoutRow.selected !== target)
                layoutRow.selected = target;
        };
        syncRowFromSettings();

        const layoutChangedId = settings.connect('changed::layout', syncRowFromSettings);
        layoutRow.connect('notify::selected', () => {
            const opt = LAYOUT_OPTIONS[layoutRow.selected] ?? LAYOUT_OPTIONS[0];
            if (settings.get_string('layout') !== opt.id)
                settings.set_string('layout', opt.id);
        });
        window.connect('close-request', () => {
            settings.disconnect(layoutChangedId);
            return false;
        });

        layoutGroup.add(layoutRow);
        page.add(layoutGroup);

        const group = new Adw.PreferencesGroup({
            title: 'Top Bar Height',
            description: 'Choose whether Aurora Top Bar adjusts GNOME’s top bar height to fit your display cutout, or leaves height control to GNOME and other extensions.',
        });

        const heightRow = new Adw.SwitchRow({
            title: 'Fit top bar around camera cutout',
            subtitle: 'Make the top bar taller when needed. Turn off to let GNOME or another extension set its height.',
        });

        settings.bind(
            'match-cutout-height',
            heightRow,
            'active',
            Gio.SettingsBindFlags.DEFAULT);

        group.add(heightRow);
        page.add(group);
        window.add(page);
    }
}
