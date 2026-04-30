#!/bin/bash
# decd permission setup — idempotent, safe to re-run.
#
# Installs the udev rule, creates the plugdev group if missing, and adds
# the current user to it. Needs sudo for the system changes.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RULE_SRC="$REPO_ROOT/packaging/udev/70-decd.rules"
RULE_DEST=/etc/udev/rules.d/70-decd.rules

if [ ! -f "$RULE_SRC" ]; then
    echo "error: $RULE_SRC not found" >&2
    echo "run this script from a checkout of the decd repository" >&2
    exit 1
fi

echo "=== decd setup ==="
echo

# -- plugdev group ---------------------------------------------------------

if getent group plugdev >/dev/null; then
    echo "✓ plugdev group already exists"
else
    echo "→ creating plugdev group"
    sudo groupadd --system plugdev
fi

if id -nG "$USER" | tr ' ' '\n' | grep -qx plugdev; then
    echo "✓ $USER is already in plugdev"
    NEED_RELOGIN=0
else
    echo "→ adding $USER to plugdev group"
    sudo usermod -aG plugdev "$USER"
    NEED_RELOGIN=1
fi

# -- udev rule -------------------------------------------------------------

if [ -f "$RULE_DEST" ] && cmp -s "$RULE_SRC" "$RULE_DEST"; then
    echo "✓ udev rule already installed at $RULE_DEST"
else
    echo "→ installing udev rule → $RULE_DEST"
    sudo install -m 0644 "$RULE_SRC" "$RULE_DEST"
    echo "→ reloading udev"
    sudo udevadm control --reload-rules
    sudo udevadm trigger --action=change --subsystem-match=usb    || true
    sudo udevadm trigger --action=change --subsystem-match=hidraw || true
fi

# -- done ------------------------------------------------------------------

echo
echo "=== setup complete ==="
echo
if [ "$NEED_RELOGIN" = 1 ]; then
    echo "⚠  Log out and log back in for your plugdev group membership to take effect."
    echo
fi
echo "Next steps:"
echo "  1. Install decd:       pipx install .    (or: pip install --user .)"
echo "  2. Create a config:    mkdir -p ~/.config/decd"
echo "                         cp decd/assets/config.example.yaml ~/.config/decd/config.yaml"
echo "                         \$EDITOR ~/.config/decd/config.yaml"
echo "  3. (Optional) Home Assistant token:"
echo "                         echo 'HA_TOKEN=…' > ~/.config/decd/env"
echo "                         chmod 600 ~/.config/decd/env"
echo "  4. Run:                decd"
echo "     (or enable the systemd user service:"
echo "         install -Dm644 packaging/systemd/decd.service \\"
echo "             ~/.config/systemd/user/decd.service"
echo "         systemctl --user daemon-reload"
echo "         systemctl --user enable --now decd)"
