#!/data/data/com.termux/files/usr/bin/bash
# Install and start UCLRCDE on the phone, in Termux. One line to paste:
#   curl -fsSL https://raw.githubusercontent.com/someonee12345678-hue/uclrcde/main/phone/install_uclrcde.sh | bash
# Safe to run again: every step is a no-op when it is already done.
# Set UCLRCDE_DRY_RUN=1 to rehearse the local steps on any machine (no installs,
# no clone, no server start) — the tests use this with a fake HOME.
set -eu

REPO_URL="https://github.com/someonee12345678-hue/uclrcde.git"
REPO_DIR="$HOME/repos/uclrcde"
DATA_DIR="$HOME/uclrcde_data"
BOOT_DIR="$HOME/.termux/boot"
BOOT_FILE="$BOOT_DIR/start-uclrcde.sh"
DRY_RUN="${UCLRCDE_DRY_RUN:-0}"

say() { printf '%s\n' "$*"; }

if [ "$DRY_RUN" = "1" ]; then
  say "DRY RUN: would run: pkg install -y python git"
  say "DRY RUN: would clone or fast-forward $REPO_URL into $REPO_DIR"
else
  pkg install -y python git
  if [ -d "$REPO_DIR/.git" ]; then
    git -C "$REPO_DIR" pull --ff-only
  else
    mkdir -p "$HOME/repos"
    git clone "$REPO_URL" "$REPO_DIR"
  fi
fi

# Private workspace: mode 700, outside the checkout.
mkdir -p "$DATA_DIR"
chmod 700 "$DATA_DIR"
case "$DATA_DIR" in
  "$REPO_DIR"*) say "Refusing: the workspace must be outside the checkout."; exit 1 ;;
esac

# Termux:Boot start script, written once and never overwritten.
mkdir -p "$BOOT_DIR"
if [ ! -f "$BOOT_FILE" ]; then
  cat > "$BOOT_FILE" <<'BOOT'
#!/data/data/com.termux/files/usr/bin/bash
# Start the UCLRCDE legal workspace after the phone reboots (on demand server only).
termux-wake-lock
cd "$HOME/repos/uclrcde/code" && nohup python3 uclrcde_start_corrected.py >> "$HOME/uclrcde_data/server.log" 2>&1 &
BOOT
  chmod 700 "$BOOT_FILE"
  say "Boot script written: $BOOT_FILE"
else
  say "Boot script already present, left as it is: $BOOT_FILE"
fi

say "Workspace (private, mode 700): $DATA_DIR"
say "Open in Chrome: http://127.0.0.1:8530/"
if [ "$DRY_RUN" = "1" ]; then
  say "DRY RUN: would start: python3 $REPO_DIR/code/uclrcde_start_corrected.py"
else
  cd "$REPO_DIR/code"
  exec python3 uclrcde_start_corrected.py
fi
