#!/bin/sh
# zenbook-fan installer
#
#   curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh
#
# Options (after "sh -s --" when piped, e.g. "| sudo sh -s -- --uninstall"):
#   --force       install on an ASUS model that isn't on the tested list
#                 (the spin test still has to pass)
#   --uninstall   remove zenbook-fan and give the fan back to the EC
#   --purge       like --uninstall, and remove /etc/zenbook-fan.conf too
set -eu

REPO_RAW="${ZENBOOK_FAN_RAW:-https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main}"
TESTED="UX533FN"
BIN=/usr/local/bin/zenbook-fan
UNIT=/etc/systemd/system/zenbook-fan.service
CONF=/etc/zenbook-fan.conf

say()  { printf '\033[1;35m::\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
fail() { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

FORCE=0 UNINSTALL=0 PURGE=0
for a in "$@"; do
    case "$a" in
        --force) FORCE=1 ;;
        --uninstall) UNINSTALL=1 ;;
        --purge) UNINSTALL=1 PURGE=1 ;;
        *) fail "unknown option: $a" ;;
    esac
done

[ "$(id -u)" -eq 0 ] || fail "run it as root: curl -fsSL $REPO_RAW/install.sh | sudo sh"
command -v systemctl >/dev/null || fail "this installer needs systemd."

# ------------------------------------------------------------ uninstall
if [ "$UNINSTALL" -eq 1 ]; then
    systemctl disable --now zenbook-fan.service 2>/dev/null || true
    [ -x "$BIN" ] && "$BIN" auto >/dev/null 2>&1 || true
    rm -f "$UNIT" "$BIN" /run/zenbook-fan.state /run/zenbook-fan.lock
    systemctl daemon-reload
    if [ "$PURGE" -eq 1 ]; then rm -f "$CONF"; else [ -f "$CONF" ] && say "kept $CONF (use --purge to remove it)"; fi
    say "zenbook-fan removed, the EC controls the fan again."
    exit 0
fi

# ------------------------------------------------------------ is this the right laptop?
[ "$(uname -m)" = x86_64 ] || fail "x86_64 only."
VENDOR=$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || echo "?")
PRODUCT=$(cat /sys/class/dmi/id/product_name 2>/dev/null || echo "?")
case "$VENDOR" in *ASUS*) ;; *) fail "this is for ASUS laptops (found: $VENDOR $PRODUCT)." ;; esac
TESTED_OK=0
for m in $TESTED; do case "$PRODUCT" in *"$m"*) TESTED_OK=1 ;; esac; done
if [ "$TESTED_OK" -eq 0 ]; then
    if [ "$FORCE" -eq 1 ]; then
        warn "$PRODUCT isn't tested. Going on because of --force; the spin test decides."
    else
        fail "$PRODUCT isn't on the tested list ($TESTED). If its fan doesn't work under Linux either, you can try: ... | sudo sh -s -- --force"
    fi
fi
say "found $VENDOR $PRODUCT"

if [ -r /sys/kernel/security/lockdown ] && ! grep -q '\[none\]' /sys/kernel/security/lockdown; then
    fail "the kernel is locked down (usually Secure Boot), so it blocks direct access to the EC's ports."
fi

# ------------------------------------------------------------ python3, from the distro
if ! command -v python3 >/dev/null; then
    say "installing python3"
    if   command -v pacman  >/dev/null; then pacman -S --needed --noconfirm python
    elif command -v apt-get >/dev/null; then apt-get install -y python3
    elif command -v dnf     >/dev/null; then dnf install -y python3
    elif command -v zypper  >/dev/null; then zypper --non-interactive install python3
    else fail "install python3 with your package manager, then run this again."
    fi
fi

# ------------------------------------------------------------ other fan tools would fight over the fan
if systemctl list-unit-files asus-fan-control-ec.service >/dev/null 2>&1 &&
   systemctl list-unit-files asus-fan-control-ec.service | grep -q asus-fan-control-ec; then
    if systemctl is-enabled --quiet asus-fan-control-ec.service 2>/dev/null ||
       systemctl is-active --quiet asus-fan-control-ec.service 2>/dev/null; then
        say "disabling asus-fan-control-ec.service (its own curve would fight zenbook-fan)"
        systemctl disable --now asus-fan-control-ec.service || true
    fi
fi
CC_PLUGIN=/etc/coolercontrol/plugins/custom-device/config.json
if [ -f "$CC_PLUGIN" ] && grep -q 'asus-fan-control-ec' "$CC_PLUGIN" && systemctl is-active --quiet coolercontrold 2>/dev/null; then
    fail "CoolerControl drives this fan through its custom-device plugin ($CC_PLUGIN), and would fight zenbook-fan. Remove that device from the plugin (or stop coolercontrold), then run this again."
fi

# ------------------------------------------------------------ fetch
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo /nonexistent)
for f in zenbook-fan zenbook-fan.service zenbook-fan.conf; do
    if [ -f "$HERE/$f" ] && [ -f "$HERE/install.sh" ]; then
        cp "$HERE/$f" "$TMP/$f"
    elif command -v curl >/dev/null; then
        curl -fsSL "$REPO_RAW/$f" -o "$TMP/$f" || fail "couldn't download $f"
    elif command -v wget >/dev/null; then
        wget -qO "$TMP/$f" "$REPO_RAW/$f" || fail "couldn't download $f"
    else
        fail "needs curl or wget."
    fi
done
python3 "$TMP/zenbook-fan" version >/dev/null || fail "the downloaded zenbook-fan doesn't run."

# ------------------------------------------------------------ check before enabling anything
systemctl stop zenbook-fan.service 2>/dev/null || true
say "checking the EC (the fan spins up for a few seconds)"
python3 "$TMP/zenbook-fan" check || fail "check failed. Nothing was installed and the EC has the fan."

# ------------------------------------------------------------ install
install -Dm755 "$TMP/zenbook-fan" "$BIN"
install -Dm644 "$TMP/zenbook-fan.service" "$UNIT"
if [ -f "$CONF" ]; then
    say "kept your $CONF"
else
    install -Dm644 "$TMP/zenbook-fan.conf" "$CONF"
fi
systemctl daemon-reload
systemctl enable --now zenbook-fan.service
sleep 2
systemctl is-active --quiet zenbook-fan.service || fail "the service didn't start: journalctl -u zenbook-fan"

say "done. zenbook-fan runs now and at every boot."
"$BIN" status | sed 's/^/   /'
cat <<EOF

   status:     zenbook-fan status
   curve:      $CONF, then: sudo systemctl restart zenbook-fan
   log:        journalctl -u zenbook-fan
   uninstall:  curl -fsSL $REPO_RAW/install.sh | sudo sh -s -- --uninstall
EOF
