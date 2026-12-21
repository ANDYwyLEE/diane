#!/bin/sh
# Diane's operator as an ordinary interactive Claude Code session in a tmux server of its own, run by the systemd
# unit that `diane operator setup --form console` writes (or by hand, below). The owner attaches to it (tmux -L diane-operator attach) and uses it as their console; Diane wakes it
# by nothing more than a background `diane wait` the session runs itself (docs/OPERATOR.md). Every promise of an answer
# is kept by Diane's ledger, not by this script: when the session is away, the fallback answers.
#
#   operator-session.sh FOLDER [MODEL] [EFFORT]        (in the foreground: it ends when Claude Code ends)
#
# MODEL is a model name Claude Code takes (empty: its default); EFFORT defaults to high (empty: none given).
#
# FOLDER is the operator's folder: its CLAUDE.md (the owner's agent writes it from skills/diane-operator/SKILL.md),
# and .claude/settings.json, which carries the deny rules (secrets, Sara's cameras.ini, Diane's code, git push, sudo):
# when it is missing this script writes it from `diane session deny`, the hosted session's rules; one that is there is
# never written over. Answers no dialog: the first time, the owner attaches once and answers the trust question themselves.
# Environment: DIANE_TMUX (the tmux socket's name, default diane-operator), DIANE_REMOTE_CONTROL=1 (Remote Control on;
# off by default; a name instead of 1, letters, digits, - and _, is the name it shows in claude.ai and the Claude app), DIANE_BOOT (the first words of a fresh conversation).
set -u
folder=$(cd "${1:?usage: operator-session.sh FOLDER [MODEL] [EFFORT]}" && pwd) || exit 2
model=${2-}
effort=${3-high}
sock=${DIANE_TMUX:-diane-operator}
state="$folder/.operator"
boot=${DIANE_BOOT:-"[Diane] You start as Diane's operator: read CLAUDE.md, run diane rules and diane pending, then run diane wait in the background."}
mkdir -p "$state" && chmod 700 "$state"
if [ ! -s "$folder/.claude/settings.json" ]; then
    mkdir -p "$folder/.claude"
    diane session deny > "$folder/.claude/settings.json.tmp" && mv "$folder/.claude/settings.json.tmp" "$folder/.claude/settings.json" \
        || { echo "operator-session: no deny rules for $folder (diane session deny failed): not started" >&2; exit 2; }
fi

# One process per conversation: a second launcher (a second service, a hand start) stops here. Where there is no
# flock (macOS), the tmux server is the lock: a second session of the same name is refused.
if command -v flock >/dev/null 2>&1; then
    exec 9>"$state/lock"
    flock -n 9 || { echo "operator-session: another launcher holds $state/lock" >&2; exit 1; }
fi
tmux -L "$sock" has-session -t operator 2>/dev/null && { echo "operator-session: tmux $sock already runs" >&2; exit 1; }

# The owner's subscription and nothing of a Claude Code session that may have started this script.
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN CLAUDECODE
for v in $(env | sed -n 's/^\(CLAUDE_[A-Z0-9_]*\)=.*/\1/p'); do unset "$v"; done
export DISABLE_AUTOUPDATER=1
claude=$(command -v claude || echo "$HOME/.local/bin/claude")
export PATH="$PATH:$(dirname "$claude")"

flags="--permission-mode auto --strict-mcp-config"
[ -n "$model" ] && flags="$flags --model $model"
[ -n "$effort" ] && flags="$flags --effort $effort"
case "${DIANE_REMOTE_CONTROL:-0}" in
    0|"") ;;
    1) flags="$flags --remote-control" ;;
    *[!A-Za-z0-9_-]*) echo "operator-session: DIANE_REMOTE_CONTROL is 1 or a name of letters, digits, - and _" >&2; exit 2 ;;
    *) flags="$flags --remote-control $DIANE_REMOTE_CONTROL" ;;
esac

# Remote Control registers once, when Claude Code starts, and a service started with the machine can be seconds
# ahead of the network (seen after a power cut: the console started 6 s before the network was there, and Remote
# Control stayed off until the owner switched it on by hand). So with Remote Control asked for, Claude Code starts
# when Anthropic's API answers, in a minute at the latest. Nothing is sent and the answer is not read (-k: only
# whether one comes). Without curl: started at once, as before.
if [ "${DIANE_REMOTE_CONTROL:-0}" != 0 ] && command -v curl >/dev/null 2>&1; then
    t0=$(date +%s)
    said=""
    until curl -s -k -o /dev/null --max-time 5 https://api.anthropic.com/; do
        if [ $(($(date +%s) - t0)) -ge 60 ]; then
            echo "operator-session: still no network after a minute: Claude Code starts without it, Remote Control may be off (/remote-control in the console switches it on)" >&2
            break
        fi
        [ -z "$said" ] && echo "operator-session: no network yet: Claude Code starts when it is there (Remote Control registers only at its start)" >&2
        said=1
        sleep 2
    done
    [ -n "$said" ] && [ $(($(date +%s) - t0)) -lt 60 ] && echo "operator-session: the network is there after $(($(date +%s) - t0)) s" >&2
fi

# The exact conversation when there is one; fresh with the first words when there is none, or when resuming it ends
# within 30 s (a conversation Claude Code cannot open). A fresh id is kept before it starts.
# The 30 s count from the start or from the last moment Claude Code was asking a person something ($state/asked, kept
# by the watch below): an id kept by a start that never got past the trust question names no conversation, and the
# next start sat at that question for as long as the owner took, then ended, and was taken for a session that had run.
rm -f "$state/asked"
if [ -s "$state/session-id" ]; then
    id=$(cat "$state/session-id")
    run="t=\$(date +%s); '$claude' $flags --resume $id \"\$DIANE_RESUME\"; a=\$(cat '$state/asked' 2>/dev/null)"
    run="$run; case \"\$a\" in ''|*[!0-9]*) a=0 ;; esac; [ \$a -gt \$t ] && t=\$a"
    run="$run; [ \$((\$(date +%s) - t)) -ge 30 ] && exit 0"
    run="$run; n=\$(cat /proc/sys/kernel/random/uuid 2>/dev/null || uuidgen | tr A-Z a-z); echo \$n > '$state/session-id'"
    run="$run; exec '$claude' $flags --session-id \$n \"\$DIANE_BOOT\""
else
    id=$(cat /proc/sys/kernel/random/uuid 2>/dev/null || uuidgen | tr A-Z a-z)
    echo "$id" > "$state/session-id"
    run="exec '$claude' $flags --session-id $id \"\$DIANE_BOOT\""
fi
export DIANE_BOOT="$boot" DIANE_RESUME="[Diane] You were restarted: run diane pending, then start diane wait in the background."
tmux -L "$sock" -f /dev/null new-session -d -s operator -x 200 -y 50 -c "$folder" "$run" || exit 1
echo "operator-session: started in tmux -L $sock (conversation $(cat "$state/session-id"))"

# A dialog waits for a person (trust, sign-in): one plain word to the developer, once; nothing is answered here.
# Only the dialogs' own words, at the foot of the screen: the conversation above shows any words (Claude Code's
# note after an idle compaction says "before the prompt cache expired"; a reply may name /login).
# Asked to end (launchd sends TERM and nothing more; systemd's unit ends the tmux server itself first): the tmux
# server is the session, so it ends with this script.
trap 'tmux -L "$sock" kill-server 2>/dev/null; echo "operator-session: ended on request" >&2; exit 0' TERM INT
told=""
round=0
unheard=0
while tmux -L "$sock" has-session -t operator 2>/dev/null; do
    sleep 10 &
    wait $!
    screen=$(tmux -L "$sock" capture-pane -p -t operator 2>/dev/null | grep -v '^[[:space:]]*$' | tail -n 12)
    case "$screen" in       # asking a person now (also the first start's "... to navigate · enter to continue")
        *"rust this folder"*|*"Do you trust the files"*|*"Please run /login"*|*"Select login method"*|*"to navigate"*"nter to continue"*)
            date +%s > "$state/asked" ;;
    esac
    case "$screen" in
        *"rust this folder"*|*"Do you trust the files"*|*"Please run /login"*|*"Select login method"*)
            if [ -z "$told" ]; then
                told=1
                msg="the operator's session waits for a person (a trust question or the sign-in): attach with tmux -L $sock attach"
                echo "operator-session: $msg" >&2
                command -v diane >/dev/null && diane dev "$msg" >/dev/null 2>&1
            fi ;;
        *) told="" ;;
    esac
    # Nobody listens: the turn that would have started diane wait again failed (Anthropic's API out of reach longer
    # than Claude Code tries), and nothing in the session itself starts another. Looked at once a minute; after ten
    # such minutes in a row, with an empty input box and no turn under way, it is told in one line. Nothing is typed
    # while the API still cannot be reached (diane wait --check then says that all is well).
    round=$((round + 1))
    [ $((round % 6)) -eq 0 ] && command -v diane >/dev/null || continue
    if diane wait --check >/dev/null 2>&1; then unheard=0; continue; fi
    unheard=$((unheard + 1))
    [ "$unheard" -ge "${DIANE_UNHEARD_MIN:-10}" ] || continue
    case "$screen" in *"esc to interrupt"*) continue ;; esac
    box=$(printf '%s\n' "$screen" | grep '❯' | tail -n 1)
    [ -n "$box" ] && [ -z "$(printf '%s' "${box##*❯}" | LC_ALL=C tr -d ' \302\240')" ] || continue
    tmux -L "$sock" send-keys -t operator -l -- "[Diane] Nobody listens for me: run diane pending, then start diane wait in the background."
    tmux -L "$sock" send-keys -t operator Enter
    echo "operator-session: nobody listened for $unheard min: the session was told" >&2
    unheard=0
done
echo "operator-session: Claude Code ended" >&2
exit 1
