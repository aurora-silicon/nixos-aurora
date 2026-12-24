// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (c) 2026 Ryan Murray <ryan@aurorasilicon.org>
//
// Aurora Top Bar: on Macs with a visible display notch or camera cutout, split
// GNOME's top-bar clock around the real aperture geometry — date immediately
// left of the cutout, time immediately right of it, staying clear of the
// privacy indicator line and glow. Clicking either opens the normal date and
// calendar menu. Notchless displays, notch-hidden (cropped) mode, and external
// primary monitors keep GNOME's standard centred clock.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GnomeDesktop from 'gi://GnomeDesktop';
import GObject from 'gi://GObject';
import GUdev from 'gi://GUdev';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {
    computeIndicatorKeepout,
    computeNativeIndicatorScale,
    computePanelHeight,
    computeSplitLayout,
    normalizeLayoutMode,
    parseCaptureIndicator,
    projectCutout,
    projectTopBarInsets,
    readCaptureIndicator,
    readCutouts,
    readPanelGeometry,
    readPreferredPanelWidth,
    splitClockText,
} from './geometry.js';

const SplitClockBox = GObject.registerClass(
class SplitClockBox extends St.Widget {
    _init(dateMenu) {
        super._init({
            style_class: 'aurora-split-clock',
            reactive: false,
            x_expand: true,
            y_expand: true,
        });

        this._dateMenu = dateMenu;
        this._geometry = null;
        this._panelWidth = 0;
        this._workAreaOffset = 0;

        this._dateLabel = new St.Label({
            style_class: 'aurora-split-label aurora-split-date-label',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._dateLabel.clutter_text.y_align = Clutter.ActorAlign.CENTER;
        this._dateLabel.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;

        this.dateButton = new St.Bin({
            style_class: 'aurora-split-button aurora-split-date',
            reactive: true,
            track_hover: true,
            can_focus: true,
            y_align: Clutter.ActorAlign.FILL,
            child: this._dateLabel,
        });

        this._timeLabel = new St.Label({
            style_class: 'aurora-split-label aurora-split-time-label',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._timeLabel.clutter_text.y_align = Clutter.ActorAlign.CENTER;
        this._timeLabel.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;

        this._timeContent = new St.BoxLayout({
            style_class: 'aurora-split-time-box',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._timeContent.add_child(this._timeLabel);

        this.timeButton = new St.Bin({
            style_class: 'aurora-split-button aurora-split-time',
            reactive: true,
            track_hover: true,
            can_focus: true,
            y_align: Clutter.ActorAlign.FILL,
            child: this._timeContent,
        });

        this._attachActivation(this.dateButton);
        this._attachActivation(this.timeButton);

        this.add_child(this.dateButton);
        this.add_child(this.timeButton);
    }

    _attachActivation(actor) {
        const gesture = new Clutter.ClickGesture();
        gesture.set_recognize_on_press(true);
        gesture.connect('recognize', () => {
            this._dateMenu.menu?.toggle();
        });
        actor.add_action(gesture);

        const keys = new Clutter.KeyController();
        keys.connect('key-press', () => {
            const [, symbol] = keys.get_key();
            if (symbol === Clutter.KEY_Return ||
                symbol === Clutter.KEY_KP_Enter ||
                symbol === Clutter.KEY_space) {
                this._dateMenu.menu?.toggle();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });
        actor.add_action(keys);
    }

    attachIndicator(indicator) {
        if (indicator && indicator.get_parent() !== this._timeContent)
            this._timeContent.add_child(indicator);
    }

    detachIndicator(indicator) {
        if (indicator && indicator.get_parent() === this._timeContent)
            this._timeContent.remove_child(indicator);
    }

    setClockParts(dateText, timeText) {
        this._dateLabel.text = dateText;
        this.dateButton.visible = dateText.length > 0;
        this._timeLabel.text = timeText;
        this.timeButton.visible = timeText.length > 0;
        this.queue_relayout();
    }

    setChecked(checked) {
        for (const btn of [this.dateButton, this.timeButton]) {
            if (checked)
                btn.add_style_pseudo_class('checked');
            else
                btn.remove_style_pseudo_class('checked');
        }
    }

    setGeometry(geometry, panelWidth, workAreaOffset) {
        this._geometry = geometry;
        this._panelWidth = panelWidth;
        this._workAreaOffset = workAreaOffset;
        this.queue_relayout();
    }

    _computeLayout() {
        if (!this._geometry || this._panelWidth <= 0)
            return null;

        const [, dateWidth] = this.dateButton.visible
            ? this.dateButton.get_preferred_width(-1)
            : [0, 0];
        const [, timeWidth] = this.timeButton.visible
            ? this.timeButton.get_preferred_width(-1)
            : [0, 0];

        return computeSplitLayout({
            panelWidth: this._panelWidth,
            workAreaOffset: this._workAreaOffset,
            cutoutLeft: this._geometry.left,
            cutoutRight: this._geometry.right,
            actorGap: this._geometry.actorGap,
            leftGap: this._geometry.leftGap ?? this._geometry.actorGap,
            rightGap: this._geometry.rightGap ?? this._geometry.actorGap,
            dateWidth,
            timeWidth,
        });
    }

    vfunc_get_preferred_width(_forHeight) {
        const layout = this._computeLayout();
        if (!layout)
            return [0, 0];
        return [layout.totalWidth, layout.totalWidth];
    }

    vfunc_get_preferred_height(forWidth) {
        const [dMin, dNat] = this.dateButton.visible
            ? this.dateButton.get_preferred_height(forWidth)
            : [0, 0];
        const [tMin, tNat] = this.timeButton.visible
            ? this.timeButton.get_preferred_height(forWidth)
            : [0, 0];
        return [Math.max(dMin, tMin), Math.max(dNat, tNat)];
    }

    vfunc_allocate(box) {
        this.set_allocation(box);

        const layout = this._computeLayout();
        if (!layout)
            return;

        const availHeight = box.y2 - box.y1;
        const childBox = new Clutter.ActorBox();
        childBox.y1 = 0;
        childBox.y2 = availHeight;

        if (this.dateButton.visible && layout.dateBox) {
            childBox.x1 = layout.dateBox.x1;
            childBox.x2 = layout.dateBox.x2;
            this.dateButton.allocate(childBox);
        }

        if (this.timeButton.visible && layout.timeBox) {
            childBox.x1 = layout.timeBox.x1;
            childBox.x2 = layout.timeBox.x2;
            this.timeButton.allocate(childBox);
        }

        if (this._dateMenu.menu)
            this._dateMenu.menu._arrowAlignment = layout.arrowAlignment;
    }
});

export default class AuroraTopBar extends Extension {
    enable() {
        this._enabled = true;
        this._active = false;
        this._rightActive = false;
        this._rightGroup = null;
        this._rightButtons = null;
        this._rightClickGesture = null;
        this._rightFindMenuForSource = null;
        this._rightMenus = null;
        this._rightMenuIds = null;
        this._rightClockLabel = null;
        this._rightClockTextId = 0;
        this._rightClockParent = null;
        this._rightOrigIndex = -1;
        this._rightQsIndex = -1;
        this._rightOrigAlignment = 0.5;
        this._syncing = false;
        this._appliedPanelHeight = null;
        this._appliedCornerInsets = null;
        this._origCornerStyles = null;
        this._panelStyleChangedId = 0;
        this._splitBox = null;
        this._origBox = null;
        this._indicatorIndex = -1;
        this._origAlignment = 0.5;
        this._origFindMenuForSource = null;
        this._origTrackHover = true;
        this._origCanFocus = true;
        this._origLabelActor = null;
        this._savedGeometryReader = null;
        this._connectedDateMenu = null;
        this._dateMenuSignals = [];
        this._liveIndicators = new Map();
        this._udevClient = null;
        this._udevSignalId = 0;

        this._settings = this.getSettings();
        this._matchCutoutHeight = this._settings.get_boolean('match-cutout-height');
        this._layoutMode = normalizeLayoutMode(this._settings.get_string('layout'));

        this._timeClock = new GnomeDesktop.WallClock({time_only: true});
        this._signals = [];

        this._connect(this._settings, 'changed::layout', () => {
            this._layoutMode = normalizeLayoutMode(this._settings.get_string('layout'));
            this._syncLayout();
        });
        this._connect(this._settings, 'changed::match-cutout-height', () => {
            this._matchCutoutHeight = this._settings.get_boolean('match-cutout-height');
            this._syncHeightMonitoring();
            this._syncLayout();
        });
        this._connect(Main.sessionMode, 'updated',
            () => this._syncLayout());
        this._connect(Main.layoutManager, 'monitors-changed',
            () => this._syncLayout());
        this._connect(global.display, 'workareas-changed',
            () => this._syncLayout());
        this._connect(
            St.ThemeContext.get_for_stage(global.stage),
            'notify::scale-factor',
            () => this._syncLayout());
        this._connect(Main.panel, 'notify::text-direction',
            () => this._syncLayout());
        this._connect(this._timeClock, 'notify::clock',
            () => this._updateClockText());

        try {
            this._udevClient = new GUdev.Client({subsystems: ['drm']});
            this._udevSignalId = this._udevClient.connect('uevent',
                (_client, action, device) => this._onDrmUevent(action, device));
        } catch (e) {
            console.error(e);
            this._udevClient = null;
            this._udevSignalId = 0;
        }

        this._syncHeightMonitoring();

        // Reuse GNOME Shell's saved-kernel aperture helper when present
        // (Aurora Fedora builds) without hard-coding any panel list here.
        this._loadSavedGeometryHelper();
        this._syncLayout();
    }

    async _loadSavedGeometryHelper() {
        try {
            const mod = await import('resource:///org/gnome/shell/ui/notchPrivacy.js');
            if (this._enabled && typeof mod?.readSavedPanelGeometry === 'function') {
                this._savedGeometryReader = mod.readSavedPanelGeometry;
                this._syncLayout();
            }
        } catch {
            // Distros without notchPrivacy.js rely on #5014 sysfs / DT directly.
        }
    }

    _connect(obj, signal, handler) {
        if (!obj)
            return;
        const id = obj.connect(signal, handler);
        this._signals.push([obj, id]);
    }

    _onDrmUevent(action, device) {
        if (action !== 'change' || !device)
            return;
        const prop = device.get_property('CAPTURE_INDICATOR');
        if (prop === null || prop === undefined)
            return;
        const name = device.get_name();
        const match = /^card[0-9]+-(.+)$/.exec(name ?? '');
        if (!match)
            return;
        const connector = match[1];
        this._liveIndicators.set(connector, parseCaptureIndicator(prop));
        this._syncLayout();
    }

    _getLiveIndicator(connector) {
        if (this._liveIndicators.has(connector))
            return this._liveIndicators.get(connector);
        const ind = readCaptureIndicator(Gio, connector);
        this._liveIndicators.set(connector, ind);
        return ind;
    }

    _findPrimaryBuiltIn() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return null;

        const manager = global.backend.get_monitor_manager();
        const logicalMonitors = manager?.get_logical_monitors?.() ?? [];
        const primaryIndex = Main.layoutManager.primaryIndex;

        const logical = logicalMonitors.find(l => l.get_number() === primaryIndex);
        if (!logical)
            return null;

        const physicalMonitors = logical.get_monitors();
        // Only adapt on an un-mirrored built-in panel; external primary
        // monitors and cloned setups keep GNOME's standard top bar.
        if (physicalMonitors.length !== 1 || !physicalMonitors[0].is_builtin())
            return null;

        const connector = physicalMonitors[0].get_connector();
        const transform = typeof logical.get_transform === 'function'
            ? logical.get_transform()
            : 0;

        return {
            monitor,
            logical,
            physical: physicalMonitors[0],
            connector,
            transform,
        };
    }

    _findActiveCornerInsets(builtin) {
        if (!builtin || builtin.transform !== 0)
            return {left: 0, right: 0};

        const panelGeometry = readPanelGeometry(Gio, builtin.connector);
        return projectTopBarInsets(
            panelGeometry,
            builtin.monitor.width,
            builtin.monitor.height,
            builtin.transform,
            Main.panel.height);
    }

    _syncCornerInsets(builtin) {
        const {left, right} = this._findActiveCornerInsets(builtin);
        this._applyCornerInsets(left, right);
    }

    _applyCornerInsets(leftInset, rightInset) {
        let leftBox, rightBox, rtl, themeScale;
        try {
            if (!Main.panel || !Main.panel.get_stage())
                return;
            leftBox = Main.panel._leftBox;
            rightBox = Main.panel._rightBox;
            if (!leftBox || !rightBox)
                return;
            rtl = Main.panel.get_text_direction() === Clutter.TextDirection.RTL;
            themeScale = St.ThemeContext.get_for_stage(global.stage)?.scale_factor || 1;
        } catch {
            // Ignore if Main.panel was already disposed during shell teardown.
            return;
        }

        const left = Number.isInteger(leftInset) && leftInset > 0 ? leftInset : 0;
        const right = Number.isInteger(rightInset) && rightInset > 0 ? rightInset : 0;
        if (left === 0 && right === 0) {
            this._resetCornerInsets();
            return;
        }

        const cssLeft = Math.ceil(left / themeScale);
        const cssRight = Math.ceil(right / themeScale);
        if (this._appliedCornerInsets &&
            this._appliedCornerInsets.left === cssLeft &&
            this._appliedCornerInsets.right === cssRight &&
            this._appliedCornerInsets.rtl === rtl)
            return;

        if (!this._origCornerStyles) {
            this._origCornerStyles = {
                left: leftBox.get_style(),
                right: rightBox.get_style(),
            };
        }

        const appendStyle = (base, extra) => {
            if (!extra)
                return base || null;
            const trimmed = base ? base.trim() : '';
            if (!trimmed)
                return extra;
            return trimmed.endsWith(';') ? `${trimmed} ${extra}` : `${trimmed}; ${extra}`;
        };

        const leftExtra = rtl
            ? (cssRight > 0 ? `padding-right: ${cssRight}px;` : '')
            : (cssLeft > 0 ? `padding-left: ${cssLeft}px;` : '');
        const rightExtra = rtl
            ? (cssLeft > 0 ? `padding-left: ${cssLeft}px;` : '')
            : (cssRight > 0 ? `padding-right: ${cssRight}px;` : '');

        leftBox.set_style(appendStyle(this._origCornerStyles.left, leftExtra));
        rightBox.set_style(appendStyle(this._origCornerStyles.right, rightExtra));
        this._appliedCornerInsets = {left: cssLeft, right: cssRight, rtl};
        Main.panel.queue_relayout();
    }

    _resetCornerInsets() {
        if (!this._origCornerStyles) {
            this._appliedCornerInsets = null;
            return;
        }
        const orig = this._origCornerStyles;
        this._origCornerStyles = null;
        this._appliedCornerInsets = null;
        try {
            Main.panel?._leftBox?.set_style(orig.left ?? null);
            Main.panel?._rightBox?.set_style(orig.right ?? null);
            Main.panel?.queue_relayout();
        } catch {
            // Ignore if actors were already disposed during shell teardown.
        }
    }

    _findActiveCutout(builtin = this._findPrimaryBuiltIn()) {
        if (!builtin)
            return null;

        const {monitor, logical, physical, connector, transform} = builtin;
        const cutouts = readCutouts(Gio, {
            savedGeometryReader: this._savedGeometryReader,
        });
        const cutout = cutouts.get(connector);

        const cutoutProj = cutout
            ? projectCutout(cutout, monitor.width, monitor.height, transform)
            : null;
        const liveIndicator = transform === 0 ? this._getLiveIndicator(connector) : null;
        let nativePanelWidth = 0;
        if (!cutoutProj && liveIndicator) {
            const prefMode = physical.get_preferred_mode?.();
            const prefRes = prefMode?.get_resolution?.();
            nativePanelWidth = Array.isArray(prefRes) && prefRes[0] > 0
                ? prefRes[0]
                : readPreferredPanelWidth(Gio, connector);
        }
        const rawLogicalScale = typeof logical.get_scale === 'function' && logical.get_scale() > 0
            ? logical.get_scale()
            : (St.ThemeContext.get_for_stage(global.stage)?.scale_factor > 0
                ? St.ThemeContext.get_for_stage(global.stage).scale_factor
                : 2);
        const indicatorScale = computeNativeIndicatorScale({
            cutoutProj,
            nativePanelWidth,
            monitorWidth: monitor.width,
            logicalScale: rawLogicalScale,
        });
        const projected = computeIndicatorKeepout(cutoutProj, liveIndicator, {
            scale: indicatorScale,
            panelWidth: monitor.width,
        });
        if (!projected)
            return null;

        const workArea = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        const workAreaOffset = workArea
            ? 2 * (workArea.x - monitor.x) + workArea.width - monitor.width
            : 0;

        return {
            geometry: projected,
            panelWidth: monitor.width,
            workAreaOffset,
        };
    }

    _syncHeightMonitoring() {
        if (this._matchCutoutHeight) {
            if (!this._panelStyleChangedId && Main.panel) {
                this._panelStyleChangedId = Main.panel.connect(
                    'style-changed', () => this._syncLayout());
            }
        } else {
            if (this._panelStyleChangedId) {
                try {
                    Main.panel.disconnect(this._panelStyleChangedId);
                } catch {
                    // Ignore if actor was already torn down on shell exit.
                }
                this._panelStyleChangedId = 0;
            }
            this._resetPanelHeight();
        }
    }

    _resetPanelHeight() {
        if (this._appliedPanelHeight !== null) {
            Main.panel.set_height(-1);
            this._appliedPanelHeight = null;
        }
    }

    _getNaturalPanelHeight() {
        let natural = 0;

        if (Main.panel.mapped || Main.panel.realized) {
            try {
                const themeNode = Main.panel.get_theme_node();
                const themeHeight = themeNode.get_height();
                const themeMinHeight = themeNode.get_min_height();
                if (themeHeight > 0)
                    natural = Math.max(natural, themeHeight);
                if (themeMinHeight > 0)
                    natural = Math.max(natural, themeMinHeight);
            } catch {
                // Theme node may not be ready during early startup.
            }
        }

        for (const box of [Main.panel._leftBox, Main.panel._centerBox, Main.panel._rightBox]) {
            if (!box)
                continue;
            const [, natHeight] = box.get_preferred_height(-1);
            if (natHeight > 0)
                natural = Math.max(natural, natHeight);
        }

        return natural;
    }

    _applyPanelHeight(targetHeight) {
        const desired = Number.isInteger(targetHeight) && targetHeight > 0
            ? targetHeight
            : null;
        if (desired === this._appliedPanelHeight)
            return;

        if (desired !== null) {
            Main.panel.set_height(desired);
            this._appliedPanelHeight = desired;
        } else {
            this._resetPanelHeight();
        }
    }

    _disconnectDateMenuSignals() {
        for (const [obj, id] of this._dateMenuSignals) {
            try {
                obj.disconnect(id);
            } catch {
                // Ignore if actor was already torn down on shell exit.
            }
        }
        this._dateMenuSignals = [];
        this._connectedDateMenu = null;
    }

    _syncDateMenuSignals(dateMenu) {
        if (dateMenu === this._connectedDateMenu)
            return;

        this._disconnectDateMenuSignals();
        if (!dateMenu)
            return;

        this._connectedDateMenu = dateMenu;
        if (dateMenu._clock) {
            const id = dateMenu._clock.connect('notify::clock',
                () => this._updateClockText());
            this._dateMenuSignals.push([dateMenu._clock, id]);
        }
        if (dateMenu.menu) {
            const id = dateMenu.menu.connect('open-state-changed',
                (_menu, open) => this._splitBox?.setChecked(open));
            this._dateMenuSignals.push([dateMenu.menu, id]);
        }
    }

    _getCenterDateMenu() {
        const {dateMenu} = Main.panel.statusArea;
        if (!dateMenu)
            return null;
        const centerItems = Main.sessionMode?.panel?.center;
        if (Array.isArray(centerItems) && !centerItems.includes('dateMenu'))
            return null;
        if (dateMenu.container && !dateMenu.container.visible)
            return null;
        return dateMenu;
    }

    _syncLayout() {
        if (!this._enabled || this._syncing)
            return;

        this._syncing = true;
        try {
            const builtin = this._findPrimaryBuiltIn();
            const active = this._findActiveCutout(builtin);
            if (!active) {
                this._deactivateSplit();
                this._syncCornerInsets(builtin);
                return;
            }

            const dateMenu = this._getCenterDateMenu();
            if (this._layoutMode === 'right') {
                this._deactivateClockSplit();
                if (dateMenu)
                    this._activateRightClock(dateMenu);
                else
                    this._deactivateRightClock();
            } else {
                this._deactivateRightClock();
                if (dateMenu) {
                    this._syncDateMenuSignals(dateMenu);
                    if (!this._active)
                        this._activateSplit(dateMenu);

                    if (this._splitBox) {
                        this._splitBox.setGeometry(
                            active.geometry, active.panelWidth, active.workAreaOffset);
                        this._updateClockText();
                    }
                } else {
                    this._deactivateClockSplit();
                }
            }

            if (this._matchCutoutHeight) {
                const targetPanelHeight = computePanelHeight(
                    active.geometry.minPanelHeight,
                    this._getNaturalPanelHeight());
                this._applyPanelHeight(targetPanelHeight);
            }
            // The insets depend on the final bar height.
            this._syncCornerInsets(builtin);

            Main.panel.queue_relayout();
        } finally {
            this._syncing = false;
        }
    }

    _activateSplit(dateMenu) {
        const origBox = dateMenu.get_first_child();
        if (!origBox)
            return;

        this._origBox = origBox;
        this._origAlignment = dateMenu.menu._arrowAlignment;
        this._origTrackHover = dateMenu.track_hover;
        this._origCanFocus = dateMenu.can_focus;
        this._origLabelActor = dateMenu.label_actor;

        this._splitBox = new SplitClockBox(dateMenu);

        // Move the unread-notifications indicator beside the time pill so it
        // stays visible outside the cutout and never shifts the left gap.
        const indicator = dateMenu._indicator;
        if (indicator && indicator.get_parent() === origBox) {
            this._indicatorIndex = origBox.get_children().indexOf(indicator);
            origBox.remove_child(indicator);
            this._splitBox.attachIndicator(indicator);
        } else {
            this._indicatorIndex = -1;
        }

        dateMenu.remove_child(origBox);
        dateMenu.add_child(this._splitBox);
        dateMenu.add_style_class_name('aurora-notch-split');
        dateMenu.track_hover = false;
        dateMenu.can_focus = false;
        dateMenu._clickGesture?.set_enabled(false);

        // Let hovering from Quick Settings onto either pill switch to the
        // calendar menu, while ignoring the dead zone over the cutout itself.
        const manager = Main.panel.menuManager;
        this._origFindMenuForSource = manager._findMenuForSource;
        const origFind = this._origFindMenuForSource;
        const splitBox = this._splitBox;
        manager._findMenuForSource = source => {
            if (source === dateMenu || source === splitBox)
                return null;
            return origFind.call(manager, source);
        };

        this._splitBox.setChecked(Boolean(dateMenu.menu?.isOpen));
        this._active = true;
    }

    _deactivateClockSplit() {
        if (!this._active)
            return;

        const {dateMenu} = Main.panel.statusArea;
        if (this._origFindMenuForSource) {
            Main.panel.menuManager._findMenuForSource = this._origFindMenuForSource;
            this._origFindMenuForSource = null;
        }

        if (dateMenu && this._splitBox) {
            const indicator = dateMenu._indicator;
            if (indicator && this._origBox && this._indicatorIndex >= 0) {
                this._splitBox.detachIndicator(indicator);
                this._origBox.insert_child_at_index(indicator, this._indicatorIndex);
            }

            if (this._splitBox.get_parent() === dateMenu)
                dateMenu.remove_child(this._splitBox);
            this._splitBox.destroy();
            this._splitBox = null;

            if (this._origBox && !this._origBox.get_parent())
                dateMenu.add_child(this._origBox);
            this._origBox = null;

            dateMenu.remove_style_class_name('aurora-notch-split');
            dateMenu.track_hover = this._origTrackHover;
            dateMenu.can_focus = this._origCanFocus;
            dateMenu.label_actor = this._origLabelActor;
            dateMenu._clickGesture?.set_enabled(true);
            if (dateMenu.menu)
                dateMenu.menu._arrowAlignment = this._origAlignment;
        } else {
            this._splitBox?.destroy();
            this._splitBox = null;
            this._origBox = null;
        }

        this._indicatorIndex = -1;
        this._active = false;
        Main.panel.queue_relayout();
    }

    _activateRightClock(dateMenu) {
        if (this._rightActive)
            return;

        const clock = dateMenu?.container;
        const centerBox = Main.panel._centerBox;
        const rightBox = Main.panel._rightBox;
        if (!clock || !centerBox || !rightBox)
            return;

        this._rightClockParent = clock.get_parent();
        this._rightOrigIndex = this._rightClockParent
            ? this._rightClockParent.get_children().indexOf(clock)
            : -1;
        this._rightOrigAlignment = dateMenu.menu?._arrowAlignment ?? 0.5;

        const {quickSettings} = Main.panel.statusArea;
        const qs = quickSettings?.container;
        if (qs && qs.get_parent() === rightBox) {
            this._rightQsIndex = rightBox.get_children().indexOf(qs);
            this._rightGroup = new St.BoxLayout({
                style_class: 'aurora-status-group',
                track_hover: true,
                reactive: true,
            });
            rightBox.insert_child_at_index(this._rightGroup, this._rightQsIndex);
            rightBox.remove_child(qs);
            this._rightClockParent?.remove_child(clock);
            this._rightGroup.add_child(qs);
            this._rightGroup.add_child(clock);

            this._rightButtons = [[qs, quickSettings], [clock, dateMenu]];
            this._rightClickGesture = new Clutter.ClickGesture();
            this._rightClickGesture.set_recognize_on_press(true);
            this._rightClickGesture.connect('may-recognize', () => {
                const event = this._rightClickGesture.get_point_event(0);
                return global.stage.get_event_actor(event) === this._rightGroup;
            });
            this._rightClickGesture.connect('recognize', () => {
                const [x] = this._rightClickGesture.get_point_event(0).get_coords();
                this._rightButtonAt(x)?.menu?.toggle();
            });
            this._rightGroup.add_action(this._rightClickGesture);

            const manager = Main.panel.menuManager;
            this._rightFindMenuForSource = manager._findMenuForSource;
            const origFind = this._rightFindMenuForSource;
            const group = this._rightGroup;
            manager._findMenuForSource = source => {
                if (source === group)
                    return this._rightButtonAt(global.get_pointer()[0])?.menu ?? null;
                return origFind.call(manager, source);
            };

            this._rightMenus = [dateMenu.menu, quickSettings.menu].filter(Boolean);
            this._rightMenuIds = this._rightMenus.map(menu =>
                menu.connect('open-state-changed', () => this._syncRightChecked()));
            this._syncRightChecked();

            if (dateMenu.menu && quickSettings.menu)
                dateMenu.menu._arrowAlignment = quickSettings.menu._arrowAlignment;
            dateMenu.menu?.actor?.add_style_class_name('aurora-right-datemenu-popover');
        } else {
            this._rightClockParent?.remove_child(clock);
            rightBox.add_child(clock);
            if (dateMenu.menu)
                dateMenu.menu._arrowAlignment = 0;
        }

        if (dateMenu._clockDisplay) {
            this._rightClockLabel = dateMenu._clockDisplay;
            this._rightClockTextId = this._rightClockLabel.connect('notify::text',
                () => this._tidyRightClock());
            this._tidyRightClock();
        }

        this._rightActive = true;
    }

    _rightButtonAt(x) {
        if (!this._rightGroup || !this._rightButtons)
            return null;
        const [groupX] = this._rightGroup.get_transformed_position();
        const split = groupX + this._rightButtons[0][0].get_allocation_box().x2;
        return this._rightButtons[x < split ? 0 : 1][1];
    }

    _tidyRightClock() {
        if (!this._rightClockLabel)
            return;
        const text = this._rightClockLabel.text;
        const tidy = text.replace(/\s+/g, ' ').trim();
        if (tidy !== text)
            this._rightClockLabel.text = tidy;
    }

    _syncRightChecked() {
        if (!this._rightGroup || !this._rightMenus)
            return;
        if (this._rightMenus.some(menu => menu.isOpen))
            this._rightGroup.add_style_pseudo_class('checked');
        else
            this._rightGroup.remove_style_pseudo_class('checked');
    }

    _deactivateRightClock() {
        if (!this._rightActive)
            return;

        const {dateMenu, quickSettings} = Main.panel.statusArea;
        const clock = dateMenu?.container;
        const qs = quickSettings?.container;
        const centerBox = Main.panel._centerBox;
        const rightBox = Main.panel._rightBox;

        if (this._rightClockLabel && this._rightClockTextId) {
            try {
                this._rightClockLabel.disconnect(this._rightClockTextId);
            } catch {
                // Ignore on shell teardown.
            }
            if (dateMenu?._clock?.clock)
                this._rightClockLabel.text = dateMenu._clock.clock;
        }
        this._rightClockLabel = null;
        this._rightClockTextId = 0;

        if (this._rightFindMenuForSource) {
            Main.panel.menuManager._findMenuForSource = this._rightFindMenuForSource;
            this._rightFindMenuForSource = null;
        }

        if (this._rightMenus && this._rightMenuIds) {
            this._rightMenus.forEach((menu, i) => {
                try {
                    menu.disconnect(this._rightMenuIds[i]);
                } catch {
                    // Ignore on shell teardown.
                }
            });
        }
        this._rightMenus = null;
        this._rightMenuIds = null;

        if (this._rightGroup) {
            if (this._rightClickGesture) {
                this._rightGroup.remove_action(this._rightClickGesture);
                this._rightClickGesture = null;
            }
            if (qs && qs.get_parent() === this._rightGroup) {
                this._rightGroup.remove_child(qs);
                const rChildren = rightBox.get_children();
                const qIdx = this._rightQsIndex >= 0
                    ? Math.min(this._rightQsIndex, rChildren.length)
                    : rChildren.length;
                rightBox.insert_child_at_index(qs, qIdx);
            }
            if (clock && clock.get_parent() === this._rightGroup)
                this._rightGroup.remove_child(clock);
            this._rightGroup.destroy();
            this._rightGroup = null;
        } else if (clock && rightBox && clock.get_parent() === rightBox) {
            rightBox.remove_child(clock);
        }

        const restoreParent = this._rightClockParent || centerBox;
        if (clock && restoreParent && !clock.get_parent()) {
            const children = restoreParent.get_children();
            const idx = this._rightOrigIndex >= 0
                ? Math.min(this._rightOrigIndex, children.length)
                : children.length;
            restoreParent.insert_child_at_index(clock, idx);
        }

        if (dateMenu?.menu) {
            dateMenu.menu._arrowAlignment = this._rightOrigAlignment;
            dateMenu.menu.actor?.remove_style_class_name('aurora-right-datemenu-popover');
        }

        this._rightButtons = null;
        this._rightClockParent = null;
        this._rightOrigIndex = -1;
        this._rightQsIndex = -1;
        this._rightActive = false;
        Main.panel.queue_relayout();
    }

    _deactivateSplit() {
        this._resetPanelHeight();
        this._deactivateClockSplit();
        this._deactivateRightClock();
    }

    _updateClockText() {
        if (!this._active || !this._splitBox)
            return;

        const {dateMenu} = Main.panel.statusArea;
        if (!dateMenu)
            return;

        const {date, time} = splitClockText(
            dateMenu._clock?.clock ?? '',
            this._timeClock?.clock ?? '');
        this._splitBox.setClockParts(date, time);
    }

    disable() {
        this._enabled = false;
        this._disconnectDateMenuSignals();
        if (this._panelStyleChangedId) {
            try {
                Main.panel.disconnect(this._panelStyleChangedId);
            } catch {
                // Ignore if actor was already torn down on shell exit.
            }
            this._panelStyleChangedId = 0;
        }
        for (const [obj, id] of this._signals) {
            try {
                obj.disconnect(id);
            } catch {
                // Ignore if actor was already torn down on shell exit.
            }
        }
        this._signals = [];
        if (this._udevClient && this._udevSignalId) {
            try {
                this._udevClient.disconnect(this._udevSignalId);
            } catch {
                // Ignore on shell teardown.
            }
        }
        this._udevSignalId = 0;
        this._udevClient = null;
        this._liveIndicators.clear();
        this._resetCornerInsets();
        this._deactivateSplit();
        this._matchCutoutHeight = false;
        this._settings = null;
        this._timeClock = null;
        this._savedGeometryReader = null;
    }
}
