#!/bin/sh
# Root install of the C4 plan feed for the C4 shadow books (team lead, 2026-11-24: shadow the SPY hedge on C4).
#
#   sudo sh install_c4_shadow_feed_vm.sh --dry-run          # every check, and what it would write; writes nothing
#   sudo sh install_c4_shadow_feed_vm.sh                    # install or update (idempotent)
#   sudo sh install_c4_shadow_feed_vm.sh uninstall [--dry-run]
#   sh install_c4_shadow_feed_vm.sh print-units --tag <tag> # no root: print the two units
#
# Run the copy inside the prod clone, which must be at a release tag holding scripts/ops/c4_shadow_feed.py.
#
# WHAT IT MAKES (nothing of any book is written, started or stopped; C4's state is never written)
#   /srv/quantt-shadow-feed          root:root 0755
#   /srv/quantt-shadow-feed/c4       quantt:quantt-shadow 2750. quantt writes; the shadow user reads; no one else.
#                                    Setgid, so each file takes the group quantt-shadow; the export writes 0640.
#   quantt-c4-shadow-feed.service    as quantt: python3 -I scripts/ops/c4_shadow_feed.py, from the prod clone
#   quantt-c4-shadow-feed.timer      22:15 to 01:15 every 30 minutes, then 06:15, 06:45 and 07:15, New York
#
# WHY /srv, NOT /home/quantt. /home/quantt is 0750: a feed under it would need an ACL entry for the shadow user on
# prod's home, which would let that user pass into every directory below it that is world-searchable.
#
# THE SANDBOX. No network (PrivateNetwork, AF_UNIX only); /home hidden but for C4's state directory and the
# script, both read-only; every book's key directory under /run inaccessible; no other process visible in
# /proc (ProtectProc, ProcSubset); one writable path, the feed directory. The script runs with --require-sandbox and refuses if C4's state is writable, a key directory is
# reachable or an internet socket opens.
#
# TIMING. C4 decides in its evening slots (22:00 to 00:30) or its morning backstop (06:00 to the 14:30 final
# check). The shadow books read the feed at 07:20, Tuesday to Saturday: the only shadow run between C4's
# evening decide and the 13:00 on-time cut-off of the session it fills in. The last export before it is 07:15.
#
# THE RELOAD IS GUARDED as in dashboard/deploy/install_site_vm.sh: refused in the send windows, while a quantt
# job runs, with a drop-in for another quantt- unit on disk, or a unit file systemd has not re-read.
# The unit names are registered in quantt/deploy/install_vm.py C4_FEED_UNIT_FILES (pinned by a test).
set -eu

RUN_USER="quantt"
RUN_HOME="/home/${RUN_USER}"
READER="quantt-shadow"                           # = shadow/deploy/install_shadow_vm.sh SVC_USER
PROD="${RUN_HOME}/prod/quantt-alpaca"            # = quantt/deploy/install_vm.py Layout.prod_dir
SCRIPT_REL="scripts/ops/c4_shadow_feed.py"
STATE="${RUN_HOME}/quantt_state/c4"
FEED_ROOT="/srv/quantt-shadow-feed"
FEED="${FEED_ROOT}/c4"
PY="/usr/bin/python3"
TZ_NAME="America/New_York"
UNIT_DIR="/etc/systemd/system"
SERVICE="quantt-c4-shadow-feed.service"
TIMER="quantt-c4-shadow-feed.timer"
# every runtime directory a book's key or settings live in (quantt/deploy/install_vm.py, the events and shadow
# installers); the script's check refuses if one it does not know about is reachable
# The IBKR twin's runtime folders too (release-20261129-1 install, 2026-11-29: the exporter refused, correctly,
# because /run/quantt-ibgw and /run/quantt-twin were reachable). /run/quantt-ibgw-ibc holds the Gateway's
# rendered IBC config, with the paper login, mode 0700 to quantt, the user this unit runs as: only the sandbox
# keeps it out. scripts/ops/tests/test_c4_shadow_feed.py fails when an installer names a /run/quantt* folder
# missing here.
KEY_DIRS="/run/quantt /run/quantt-c4 /run/quantt-events /run/quantt-shadow /run/quantt-reports /run/quantt-reports-cef-pnl /run/quantt-reports-c4-pnl /run/quantt-site /run/quantt-ibgw /run/quantt-ibgw-ibc /run/quantt-ibgw-status /run/quantt-twin"
CALENDARS="*-*-* 22,23,00:15,45:00|*-*-* 01:15:00|*-*-* 06:15,45:00|*-*-* 07:15:00"

MODE="install"
DRY=0
TAG=""

die() { echo "REFUSED: $*" >&2; exit 2; }
step() { echo "== $*"; }
as_quantt() { runuser -u "${RUN_USER}" -- env HOME="${RUN_HOME}" "$@"; }
as_reader() { runuser -u "${READER}" -- "$@"; }
act() { if [ "${DRY}" -eq 1 ]; then echo "   would run: $*"; else "$@"; fi; }

parse() {
  while [ $# -gt 0 ]; do
    case "$1" in
      install) MODE="install"; shift ;;
      uninstall) MODE="uninstall"; shift ;;
      print-units) MODE="print"; shift ;;
      --dry-run) DRY=1; shift ;;
      --tag) [ $# -ge 2 ] || die "--tag needs a value"; TAG="$2"; shift 2 ;;
      *) die "unknown argument '$1'" ;;
    esac
  done
  if [ "${MODE}" = "print" ]; then
    case "${TAG}" in release-[0-9]*) ;; *) die "print-units needs --tag release-..." ;; esac
  fi
}

check_root() {
  [ "$(id -u)" -eq 0 ] || die "run as root (sudo)"
  command -v systemctl >/dev/null 2>&1 || die "systemctl not found; this is for the systemd VM"
  command -v runuser >/dev/null 2>&1 || die "runuser not found"
  [ "$(timedatectl show -p Timezone --value)" = "${TZ_NAME}" ] \
    || die "system zone is not ${TZ_NAME}; the timer is New York wall-clock time"
}

check_layout() {
  step "users, prod clone at a release tag, the script"
  id -u "${RUN_USER}" >/dev/null 2>&1 || die "user ${RUN_USER} does not exist; prod is not installed here"
  id -u "${READER}" >/dev/null 2>&1 || die "user ${READER} does not exist; install the shadow runner first"
  getent group "${READER}" >/dev/null || die "group ${READER} does not exist"
  [ -d "${STATE}" ] || die "${STATE} does not exist; C4 is not installed here"
  [ -x "${PY}" ] || die "${PY} not found"
  "${PY}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || die "${PY} is older than 3.9"
  [ -z "$(as_quantt git -C "${PROD}" status --porcelain)" ] || die "${PROD} has local modifications"
  for t in $(as_quantt git -C "${PROD}" tag --points-at HEAD); do
    case "${t}" in release-[0-9]*) TAG="${t}" ;; esac
  done
  [ -n "${TAG}" ] || die "${PROD} HEAD is not at a release-* tag"
  as_quantt git -C "${PROD}" cat-file -e "HEAD:${SCRIPT_REL}" || die "release ${TAG} does not contain ${SCRIPT_REL}"
  here="$(cd "$(dirname "$0")" && pwd -P)"
  [ "${here}" = "$(cd "${PROD}/scripts/ops/deploy" && pwd -P)" ] \
    || die "run the copy inside the prod clone (${PROD}/scripts/ops/deploy), not ${here}"
  echo "   release ${TAG}"
}

calendars() { printf '%s\n' "${CALENDARS}" | tr '|' '\n'; }

check_calendars() {
  while IFS= read -r c; do
    systemd-analyze calendar "${c}" >/dev/null || die "systemd-analyze rejects OnCalendar=${c}"
  done <<EOF
$(calendars)
EOF
}

check_safe_to_reload() {
  step "safe to reload systemd"
  dow="$(date +%u)"
  hm="$(date +%H%M)"
  if [ "${dow}" -le 5 ]; then
    if { [ "${hm}" -ge 1230 ] && [ "${hm}" -lt 1300 ]; } || { [ "${hm}" -ge 1530 ] && [ "${hm}" -lt 1600 ]; }; then
      die "it is ${hm} New York on a weekday, inside a send window (12:30-13:00, 15:30-16:00); re-run after it"
    fi
  fi
  jobs="$(systemctl list-jobs --no-legend 'quantt-*')" || die "cannot list systemd jobs"
  [ -z "${jobs}" ] || die "a quantt job is queued or running: ${jobs}"
  running="$(systemctl list-units --type=service --state=activating,running --no-legend --plain 'quantt-*')" \
    || die "cannot list the running quantt units"
  # quantt-ibgw.service is the IBKR Gateway, which runs all the time by design (the twin); it is not a book's
  # job, and counting it refused every install (2026-11-29). Every other running quantt service still refuses.
  active="$(printf '%s\n' "${running}" | awk 'NF && $1 != "quantt-ibgw.service" {print $1}' | tr '\n' ' ')"
  [ -z "$(echo "${active}" | tr -d ' ')" ] || die "a quantt job is running: ${active}; run this between the books' jobs"
  loaded="$(systemctl list-units --all --no-legend --plain 'quantt-*')" || die "cannot list the quantt units"
  stale=""
  for u in $(printf '%s\n' "${loaded}" | awk 'NF {print $1}'); do
    case "${u}" in "${SERVICE}"|"${TIMER}") continue ;; esac
    need="$(systemctl show -p NeedDaemonReload --value "${u}")" || die "cannot read NeedDaemonReload of ${u}"
    [ "${need}" = "no" ] || stale="${stale} ${u}"
  done
  [ -z "${stale}" ] || die "unit file(s) changed on disk since systemd read them would go live at this reload:${stale}"
  found=""
  for root in /etc/systemd/system /run/systemd/system /usr/lib/systemd/system /lib/systemd/system \
              /etc/systemd/system.control /run/systemd/system.control /run/systemd/transient; do
    for d in "${root}"/quantt-*.d "${root}"/service.d "${root}"/timer.d; do
      [ -d "${d}" ] || continue
      for f in "${d}"/*.conf; do
        [ -e "${f}" ] && found="${found} ${f}"
      done
    done
  done
  [ -z "${found}" ] || die "drop-in(s) on disk would go live at this reload:${found}. Read them, remove them, and re-run"
}

render_service() {
  cat <<EOF
# ${SERVICE}: C4's decided plans into ${FEED} for the C4 shadow books. READ ONLY on C4's state.
# Code: the prod clone at ${TAG}. RENDERED by scripts/ops/deploy/install_c4_shadow_feed_vm.sh; do not hand-edit.
[Unit]
Description=QUANTT C4 plan feed for the shadow books (${TAG})

[Service]
Type=oneshot
User=${RUN_USER}
Group=${RUN_USER}
UMask=0027
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=${PY} -B -I ${PROD}/${SCRIPT_REL} --state ${STATE} --out ${FEED} --days 7 --require-sandbox
PrivateNetwork=yes
IPAddressDeny=any
RestrictAddressFamilies=AF_UNIX
ProtectSystem=strict
ProtectHome=tmpfs
BindReadOnlyPaths=${STATE} ${PROD}/${SCRIPT_REL}
ReadWritePaths=${FEED}
InaccessiblePaths=$(for d in ${KEY_DIRS}; do printf -- '-%s ' "${d}"; done | sed 's/ $//')
PrivateTmp=yes
PrivateDevices=yes
ProtectProc=invisible
ProcSubset=pid
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
MemoryMax=100M
Nice=10
TimeoutStartSec=120
EOF
}

render_timer() {
  echo "# ${TIMER}: New York wall clock (the system zone). After each of C4's evening slots, and its first"
  echo "# three morning ones; the last, 07:15, is before the shadow runner's 07:20. Persistent=false."
  echo "# RENDERED by scripts/ops/deploy/install_c4_shadow_feed_vm.sh; do not hand-edit."
  echo "[Unit]"
  echo "Description=QUANTT C4 plan feed schedule"
  echo ""
  echo "[Timer]"
  calendars | sed 's/^/OnCalendar=/'
  echo "AccuracySec=1s"
  echo "Persistent=false"
  echo "Unit=${SERVICE}"
  echo ""
  echo "[Install]"
  echo "WantedBy=timers.target"
}

write_unit() {
  # write_unit <name> <render function>: atomically, mode 0644, only if it changed
  new="$($2)"
  if [ -f "${UNIT_DIR}/$1" ] && [ "$(cat "${UNIT_DIR}/$1")" = "${new}" ]; then
    echo "   ${UNIT_DIR}/$1: unchanged"
    return 0
  fi
  if [ "${DRY}" -eq 1 ]; then
    echo "   would write ${UNIT_DIR}/$1:"
    printf '%s\n' "${new}" | sed 's/^/     | /'
    return 0
  fi
  printf '%s\n' "${new}" > "${UNIT_DIR}/.$1.tmp"
  chmod 0644 "${UNIT_DIR}/.$1.tmp"
  mv -f "${UNIT_DIR}/.$1.tmp" "${UNIT_DIR}/$1"
  echo "   wrote ${UNIT_DIR}/$1"
}

make_feed_dir() {
  step "feed directory ${FEED} (${RUN_USER}:${READER} 2750)"
  # Root never follows a link into a path the trading user owns (team lead 2026-11-26, "Yes, in
  # Sunday's release"; release check of 2ad5fa9). FEED_ROOT is root's, so only root can make
  # FEED; a link at either is refused. The files INSIDE FEED are quantt's: root does not touch
  # them. The exporter writes each one 0640 through fchmod (scripts/ops/c4_shadow_feed.py), and
  # the setgid directory gives it the reader's group.
  for d in "${FEED_ROOT}" "${FEED}"; do
    if [ -L "${d}" ]; then die "${d} is a symbolic link; refusing to install through it"; fi
  done
  act install -d -m 0755 -o root -g root "${FEED_ROOT}"
  act install -d -m 2750 -o "${RUN_USER}" -g "${READER}" "${FEED}"
  act chmod 2750 "${FEED}"
}

verify_access() {
  step "access, both ways"
  [ "$(stat -c '%U:%G %a' "${FEED}")" = "${RUN_USER}:${READER} 2750" ] || die "${FEED} is $(stat -c '%U:%G %a' "${FEED}")"
  as_reader test -r "${FEED}" || die "${READER} cannot list ${FEED}"
  as_reader test -x "${FEED}" || die "${READER} cannot enter ${FEED}"
  if as_reader test -w "${FEED}"; then die "${READER} can WRITE ${FEED}"; fi
  if as_reader test -x "${STATE}"; then die "${READER} can enter C4's state ${STATE}"; fi
  if as_reader test -x "${RUN_HOME}"; then die "${READER} can enter ${RUN_HOME}"; fi
  newest="$(find "${FEED}" -maxdepth 1 -type f -name '*.json' | sort | tail -n 1)"
  if [ -n "${newest}" ]; then
    as_reader test -r "${newest}" || die "${READER} cannot read ${newest}"
    if as_reader test -w "${newest}"; then die "${READER} can WRITE ${newest}"; fi
    echo "   newest ${newest}: readable by ${READER}, not writable"
  else
    echo "   note: no feed file yet (C4 has no decided plan in the last 7 days)"
  fi
}

do_install() {
  check_root
  check_layout
  check_calendars
  check_safe_to_reload
  make_feed_dir
  step "systemd units"
  write_unit "${SERVICE}" render_service
  write_unit "${TIMER}" render_timer
  if [ "${DRY}" -eq 1 ]; then
    echo "   would run: systemctl daemon-reload; systemctl start ${SERVICE}; systemctl enable --no-reload --now ${TIMER}"
    step "dry run: nothing was written"
    return 0
  fi
  systemctl daemon-reload
  step "first run"
  systemctl start "${SERVICE}" || die "the first export failed: journalctl -u ${SERVICE}"
  verify_access
  systemctl enable --no-reload --now "${TIMER}" >/dev/null
  step "done: timer $(systemctl is-active "${TIMER}")"
  systemctl list-timers "${TIMER}" --no-pager | sed -n 1,3p
}

do_uninstall() {
  check_root
  check_safe_to_reload
  if [ -f "${UNIT_DIR}/${TIMER}" ]; then act systemctl disable --now "${TIMER}"; fi
  act rm -f "${UNIT_DIR}/${SERVICE}" "${UNIT_DIR}/${TIMER}"
  act systemctl daemon-reload
  if [ "${DRY}" -eq 1 ]; then
    step "dry run: nothing was removed"
  else
    step "units removed; ${FEED} and its files are left in place (remove them by hand if meant)"
  fi
}

main() {
  parse "$@"
  case "${MODE}" in
    print) render_service; echo "-----"; render_timer ;;
    install) do_install ;;
    uninstall) do_uninstall ;;
  esac
}

main "$@"
