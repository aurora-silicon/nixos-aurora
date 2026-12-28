// SPDX-License-Identifier: GPL-2.0-or-later
// Copyright (c) 2026 Ryan Murray <ryan@aurorasilicon.org>
//
// Aperture geometry, projection, privacy-indicator clearance and clock-text
// splitting for aurora-topbar@aurorasilicon.org. Kept free of GNOME Shell UI
// imports so every rule can be tested directly under gjs or node.

// Matches DCP_PRIVACY_MARGIN in drivers/gpu/drm/apple/dcp-privacy-render.h
// (DCP_PRIVACY_LINE 2 + DCP_PRIVACY_GLOW 4 + 1 = 7 native pixels) and
// LINE_WIDTH (1.5) + GLOW_RADIUS (5) = 6.5 logical pixels in notchPrivacy.js.
export const KERNEL_PRIVACY_MARGIN_PX = 7;
export const SHELL_PRIVACY_MARGIN_LOGICAL = 6.5;

// Extra breathing space outside the privacy indicator glow before the visible
// hover/checked pill edge, plus the transparent 3px border that GNOME panel
// buttons carry outside their inset highlight.
const PILL_GLOW_GAP = 1;
const PILL_TRANSPARENT_BORDER = 3;
// Breathing space between the visible kernel privacy dot bounding box and the
// visible hover/checked pill edge (logical pixels). Combined with the split
// button's 6 px inner padding, this places the clock text ~1 dot-width clear
// of the dot while keeping the hover pill cleanly outside the dot rim.
const INDICATOR_DOT_GAP = 1;
const INDICATOR_STATES = new Set(['off', 'camera', 'mic', 'both']);
const INDICATOR_STYLES = new Set(['none', 'dot', 'outline', 'bar']);
export const LAYOUT_MODES = Object.freeze(['split', 'right']);

export function normalizeLayoutMode(mode) {
    return mode === 'right' ? 'right' : 'split';
}

// Pure aspect-ratio fallback width (width / notchRows) used only on older
// kernels that expose apple,notch-height in DT without cutout_geometry or
// apple,panel-cutout yet.
const FALLBACK_NOTCH_ASPECT = 5;

const DECODER = new TextDecoder();

export function isValidCutout(c) {
    if (!c)
        return false;
    const {
        panelWidth, panelHeight, x, y, width, height,
        topRadius = 0, bottomRadius = 0, notchRows,
    } = c;
    return Number.isInteger(panelWidth) && panelWidth > 0 &&
        Number.isInteger(panelHeight) && panelHeight > 0 &&
        Number.isInteger(x) && x >= 0 &&
        Number.isInteger(y) && y >= 0 &&
        Number.isInteger(width) && width > 0 &&
        Number.isInteger(height) && height > 0 &&
        Number.isInteger(topRadius) && topRadius >= 0 &&
        Number.isInteger(bottomRadius) && bottomRadius >= 0 &&
        Number.isInteger(notchRows) && notchRows > 0 &&
        notchRows < panelHeight &&
        x + width <= panelWidth &&
        y + height <= notchRows &&
        2 * Math.max(topRadius, bottomRadius) <= width &&
        topRadius + bottomRadius <= height &&
        (y > 0 || topRadius === 0);
}

/**
 * Parse /sys/class/drm/cardN-eDP-M/cutout_geometry (linux#5014 ABI):
 *   panel_width panel_height x y width height top_radius bottom_radius notch_rows
 */
export function parseCutoutGeometry(text) {
    if (typeof text !== 'string')
        return null;
    const items = text.trim().split(/\s+/);
    if (items.length !== 9 || items.some(item => !/^\d+$/.test(item)))
        return null;
    const [
        panelWidth, panelHeight, x, y, width, height,
        topRadius, bottomRadius, notchRows,
    ] = items.map(Number);
    const cutout = {
        panelWidth, panelHeight, x, y, width, height,
        topRadius, bottomRadius, notchRows,
    };
    return isValidCutout(cutout) ? cutout : null;
}

/**
 * Parse big-endian DT properties apple,panel-cutout (8 u32) and
 * apple,notch-height (1 u32).
 */
export function parseDtCutout(cutoutBytes, notchHeightBytes) {
    if (!notchHeightBytes || notchHeightBytes.length !== 4)
        return null;
    const notchView = new DataView(
        notchHeightBytes.buffer, notchHeightBytes.byteOffset, 4);
    const notchRows = notchView.getUint32(0, false);
    if (!notchRows)
        return null;

    if (!cutoutBytes || cutoutBytes.length !== 32)
        return {notchRows};

    const view = new DataView(
        cutoutBytes.buffer, cutoutBytes.byteOffset, 32);
    const cutout = {
        panelWidth: view.getUint32(0, false),
        panelHeight: view.getUint32(4, false),
        x: view.getUint32(8, false),
        y: view.getUint32(12, false),
        width: view.getUint32(16, false),
        height: view.getUint32(20, false),
        topRadius: view.getUint32(24, false),
        bottomRadius: view.getUint32(28, false),
        notchRows,
    };
    return isValidCutout(cutout) ? cutout : {notchRows};
}

/**
 * Fallback for kernels that predate linux#5014 and only expose
 * apple,notch-height in DT. Derives the native panel size from DRM's preferred
 * mode list (16:10 usable desktop + notchRows) and places a centred top-edge
 * keep-out proportional to notchRows, with no per-model table.
 */
export function deriveNotchBandCutout(notchRows, modesText) {
    if (!Number.isInteger(notchRows) || notchRows <= 0 || typeof modesText !== 'string')
        return null;
    for (const [, wStr, hStr] of modesText.matchAll(/^(\d+)x(\d+)$/gm)) {
        const panelWidth = Number(wStr);
        const modeHeight = Number(hStr);
        const usableHeight = Math.round(panelWidth * 10 / 16);
        const panelHeight = usableHeight + notchRows;
        if (modeHeight !== panelHeight && modeHeight !== usableHeight)
            continue;
        const width = Math.min(
            Math.round(notchRows * FALLBACK_NOTCH_ASPECT),
            Math.floor(panelWidth / 2));
        if (width <= 0)
            return null;
        const cutout = {
            panelWidth,
            panelHeight,
            x: Math.round((panelWidth - width) / 2),
            y: 0,
            width,
            height: notchRows,
            topRadius: 0,
            bottomRadius: 0,
            notchRows,
            estimated: true,
        };
        return isValidCutout(cutout) ? cutout : null;
    }
    return null;
}

/**
 * Read DT aperture properties from /sys/firmware/devicetree/base (via Gio.File).
 */
export function readDtCutout(Gio, rootPath = '/sys/firmware/devicetree/base') {
    try {
        const root = Gio.File.new_for_path(rootPath);
        const [, aliasBytes] = root.resolve_relative_path('aliases/dcp').load_contents(null);
        const dcpPath = DECODER.decode(aliasBytes).split('\0')[0];
        if (!dcpPath.startsWith('/') || dcpPath.split('/').includes('..'))
            return null;

        const dcp = root.resolve_relative_path(dcpPath.slice(1));
        const notchFile = dcp.get_child('apple,notch-height');
        if (!notchFile.query_exists(null))
            return null;
        const [, notchBytes] = notchFile.load_contents(null);

        let cutoutBytes = null;
        const cutoutFile = dcp.get_child('apple,panel-cutout');
        if (cutoutFile.query_exists(null))
            [, cutoutBytes] = cutoutFile.load_contents(null);

        return parseDtCutout(cutoutBytes, notchBytes);
    } catch (e) {
        if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            console.error(e);
        return null;
    }
}

/**
 * Discover per-connector aperture geometry for built-in eDP displays.
 *
 * Priority:
 *  1. Kernel #5014 DRM connector sysfs: /sys/class/drm/cardN-eDP-M/cutout_geometry
 *  2. Live device tree: apple,panel-cutout + apple,notch-height
 *  3. Saved-kernel helper (if GNOME Shell's notchPrivacy.js is installed) or
 *     pure notchRows + DRM modes fallback when neither #5014 source exists yet.
 *
 * Connectors with camera_above_active_area (notchless bezel cameras such as
 * MacBook Neo) or no notch/cutout properties are omitted.
 */
export function readCutouts(Gio, {
    drmPath = '/sys/class/drm',
    dtRootPath = '/sys/firmware/devicetree/base',
    savedGeometryReader = null,
} = {}) {
    const cutouts = new Map();
    const drm = Gio.File.new_for_path(drmPath);
    let dtCutout;
    let savedGeometry;
    let dtLoaded = false;
    let savedLoaded = false;

    const getDtCutout = () => {
        if (!dtLoaded) {
            dtLoaded = true;
            dtCutout = readDtCutout(Gio, dtRootPath);
        }
        return dtCutout;
    };

    const getSavedGeometry = () => {
        if (!savedLoaded) {
            savedLoaded = true;
            try {
                savedGeometry = savedGeometryReader ? savedGeometryReader() : null;
            } catch {
                savedGeometry = null;
            }
        }
        return savedGeometry;
    };

    let enumerator;
    try {
        enumerator = drm.enumerate_children(
            'standard::name', Gio.FileQueryInfoFlags.NONE, null);
        for (let info; (info = enumerator.next_file(null)); ) {
            const name = info.get_name();
            const match = /^card[0-9]+-(eDP-[0-9]+)$/.exec(name);
            if (!match)
                continue;

            const connector = match[1];
            const dir = drm.get_child(name);

            // A bezel camera above the active area has no cutout in the panel.
            if (dir.get_child('camera_above_active_area').query_exists(null)) {
                cutouts.set(connector, null);
                continue;
            }

            let geometry = null;
            const cutoutFile = dir.get_child('cutout_geometry');
            if (cutoutFile.query_exists(null)) {
                try {
                    const [, bytes] = cutoutFile.load_contents(null);
                    geometry = parseCutoutGeometry(DECODER.decode(bytes));
                } catch (e) {
                    if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                        console.error(e);
                }
            }

            if (!geometry) {
                const dt = getDtCutout();
                if (isValidCutout(dt)) {
                    geometry = dt;
                } else if (dt?.notchRows) {
                    const saved = getSavedGeometry();
                    if (isValidCutout(saved)) {
                        geometry = saved;
                    } else {
                        try {
                            const [, modeBytes] = dir.get_child('modes').load_contents(null);
                            geometry = deriveNotchBandCutout(
                                dt.notchRows, DECODER.decode(modeBytes));
                        } catch (e) {
                            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                                console.error(e);
                        }
                    }
                }
            }

            if (geometry) {
                // Duplicate connector name across DRM cards is ambiguous.
                cutouts.set(connector, cutouts.has(connector) ? null : geometry);
            }
        }
    } catch (e) {
        if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            console.error(e);
    } finally {
        enumerator?.close(null);
    }
    return cutouts;
}

/**
 * Project a native-pixel cutout into logical monitor coordinates.
 * Returns null when the display is in notch-hidden (cropped) mode, rotated,
 * or running a non-matching aspect ratio mode.
 */
export function projectCutout(cutout, monitorWidth, monitorHeight, transform = 0) {
    if (!isValidCutout(cutout) || !monitorWidth || !monitorHeight || transform !== 0)
        return null;

    const scale = monitorWidth / cutout.panelWidth;
    const scaleY = monitorHeight / cutout.panelHeight;
    if (!Number.isFinite(scale) || scale <= 0 || !Number.isFinite(scaleY) || scaleY <= 0)
        return null;

    const fullHeight = cutout.panelHeight * scale;
    const hiddenHeight = (cutout.panelHeight - cutout.notchRows) * scale;
    const hidden = Math.abs(monitorHeight - hiddenHeight) < Math.abs(monitorHeight - fullHeight);

    // Cropped / notch-hidden mode keeps the normal centred clock.
    if (hidden)
        return null;

    // Width and height rounding can each move the expected edge by one pixel.
    if (Math.abs(monitorHeight - fullHeight) > 2)
        return null;

    const left = cutout.x * scale;
    const right = (cutout.x + cutout.width) * scale;
    const top = cutout.y * scaleY;
    const height = cutout.height * scaleY;
    const notchHeight = cutout.notchRows * scaleY;
    const minPanelHeight = Math.ceil(Math.max(notchHeight, top + height) - 1e-6);
    const indicatorClearance = Math.max(
        KERNEL_PRIVACY_MARGIN_PX * scale,
        SHELL_PRIVACY_MARGIN_LOGICAL);
    // Visible pill edge sits indicatorClearance + PILL_GLOW_GAP outside the
    // physical cutout; subtract the transparent 3px CSS border to get the
    // actor-box keep-out distance.
    const visibleClearance = Math.ceil(indicatorClearance) + PILL_GLOW_GAP;
    const actorGap = Math.max(0, visibleClearance - PILL_TRANSPARENT_BORDER);

    return {
        left,
        right,
        center: (left + right) / 2,
        width: cutout.width * scale,
        top,
        height,
        notchHeight,
        minPanelHeight,
        attached: cutout.y === 0,
        scale,
        scaleY,
        indicatorClearance,
        visibleClearance,
        actorGap,
    };
}

/**
 * Minimum horizontal inset in native pixels at vertical offset @y from a
 * rounded corner edge of radius @radius to clear the corner arc (matches
 * dcp_panel_corner_x_inset in drivers/gpu/drm/apple/dcp-notch.h).
 */
export function cornerXInset(radius, y = 0) {
    if (!Number.isInteger(radius) || radius <= 0)
        return 0;
    if (!Number.isInteger(y) || y <= 0)
        return radius;
    if (y >= radius)
        return 0;
    const v = y * (2 * radius - y);
    let root = Math.floor(Math.sqrt(v));
    while ((root + 1) * (root + 1) <= v)
        root++;
    while (root * root > v)
        root--;
    return Math.max(0, radius - root);
}

/**
 * Parse /sys/class/drm/cardN-eDP-M/panel_geometry (linux#6121 + linux#6141 ABI):
 * key-value lines describing full native panel geometry, outer corner radii,
 * and derived safe-area top/bottom insets in native full-panel pixels.
 * Unknown keys are ignored for forward compatibility.
 */
export function parsePanelGeometry(text) {
    if (typeof text !== 'string')
        return null;

    let panelWidth = 0;
    let panelHeight = 0;
    let cornerRadius = null;
    let cornerExponent = 2000;
    let notchRows = 0;
    let scanoutOffsetY = 0;
    let safeAreaTopInsets = null;
    let safeAreaBottomInsets = null;

    const parseInts = (parts, count) => {
        if (parts.length !== count)
            return null;
        if (parts.some(item => !/^\d+$/.test(item)))
            return null;
        return parts.map(Number);
    };

    for (const rawLine of text.split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line)
            continue;
        const [key, ...rest] = line.split(/\s+/);
        switch (key) {
        case 'panel_width': {
            const vals = parseInts(rest, 1);
            if (!vals || vals[0] <= 0)
                return null;
            panelWidth = vals[0];
            break;
        }
        case 'panel_height': {
            const vals = parseInts(rest, 1);
            if (!vals || vals[0] <= 0)
                return null;
            panelHeight = vals[0];
            break;
        }
        case 'corner_radius': {
            const vals = parseInts(rest, 4);
            if (!vals)
                return null;
            cornerRadius = {
                topLeft: vals[0],
                topRight: vals[1],
                bottomRight: vals[2],
                bottomLeft: vals[3],
            };
            break;
        }
        case 'corner_exponent': {
            const vals = parseInts(rest, 1);
            if (!vals || vals[0] < 2000)
                return null;
            cornerExponent = vals[0];
            break;
        }
        case 'notch_rows': {
            const vals = parseInts(rest, 1);
            if (!vals)
                return null;
            notchRows = vals[0];
            break;
        }
        case 'scanout_offset_y': {
            const vals = parseInts(rest, 1);
            if (!vals)
                return null;
            scanoutOffsetY = vals[0];
            break;
        }
        case 'safe_area_top_insets': {
            const vals = parseInts(rest, 2);
            if (!vals)
                return null;
            safeAreaTopInsets = {left: vals[0], right: vals[1]};
            break;
        }
        case 'safe_area_bottom_insets': {
            const vals = parseInts(rest, 2);
            if (!vals)
                return null;
            safeAreaBottomInsets = {left: vals[0], right: vals[1]};
            break;
        }
        default:
            break;
        }
    }

    if (panelWidth <= 0 || panelHeight <= 0 ||
        notchRows >= panelHeight || scanoutOffsetY >= panelHeight)
        return null;
    if (safeAreaTopInsets &&
        safeAreaTopInsets.left + safeAreaTopInsets.right >= panelWidth)
        return null;

    return {
        panelWidth,
        panelHeight,
        cornerRadius,
        cornerExponent,
        notchRows,
        scanoutOffsetY,
        safeAreaTopInsets,
        safeAreaBottomInsets,
    };
}

/**
 * Read /sys/class/drm/cardN-<connector>/panel_geometry for a built-in display.
 * Returns null when the ABI attribute is absent, ambiguous across DRM cards,
 * or malformed.
 */
export function readPanelGeometry(Gio, connector, {drmPath = '/sys/class/drm'} = {}) {
    if (!connector)
        return null;
    const drm = Gio.File.new_for_path(drmPath);
    let enumerator;
    let found = null;
    try {
        enumerator = drm.enumerate_children(
            'standard::name', Gio.FileQueryInfoFlags.NONE, null);
        for (let info; (info = enumerator.next_file(null)); ) {
            const name = info.get_name();
            const match = /^card[0-9]+-(.+)$/.exec(name);
            if (!match || match[1] !== connector)
                continue;
            const file = drm.get_child(name).get_child('panel_geometry');
            if (!file.query_exists(null))
                continue;
            const [, bytes] = file.load_contents(null);
            const parsed = parsePanelGeometry(DECODER.decode(bytes));
            if (parsed) {
                if (found)
                    return null;
                found = parsed;
            }
        }
    } catch (e) {
        if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            console.error(e);
        return null;
    } finally {
        enumerator?.close(null);
    }
    return found;
}

/**
 * Project native top-bar safe-area corner insets from panel_geometry into
 * logical stage pixels.
 *
 * GNOME draws each top-bar button as a pill with round ends, centred in a bar
 * of @barHeight stage pixels with the same margin at the top and at the side.
 * Centring the pill's end cap under the centre of the display corner keeps that
 * margin all the way round the arc, so the bar moves in by the corner radius
 * less half the bar height, not by the whole radius. Without a usable
 * @barHeight the whole radius is used.
 *
 * safe_area_top_insets stands in for the radius when corner_radius is absent.
 * Returns {left: 0, right: 0} when the ABI is absent, the display is in
 * notch-hidden mode, rotated, or running a non-matching aspect ratio.
 */
export function projectTopBarInsets(panelGeometry, monitorWidth, monitorHeight,
    transform = 0, barHeight = 0) {
    const zero = {left: 0, right: 0};
    if (!panelGeometry || !monitorWidth || !monitorHeight || transform !== 0)
        return zero;

    const {
        panelWidth, panelHeight, cornerRadius, notchRows = 0,
        scanoutOffsetY = 0, safeAreaTopInsets = null,
    } = panelGeometry;
    if (!Number.isInteger(panelWidth) || panelWidth <= 0 ||
        !Number.isInteger(panelHeight) || panelHeight <= 0)
        return zero;

    const scale = monitorWidth / panelWidth;
    if (!Number.isFinite(scale) || scale <= 0)
        return zero;

    const fullHeight = panelHeight * scale;
    let hidden = false;
    if (notchRows > 0) {
        const hiddenHeight = (panelHeight - notchRows) * scale;
        hidden = Math.abs(monitorHeight - hiddenHeight) < Math.abs(monitorHeight - fullHeight);
    }

    const expectedHeight = hidden
        ? (panelHeight - notchRows) * scale
        : (panelHeight - scanoutOffsetY) * scale;
    if (Math.abs(monitorHeight - expectedHeight) > 2 &&
        Math.abs(monitorHeight - fullHeight) > 2)
        return zero;

    const halfBar = Number.isFinite(barHeight) && barHeight > 0
        ? barHeight / (2 * scale)
        : 0;
    const scanoutY = hidden ? Math.max(scanoutOffsetY, notchRows) : scanoutOffsetY;
    const pillInset = (radius, y) =>
        cornerXInset(Math.ceil(radius - halfBar - 1e-6), y);

    let nativeLeft = 0;
    let nativeRight = 0;
    if (cornerRadius) {
        nativeLeft = pillInset(cornerRadius.topLeft, scanoutY);
        nativeRight = pillInset(cornerRadius.topRight, scanoutY);
    } else if (safeAreaTopInsets && (!hidden || scanoutOffsetY >= notchRows)) {
        // Already measured at the first visible row.
        nativeLeft = pillInset(safeAreaTopInsets.left, 0);
        nativeRight = pillInset(safeAreaTopInsets.right, 0);
    }

    const maxInset = Math.floor(monitorWidth / 4);
    const left = nativeLeft > 0
        ? Math.min(maxInset, Math.ceil(nativeLeft * scale - 1e-6))
        : 0;
    const right = nativeRight > 0
        ? Math.min(maxInset, Math.ceil(nativeRight * scale - 1e-6))
        : 0;

    return {left, right};
}

/**
 * Determine whether Main.panel needs an explicit height override to enclose
 * the display cutout/notch band in logical stage pixels. Returns the integer
 * target height when the cutout band exceeds the panel's natural height, or
 * null to leave GNOME's theme height untouched.
 */
export function computePanelHeight(minPanelHeight, naturalPanelHeight = 0) {
    if (!Number.isFinite(minPanelHeight) || minPanelHeight <= 0)
        return null;
    const target = Math.ceil(minPanelHeight - 1e-6);
    const natural = Number.isFinite(naturalPanelHeight) && naturalPanelHeight > 0
        ? naturalPanelHeight
        : 0;
    return target > natural ? target : null;
}

/**
 * Parse /sys/class/drm/cardN-eDP-M/capture_indicator (and its CAPTURE_INDICATOR
 * KOBJ_CHANGE uevent property):
 *   state x y w h style
 * Returns null when off, malformed, or zero-sized.
 */
export function parseCaptureIndicator(text) {
    if (typeof text !== 'string')
        return null;
    const items = text.trim().split(/\s+/);
    if (items.length !== 6)
        return null;
    const [state, xStr, yStr, wStr, hStr, style] = items;
    if (!INDICATOR_STATES.has(state) || !INDICATOR_STYLES.has(style))
        return null;
    if (![xStr, yStr, wStr, hStr].every(s => /^\d+$/.test(s)))
        return null;
    const [x, y, width, height] = [xStr, yStr, wStr, hStr].map(Number);
    if (state === 'off' || style === 'none' || width <= 0 || height <= 0)
        return null;
    return {state, x, y, width, height, style};
}

/**
 * Parse the preferred native panel width from /sys/class/drm/cardN-<conn>/modes
 * (DRM lists the preferred native mode first).
 */
export function parsePreferredPanelWidth(modesText) {
    if (typeof modesText !== 'string')
        return 0;
    const match = /^\s*(\d+)x(\d+)/m.exec(modesText);
    if (!match)
        return 0;
    const width = Number(match[1]);
    return Number.isInteger(width) && width > 0 ? width : 0;
}

/**
 * Read the preferred native panel width for @connector from DRM sysfs.
 */
export function readPreferredPanelWidth(Gio, connector, {drmPath = '/sys/class/drm'} = {}) {
    if (!connector)
        return 0;
    const drm = Gio.File.new_for_path(drmPath);
    let enumerator;
    try {
        enumerator = drm.enumerate_children(
            'standard::name', Gio.FileQueryInfoFlags.NONE, null);
        for (let info; (info = enumerator.next_file(null)); ) {
            const name = info.get_name();
            const match = /^card[0-9]+-(.+)$/.exec(name);
            if (!match || match[1] !== connector)
                continue;
            const file = drm.get_child(name).get_child('modes');
            if (!file.query_exists(null))
                continue;
            const [, bytes] = file.load_contents(null);
            return parsePreferredPanelWidth(DECODER.decode(bytes));
        }
    } catch (e) {
        if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            console.error(e);
    } finally {
        enumerator?.close(null);
    }
    return 0;
}

/**
 * Native-panel-pixel to logical-pixel scale factor for capture_indicator.
 *
 * Kernel capture_indicator coordinates are always in native physical scanout
 * pixels, even under fractional compositor scaling or display-controller
 * scaled virtual modes (e.g. 3212x2008@2x on a 2408x1506 native panel).
 * Dividing logical monitor width by native panel width stays exact in both
 * cases; logicalScale (1 / monitorScale) is used only as a fallback.
 */
export function computeNativeIndicatorScale({
    cutoutProj = null,
    nativePanelWidth = 0,
    monitorWidth = 0,
    logicalScale = 0,
} = {}) {
    if (cutoutProj && Number.isFinite(cutoutProj.scale) && cutoutProj.scale > 0)
        return cutoutProj.scale;
    if (Number.isFinite(nativePanelWidth) && nativePanelWidth > 0 &&
        Number.isFinite(monitorWidth) && monitorWidth > 0)
        return monitorWidth / nativePanelWidth;
    if (Number.isFinite(logicalScale) && logicalScale > 0)
        return 1 / logicalScale;
    return 0.5;
}

/**
 * Read the current kernel capture indicator state for @connector from DRM sysfs.
 */
export function readCaptureIndicator(Gio, connector, {drmPath = '/sys/class/drm'} = {}) {
    if (!connector)
        return null;
    const drm = Gio.File.new_for_path(drmPath);
    let enumerator;
    try {
        enumerator = drm.enumerate_children(
            'standard::name', Gio.FileQueryInfoFlags.NONE, null);
        for (let info; (info = enumerator.next_file(null)); ) {
            const name = info.get_name();
            const match = /^card[0-9]+-(.+)$/.exec(name);
            if (!match || match[1] !== connector)
                continue;
            const file = drm.get_child(name).get_child('capture_indicator');
            if (!file.query_exists(null))
                continue;
            const [, bytes] = file.load_contents(null);
            return parseCaptureIndicator(DECODER.decode(bytes));
        }
    } catch (e) {
        if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            console.error(e);
    } finally {
        enumerator?.close(null);
    }
    return null;
}

/**
 * Combine an optional projected cutout with an optional live kernel capture
 * indicator rect into a single logical-pixel keepout for SplitClockBox.
 *
 * - On cutout panels (notch or PROLED pill), keeps the cutout keepout and
 *   expands whichever side a live indicator (e.g. style=dot right of the
 *   cutout) extends into so the split clock never overlaps the dot.
 * - On notchless/basic panels (or cropped mode), leaves the clock centred
 *   while off or while a thin top-edge bar sits clear above the text, and
 *   opens a gap around a live dot so the dot sits cleanly between date and time.
 */
export function computeIndicatorKeepout(cutoutProj, indicator, {
    scale = 0,
    panelWidth = 0,
} = {}) {
    const effScale = cutoutProj?.scale ?? scale;
    let indLeft = null;
    let indRight = null;
    let indTop = 0;
    let indHeight = 0;

    if (indicator && Number.isFinite(effScale) && effScale > 0 && indicator.style !== 'bar') {
        indLeft = indicator.x * effScale;
        indRight = (indicator.x + indicator.width) * effScale;
        indTop = indicator.y * effScale;
        indHeight = indicator.height * effScale;
    }

    if (cutoutProj) {
        let left = cutoutProj.left;
        let right = cutoutProj.right;
        let leftGap = cutoutProj.actorGap;
        let rightGap = cutoutProj.actorGap;

        if (indLeft !== null && indRight !== null) {
            const dotActorGap = INDICATOR_DOT_GAP - PILL_TRANSPARENT_BORDER;
            const curLeftEdge = left - leftGap;
            const indLeftEdge = indLeft - dotActorGap;
            if (indLeftEdge < curLeftEdge) {
                left = indLeft;
                leftGap = dotActorGap;
            }
            const curRightEdge = right + rightGap;
            const indRightEdge = indRight + dotActorGap;
            if (indRightEdge > curRightEdge) {
                right = indRight;
                rightGap = dotActorGap;
            }
        }

        return {
            ...cutoutProj,
            left,
            right,
            leftGap,
            rightGap,
        };
    }

    if (indLeft === null || indRight === null || panelWidth <= 0)
        return null;

    const minStandaloneGap = -Math.floor((indRight - indLeft) / 2);
    const dotActorGap = Math.max(minStandaloneGap, INDICATOR_DOT_GAP - PILL_TRANSPARENT_BORDER);
    return {
        left: indLeft,
        right: indRight,
        center: (indLeft + indRight) / 2,
        width: indRight - indLeft,
        top: indTop,
        height: indHeight,
        notchHeight: 0,
        minPanelHeight: 0,
        attached: false,
        scale: effScale,
        scaleY: effScale,
        indicatorClearance: INDICATOR_DOT_GAP,
        visibleClearance: INDICATOR_DOT_GAP,
        actorGap: dotActorGap,
        leftGap: dotActorGap,
        rightGap: dotActorGap,
    };
}

/**
 * Compute local allocations for SplitClockBox inside Main.panel._centerBox.
 *
 * Panel.vfunc_allocate places _centerBox at:
 *   x1 = Math.ceil(Math.max(0, (panelWidth - centerWidth + workAreaOffset) / 2))
 *
 * By picking totalWidth = 2 * halfWidth symmetrically around panelCenter,
 * dateBox's right edge lands exactly at cutoutLeft - leftGap and timeBox's
 * left edge lands exactly at cutoutRight + rightGap even when dateWidth and
 * timeWidth differ, when a side dock shifts workAreaOffset, or when a cutout
 * or live indicator is off-centre.
 */
export function computeSplitLayout({
    panelWidth,
    workAreaOffset = 0,
    cutoutLeft,
    cutoutRight,
    actorGap,
    leftGap = actorGap,
    rightGap = actorGap,
    dateWidth,
    timeWidth,
}) {
    if (panelWidth <= 0)
        return null;

    const panelCenter = (panelWidth + workAreaOffset) / 2;
    const cutoutCenter = (cutoutLeft + cutoutRight) / 2;

    const dateRight = Math.max(0, Math.floor(cutoutLeft - leftGap));
    const clampedDateWidth = Math.min(Math.max(0, Math.ceil(dateWidth)), dateRight);
    const dateLeft = dateRight - clampedDateWidth;

    const timeLeft = Math.min(panelWidth, Math.ceil(cutoutRight + rightGap));
    const clampedTimeWidth = Math.min(Math.max(0, Math.ceil(timeWidth)), panelWidth - timeLeft);
    const timeRight = timeLeft + clampedTimeWidth;

    const needLeft = clampedDateWidth > 0
        ? Math.max(0, panelCenter - dateLeft)
        : Math.max(0, panelCenter - dateRight);
    const needRight = clampedTimeWidth > 0
        ? Math.max(0, timeRight - panelCenter)
        : Math.max(0, timeLeft - panelCenter);

    const maxHalf = Math.floor(panelWidth / 2);
    const halfWidth = Math.min(maxHalf, Math.ceil(Math.max(needLeft, needRight)));
    const totalWidth = Math.min(panelWidth, 2 * halfWidth);
    const originX = Math.ceil(Math.max(0, (panelWidth - totalWidth + workAreaOffset) / 2));

    const dateBox = clampedDateWidth > 0 ? {
        x1: Math.max(0, dateLeft - originX),
        x2: Math.max(0, dateRight - originX),
    } : null;

    const timeBox = clampedTimeWidth > 0 ? {
        x1: Math.min(totalWidth, Math.max(0, timeLeft - originX)),
        x2: Math.min(totalWidth, Math.max(0, timeRight - originX)),
    } : null;

    const arrowAlignment = totalWidth > 0
        ? Math.min(1, Math.max(0, (cutoutCenter - originX) / totalWidth))
        : 0.5;

    return {
        totalWidth,
        originX,
        dateBox,
        timeBox,
        arrowAlignment,
    };
}

function tidySpaces(text) {
    return text.replace(/[\s\u2002\u2003\u2007\u2009\u202f]+/g, ' ').trim();
}

/**
 * Split GnomeDesktop.WallClock's full clock string into {date, time} using a
 * companion time-only WallClock string so every locale, 12h/24h format,
 * weekday toggle, seconds toggle and date toggle works without regex guessing.
 */
export function splitClockText(fullClock, timeOnlyClock = '') {
    const rawFull = typeof fullClock === 'string' ? fullClock : '';
    const rawTime = typeof timeOnlyClock === 'string' ? timeOnlyClock : '';
    const full = rawFull.trim();
    const time = tidySpaces(rawTime);

    if (!full)
        return {date: '', time};

    const tidyFull = tidySpaces(full);
    if (!time) {
        // Fallback if time-only clock was not provided: split on GNOME's
        // en-space / figure-space separator run.
        const parts = full.split(/[\u2002\u2003\u2007]+/);
        if (parts.length >= 2) {
            const right = tidySpaces(parts.pop());
            const left = tidySpaces(parts.join(' '));
            return {date: left, time: right};
        }
        return {date: '', time: tidyFull};
    }

    if (tidyFull === time)
        return {date: '', time};

    if (tidyFull.endsWith(time)) {
        const date = tidyFull.slice(0, tidyFull.length - time.length).trim();
        return {date, time};
    }

    if (tidyFull.startsWith(time)) {
        const date = tidyFull.slice(time.length).trim();
        return {date, time};
    }

    // Transient tick skew between the two WallClock instances: split the full
    // clock on GNOME's Unicode separator so neither half lags by a minute.
    const sepMatch = /^(.*?)[\u2002\u2003\u2007]+([^\u2002\u2003\u2007]+)$/.exec(full);
    if (sepMatch) {
        return {
            date: tidySpaces(sepMatch[1]),
            time: tidySpaces(sepMatch[2]),
        };
    }

    return {date: '', time: tidyFull};
}
