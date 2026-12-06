#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
set -euo pipefail

STORAGE_PATH="$(bashio::config 'storage_path')"
SSH_USER="$(bashio::config 'ssh_username')"
SSH_PASSWORD="$(bashio::config 'ssh_password')"

if [[ -z "${STORAGE_PATH}" ]]; then
    STORAGE_PATH="/share/android"
fi
if [[ -z "${SSH_USER}" ]]; then
    SSH_USER="android"
fi

# Persist ADB vendor/auth keys across container rebuilds
mkdir -p "${STORAGE_PATH}" /data/.android /data/ssh
export HOME="/data"
export ANDROID_TOOLS_STORAGE="${STORAGE_PATH}"

# Ensure SSH user exists and has access to storage and USB devices
if ! id -u "${SSH_USER}" >/dev/null 2>&1; then
    useradd -m -d "${STORAGE_PATH}" -s /bin/bash -G plugdev "${SSH_USER}" 2>/dev/null \
        || useradd -m -d "${STORAGE_PATH}" -s /bin/bash "${SSH_USER}"
fi
chown "${SSH_USER}:${SSH_USER}" "${STORAGE_PATH}" || true

# Allow SSH user to run adb/fastboot with USB hardware permissions even for hotplugged devices
cat > /etc/sudoers.d/android_tools <<EOF
Defaults:${SSH_USER} env_keep += "HOME ANDROID_TOOLS_STORAGE"
${SSH_USER} ALL=(root) NOPASSWD:SETENV: /usr/bin/adb, /usr/bin/fastboot, /usr/local/bin/adb, /usr/local/bin/fastboot
EOF
chmod 0440 /etc/sudoers.d/android_tools
chmod -R a+rw /dev/bus/usb 2>/dev/null || true

# Persist SSH host keys across add-on updates/restarts
if [[ ! -f /data/ssh/ssh_host_ed25519_key ]]; then
    ssh-keygen -t ed25519 -f /data/ssh/ssh_host_ed25519_key -N "" >/dev/null
fi
if [[ ! -f /data/ssh/ssh_host_rsa_key ]]; then
    ssh-keygen -t rsa -b 4096 -f /data/ssh/ssh_host_rsa_key -N "" >/dev/null
fi

# Configure authorized_keys if provided
AUTH_KEYS_DIR="${STORAGE_PATH}/.ssh"
AUTH_KEYS_FILE="${AUTH_KEYS_DIR}/authorized_keys"
HAS_KEYS=false
if bashio::config.has_value 'ssh_authorized_keys'; then
    mkdir -p "${AUTH_KEYS_DIR}"
    : > "${AUTH_KEYS_FILE}"
    while IFS= read -r key; do
        if [[ -n "${key}" ]]; then
            echo "${key}" >> "${AUTH_KEYS_FILE}"
            HAS_KEYS=true
        fi
    done < <(bashio::config 'ssh_authorized_keys')
    chmod 700 "${AUTH_KEYS_DIR}"
    chmod 600 "${AUTH_KEYS_FILE}"
    chown -R "${SSH_USER}:${SSH_USER}" "${AUTH_KEYS_DIR}" || true
fi

# Configure password auth if provided
HAS_PASS=false
if [[ -n "${SSH_PASSWORD}" && "${SSH_PASSWORD}" != "null" ]]; then
    echo "${SSH_USER}:${SSH_PASSWORD}" | chpasswd
    HAS_PASS=true
else
    passwd -l "${SSH_USER}" >/dev/null 2>&1 || true
fi

# Start OpenSSH SFTP daemon only when password or SSH key is configured
if [[ "${HAS_PASS}" == "true" || "${HAS_KEYS}" == "true" ]]; then
    cat > /etc/ssh/sshd_config_android <<EOF
Port 2222
ListenAddress 0.0.0.0
HostKey /data/ssh/ssh_host_ed25519_key
HostKey /data/ssh/ssh_host_rsa_key
PermitRootLogin no
AllowUsers ${SSH_USER}
PasswordAuthentication $( [[ "${HAS_PASS}" == "true" ]] && echo "yes" || echo "no" )
PubkeyAuthentication $( [[ "${HAS_KEYS}" == "true" ]] && echo "yes" || echo "no" )
KbdInteractiveAuthentication no
UsePAM yes
Subsystem sftp internal-sftp -d ${STORAGE_PATH}
EOF
    /usr/sbin/sshd -f /etc/ssh/sshd_config_android
    bashio::log.info "SSH/SFTP daemon started on port 2222 for user '${SSH_USER}' (root: ${STORAGE_PATH})"
else
    bashio::log.warning "SSH/SFTP daemon disabled: configure ssh_password or ssh_authorized_keys to enable WinSCP access."
fi

# Start ADB server and connect configured TCP/IP targets (e.g. Nvidia Shield over LAN)
adb start-server || bashio::log.warning "Failed to start ADB server"
if bashio::config.has_value 'adb_tcp_targets'; then
    while IFS= read -r target; do
        if [[ -n "${target}" ]]; then
            bashio::log.info "Connecting ADB over TCP to ${target}..."
            adb connect "${target}" || true
        fi
    done < <(bashio::config 'adb_tcp_targets')
fi

bashio::log.info "Starting Android Tools Ingress Web UI on port 8099..."
exec python3 /opt/webui/server.py
