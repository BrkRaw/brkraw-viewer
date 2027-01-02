
# Shared by the .run file and install.sh; the build puts it into both. Writes nothing. Needs stop TEXT...
check_machine() {
  [ "$(uname -s)" = Linux ] || stop "This installer is for Linux."
  machine=$(uname -m)
  [ "$machine" = x86_64 ] ||
    stop "This installer is for x86_64 (Intel or AMD, 64-bit). This computer is $machine."
  libc=$(getconf GNU_LIBC_VERSION 2>/dev/null) || libc=
  case "$libc" in
    "glibc "[0-9]*.[0-9]*) libc=${libc#glibc } ;;
    *)
      case "$(ldd --version 2>&1)" in
        *musl*) stop "This Linux uses musl (as Alpine does). BrkRaw needs a Linux with glibc @GLIBC@ or newer." ;;
      esac
      stop "No glibc was found on this Linux. BrkRaw needs glibc @GLIBC@ or newer." ;;
  esac
  needed=@GLIBC@
  major=${libc%%.*}
  minor=${libc#*.}
  minor=${minor%%[!0-9]*}
  if [ "$major" -lt "${needed%%.*}" ] || { [ "$major" -eq "${needed%%.*}" ] && [ "$minor" -lt "${needed#*.}" ]; }; then
    stop "This Linux is too old: it has glibc $libc, and BrkRaw needs glibc @GLIBC@ or newer."
  fi
  [ -e /lib64/ld-linux-x86-64.so.2 ] ||
    stop "This Linux cannot start ordinary 64-bit programs (/lib64/ld-linux-x86-64.so.2 is missing)."
}

# Sets data (the data folder of the user) and app (the folder of BrkRaw in it).
find_app() {
  if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
    stop "Please run this without sudo. BrkRaw is installed for you alone and needs no administrator rights."
  fi
  case "${XDG_DATA_HOME:-}" in
    /*) data=${XDG_DATA_HOME%/} ;;
    *)
      case "${HOME:-}" in
        /*) data=${HOME%/}/.local/share ;;
        *) stop "The variable HOME does not name your home folder." ;;
      esac ;;
  esac
  app=$data/BrkRaw
}

