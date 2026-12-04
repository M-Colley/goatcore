# shellcheck shell=sh
# ops/rpi-base-image/dracut/lib/boot-files.sh: the boot files a Raspberry Pi's
# firmware reads, for the Ubuntu 26.04 steps that change them. Sourced, not
# run; POSIX sh (no local: its variables are named _bf_*).
#
# config.txt's os_prefix names where the firmware reads initrd.img and
# cmdline.txt: <prefix>initrd.img. On 26.04 the Pi 5's flash-kernel is
# piboot-try's pi-try method, which keeps two copies:
#   current/  the known-good copy ([all] os_prefix=current/), booted normally
#   new/      each rebuild ([tryboot] os_prefix=new/): flash-kernel writes the
#             initramfs there, copies current/cmdline.txt in, and writes
#             new/state "unknown"
# piboot-try --reboot boots new/ once, directly. A plain reboot boots current/
# first: piboot-try-reboot (at sysinit, after the root is open) then reboots
# into new/. If the new/ boot reaches multi-user, piboot-try-validate makes it
# current/; if it fails or is interrupted, the Pi boots current/ and new/ is
# marked bad. A flash-kernel run before the try copies current/cmdline.txt
# over new/'s.
# A step that changes the boot therefore changes new/ and requires it; it
# leaves current/ as it boots and reports it separately. Without os_prefix
# both copies are the top-level files.

# The os_prefix for one section: "all" (lines under [all] or before any
# section) or "tryboot" (lines under [tryboot]); empty when none is set.
boot_prefix() {
    awk -v want="$2" '
        /^[[:space:]]*#/ { next }
        /^[[:space:]]*\[/ { sec = $0; gsub(/[][[:space:]]/, "", sec); next }
        /^[[:space:]]*os_prefix=/ {
            v = $0; sub(/^[[:space:]]*os_prefix=/, "", v); gsub(/[[:space:]]/, "", v)
            if ((want == "all" && (sec == "" || sec == "all")) || (want == "tryboot" && sec == "tryboot")) p = v
        }
        END { print p }' "$1/config.txt" 2>/dev/null
}

# Whether the boot partition has a tryboot copy: a [tryboot] prefix that is
# not the [all] prefix (piboot-try's layout).
boot_tryboot() {
    _bf_t="$(boot_prefix "$1" tryboot)"
    [ -n "$_bf_t" ] && [ "$_bf_t" != "$(boot_prefix "$1" all)" ]
}

# boot_file <fw> next|current <name>: the path the firmware reads <name> from.
# next: the copy the next boot loads, the tryboot copy when there is one.
# current: the copy a normal boot, or a failed try, loads.
boot_file() {
    _bf_p="$(boot_prefix "$1" all)"
    if [ "$2" = next ] && boot_tryboot "$1"; then _bf_p="$(boot_prefix "$1" tryboot)"; fi
    printf '%s\n' "$1/${_bf_p}$3"
}

# Whether the next boot will try the tryboot copy: its state reads "unknown".
boot_tryboot_pending() {
    boot_tryboot "$1" || return 1
    [ "$(cat "$(boot_file "$1" next state)" 2>/dev/null)" = unknown ]
}

# The lines every step prints after changing the tryboot copy.
boot_tryboot_note() {
    boot_tryboot "$1" || return 0
    printf '%s\n' \
        "> Boot the new copy, $(boot_file "$1" next ''), with:" \
        ">     sudo piboot-try --reboot" \
        "> A plain reboot boots $(boot_file "$1" current '') first, and switches to the new copy" \
        "> only after that boot has opened the root. Do it before any other package change:" \
        "> a flash-kernel run copies current/cmdline.txt over the new copy's." \
        "> If the new copy's boot fails or is interrupted, the Pi boots $(boot_file "$1" current '')," \
        "> which unlocks only as that copy can (the console, if it holds no unlock), and" \
        "> piboot-try marks the new copy bad. Try it again with:" \
        ">     sudo piboot-try --reset-new --reboot"
}
