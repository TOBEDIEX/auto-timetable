#!/usr/bin/env bash
# Sets up a daily backup (and, if asked, the service itself and the firewall) on an Ubuntu server.
#
#   sudo deploy/install-ubuntu.sh --dir /srv/auto-timetable --user timetable --backup-only        just the daily backup (safe next to what already runs)
#   sudo deploy/install-ubuntu.sh --dir /srv/auto-timetable --user timetable --service            also start on boot / restart on a crash
#   sudo deploy/install-ubuntu.sh ... --to /mnt/usb/tt-backups                                    also copy each backup to another disk
#   sudo deploy/install-ubuntu.sh ... --ufw                                                        allow ssh, 80, 443 only (port 8000 stays closed from outside)
#   add --print to only show what would be written, changing nothing
# --service: stop whatever already listens on the port first (a second copy cannot start), and run ./run.sh by hand once before (it installs the packages).
set -euo pipefail
DIR=""; USER_NAME=""; PORT=8000; HOST="127.0.0.1"; TO=""; SERVICE=0; UFW=0; PRINT=0; BACKUP=1
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --user) USER_NAME="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --to) TO="$2"; shift 2 ;;
    --service) SERVICE=1; shift ;;
    --backup-only) SERVICE=0; shift ;;
    --ufw) UFW=1; shift ;;
    --print) PRINT=1; shift ;;
    *) echo "ไม่รู้จักตัวเลือก $1"; exit 2 ;;
  esac
done
[ -n "$DIR" ] && [ -n "$USER_NAME" ] || { sed -n 2,10p "$0"; exit 2; }
SRC="$(cd "$(dirname "$0")" && pwd)"
TO_ARG=""; [ -z "$TO" ] || TO_ARG=" --to $TO"
render() { sed -e "s#@DIR@#$DIR#g" -e "s#@USER@#$USER_NAME#g" -e "s#@PORT@#$PORT#g" -e "s#@HOST@#$HOST#g" -e "s#@TO@#$TO_ARG#g" "$1"; }
put() {   # put <template> <target>
  if [ "$PRINT" = 1 ]; then echo "# ---- $2"; render "$SRC/$1"; echo; else render "$SRC/$1" > "$2"; echo "เขียน $2"; fi
}
run() { if [ "$PRINT" = 1 ]; then echo "\$ $*"; else "$@"; fi; }

[ "$PRINT" = 1 ] || { [ "$(id -u)" = 0 ] || { echo "ต้องรันด้วย sudo"; exit 1; }; [ -d "$DIR/app" ] || { echo "ไม่พบโปรแกรมที่ $DIR"; exit 1; }; [ -x "$DIR/.venv/bin/python" ] || { echo "ยังไม่มี .venv: รัน ./run.sh ด้วยมือหนึ่งครั้งก่อน (ติดตั้งแพ็กเกจและสร้างรหัสผ่าน) แล้วกด Ctrl+C"; exit 1; }; id "$USER_NAME" >/dev/null 2>&1 || { echo "ไม่มีผู้ใช้ $USER_NAME"; exit 1; }; }
run mkdir -p "$DIR/backups"
run chown "$USER_NAME" "$DIR/backups"
if [ "$SERVICE" = 1 ]; then put timetable.service /etc/systemd/system/timetable.service; fi
put timetable-backup.service /etc/systemd/system/timetable-backup.service
put timetable-backup.timer /etc/systemd/system/timetable-backup.timer
run systemctl daemon-reload
[ "$SERVICE" = 0 ] || run systemctl enable --now timetable.service
run systemctl enable --now timetable-backup.timer
if [ "$UFW" = 1 ]; then
  run ufw allow OpenSSH
  run ufw allow 80/tcp
  run ufw allow 443/tcp
  run ufw --force enable
fi
echo
echo "ลองสำรองทันที:  sudo -u $USER_NAME $DIR/.venv/bin/python $DIR/tools/backup.py"
echo "ดูตารางเวลา:    systemctl list-timers timetable-backup.timer"
