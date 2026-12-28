"""Build the public hummingbird gallery from the wintering-bird log."""
import argparse
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from urllib.parse import quote
from xml.etree import ElementTree

from openpyxl import load_workbook
from PIL import Image, ImageCms, ImageOps

DATA = Path(__file__).resolve().parent
DRIVE = "https://www.googleapis.com/drive/v3/files"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
TABS = {"texaswinteringvagranthummingbirdsbanded", "texaswinteringvagranthummingb"}
FIELDS = ("species", "county", "date", "age", "sex")
CODES = {"ALHU": "Allen's", "BCHU": "Black-chinned", "BTHU": "Broad-tailed",
         "RTHU": "Ruby-throated", "RUHU": "Rufous", "CAHU": "Calliope", "ANHU": "Anna's", "BBIH": "Broad-billed"}
PHOTO_NAME = re.compile(
    r"(.+?)\s+(\d{1,2})[/_.-](\d{1,2})[/_.-](\d{4})\s+(AHY|ASY|HY|SY|U)\s+([MFU])(?:\s+\d+)?\s*$", re.I
)
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
MAX_IMAGE_BYTES = 32 * 1024**2


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def find_tab(titles):
    matches = [title for title in titles if normalize(title) in TABS]
    if len(matches) != 1:
        raise ValueError("Expected one Texas Wintering/Vagrant Hummingbirds Banded tab.")
    return matches[0]


def excel_rows(source):
    workbook = load_workbook(source, read_only=True, data_only=True)
    try:
        return list(workbook[find_tab(workbook.sheetnames)].values)
    finally:
        workbook.close()


def get(session, url, params=None):
    response = session.get(url, params=params, timeout=60)
    if not response.ok:
        raise RuntimeError(f"Google API returned HTTP {response.status_code}. Check access and enabled APIs.")
    return response


def drive_children(session, folder_id):
    params = {
        "q": f"'{folder_id}' in parents and trashed = false",
        "fields": "nextPageToken,files(id,name,mimeType,size)",
        "pageSize": 1000,
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    while True:
        page = get(session, DRIVE, params).json()
        yield from page.get("files", [])
        if not page.get("nextPageToken"):
            return
        params["pageToken"] = page["nextPageToken"]


def google_inputs():
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession

    sheet_id = os.environ.get("BANDING_LOG_ID", "")
    gallery_id = os.environ.get("HUMMINGBIRD_GALLERY_ID", "")
    key = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if not key or any(not re.fullmatch(r"[A-Za-z0-9_-]+", identifier) for identifier in (sheet_id, gallery_id)):
        raise ValueError("Set the two Google file IDs and the Google service-account secret.")
    credentials = service_account.Credentials.from_service_account_info(
        json.loads(key),
        scopes=["https://www.googleapis.com/auth/spreadsheets.readonly",
                "https://www.googleapis.com/auth/drive.readonly"],
    )
    session = AuthorizedSession(credentials)
    mime = get(session, f"{DRIVE}/{sheet_id}", {"fields": "mimeType", "supportsAllDrives": "true"}).json()["mimeType"]
    if mime == "application/vnd.google-apps.spreadsheet":
        meta = get(session, f"{SHEETS}/{sheet_id}", {"fields": "sheets(properties(title))"}).json()
        title = find_tab([sheet["properties"]["title"] for sheet in meta["sheets"]])
        range_name = quote("'" + title.replace("'", "''") + "'", safe="")
        rows = get(session, f"{SHEETS}/{sheet_id}/values/{range_name}",
                   {"valueRenderOption": "UNFORMATTED_VALUE"}).json()["values"]
    elif mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
        rows = excel_rows(BytesIO(get(session, f"{DRIVE}/{sheet_id}",
                                      {"alt": "media", "supportsAllDrives": "true"}).content))
    else:
        raise ValueError("The banding log must be a Google Sheet or an XLSX on Drive.")

    folders = {}
    for folder in drive_children(session, gallery_id):
        if folder["mimeType"] == "application/vnd.google-apps.folder":
            files = [
                (file["name"], file["id"], int(file.get("size", 0)))
                for file in drive_children(session, folder["id"])
                if Path(file["name"]).suffix.casefold() in IMAGES
            ]
            if files:
                folders[folder["id"]] = (folder["name"], files)

    def download(file_id):
        return get(session, f"{DRIVE}/{file_id}", {"alt": "media", "supportsAllDrives": "true"}).content

    return rows, folders, download


def local_photos(directory):
    folders = {}
    if directory:
        for folder in directory.iterdir():
            if folder.is_dir():
                files = [(file.name, file, file.stat().st_size) for file in folder.iterdir()
                         if file.is_file() and file.suffix.casefold() in IMAGES]
                if files:
                    folders[folder.name] = (folder.name, files)
    return folders


def date_value(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return date(1899, 12, 30) + timedelta(days=int(value))
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError("Invalid date.")


def species_name(value):
    name = re.sub(r"\s+hummingbird$", "", str(value or "").strip(), flags=re.I).replace("’", "'")
    if not re.fullmatch(r"[A-Za-z][A-Za-z '\-]{1,48}", name):
        raise ValueError("Invalid species field.")
    if re.fullmatch(r"[A-Z]{4}", name) and name not in CODES:
        raise ValueError("Unknown species code.")
    return CODES.get(name.upper(), name.capitalize())


def parse_rows(rows, counties):
    if not rows:
        raise ValueError("The wintering hummingbird tab is empty.")
    header = [normalize(value) for value in rows[0]]
    indexes = {name: header.index(name) for name in (*FIELDS, "photofolder") if name in header}
    if not set(FIELDS) <= indexes.keys():
        raise ValueError("The tab must have Species, County, Date, Age, and Sex columns.")
    county_names = {name.casefold(): name for name in counties}
    for number, row in enumerate(rows[1:], 2):
        def value(name):
            index = indexes.get(name, len(row))
            return row[index] if index < len(row) else None
        if not any(value(key) is not None and str(value(key)).strip() for key in FIELDS):
            continue
        try:
            bird_date = date_value(value("date"))
            start = bird_date.year - (bird_date.month < 8)
            name = re.sub(r"\s+county$", "", str(value("county") or "").strip(), flags=re.I)
            county = county_names[name.casefold()]
            age = str(value("age") or "U").strip().upper()
            sex = str(value("sex") or "U").strip().upper()
            sex = {"MALE": "M", "FEMALE": "F", "UNKNOWN": "U"}.get(sex, sex)
            if age not in {"HY", "AHY", "SY", "ASY", "U"} or sex not in {"M", "F", "U"}:
                raise ValueError("Unrecognized age or sex code.")
            record = {"species": species_name(value("species")), "county": county,
                      "date": bird_date.isoformat(), "age": age, "sex": sex,
                      "season": f"{start}–{start + 1}", "photos": [], "story": ""}
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError(f"Review species, Texas county, date, age and sex on row {number}.") from None
        yield record, str(value("photofolder") or "").strip(), number


def record_key(bird):
    return tuple(bird[field].casefold() for field in FIELDS)


def photo_key(bird):
    return tuple(bird[key].casefold() for key in ("species", "date", "age", "sex"))


def folder_key(name):
    match = PHOTO_NAME.fullmatch(name)
    if match is None:
        return None
    species, month, day, year, age, sex = match.groups()
    try:
        return (species_name(species).casefold(), date(int(year), int(month), int(day)).isoformat(),
                age.casefold(), sex.casefold())
    except ValueError:
        return None


def render_photo(data, suffix):
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Photo exceeds 32 MB.")
    if suffix in {".heic", ".heif"}:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    with Image.open(BytesIO(data)) as photo:
        profile = photo.info.get("icc_profile")
        image = ImageOps.exif_transpose(photo).convert("RGB")
        if profile:  # Phone photos use a wide-gamut profile; convert so colors survive stripping it.
            image = ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(BytesIO(profile)),
                                              ImageCms.createProfile("sRGB"))
        image.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
        image.info.clear()
        result = BytesIO()
        image.save(result, "WEBP", quality=85)
    return result.getvalue()


def sync(root, rows, folders, read_photo, allow_edits=False):
    assets = root / "assets/hummingbirds"
    counties = json.loads((DATA / "texas-county-centers.json").read_text())
    source = (assets / "records.js").read_text()
    raw, sep, tail = source.partition("const hummingbirdCounties")
    if not sep or not raw.strip().startswith("const hummingbirdRecords ="):
        raise ValueError("The website records.js format has changed.")
    previous = json.loads(raw.partition("=")[2].strip().removesuffix(";"))
    known = defaultdict(deque)
    for bird in previous:
        known[record_key(bird)].append(bird)

    entries = list(parse_rows(rows, counties))
    if not entries:
        raise ValueError("The wintering hummingbird tab is empty.")
    duplicates = Counter(photo_key(bird) for bird, _, _ in entries)
    matched = []
    for bird, folder, row in entries:
        old = known[record_key(bird)]
        if old:
            bird["photos"] = list(old[0]["photos"])
            bird["story"] = old.popleft().get("story", "")
        matched.append((bird, folder, row))
    unmatched = [bird for birds in known.values() for bird in birds]
    if unmatched:
        print("Published records with no exact match in the log:")
        for bird in unmatched:
            print("  " + ", ".join(bird[field] for field in FIELDS) + f" ({len(bird['photos'])} photos)")
        if not allow_edits:
            raise ValueError("The log differs from previously published records. If you corrected or removed those "
                             "rows on purpose, run again with 'Allow edited or removed birds' checked.")

    by_key = defaultdict(list)
    for folder_id, (name, files) in folders.items():
        key = folder_key(name)
        if key is not None:
            by_key[key].append(folder_id)
    used_folders = set()
    photo_updates = {}
    for bird, explicit, row in matched:
        if explicit:
            match = re.fullmatch(r"https://drive\.google\.com/drive/(?:u/\d+/)?folders/([\w-]+)(?:\?.*)?", explicit)
            target = match[1] if match else explicit
            candidates = [i for i, (name, _) in folders.items() if target in (i, name)]
        elif duplicates[photo_key(bird)] == 1:
            candidates = by_key[photo_key(bird)]
        else:
            if by_key[photo_key(bird)] and not bird["photos"]:
                print(f"Row {row}: photo match is ambiguous. Add the Photo folder link or exact name.")
            continue
        if len(candidates) != 1:
            if candidates or explicit:
                print(f"Row {row}: photo folder could not be matched uniquely.")
            continue
        folder_id = candidates[0]
        if folder_id in used_folders:
            raise ValueError(f"The same photo folder was specified for multiple birds (row {row}).")
        used_folders.add(folder_id)
        # Preserve the original galleries, which use a different conversion and cover-photo order.
        if bird["photos"] and not explicit and not any(p.startswith("sync-") for p in bird["photos"]):
            continue
        files = sorted(folders[folder_id][1], key=lambda f: (
            not f[0].casefold().startswith(("cover", "face")), f[0].casefold()
        ))
        for filename, reference, size in files:
            if size > MAX_IMAGE_BYTES:
                raise ValueError(f"A photo on row {row} exceeds 32 MB.")
            data = render_photo(read_photo(reference), Path(filename).suffix.casefold())
            public = "sync-" + sha256(data).hexdigest()[:24] + ".webp"
            if public not in bird["photos"]:
                bird["photos"].append(public)
            if not (assets / public).is_file():
                photo_updates[public] = data

    map_svg = ElementTree.fromstring((assets / "texas-counties.svg").read_text())
    rect = map_svg.find("{*}rect")
    land = map_svg.find("{*}g")
    style = (rect.attrib["fill"], land.attrib["fill"], land.attrib["stroke"])
    if any(not re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", color) for color in style):
        raise ValueError("The county map styling has changed.")
    new_map = (DATA / "texas-map-template.svg").read_text()
    for token, color in zip(("MAP_BACKGROUND", "COUNTY_FILL", "COUNTY_STROKE"), style):
        new_map = new_map.replace(token, color)
    records = [bird for bird, _, _ in matched]
    page_path = assets / "page.js"
    page = page_path.read_text()
    if any(bird["sex"] == "U" for bird in records):
        old = 'bird.sex === "M" ? "Male" : "Female"'
        replacement = '({ M: "Male", F: "Female", U: "Unknown sex" })[bird.sex] || "Unknown sex"'
        if old not in page and replacement not in page:
            raise ValueError("The site's sex-label code changed. Review unknown-sex display.")
        page_path.write_text(page.replace(old, replacement))
    html_path = root / "wintering-hummingbirds.html"
    html = html_path.read_text()
    updated_html = html.replace(
        'alt="County boundaries in central and eastern Texas"',
        'alt="County boundaries across Texas"',
    ).replace(
        "The current log includes five species: Allen’s, Black-chinned, Broad-tailed, Ruby-throated, and Rufous Hummingbirds. The gallery shows which counties and dates each species was recorded in.",
        "Use the Species filter to see which hummingbirds are in the log. The gallery shows the county and date for each record.",
    )
    if updated_html != html:
        html_path.write_text(updated_html)
    for filename, data in photo_updates.items():
        (assets / filename).write_bytes(data)
    (assets / "texas-counties.svg").write_text(new_map)
    (assets / "records.js").write_text(
        "const hummingbirdRecords = " + json.dumps(records, indent=2, ensure_ascii=True)
        + ";\n\nconst hummingbirdCounties = " + json.dumps(counties, indent=2, ensure_ascii=True) + ";\n"
    )
    print(f"Prepared {len(records)} records across {len({r['county'] for r in records})} counties "
          f"and {len(photo_updates)} new public photo files.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", type=Path, default=DATA.parent)
    parser.add_argument("--workbook", type=Path, help="Test locally using an XLSX export.")
    parser.add_argument("--photos", type=Path, help="Optional extracted local gallery for an XLSX test.")
    parser.add_argument("--allow-edits", action="store_true",
                        help="Publish even if existing records were edited or removed in the log.")
    args = parser.parse_args()
    if args.workbook:
        rows = excel_rows(args.workbook)
        folders = local_photos(args.photos)
        read_photo = Path.read_bytes
    else:
        rows, folders, read_photo = google_inputs()
    sync(args.site, rows, folders, read_photo,
         args.allow_edits or os.environ.get("ALLOW_EDITS") == "true")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as error:
        raise SystemExit(str(error)) from None
