# Updating the hummingbird map

Updates are run on request by Claude, using the owner's connected Google Drive.

1. Read the "Texas Wintering/Vagrant Hummingbirds Banded" tab of the Bird Banding Log and save it as an XLSX.
2. For birds not on the site yet, download their folders from "Wintering Hummingbirds Photo Gallery".
   Prefix the clearest face photo with `face` so it becomes the cover.
   When two birds share the same details, add a `Photo folder` column naming each bird's folder.
3. Run `python scripts/sync_hummingbirds.py --workbook LOG.xlsx --photos PHOTO_DIR`.
   Add `--allow-edits` only when existing rows were changed on purpose.
4. Check the map and gallery, show the owner what is new, and publish to `main` once they approve.

Only species, county, date, age, sex, season, photos and story are published. Keep the log and its links out of this repository.

When `page.css` or `page.js` changes, raise the `?v=` number on its link in `wintering-hummingbirds.html` so browsers load the new file right away.
