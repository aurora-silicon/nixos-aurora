# Force Touch in Plasma

The KDE profile adds controls to the existing Touchpad page. KWin supplies the selected event name. The helper matches that event to a host-controlled pressure pad with FF_HAPTIC and a sibling actuator. The group stays hidden for other devices, including firmware-managed pads.

* **Click Level** selects Light, Medium or Firm. The pinned [shared helper](https://github.com/aurora-silicon/aurora-platform/pull/127) owns preset validation, locking and the Fedora-compatible level file.
* **Silent Click** appears only with [driver support](https://github.com/aurora-silicon/linux/pull/7050). Clearing haptic_press would return clicks to firmware. The separate haptic_silent boolean leaves pressure, key reporting and actuator ownership alone.
* **Force Click** binds the live Info or F13 key to Overview for this user. Disabled removes that binding. Shortcuts opens KDE's editor for other actions. A keyboard emitting the same key shares the binding. The KCM preserves other shortcuts and leaves custom mappings in the editor. The driver registers haptic_deep_keycode at probe with mode 0444. Plasma leaves this system policy alone. A zero keycode or disabled deep threshold hides the row.

The hardware settings take effect immediately for all users. Only explicit changes invoke pkexec. The KDE profile defaults security.polkit.enablePkexecWrapper to true. A denied request or disabled wrapper leaves hardware settings read-only. The session bus handles shortcuts separately.

The boot unit and HID bind rule replay saved preferences under /var/lib/aurora-trackpad. Set Medium and turn Silent Click off before removing the module to restore driver defaults. Remove the level and silent files to forget these preferences. Remove the shortcut in KDE if desired.

## Testing

The Nix helper build runs the Python fixtures. To run locally, place the pinned helper beside the tests' source tree as trackpad.py in a private import directory, then set PYTHONPATH to that directory. These commands run from trackpad-kde with Python dbus and PyGObject, Qt 6 development tools and Kirigami installed.

```sh
python3 -B -m unittest discover -s tests
dbus-run-session -- python3 -B tests/shortcuts.py
tests/controller.sh
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software qmltestrunner -input tests
```

On a host-controlled Mac, check all three presets, Silent Click on both stages and their releases, and the Overview binding across a new session. Verify that another touchpad shows no controls, a denied write restores the displayed selection, and settings survive boot and a rebind. Check a firmware-managed pad separately.
