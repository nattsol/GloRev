#!/bin/bash
# List the sandbox denials macOS recorded for the browser's processes since a given time, counted and grouped.
#
#   bash denials.sh START_EPOCH [PROCESS_NAME_PATTERN]
#
# START_EPOCH: seconds since 1970 (take it with `date +%s` before starting the browser).
# PROCESS_NAME_PATTERN: extended regular expression for the process names to keep (default: every process). The
# name is the kernel's short process name, cut to 15 characters: a Firefox child shows as "plugin-containe".
#
# Where macOS records denials:
#   OS X 10.9 to 10.11: the system log (/var/log/system.log, read with syslog), in one of two forms: sandboxd's
#     "([PID]) storeagent(PID) deny file-read-data /path" (seen on 10.9), or the kernel's own
#     "Sandbox: plugin-container(PID) deny mach-lookup com.apple.example" (sender kernel; what OS X 10.10.5 writes).
#   macOS 10.12 and later: the kernel's Sandbox extension writes to the unified log (log show, sender "Sandbox").
# A process logs denials only when its policy asks for it: start the browser with MOZ_SANDBOX_LOGGING=1 (or the
# preference security.sandbox.logging.enabled) so Firefox's policies use (deny ...) instead of (deny ... (with
# no-log)). bash 3.2 compatible; needs read access to the system log.
#
# Output: "COUNT PROCESS OPERATION ARGUMENT" lines, most frequent first; exit 0 always (an empty list is a result).

set -u
start="${1:?usage: $0 START_EPOCH [PROCESS_NAME_PATTERN]}"
pat="${2:-.}"
minor="$(sw_vers -productVersion | awk -F. '{ if ($1 == 10) print $2; else print 100 }')"

if [ "$minor" -le 11 ]; then
  # syslog's own time filter takes an absolute time in seconds. Every sender: sandboxd or the kernel.
  /usr/bin/syslog -F '$Message' -k Time ge "$start" 2>/dev/null
else
  since="$(date -r "$start" '+%Y-%m-%d %H:%M:%S')"
  /usr/bin/log show --style syslog --start "$since" --predicate 'sender == "Sandbox"' 2>/dev/null
fi |
  grep ') deny' |
  sed -E 's/^.*Sandbox: //; s/^.*\(\[[0-9]+\]\) //' |
  sed -n -E 's/^([^(]+)\([0-9]+\) deny(\([0-9]+\))? ([^ ]+) ?(.*)$/\1	\3	\4/p' |
  grep -E "^($pat)" |
  sort | uniq -c | sort -rn
exit 0
