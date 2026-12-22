# PID URL update

PID's old photo URLs are dead. `pid_urls.py` finds each Commons file's photo on PID's new site and puts the
new image URL and the photo's page URL (field `2`) into `{{Source-PID}}`.

**Matching.** Cut PID's image at the height of the Commons file, save it as the bot does (JPEG 95, or 100
since December 2026), and compare the SHA-1 with the one Commons reports. Equal means it is that photo.
Older versions in the file history count too, so files that volunteers have re-cropped still match.

**Times.** PID's new site shows migrated photos exactly 6 hours late. The tool uses its times only to
narrow down candidates. Never copy them to `{{Date-PID}}`.

**Leftovers.** Side-cropped files are searched for inside that day's unmatched photos. If the cut reproduces
the file's SHA-1 it counts as a match (`exact_side`); otherwise it is only a suggestion for a person.

**Chart.** `url_chart.csv` has one row per old URL and lists every file that uses it, so crops made by
volunteers are updated with the original. `url_todo.wikitext` lists what is left. Volunteers paste PID's page
address after `page:`, and the next run picks it up (only addresses in PID's own list are accepted). On
Commons the list belongs at `User:PID-Bangladesh-UploadBot/URLMap/To do`.

    python pid_urls.py run             # everything, reporting only
    python pid_urls.py run --live      # saves to Commons and the Wayback Machine
    python tests/test_pid_urls.py

Every stage resumes where it stopped. `start_toolforge.sh` starts the job and its hourly watchdog.
Photos are handled in memory, 100 at a time, and are never stored.
