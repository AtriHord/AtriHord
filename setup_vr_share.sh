#!/bin/bash
# One-time root setup of the VR share (AtriHord's vr_share.py fills the folder).
#
#   sudo bash /opt/atrihord/setup_vr_share.sh
#
# Makes /mnt/media/vr (owned by the server's account, $MEDIA_USER, default atrihord), a Samba-only account "vr"
# for the headset, and a read-only share [vr] served as that account. Safe to run again:
# every step checks first. Asks for the vr account's password at the end - that
# is what goes into SKYBOX.
set -euo pipefail

OWNER_USER=${MEDIA_USER:-atrihord}   # the account the server runs as

DIR=/mnt/media/vr
CONF=/etc/samba/smb.conf

if [ "$(id -u)" -ne 0 ]; then
    echo "run with sudo" >&2
    exit 1
fi

install -d -o "$OWNER_USER" -g "$OWNER_USER" -m 755 "$DIR"
echo "folder: $(stat -c '%U:%G %a %n' "$DIR")"

if ! id vr >/dev/null 2>&1; then
    useradd --system --no-create-home --shell /usr/sbin/nologin vr
    echo "account vr made (no shell, no home)"
fi

if ! grep -q '^\[vr\]' "$CONF"; then
    cp -p "$CONF" "$CONF.before-vr-$(date +%Y%m%d-%H%M%S)"
    cat >> "$CONF" <<EOF

[vr]
   comment = 180/360 videos for SKYBOX - kept by AtriHord, read-only
   path = /mnt/media/vr
   read only = yes
   browseable = yes
   valid users = vr $OWNER_USER
   force user = $OWNER_USER
   veto files = /.*/
EOF
    echo "share [vr] added to $CONF"
fi

testparm -s >/dev/null 2>&1 || { echo "testparm rejects $CONF - nothing reloaded" >&2; exit 1; }
systemctl reload smbd
echo "smbd reloaded"

if ! pdbedit -L 2>/dev/null | grep -q '^vr:'; then
    echo "Password for the Samba account vr (this goes into SKYBOX):"
    smbpasswd -a vr
else
    echo "Samba account vr exists (change its password with: sudo smbpasswd vr)"
fi
echo "done - in SKYBOX add SMB server <this machine's address>, user vr, share vr"
