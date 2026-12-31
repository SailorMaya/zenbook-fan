#!/bin/sh
# zenbook-fan installer
#
#   curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh
#
# Options go after "sh -s --", e.g.
#   curl -fsSL https://raw.githubusercontent.com/SailorMaya/zenbook-fan/main/install.sh | sudo sh -s -- --uninstall
#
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
    rm -f "$UNIT" "$BIN" /run/zenbook-fan.state /run/zenbook-fan.lock /run/zenbook-fan-config.lock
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
        fail "$PRODUCT isn't on the tested list ($TESTED). If its fan has the same problem, you can try it anyway (the spin test still has to pass):
   curl -fsSL $REPO_RAW/install.sh | sudo sh -s -- --force"
    fi
fi
say "found $VENDOR $PRODUCT"

if [ -r /sys/kernel/security/lockdown ] && ! grep -q '\[none\]' /sys/kernel/security/lockdown; then
    fail "the kernel is locked down (usually Secure Boot), so it blocks direct access to the EC's ports."
fi

# ------------------------------------------------------------ python3, from the distro
if ! command -v python3 >/dev/null; then
    say "installing python3"
    # </dev/null: with "curl | sh" the script itself is stdin, don't let anything eat it
    if   command -v pacman  >/dev/null; then pacman -S --needed --noconfirm python </dev/null
    elif command -v apt-get >/dev/null; then apt-get install -y python3 </dev/null
    elif command -v dnf     >/dev/null; then dnf install -y python3 </dev/null
    elif command -v zypper  >/dev/null; then zypper --non-interactive install python3 </dev/null
    else fail "install python3 with your package manager, then run this again."
    fi
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null ||
    fail "needs Python 3.8 or newer (found $(python3 --version 2>&1))."

# ------------------------------------------------------------ fetch
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
# run from a clone (sh path/to/install.sh): use its files; piped from curl: download
case "$0" in
    *install.sh) HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo /nonexistent) ;;
    *) HERE=/nonexistent ;;
esac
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
python3 "$TMP/zenbook-fan" version </dev/null >/dev/null || fail "the downloaded zenbook-fan doesn't run."
if [ -f "$CONF" ] && ! python3 "$TMP/zenbook-fan" curve </dev/null >/dev/null; then
    fail "the new zenbook-fan can't read your $CONF (see above). Fix it, or move it away for the default, and run this again."
fi

# ------------------------------------------------------------ check before changing anything
# asus-fan-control-ec's daemon drives the same fan: stop it for the check, and only
# disable it once zenbook-fan runs. (zenbook-fan check also refuses if anything else
# has the fan in manual mode.)
OTHER=asus-fan-control-ec.service
OTHER_ACTIVE=0 OTHER_ENABLED=0 WAS_RUNNING=0
if systemctl is-active --quiet "$OTHER" 2>/dev/null; then OTHER_ACTIVE=1; fi
if systemctl is-enabled --quiet "$OTHER" 2>/dev/null; then OTHER_ENABLED=1; fi
if systemctl is-active --quiet zenbook-fan.service 2>/dev/null; then WAS_RUNNING=1; fi
if [ "$OTHER_ACTIVE" -eq 1 ]; then systemctl stop "$OTHER" </dev/null; fi
systemctl stop zenbook-fan.service </dev/null 2>/dev/null || true

put_back() {  # after a failure: everything as it was
    if [ "$OTHER_ACTIVE" -eq 1 ]; then systemctl start "$OTHER" </dev/null || true; fi
    if [ "$WAS_RUNNING" -eq 1 ]; then systemctl start zenbook-fan.service </dev/null || true; fi
}

say "checking the EC (the fan speeds up and down for 10-20 s)"
if ! python3 "$TMP/zenbook-fan" check </dev/null; then
    put_back
    if [ "$WAS_RUNNING" -eq 1 ]; then
        fail "check failed, so nothing was changed. The zenbook-fan you already had is running again."
    fi
    fail "check failed, so nothing was installed."
fi

# ------------------------------------------------------------ install
# from here a failure must not leave both services stopped, so no step may end the
# script under set -e before the check below
installed=1
install -Dm755 "$TMP/zenbook-fan" "$BIN" || installed=0
install -Dm644 "$TMP/zenbook-fan.service" "$UNIT" || installed=0
if [ -f "$CONF" ]; then
    say "kept your $CONF"
else
    install -Dm644 "$TMP/zenbook-fan.conf" "$CONF" || installed=0
fi
if [ "$installed" -eq 1 ]; then
    systemctl daemon-reload </dev/null || true
    # Type=notify: this fails if the daemon dies before it is ready; checked below
    systemctl enable --now zenbook-fan.service </dev/null || true
    sleep 2
fi
if [ "$installed" -eq 0 ]; then
    put_back
    fail "couldn't install the files. Whatever ran before is running again."
fi
if ! systemctl is-active --quiet zenbook-fan.service; then
    if [ "$OTHER_ACTIVE" -eq 1 ] || [ "$OTHER_ENABLED" -eq 1 ]; then
        systemctl disable --now zenbook-fan.service </dev/null 2>/dev/null || true
        systemctl start "$OTHER" </dev/null || true
        fail "zenbook-fan didn't start, so $OTHER is running again. Why: journalctl -u zenbook-fan"
    fi
    fail "the service didn't start (the EC keeps the fan meanwhile). Why: journalctl -u zenbook-fan"
fi
if [ "$OTHER_ENABLED" -eq 1 ]; then
    systemctl disable "$OTHER" </dev/null 2>/dev/null || true
    say "disabled $OTHER, zenbook-fan replaces it (to undo: systemctl enable --now $OTHER)"
fi

say "done. zenbook-fan runs now and at every boot."
"$BIN" status </dev/null | sed 's/^/   /'
cat <<EOF

   status:     zenbook-fan status
   curve:      zenbook-fan curve  (sudo zenbook-fan curve preset quiet|balanced|cool, curve set, curve edit)
   log:        journalctl -u zenbook-fan
   uninstall:  curl -fsSL $REPO_RAW/install.sh | sudo sh -s -- --uninstall
EOF
