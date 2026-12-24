#!/bin/bash
# Starts the caption cleanup on Toolforge with an hourly watchdog that resumes it.
#   bash start_toolforge.sh --live
set -e
T=/data/project/pid-bangladesh-uploadbot
IMG=tool-pid-bangladesh-uploadbot/tool-pid-bangladesh-uploadbot:latest
CMD="env PID_URLS_DATA=$T/cap_fix PYWIKIBOT_DIR=$T PYTHONDONTWRITEBYTECODE=1 python $T/PID-Bangladesh-UploadBot/caption_fix/fix_captions.py $1"
toolforge jobs run pid-captions --retry 5 --image "$IMG" --command "$CMD" --mount all --mem 768Mi -o $T/cap_fix/out -e $T/cap_fix/err
toolforge jobs run pid-captions-watchdog --image "$IMG" --command "$CMD" --mount all --mem 768Mi --schedule @hourly -o $T/cap_fix/out -e $T/cap_fix/err
