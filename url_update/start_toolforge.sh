#!/bin/bash
# Starts the URL update on Toolforge, plus an hourly watchdog that resumes it.
#   bash start_toolforge.sh          report only: matches and builds the chart, edits nothing
#   bash start_toolforge.sh --live   also saves to Commons and the Wayback Machine
set -e
T=/data/project/pid-bangladesh-uploadbot
IMG=tool-pid-bangladesh-uploadbot/tool-pid-bangladesh-uploadbot:latest
# One malloc arena keeps the threads from holding on to freed image memory.
CMD="env MALLOC_ARENA_MAX=1 python $T/PID-Bangladesh-UploadBot/url_update/pid_urls.py run $1"
toolforge jobs run pid-urls --retry 5 --image "$IMG" --command "$CMD" --mount all --mem 2560Mi --cpu 2 -o $T/pid-urls.out -e $T/pid-urls.err
toolforge jobs run pid-urls-watchdog --image "$IMG" --command "$CMD" --mount all --mem 2560Mi --cpu 2 --schedule @hourly -o $T/pid-urls.out -e $T/pid-urls.err
toolforge jobs list
