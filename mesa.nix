{ callPackage, lib, mesa, src, version, vulkan-loader, llvmPackages, spirv-tools, stdenv
, mesa-libclc, spirv-llvm-translator, lm_sensors, libunwind
, rustc, rust-bindgen, rust-cbindgen, valgrind-light
, commit, guest ? false, compilerTools ? null, nvkCrates ? [ ] }:
(callPackage ./pkgs/mesa-common.nix {
  inherit lib mesa src version llvmPackages spirv-tools stdenv mesa-libclc
    spirv-llvm-translator lm_sensors libunwind rustc rust-bindgen rust-cbindgen
    valgrind-light commit guest nvkCrates;
}).overrideAttrs (old: {
  outputs = [ "out" ] ++ lib.optionals (!guest) [ "dev" ];
  configurePhase = ''
    runHook preConfigure
  '' + lib.optionalString (compilerTools == null) ''
    meson setup tools --prefix="$out" --libdir=lib --buildtype=release "''${mesonFlags[@]}" \
      -Dgallium-drivers="$agx_driver",zink,softpipe -Dvulkan-drivers="$agx_driver" -Dgallium-va=disabled \
      -Dllvm=enabled -Dbuild-tests=false
    meson introspect tools --compilers | python3 -c '
import json,sys
assert json.load(sys.stdin)["host"]["c"]["id"] == "clang", "Mesa must use the selected Clang toolchain"
'
    # Mesa moves the AGX sources from src/asahi to src/aurora; the tool keeps its name.
    if [ -d src/aurora/clc ]; then
      asahi_clc=src/aurora/clc/asahi_clc
    else
      asahi_clc=src/asahi/clc/asahi_clc
    fi
    ninja -C tools -j "$NIX_BUILD_CORES" src/compiler/clc/mesa_clc \
      src/compiler/spirv/vtn_bindgen2 "$asahi_clc"
    printf "[binaries]\nmesa_clc = '%s'\nvtn_bindgen2 = '%s'\nasahi_clc = '%s'\n" \
      "$PWD/tools/src/compiler/clc/mesa_clc" "$PWD/tools/src/compiler/spirv/vtn_bindgen2" \
      "$PWD/tools/$asahi_clc" > tools.ini
  '' + lib.optionalString (compilerTools != null) ''
    printf "[binaries]\nmesa_clc = '%s/bin/mesa_clc'\nvtn_bindgen2 = '%s/bin/vtn_bindgen2'\nasahi_clc = '%s/bin/asahi_clc'\n" \
      ${compilerTools} ${compilerTools} ${compilerTools} > tools.ini
  '' + ''
    meson setup build --prefix=${if guest then "/usr" else "\"$out\""} \
      --libdir=${if guest && llvmPackages.stdenv.hostPlatform.is64bit then "lib64" else "lib"} \
      --buildtype=release "''${mesonFlags[@]}" \
      ${lib.optionalString (!guest) "-Dvulkan-layers=device-select"} \
      --native-file tools.ini -Dllvm=disabled -Dspirv-tools=disabled \
      -Dmesa-clc=system -Dprecomp-compiler=system -Dbuild-tests=true
    runHook postConfigure
    cd build
  '';
  postInstall = ''
    # Assert the installed artifact, including after Meson test regeneration.
    # Mesa renames libvulkan_asahi.so to libvulkan_aurora.so; check whichever it installed.
    vulkan="$out/${if guest then "usr/${if llvmPackages.stdenv.hostPlatform.is64bit then "lib64" else "lib"}" else "lib"}/libvulkan_aurora.so"
    [ -e "$vulkan" ] || vulkan="''${vulkan%_aurora.so}_asahi.so"
    strings "$vulkan" | \
      grep -F '(git-${builtins.substring 0 10 commit}), Borealis'
    echo ${commit} > "$out/.aurora-mesa-commit"
  '';
  # Guest libraries run inside a distribution rootfs, so they use its loaders
  # and dependencies, never the host's Nix store or release-specific LLVM.
  installPhase = if guest then ''
    runHook preInstall
    DESTDIR="$out" meson install --no-rebuild
    runHook postInstall
  '' else (old.installPhase or ''
    runHook preInstall
    ninja install
    runHook postInstall
  '');
  postFixup = if guest then ''
    # Removing an RPATH tag alone leaves its old .dynstr bytes behind.
    # Empty it first so neither the loader nor Nix retains host paths.
    find "$out" -type f -name '*.so*' -exec patchelf --set-rpath "" {} +
    find "$out" -type f -name '*.so*' -exec patchelf --remove-rpath {} +
    rm -rf "$out/usr/include" "$out/usr/lib/pkgconfig" "$out/usr/lib64/pkgconfig"
    echo ${commit} > "$out/.aurora-mesa-commit"
    if find "$out" -type f -name '*.so*' -exec readelf -d {} + | \
      grep -E '\(NEEDED\).*(libLLVM|libSPIRV-Tools|libdisplay-info|libsensors|libunwind|/nix/store)|\((RPATH|RUNPATH)\).*/nix/store'; then
      echo 'guest Mesa retains a host or release-specific dependency' >&2
      exit 1
    fi
    if find "$out" -type f -name '*.so*' -exec readelf --dyn-syms -W {} + | \
      grep -E '[[:space:]]UND[[:space:]]+XML_GetCurrent(LineNumber|ColumnNumber|ByteIndex)64($|@|[[:space:]])'; then
      echo 'guest Mesa requires Expat >= 2.9 *64 symbols absent from stock guest rootfs' >&2
      exit 1
    fi
  '' else ''
    for js in "$out"/share/glvnd/egl_vendor.d/*.json; do
      substituteInPlace "$js" --replace-fail '"libEGL_' '"'"$out/lib/libEGL_"
    done
    python3 - "$out" <<'PYFIX'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
expected = {
    "libvulkan_radeon.so", "libvulkan_intel.so",
    "libvulkan_intel_hasvk.so", "libvulkan_nouveau.so",
}
# Exactly one of the Aurora driver's names: the new one, or the old before Mesa renames it.
aurora = {"libvulkan_aurora.so", "libvulkan_asahi.so"}
seen = set()
for path in (root / "share/vulkan/icd.d").glob("*.json"):
    data = json.loads(path.read_text())
    name = pathlib.Path(data["ICD"]["library_path"]).name
    assert name in expected | aurora, name
    library = root / "lib" / name
    assert library.is_file(), library
    data["ICD"]["library_path"] = str(library)
    path.write_text(json.dumps(data, indent=2) + "\n")
    seen.add(name)
assert seen - aurora == expected and len(seen & aurora) == 1, (seen, expected)
layer_json = root / "share/vulkan/implicit_layer.d/VkLayer_MESA_device_select.json"
assert layer_json.is_file(), layer_json
layer_data = json.loads(layer_json.read_text())
layer_name = pathlib.Path(layer_data["layer"]["library_path"]).name
assert layer_name == "libVkLayer_MESA_device_select.so", layer_name
layer_lib = root / "lib" / layer_name
assert layer_lib.is_file(), layer_lib
layer_data["layer"]["library_path"] = str(layer_lib)
layer_json.write_text(json.dumps(layer_data, indent=2) + "\n")
PYFIX
    patchelf --add-rpath ${vulkan-loader}/lib "$out"/lib/libgallium*.so
  '';
  disallowedRequisites = [ llvmPackages.libllvm spirv-tools ];
  allowedReferences = if guest then [ "out" ] else null;
})
