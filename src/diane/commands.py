"""How the operator answers Diane: the syntax of the commands an agent runs (whoever the agent is: Diane's hosted
session, or an outside agent woken by `[session] wake`). Kept apart so that `diane rules`, read.py, the wake's JSON
and the session's notes all say the same; the standard library alone."""
from __future__ import annotations

DECIDE_SYNTAX = ('diane decide N --confirmed|--rejected --severity 0-3 --label "..." --report "..." --message "..." '
                 '[--notify-now] [--ongoing] [--best sheet|zoom|around|now]')
SAY_SYNTAX = ('diane say --to owner|CHANNEL|PERSON "text" [--picture P] [--video V] [--owner-asked]; a chat message\'s '
              'answer: diane say --answer ASK "text" (--correct ASK after it was answered; --free: your own word)')
END_SYNTAX = 'diane end EPISODE --send [--say "..."] | --drop --why "..."'
MORNING_SYNTAX = 'diane morning --say "..." [--picture P]... [--to CHANNEL]'
LABEL_SYNTAX = 'diane label N right|wrong [--what W] [--severity S] [--text T]'
NOTE_SYNTAX = 'diane note CAMERA "fact" [--until WHEN]'
