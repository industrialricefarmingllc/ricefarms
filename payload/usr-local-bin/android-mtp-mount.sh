#!/bin/bash
# Universal Android MTP auto-mount to /mnt/android for ALL users
set -e
MOUNT_POINT="/mnt/android"
LOG="/var/log/android-mtp.log"
TMPLOG="/tmp/android-mtp.log"
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG" >> "$TMPLOG" 2>/dev/null || echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG"; }
touch "$LOG" "$TMPLOG" 2>/dev/null || true
chmod 666 "$LOG" "$TMPLOG" 2>/dev/null || true
grep -q "^user_allow_other" /etc/fuse.conf 2>/dev/null || echo "user_allow_other" >> /etc/fuse.conf 2>/dev/null || true
ACTION="$1"
DEVICE="$2"
log "=== $ACTION requested ${DEVICE:+for $DEVICE} uid=$(id -u) ==="
is_mounted() { mountpoint -q "$MOUNT_POINT" 2>/dev/null; }
is_accessible_by_all() { sudo -u nobody ls "$MOUNT_POINT" >/dev/null 2>&1; }
case "$ACTION" in
  mount|add|start)
    mkdir -p "$MOUNT_POINT"
    chmod 777 "$MOUNT_POINT"
    chmod 755 /mnt 2>/dev/null || true
    if is_mounted; then
      log "already mounted"
      if is_accessible_by_all; then log "already universal, exit"; exit 0; else log "mounted but NOT universal, will remount"; fusermount -u "$MOUNT_POINT" 2>/dev/null || fusermount3 -u "$MOUNT_POINT" 2>/dev/null || umount "$MOUNT_POINT" 2>/dev/null || umount -l "$MOUNT_POINT" 2>/dev/null || true; sleep 1; fi
    fi
    exec 9>/tmp/android-mtp.lock
    if ! flock -n 9; then log "another mount in progress"; exit 0; fi
    if is_mounted; then log "already mounted after lock"; exit 0; fi
    sleep 2
    chmod 777 "$MOUNT_POINT"
    if command -v /usr/local/bin/jmtpfs >/dev/null 2>&1; then
      log "trying jmtpfs -o allow_other $MOUNT_POINT"
      if /usr/local/bin/jmtpfs -o allow_other "$MOUNT_POINT" >>"$LOG" 2>&1; then
        sleep 2
        if is_mounted && is_accessible_by_all; then log "jmtpfs SUCCESS universal"; ls -lh "$MOUNT_POINT" >>"$LOG" 2>&1 | head -n 20 || true; mount | grep "$MOUNT_POINT" >>"$LOG" 2>&1 || true; exit 0; else log "jmtpfs mounted but not universal or not mounted, cleaning"; fusermount -u "$MOUNT_POINT" 2>/dev/null || fusermount3 -u "$MOUNT_POINT" 2>/dev/null || true; sleep 1; fi
      else log "jmtpfs FAILED exit $?"; fi
    fi
    if command -v /usr/bin/aft-mtp-mount >/dev/null 2>&1; then
      log "trying aft-mtp-mount $MOUNT_POINT"
      if /usr/bin/aft-mtp-mount "$MOUNT_POINT" >>"$LOG" 2>&1; then
        sleep 2
        if is_mounted; then
          chmod 777 "$MOUNT_POINT" 2>/dev/null || true
          if is_accessible_by_all; then log "aft-mtp-mount SUCCESS universal"; else log "aft-mtp-mount SUCCESS but NOT universal (only root) - will keep but warn"; log "Workaround: access via sudo or sudo -u nobody not possible, use sudo ls"; fi
          mount | grep "$MOUNT_POINT" >>"$LOG" 2>&1 || true
          ls -lh "$MOUNT_POINT" >>"$LOG" 2>&1 | head -n 20 || true
          exit 0
        fi
      else log "aft-mtp-mount FAILED"; fusermount -u "$MOUNT_POINT" 2>/dev/null || fusermount3 -u "$MOUNT_POINT" 2>/dev/null || true; sleep 1; fi
    fi
    if command -v /usr/bin/mtpfs >/dev/null 2>&1; then
      log "trying mtpfs -o allow_other $MOUNT_POINT"
      if /usr/bin/mtpfs -o allow_other "$MOUNT_POINT" >>"$LOG" 2>&1; then
        sleep 2
        if is_mounted && is_accessible_by_all; then log "mtpfs SUCCESS universal"; exit 0; else log "mtpfs mounted but check failed"; fusermount -u "$MOUNT_POINT" 2>/dev/null || true; fi
      fi
      log "mtpfs FAILED"
    fi
    log "ERROR all mounts failed"
    exit 1
    ;;
  umount|unmount|remove|stop)
    exec 9>/tmp/android-mtp.lock
    flock -n 9 || { echo "mount in progress, skip umount" >> "$LOG"; exit 0; }
    if is_mounted; then log "unmounting $MOUNT_POINT"; fusermount -u "$MOUNT_POINT" >>"$LOG" 2>&1 || fusermount3 -u "$MOUNT_POINT" >>"$LOG" 2>&1 || umount "$MOUNT_POINT" >>"$LOG" 2>&1 || umount -l "$MOUNT_POINT" >>"$LOG" 2>&1 || true; sleep 1; is_mounted && log "umount failed" || log "umount SUCCESS"; chmod 777 "$MOUNT_POINT" 2>/dev/null || true; else log "not mounted"; chmod 777 "$MOUNT_POINT" 2>/dev/null || true; fi
    ;;
  status)
    if is_mounted; then echo "mounted at $MOUNT_POINT"; mount | grep "$MOUNT_POINT"; echo "universal test (nobody): $(sudo -u nobody ls $MOUNT_POINT 2>&1 | head -n 5 || echo FAILED)"; echo "nicerice test: $(sudo -u nicerice ls $MOUNT_POINT 2>&1 | head -n 5 || echo FAILED)"; sudo ls -lh "$MOUNT_POINT" 2>&1 | head -n 40; echo "perms: $(ls -ld $MOUNT_POINT)"; else echo "not mounted at $MOUNT_POINT"; tail -n 40 "$LOG" 2>&1 | tail -n 40 || true; echo "--- device ---"; lsusb -d 0fce: 2>&1 || lsusb 2>&1 | grep Sony || echo "no device"; fi
    ;;
  *) echo "Usage: $0 {mount|umount|status}" >&2; exit 1;;
esac
