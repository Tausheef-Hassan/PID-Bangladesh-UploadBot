#!/bin/bash
# Starts the repair of the English captions on Toolforge with an hourly watchdog that resumes it.
#   bash start_english.sh --live
set -e
T=/data/project/pid-bangladesh-uploadbot
IMG=tool-pid-bangladesh-uploadbot/tool-pid-bangladesh-uploadbot:latest
CMD="env PID_URLS_DATA=$T/en_fix PYWIKIBOT_DIR=$T PYTHONDONTWRITEBYTECODE=1 python $T/PID-Bangladesh-UploadBot/caption_fix/fix_english.py $1"
if [ "$1" != "--live" ]; then
    toolforge jobs run pid-english-dry --image "$IMG" --command "$CMD" --mount all --mem 768Mi -o $T/en_fix/dry.out -e $T/en_fix/dry.err
    exit
fi
toolforge jobs run pid-english --retry 5 --image "$IMG" --command "$CMD" --mount all --mem 768Mi -o $T/en_fix/out -e $T/en_fix/err
toolforge jobs run pid-english-watchdog --image "$IMG" --command "$CMD" --mount all --mem 768Mi --schedule @hourly -o $T/en_fix/out -e $T/en_fix/err
