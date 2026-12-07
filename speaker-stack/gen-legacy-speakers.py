#!/usr/bin/python3 -I
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Aurora Silicon Contributors
"""Cut the Asahi speaker DSP out of a full asahi-audio install.

usage: gen-legacy-speakers.py <aurora-speaker-stack> <full install root> <output root>

From the install's WirePlumber configuration it keeps the speaker graph
rules (create-filter rules whose graph is a graph*.json), the ALSA rules for
the same speaker PCMs or for the node the graphs target, the raw speaker
volume lock, and the main profile's requirements for the lock and for
node.software-dsp (which turns graph rules into filters). It copies those graphs, every FIR they load and the lock script
to the output root and writes one WirePlumber fragment that is installed
outside wireplumber.conf.d: aurora-speaker-stack links it in only when the
user selects speakersafetyd. Every speaker PCM the fragment names is then
checked with aurora-speaker-stack's own speaker DSP check; any gap fails.
"""

import importlib.machinery
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile

FRAGMENT_DIR = Path("/usr/share/aurora-audio/legacy-speakers")
FRAGMENT_NAME = "90-aurora-legacy-speakers.conf"
WP_CONF = Path("/usr/share/wireplumber/wireplumber.conf.d")
WP_SCRIPTS = Path("/usr/share/wireplumber/scripts")


def load_tool(path):
    loader = importlib.machinery.SourceFileLoader("aurora_speaker_stack", path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


def paths_of(rule):
    return [m.get("api.alsa.path") for m in rule.get("matches") or []
            if isinstance(m, dict) and isinstance(m.get("api.alsa.path"), str)]


def copy_into(src_root, out_root, path):
    src = src_root / Path(path).relative_to("/")
    dst = out_root / Path(path).relative_to("/")
    if not src.is_file():
        raise SystemExit(f"{path} is not in the install")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def main(tool_path, full, out):
    tool = load_tool(tool_path)
    full, out = Path(full), Path(out)
    confs = sorted((full / WP_CONF.relative_to("/")).glob("*.conf"))
    if not confs:
        raise SystemExit("no WirePlumber configuration in the install")
    filters, alsa, components, profiles = [], [], [], {}
    for conf_path in confs:
        conf = tool.parse_spa_json(conf_path.read_text(encoding="utf-8"))
        filters += [r for r in conf.get("node.software-dsp.rules") or [] if isinstance(r, dict)]
        alsa += [r for r in conf.get("monitor.alsa.rules") or [] if isinstance(r, dict)]
        components += [c for c in conf.get("wireplumber.components") or [] if isinstance(c, dict)]
        for name, prof in (conf.get("wireplumber.profiles") or {}).items():
            if isinstance(prof, dict):
                profiles.setdefault(name, {}).update(prof)

    speaker_rules, speaker_paths, targets, files = [], set(), set(), []
    for rule in filters:
        fp = ((rule.get("actions") or {}).get("create-filter") or {}).get("filter-path")
        if not isinstance(fp, str) or not re.fullmatch(r"graph[^/]*\.json", Path(fp).name):
            continue
        graph = tool.parse_spa_json((full / Path(fp).relative_to("/")).read_text(encoding="utf-8"))
        target = (graph.get("playback.props") or {}).get("target.object")
        if not isinstance(target, str):
            raise SystemExit(f"{fp} names no target speaker node")
        speaker_rules.append(rule)
        speaker_paths.update(paths_of(rule))
        targets.add(target)
        files += [fp] + tool._filter_files(graph)
    if not speaker_rules:
        raise SystemExit("the install has no speaker graph rule")

    def speaker_alsa(rule):
        name = ((rule.get("actions") or {}).get("update-props") or {}).get("node.name")
        return name in targets or any(p in speaker_paths for p in paths_of(rule))

    alsa_rules = [r for r in alsa if speaker_alsa(r)]
    lock = [c for c in components if c.get("name") == tool.LEGACY_VOLUME_LOCK_SCRIPT]
    if len(lock) != 1 or not isinstance(lock[0].get("provides"), str):
        raise SystemExit(f"the install has no single {tool.LEGACY_VOLUME_LOCK_SCRIPT} component")
    feature = lock[0]["provides"]
    for need in (feature, tool.WP_SOFTWARE_DSP):
        if profiles.get(tool.WP_PROFILE, {}).get(need) != "required":
            raise SystemExit(f"the install's {tool.WP_PROFILE} profile does not require {need}")

    if out.exists():
        shutil.rmtree(out)
    for f in sorted(set(files)):
        copy_into(full, out, f)
    copy_into(full, out, str(WP_SCRIPTS / tool.LEGACY_VOLUME_LOCK_SCRIPT))
    frag = out / FRAGMENT_DIR.relative_to("/") / FRAGMENT_NAME
    frag.parent.mkdir(parents=True, exist_ok=True)
    sections = [
        ("monitor.alsa.rules", alsa_rules),
        ("node.software-dsp.rules", speaker_rules),
        ("wireplumber.components", lock),
        ("wireplumber.profiles", {tool.WP_PROFILE: {feature: "required", tool.WP_SOFTWARE_DSP: "required"}}),
    ]
    body = ("# The Asahi speaker DSP (graphs, raw speaker node, raw speaker volume lock)\n"
            "# for speakersafetyd. Generated from asahi-audio by gen-legacy-speakers.py.\n"
            "# aurora-speaker-stack links this file into /etc/wireplumber/wireplumber.conf.d\n"
            "# only while speakersafetyd is the selected speaker stack.\n")
    body += "".join(f"{k} = {json.dumps(v, indent=2)}\n" for k, v in sections)
    frag.write_text(body, encoding="utf-8")

    # Check every exact speaker PCM with the tool's own check, on a view of
    # the output with the fragment where WirePlumber would read it.
    tool.WP_DIRS = (WP_CONF.parent,)
    tool.WP_DIRS_FILE = Path("/nonexistent/aurora-wireplumber-data-dirs")
    checked = []
    with tempfile.TemporaryDirectory() as tmp:
        view = Path(tmp) / "view"
        shutil.copytree(out, view, symlinks=True)
        (view / WP_CONF.relative_to("/")).mkdir(parents=True, exist_ok=True)
        shutil.copy2(frag, view / WP_CONF.relative_to("/") / FRAGMENT_NAME)
        for p in sorted(speaker_paths):
            m = re.fullmatch(r"hw:([^,]+),(\d+)", p)
            if not m:
                continue
            sys_sound = Path(tmp) / "sys" / m.group(1)
            (sys_sound / f"pcmC0D{m.group(2)}p").mkdir(parents=True)
            problems = tool.legacy_dsp_problems({"card": "0", "id": m.group(1)}, root=view, sys_sound=sys_sound)
            if problems:
                raise SystemExit("\n".join(problems))
            checked.append(m.group(1))
    print(f"legacy speaker DSP for {len(checked)} speaker PCMs: {' '.join(checked)}")
    print(f"{len(alsa_rules)} ALSA rules, {len(speaker_rules)} graph rules, {len(set(files))} graph files")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
