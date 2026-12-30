#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Install or remove the system Aurora GL extension and its owned overrides."""
import argparse
import importlib.util
import os
from pathlib import Path
import subprocess

spec = importlib.util.spec_from_file_location('repository', Path(__file__).with_name('validate-repository.py'))
repository = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repository)

REMOTE = 'aurora-gl'
GL = '/usr/lib/aarch64-linux-gnu/GL'
AURORA_ICD = repository.AURORA_ICD
LEGACY_ICD = repository.LEGACY_ICD


def freedesktop_environment(icd, *, masked=True):
    """Overrides selecting the Vulkan ICD manifest the installed payload ships.

    When GL.aurora ships aurora_icd.aarch64.json it also shadows
    asahi_icd.aarch64.json with a non-ICD JSON mask at higher priority than
    GL.default. Listing aurora_icd before asahi_icd therefore yields:
    - 1 hardware ICD (Borealis) on upgraded branches with GL.aurora + GL.default;
    - 1 hardware ICD (Borealis) on upgraded branches under FLATPAK_GL_DRIVERS=aurora;
    - 1 hardware ICD on un-updated GL.aurora branches during a partial upgrade;
    - 1 hardware ICD (GL.default) on older GL.default-only runtimes (e.g. 24.08).
    """
    if icd == AURORA_ICD and masked:
        vk = (f'{GL}/vulkan/icd.d/{AURORA_ICD}:'
              f'{GL}/vulkan/icd.d/{LEGACY_ICD}:'
              f'{GL}/vulkan/icd.d/lvp_icd.aarch64.json')
    else:
        vk = f'{GL}/vulkan/icd.d/{icd}:{GL}/vulkan/icd.d/lvp_icd.aarch64.json'
    return {
        'VK_DRIVER_FILES': vk,
        '__EGL_VENDOR_LIBRARY_FILENAMES': f'{GL}/glvnd/egl_vendor.d/50_mesa.json',
        'LIBGL_DRIVERS_PATH': f'{GL}/aurora/lib/dri:{GL}/lib/dri',
        # Flatpak puts /app/lib ahead of runtime extensions in ld.so.cache.
        'LD_LIBRARY_PATH': f'{GL}/aurora/lib/mesa:/app/lib',
    }


# Fedora Platform mounts GL.default under lib64 and accepts only branch 1.4
# of freedesktop GL. Use its merged Mesa vendor and native lavapipe manifest
# without pulling in unrelated hardware ICDs.
FEDORA_PATHS = {
    'VK_DRIVER_FILES': ('/usr/lib64/GL/vulkan/icd.d/lvp_icd.aarch64.json',
                        '/usr/lib64/GL/vulkan/icd.d/lvp_icd.x86_64.json'),
    '__EGL_VENDOR_LIBRARY_FILENAMES': ('/usr/lib64/GL/glvnd/egl_vendor.d/50_mesa.json',),
    'LIBGL_DRIVERS_PATH': ('/usr/lib64/GL/lib/dri',),
}


def environment(icd, *, masked=True):
    env = freedesktop_environment(icd, masked=masked)
    for key, paths in FEDORA_PATHS.items():
        env[key] += ':' + ':'.join(paths)
    return env


def owned_overrides():
    # Recognize exact defaults on upgrade and removal, including freedesktop-only
    # values and the intermediate AArch64-only Fedora fallback.
    yield f'LIBGL_DRIVERS_PATH={GL}/lib/dri'
    for env in (freedesktop_environment(LEGACY_ICD),
                freedesktop_environment(AURORA_ICD),
                freedesktop_environment(AURORA_ICD, masked=False)):
        for key, value in env.items():
            line = f'{key}={value}'
            yield line
            for path in FEDORA_PATHS.get(key, ()):
                line += ':' + path
                yield line


OWNED = set(owned_overrides())


def flatpak(*args):
    return subprocess.check_output(['flatpak', '--system', *args], text=True)


def remotes():
    # With no remotes configured, flatpak prints a single empty line.
    rows = (line.partition('\t') for line in flatpak('remotes', '--columns=name,url').splitlines() if line.strip())
    return {name: url for name, _, url in rows}


def classify_branch(icd_dir):
    """Classify an installed GL.aurora branch's Vulkan manifest layout."""
    aurora_path = icd_dir / AURORA_ICD
    asahi_path = icd_dir / LEGACY_ICD
    has_aurora = repository.is_real_icd_manifest(aurora_path)
    has_asahi = repository.is_real_icd_manifest(asahi_path)
    has_mask = repository.is_shadow_mask_manifest(asahi_path)
    if has_aurora and has_mask:
        return 'aurora-masked'
    if has_aurora and not asahi_path.exists():
        return 'aurora-unmasked'
    if has_asahi and not aurora_path.exists():
        return 'asahi'
    return None


def installed_icds():
    """Return the set of branch classifications across all installed GL.aurora branches.

    Returns None if installed branches cannot be inspected or any installed branch
    lacks a valid Vulkan ICD layout.
    """
    states = set()
    try:
        refs = flatpak('list', '--runtime', '--columns=ref').splitlines()
    except subprocess.CalledProcessError:
        return None
    for ref in refs:
        ref = ref.strip()
        if not ref.startswith(repository.ID + '/aarch64/'):
            continue
        try:
            location = flatpak('info', '--show-location', 'runtime/' + ref).strip()
        except subprocess.CalledProcessError:
            return None
        if not location:
            return None
        state = classify_branch(Path(location) / 'files' / 'vulkan' / 'icd.d')
        if state is None:
            return None
        states.add(state)
    return states


OVERRIDES = Path('/var/lib/flatpak/overrides/global')


def enable(repo, commit):
    # Validate every pinned runtime before making any host changes.
    icd = repository.validate(repo, commit)
    url = Path(repo).as_uri()
    if REMOTE in remotes():
        flatpak('remote-modify', '--no-gpg-verify', '--url=' + url, REMOTE)
    else:
        flatpak('remote-add', '--no-gpg-verify', '--no-enumerate', '--no-use-for-deps',
                '--title=Aurora Mesa (local)', REMOTE, url)
    first_error = None
    for branch in repository.supported_branches():
        ref = f'runtime/{repository.ID}/aarch64/{branch}'
        try:
            flatpak('install', '--noninteractive', '-y', '--no-deps', '--no-related', '--or-update', REMOTE, ref)
            flatpak('pin', ref)
        except subprocess.CalledProcessError as exc:
            if first_error is None:
                first_error = exc
    if first_error is None:
        env = environment(icd, masked=True)
    else:
        found = installed_icds()
        if not found:
            raise first_error
        if 'aurora-masked' in found and found <= {'aurora-masked', 'asahi'}:
            env = environment(AURORA_ICD, masked=True)
        elif found == {'asahi'}:
            env = environment(LEGACY_ICD)
        elif found == {'aurora-unmasked'}:
            env = environment(AURORA_ICD, masked=False)
        else:
            raise first_error
    if OVERRIDES.exists():
        for line in OVERRIDES.read_text().splitlines():
            key, sep, _ = line.partition('=')
            if sep and line not in OWNED:
                env.pop(key, None)
    if env:
        flatpak('override', *(f'--env={key}={value}' for key, value in env.items()))
    if first_error is not None:
        raise first_error


def remove_owned_overrides(path):
    """Keep keys changed by an administrator, including other environments."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return
    lines = path.read_text().splitlines(keepends=True)
    section = None
    kept = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('['):
            section = stripped
        if section == '[Environment]' and stripped in OWNED:
            continue
        kept.append(line)
    if not any(line.strip() and not line.lstrip().startswith(('[', '#', ';')) for line in kept):
        path.unlink()
    else:
        temporary = path.with_name(path.name + '.aurora-new')
        temporary.write_text(''.join(kept))
        os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)


def disable(repo):
    remove_owned_overrides(OVERRIDES)
    # A remote replaced by an administrator no longer owns our deployments.
    if remotes().get(REMOTE) != Path(repo).as_uri():
        return
    for line in flatpak('list', '--runtime', '--columns=ref,origin').splitlines():
        ref, _, origin = line.partition('\t')
        if ref.startswith(repository.ID + '/aarch64/') and origin == REMOTE:
            flatpak('pin', '--remove', 'runtime/' + ref)
            flatpak('uninstall', '--noninteractive', '-y', 'runtime/' + ref)
    # An administrator's replacement remote is left in place.
    if remotes().get(REMOTE) == Path(repo).as_uri():
        flatpak('remote-delete', REMOTE)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['enable', 'disable'])
    parser.add_argument('--repo', required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    if args.action == 'enable':
        enable(args.repo, args.commit)
    else:
        disable(args.repo)
