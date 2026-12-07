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


# If a partial upgrade leaves one installed branch on aurora_icd and another on
# asahi_icd, keep both names in the merged GL directory (aurora_icd first) so
# both GL.aurora branches and any GL.default-only runtime keep hardware Vulkan
# until the interrupted upgrade completes.
VK_MIXED = (f'{GL}/vulkan/icd.d/aurora_icd.aarch64.json:'
            f'{GL}/vulkan/icd.d/asahi_icd.aarch64.json:'
            f'{GL}/vulkan/icd.d/lvp_icd.aarch64.json')


def environment_for_vk(vk_driver_files):
    return {
        'VK_DRIVER_FILES': vk_driver_files,
        '__EGL_VENDOR_LIBRARY_FILENAMES': f'{GL}/glvnd/egl_vendor.d/50_mesa.json',
        'LIBGL_DRIVERS_PATH': f'{GL}/lib/dri',
    }


def environment(icd):
    """Overrides selecting the Vulkan ICD manifest the installed payload ships."""
    return environment_for_vk(f'{GL}/vulkan/icd.d/{icd}:{GL}/vulkan/icd.d/lvp_icd.aarch64.json')


# Overrides written by either Mesa naming (or a mixed partial upgrade) are ours to remove.
OWNED = ({f'{key}={value}' for _, icd in repository.VULKAN_DRIVERS for key, value in environment(icd).items()}
         | {f'VK_DRIVER_FILES={VK_MIXED}'})


def flatpak(*args):
    return subprocess.check_output(['flatpak', '--system', *args], text=True)


def remotes():
    # With no remotes configured, flatpak prints a single empty line.
    rows = (line.partition('\t') for line in flatpak('remotes', '--columns=name,url').splitlines() if line.strip())
    return {name: url for name, _, url in rows}


def installed_icds():
    """Return the set of Aurora Vulkan ICD manifest names across all installed GL.aurora branches.

    Returns None if installed branches cannot be inspected or any installed branch
    lacks a verified Aurora Vulkan ICD manifest.
    """
    manifests = set()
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
        icd_dir = Path(location) / 'files' / 'vulkan' / 'icd.d'
        branch_manifests = [manifest for _, manifest in repository.VULKAN_DRIVERS
                            if (icd_dir / manifest).exists()]
        if not branch_manifests:
            return None
        manifests.update(branch_manifests)
    return manifests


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
        env = environment(icd)
    else:
        found = installed_icds()
        if not found:
            raise first_error
        if len(found) == 1:
            env = environment(next(iter(found)))
        else:
            env = environment_for_vk(VK_MIXED)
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
    remove_owned_overrides('/var/lib/flatpak/overrides/global')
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
