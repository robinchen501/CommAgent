#!/bin/zsh
set -eu
cd "$(dirname "$0")/.."

has_default_route() {
    /sbin/route -n get -inet default >/dev/null 2>&1 ||
        /sbin/route -n get -inet6 default >/dev/null 2>&1
}

date
print 'ARMED: waiting for removal of IPv4 and IPv6 default routes'
for ((attempt=0; attempt<90; attempt++)); do
    if ! has_default_route; then
        print 'Offline route check passed; waiting 12 seconds for dictation to start'
        sleep 12
        if has_default_route; then
            print 'Network returned before the test; canceled'
            exit 1
        fi
        routes=$(/tmp/duijiangji-all-audio-status)
        for kind in input media alerts; do
            if ! print -r -- "$routes" | grep -q "^$kind: .*name=BlackHole 2ch"; then
                print "BlackHole route check failed: $kind"
                exit 1
            fi
        done
        date
        .ptt-runtime/play_blackhole_sample evidence-stage2/output-audio/doubao-synthetic-zh.f32
        if has_default_route; then
            print 'Network returned during the sample; discard the result'
            exit 1
        fi
        sleep 10
        if has_default_route; then
            print 'Network returned during the recognition window; discard the result'
            exit 1
        fi
        date
        print 'OFFLINE WINDOW COMPLETE'
        exit 0
    fi
    sleep 2
done
print 'Timed out waiting for disconnection; no audio sent'
exit 1
