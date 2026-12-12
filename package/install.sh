#!/bin/sh
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=/data/awg-native
. "$HERE/console.sh"
ui_init install 0.4.1
case "${1:-}" in
    ''|--check) ;;
    *) echo 'Допустим только параметр --check.'; exit 2 ;;
esac

check_install() {
[ "$(id -u)" = 0 ] || { echo "Выполните установку по SSH на роутере от root."; exit 1; }
for tool in python3 ip wg systemctl curl iptables conntrack nginx ubios-udapi-client flock sha256sum sysctl; do
 command -v "$tool" >/dev/null || { echo "Отсутствует компонент: $tool"; exit 1; }
done
if [ "${AWG_UPDATE_WORKER:-}" != 1 ]; then
 exec 8>/run/awg-native-update.lock
 flock -n 8 || { echo 'Сейчас выполняется обновление панели.'; exit 1; }
fi
exec 9>/run/awg-native-recovery.lock
flock -w 120 9 || { echo 'Другая операция с панелью ещё выполняется.'; exit 1; }
case "$(uname -m)" in
 aarch64|arm64) ;;
 *) echo 'Движки в этом пакете собраны для ARM64.'; exit 1 ;;
esac
[ -c /dev/net/tun ] || { echo "Устройство TUN недоступно."; exit 1; }
[ -x /usr/bin/python3 ] && /usr/bin/python3 -c 'from pathlib import Path; import inspect,sys; sys.exit("missing_ok" not in inspect.signature(Path.unlink).parameters)' || {
 echo "Службам нужен /usr/bin/python3 с поддержкой Path.unlink(missing_ok)."; exit 1;
}
for required in /data/unifi-core/config/http/shared-runnable-network.conf /usr/share/unifi-core/http/auth.conf /usr/share/unifi-core/http/cors.conf /usr/share/unifi-core/http/security.conf /usr/share/unifi-core/http/proxy.conf; do
 [ -r "$required" ] || { echo "Для интеграции с UniFi недоступен файл $required"; exit 1; }
done
/usr/bin/python3 -c 'import grp; grp.getgrnam("nginx")' || { echo 'Не найдена системная группа nginx для локальных сокетов.'; exit 1; }
if ! command -v openssl >/dev/null; then
 if [ -f "$ROOT/remote-access.json" ] && ! python3 -c 'import json,sys; sys.exit(bool(json.load(open(sys.argv[1])).get("enabled")))' "$ROOT/remote-access.json"; then
  echo 'Для уже включённого внешнего доступа нужен openssl.'; exit 1
 fi
 echo '! Локальная панель доступна. Для внешнего доступа понадобится openssl.'
fi
if [ -f "$ROOT/active.conf" ]; then
 echo 'Найдена старая установка 0.2.x. Сохраните конфиг и удалите старую интеграцию перед установкой.'
 exit 1
fi
/usr/bin/python3 "$HERE/prepare_install.py" --check
if [ ! -f "$ROOT/service.py" ]; then
 if ip netns list | awk '{print $1}' | grep -qx awgm; then echo 'Имя awgm занято.'; exit 1; fi
 python3 - <<'PY'
import socket
for port in range(52001, 52005):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.bind(('127.0.0.1', port))
        except OSError:
            raise SystemExit(f'Внутренний UDP-порт 127.0.0.1:{port} занят.')
PY
fi
}

install_components() {
umask 077
systemctl stop awg-native-recover.timer awg-native-recover.service 2>/dev/null || true
systemctl stop awg-native-maintain.timer awg-native-maintain.service awg-native-panel.service awg-native.service 2>/dev/null || true
/usr/bin/python3 "$HERE/prepare_install.py"
python3 "$HERE/remove_legacy_ha.py"
mkdir -p "$ROOT/bin" "$ROOT/connections"
chmod 700 "$ROOT/connections"
install -m 755 "$HERE/bin/awg" "$HERE/bin/amneziawg-go" "$ROOT/bin/"
for file in compatibility.py config_parser.py health.py updater.py release_source.py service.py server_manager.py server_runtime.py server_lan.py server_mdns.py server_profiles.py server_native.py qrcodegen.py maintain.py uninstall.py uninstall.sh console.sh panel_service.py panel_common.py remote_access.py telemetry.py remove_legacy_ha.py recovery.py recover.sh ui_adapter.py prepare_install.py portal_compatibility.py; do
 install -m 700 "$HERE/$file" "$ROOT/$file"
done
install -m 644 "$HERE/awg-native-panel.service" /etc/systemd/system/awg-native-panel.service
install -m 644 "$HERE/awg-native-remote.service" /etc/systemd/system/awg-native-remote.service
install -m 644 "$HERE/awg-native-recover.service" /etc/systemd/system/awg-native-recover.service
install -m 644 "$HERE/awg-native-recover.timer" /etc/systemd/system/awg-native-recover.timer
install -m 600 "$HERE/route.conf" "$ROOT/route.conf.template"
for file in cache-loader.js refresh.html remote.html remote.css panel-module.js policies.js unifi-devices.js settings-panel.js statistics-panel.js server-panel.js server-view.js server.css server-remote.html vpn-frame.js; do install -m 644 "$HERE/$file" "$ROOT/$file"; done
for file in remote.js server-remote.js; do
 cat "$HERE/remote-widgets.js" "$HERE/$file" > "$ROOT/$file.new"
 chmod 644 "$ROOT/$file.new"
 mv -f "$ROOT/$file.new" "$ROOT/$file"
done
cat > /etc/systemd/system/awg-native.service <<'UNIT'
[Unit]
Description=AmneziaWG Client and Server for UniFi
After=network-online.target unifi-core.service unifi.service nginx.service
[Service]
Type=simple
RuntimeDirectory=awg-native
RuntimeDirectoryMode=0750
Group=nginx
UMask=0077
Environment=GOMEMLIMIT=96MiB
ExecStart=/usr/bin/python3 /data/awg-native/service.py
Restart=on-failure
RestartSec=5
TimeoutStopSec=45
[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/awg-native-maintain.service <<'UNIT'
[Unit]
Description=Maintain tested AmneziaWG panel assets
After=unifi-core.service nginx.service
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /data/awg-native/maintain.py
UNIT
cat > /etc/systemd/system/awg-native-maintain.timer <<'UNIT'
[Unit]
Description=Restore AmneziaWG routes after UniFi regenerates nginx config
[Timer]
OnBootSec=45s
OnUnitActiveSec=15s
Unit=awg-native-maintain.service
[Install]
WantedBy=timers.target
UNIT
}

start_panel() {
python3 "$ROOT/maintain.py"
python3 "$ROOT/recovery.py" --register
systemctl daemon-reload
systemctl enable --now awg-native.service awg-native-maintain.timer awg-native-panel.service awg-native-recover.timer
systemctl enable awg-native-recover.service
systemctl is-active --quiet awg-native.service awg-native-panel.service awg-native-maintain.timer awg-native-recover.timer
}

ui_run 'Проверка совместимости' check_install
if [ "${1:-}" = --check ]; then
 grep '^OS ' "$AWG_UI_LOG" >&3 || :
fi
sed -n 's/^! /  ! /p' "$AWG_UI_LOG" >&3
if [ "${1:-}" = --check ]; then
 ui_success 'Проверка завершена. Установка не запускалась.'
 exit 0
fi
ui_run 'Установка компонентов' install_components
ui_run 'Запуск панели' start_panel
ui_success 'Панель установлена'
ui_note 'UniFi Network → Settings → VPN → AmneziaWG Client / Server'
printf '\n' >&3
