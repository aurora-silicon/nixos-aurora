#!/usr/bin/env python3
"""Check WinePulse, FEX Wine pairs and vkd3d-proton DLLs against the unmodified GE Wine tree."""
import argparse
import os
from pathlib import Path
import re
import subprocess


def output(*args):
    return subprocess.check_output(args, text=True, env={**os.environ, "LC_ALL": "C"})


def pe_exports(path):
    data = output("llvm-readobj", "--coff-exports", path)
    exports = re.findall(r"Ordinal: (\d+)\s+Name: ([^\n]*)", data)
    if not exports or len(exports) != data.count("Export {"):
        raise ValueError(f"{path}: missing or malformed PE exports")
    # ARM64X providers can list the same export in both images.
    return set(exports)


def pe_imports(path):
    data = output("llvm-readobj", "--coff-imports", path)
    imports = {}
    for block in data.split("Import {")[1:]:
        provider = re.search(r"Name: (\S+)", block)
        symbols = set(re.findall(r"Symbol: (\S+)", block))
        if not provider or not symbols:
            raise ValueError(f"{path}: malformed PE imports")
        imports.setdefault(provider[1].lower(), set()).update(symbols)
    if not imports:
        raise ValueError(f"{path}: no PE imports")
    return imports


def verify_pe(original, replacement):
    if pe_exports(original) != pe_exports(replacement):
        raise ValueError(f"{replacement}: PE exports differ from GE")
    # Aurora uses additional ntdll functions. Resolve against the DLLs GE
    # ships, restricting providers to those already used by this module.
    providers = pe_imports(original)
    for name, symbols in pe_imports(replacement).items():
        provider = original.parent / name
        if name not in providers or not provider.is_file():
            raise ValueError(f"{replacement}: unexpected import provider {name}")
        missing = symbols - {symbol for _, symbol in pe_exports(provider)}
        if missing:
            raise ValueError(f"{replacement}: unresolved imports from {name}: {sorted(missing)}")


def elf_properties(path, require_exports=True):
    data = output("readelf", "--wide", "--file-header", "--dyn-syms", "--dynamic", "--version-info", path)
    if not all(value in data for value in ("ELF64", "little endian", "AArch64")):
        raise ValueError(f"{path}: expected a little-endian AArch64 ELF64 binary")
    exports = set()
    for line in data.splitlines():
        fields = line.split()
        if len(fields) >= 8 and fields[4] == "GLOBAL" and fields[6] != "UND":
            exports.add(fields[7])
    needed = set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", data))
    versions = set(re.findall(r"Name: (\S+)", data))
    paths = re.findall(r"\((RPATH|RUNPATH)\).*?\[(.*?)\]", data)
    if (require_exports and not exports) or not needed or not versions:
        raise ValueError(f"{path}: incomplete ELF interface")
    return exports, needed, versions, paths


def verify_elf(original, replacement):
    exports, needed, versions, paths = elf_properties(original)
    new_exports, new_needed, new_versions, new_paths = elf_properties(replacement)
    if exports != new_exports:
        raise ValueError(f"{replacement}: GLOBAL exports differ: {sorted(exports ^ new_exports)}")
    if needed != new_needed:
        raise ValueError(f"{replacement}: NEEDED differs: {sorted(needed ^ new_needed)}")
    if not new_versions <= versions:
        raise ValueError(f"{replacement}: new symbol versions: {sorted(new_versions - versions)}")
    if paths != new_paths:
        raise ValueError(f"{replacement}: runtime paths differ: {paths} -> {new_paths}")


def elf_interp(path):
    data = output("readelf", "--wide", "--program-headers", path)
    match = re.search(r"Requesting program interpreter:\s*([^\]]+)\]", data)
    return match.group(1).strip() if match else None


def verify_executable(original, replacement):
    _, needed, versions, paths = elf_properties(original, require_exports=False)
    _, new_needed, new_versions, new_paths = elf_properties(replacement, require_exports=False)
    if elf_interp(original) != elf_interp(replacement):
        raise ValueError(f"{replacement}: interpreter differs: {elf_interp(original)} -> {elf_interp(replacement)}")
    if not new_needed <= needed:
        raise ValueError(f"{replacement}: adds NEEDED libraries: {sorted(new_needed - needed)}")
    if not new_versions <= versions:
        raise ValueError(f"{replacement}: new symbol versions: {sorted(new_versions - versions)}")
    if paths != new_paths:
        raise ValueError(f"{replacement}: runtime paths differ: {paths} -> {new_paths}")


def pe_machine(path):
    match = re.search(r"Machine: (\S+)", output("llvm-readobj", "--file-headers", path))
    if not match:
        raise ValueError(f"{path}: missing PE machine header")
    return match.group(1)


def verify_vkd3d(original_dir, replacement_dir, wine_windows_dir):
    for name in ("d3d12", "d3d12core"):
        orig_dll = original_dir / f"{name}.dll"
        new_dll = replacement_dir / f"{name}.dll"
        if pe_machine(orig_dll) != pe_machine(new_dll):
            raise ValueError(f"{new_dll}: PE machine differs from GE")
        previous = {symbol for _, symbol in pe_exports(orig_dll)}
        current = {symbol for _, symbol in pe_exports(new_dll)}
        if current != previous:
            raise ValueError(
                f"{new_dll}: PE exports differ from GE: "
                f"missing={sorted(previous - current)}, additional={sorted(current - previous)}"
            )
        resolved = 0
        for provider_name, symbols in pe_imports(new_dll).items():
            candidates = [replacement_dir / provider_name, wine_windows_dir / provider_name]
            # Wine resolves API sets through its schema, not files: CRT sets to
            # ucrtbase, core sets to kernelbase.
            if provider_name.startswith("api-ms-win-crt-"):
                candidates.append(wine_windows_dir / "ucrtbase.dll")
            elif provider_name.startswith("api-ms-win-core-"):
                candidates.append(wine_windows_dir / "kernelbase.dll")
            provider_path = next((c for c in candidates if c.is_file()), None)
            if provider_path is None:
                raise ValueError(f"{new_dll}: unexpected import provider {provider_name}")
            provided = {symbol for _, symbol in pe_exports(provider_path)}
            missing = symbols - provided
            if missing:
                raise ValueError(f"{new_dll}: unresolved imports from {provider_name}: {sorted(missing)}")
            resolved += len(symbols)
        if resolved <= 0:
            raise ValueError(f"{new_dll}: resolved zero PE imports")
        print(f"Verified {name}.dll against GE ({len(current)} exports, {resolved} resolved imports)")


def verify(original, replacement, winepulse, vkd3d=None, win32u=None, wineserver=None):
    verify_elf(original / "aarch64-unix/winepulse.so", winepulse)
    if win32u is not None:
        verify_elf(original / "aarch64-unix/win32u.so", win32u)
        print("Verified win32u.so against GE")
    if wineserver is not None:
        verify_executable(original.parents[1] / "bin-arm64/wineserver", wineserver)
        print("Verified wineserver against GE")
    for name in ("libarm64ecfex", "libwow64fex"):
        dll = Path("aarch64-windows") / f"{name}.dll"
        so = Path("aarch64-unix") / f"{name}.so"
        verify_pe(original / dll, replacement / dll)
        verify_elf(original / so, replacement / so)
        print(f"Verified {name} DLL and Unix library against GE")
    if vkd3d is not None:
        verify_vkd3d(original / "vkd3d-proton/aarch64-windows", vkd3d, original / "aarch64-windows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("replacement", type=Path)
    parser.add_argument("winepulse", type=Path)
    parser.add_argument("--vkd3d", type=Path, default=None)
    parser.add_argument("--win32u", type=Path, default=None)
    parser.add_argument("--wineserver", type=Path, default=None)
    args = parser.parse_args()
    verify(
        args.original,
        args.replacement,
        args.winepulse,
        vkd3d=args.vkd3d,
        win32u=args.win32u,
        wineserver=args.wineserver,
    )
