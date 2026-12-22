# The given Clang wrapper, unchanged except that it starts the real compiler
# through ccache. nixpkgs' ccacheWrapper loses the C++ library flags for Clang.
#
# CI exposes a cache directory to the sandbox (checks.yml). Anywhere else the
# real compiler runs directly, so the objects are the same either way.
{ runCommand, writeShellScript, ccache, clang }:
let
  compiler = name: writeShellScript name ''
    if [ -d /var/cache/aurora-ccache ] && [ -w /var/cache/aurora-ccache ]; then
      export CCACHE_DIR=/var/cache/aurora-ccache
      export CCACHE_MAXSIZE=2G
      export CCACHE_COMPILERCHECK=content
      export CCACHE_SLOPPINESS=time_macros,include_file_mtime,include_file_ctime,random_seed
      export CCACHE_UMASK=000
      exec ${ccache}/bin/ccache ${clang.cc}/bin/${name} "$@"
    fi
    exec ${clang.cc}/bin/${name} "$@"
  '';
in runCommand "ccache-${clang.name}" { } ''
  mkdir -p "$out/bin"
  wrap() {
    substitute ${clang}/bin/"$1" "$out/bin/$1" --replace-fail "${clang.cc}/bin/$1" "$2"
    chmod +x "$out/bin/$1"
  }
  wrap clang ${compiler "clang"}
  wrap clang++ ${compiler "clang++"}
''
