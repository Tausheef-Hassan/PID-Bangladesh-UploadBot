#!/bin/bash
# Starts the file renames on Toolforge; they wait until fix_english.py has finished.
#   bash start_renames.sh --live
set -e
T=/data/project/pid-bangladesh-uploadbot
IMG=tool-pid-bangladesh-uploadbot/tool-pid-bangladesh-uploadbot:latest
CMD="env PID_URLS_DATA=$T/ren_fix CAPTIONS_DATA=$T/en_fix PYWIKIBOT_DIR=$T PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 python $T/PID-Bangladesh-UploadBot/caption_fix/rename_files.py $1"
if [ "$1" != "--live" ]; then
    toolforge jobs run pid-rename-dry --image "$IMG" --command "$CMD" --mount all --mem 512Mi -o $T/ren_fix/dry.out -e $T/ren_fix/dry.err
    exit
fi
toolforge jobs run pid-rename --retry 5 --image "$IMG" --command "$CMD" --mount all --mem 512Mi -o $T/ren_fix/out -e $T/ren_fix/err
