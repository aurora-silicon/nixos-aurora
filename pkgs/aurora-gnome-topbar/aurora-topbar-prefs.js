// SPDX-License-Identifier: GPL-2.0-or-later

import Adw from 'gi://Adw';
import Gio from 'gi://Gio';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class AuroraTopBarPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        window._settings = settings;

        const page = new Adw.PreferencesPage({
            title: 'General',
            icon_name: 'preferences-system-symbolic',
        });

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
