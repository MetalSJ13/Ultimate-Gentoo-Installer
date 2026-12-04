#!/bin/bash
HERE="$(cd "$(dirname "$0")" && pwd)"
TOOL="$HERE/../../ugi/data/ugi-rollback"
fail=0
make_layout() {  # $1 = space-separated module versions in snapshot 3; $2 = kernels in /boot
    R=$(mktemp -d); export FAKE_TOP="$R/top" UGI_SNAPSHOTS="$R/top/@snapshots" UGI_BOOT="$R/boot"
    mkdir -p "$FAKE_TOP/@/etc" "$FAKE_TOP/@snapshots/3/snapshot/etc" "$UGI_BOOT"
    echo current > "$FAKE_TOP/@/etc/which"; echo snap3 > "$FAKE_TOP/@snapshots/3/snapshot/etc/which"
    echo "<snapshot><date>2026-12-01 10:00:00</date><description>before update</description></snapshot>" > "$FAKE_TOP/@snapshots/3/info.xml"
    for m in $1; do mkdir -p "$FAKE_TOP/@snapshots/3/snapshot/lib/modules/$m"; done
    for k in $2; do touch "$UGI_BOOT/vmlinuz-$k"; done
}
run() { PATH="$HERE/rollback-shims":$PATH "$TOOL" "$@" > "$R/out" 2>&1; echo $?; }
check() { if eval "$2"; then echo "  ok   $1"; else echo "  FAIL $1"; sed 's/^/       | /' "$R/out"; fail=1; fi; }
backup() { ls -d "$FAKE_TOP"/@rollback-backup-* 2>/dev/null | head -n1; }

echo "A) newest kernel missing in snapshot, older one matches"
make_layout "6.12.1-gentoo-dist" "6.12.1-gentoo-dist 6.12.5-gentoo-dist"
rc=$(run 3 --yes)
check "exit 0"                         '[ "$rc" = 0 ]'
check "new @ is the snapshot"          'grep -q snap3 "$FAKE_TOP/@/etc/which"'
check "old system kept as backup"      'grep -q current "$(backup)/etc/which"'
check "warns to pick older kernel"     'grep -q "Advanced options" "$R/out" && grep -q "6.12.1-gentoo-dist" "$R/out"'
check "top level unmounted"            '! grep -q "ugi-rollback\." /proc/mounts'

echo "B) no kernel matches"
make_layout "6.1.0-gentoo-dist" "6.12.5-gentoo-dist"
rc=$(run 3 --yes)
check "refuses without --force"        '[ "$rc" != 0 ] && grep -q "refusing" "$R/out"'
check "nothing changed"                'grep -q current "$FAKE_TOP/@/etc/which" && [ -z "$(backup)" ]'
rc=$(run 3 --yes --force)
check "--force proceeds"               '[ "$rc" = 0 ] && grep -q snap3 "$FAKE_TOP/@/etc/which"'

echo "C) btrfs snapshot fails"
make_layout "6.12.5-gentoo-dist" "6.12.5-gentoo-dist"
rc=$(BTRFS_FAIL=1 run 3 --yes)
check "error reported"                 '[ "$rc" != 0 ] && grep -q "nothing was changed" "$R/out"'
check "@ restored, no backup left"     'grep -q current "$FAKE_TOP/@/etc/which" && [ -z "$(backup)" ]'

echo "D) kernel matches"
make_layout "6.12.5-gentoo-dist" "6.12.1-gentoo-dist 6.12.5-gentoo-dist"
rc=$(run 3 --yes)
check "OK message"                     '[ "$rc" = 0 ] && grep -q "Kernel check: OK" "$R/out"'

echo "E) bad input"
make_layout "6.12.5-gentoo-dist" "6.12.5-gentoo-dist"
rc=$(run 9 --yes);   check "missing snapshot rejected"  '[ "$rc" != 0 ] && grep -q "does not exist" "$R/out"'
rc=$(run 0 --yes);   check "snapshot 0 rejected"        '[ "$rc" != 0 ]'
rc=$(run 3 <<< "no"); check "answering no aborts"       '[ "$rc" != 0 ] && grep -q current "$FAKE_TOP/@/etc/which"'

echo "F) empty /boot"
make_layout "6.12.5-gentoo-dist" ""
rc=$(run 3 --yes)
check "warns but works"                '[ "$rc" = 0 ] && grep -q "no kernels found" "$R/out"'

echo "G) --list"
rc=$(run --list); check "lists snapshots"  '[ "$rc" = 0 ] && grep -q "before update" "$R/out"'
exit $fail
