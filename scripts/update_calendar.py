
import csv
import io
import json
import re
import sys
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin
from urllib.request import Request, urlopen

DATASET_URL = "https://data.gov.tw/dataset/14718"
OUTPUT_FILE = Path("calendar-data.json")


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def download(url):
    request = Request(
        url,
        headers={"User-Agent": "GreenSkyMountainCalendar/1.0"}
    )
    with urlopen(request, timeout=40) as response:
        return response.read()


def find_latest_csv():
    page = download(DATASET_URL).decode("utf-8", errors="replace")

    parser = LinkParser()
    parser.feed(page)

    candidates = []

    for href in parser.links:
        decoded = unquote(href)

        if ".csv" not in decoded.lower():
            continue

        if "google" in decoded.lower():
            continue

        match = re.search(
            r"(\d{2,3})年中華民國政府行政機關辦公日曆表",
            decoded
        )

        if not match:
            continue

        roc_year = int(match.group(1))
        candidates.append((roc_year, urljoin(DATASET_URL, href)))

    if not candidates:
        raise RuntimeError("找不到官方年度 CSV，保留原有資料。")

    candidates.sort(key=lambda item: item[0], reverse=True)

    roc_year, csv_url = candidates[0]
    print(f"找到官方最新年度：民國 {roc_year} 年")

    return roc_year + 1911, csv_url


def parse_date(value):
    value = value.strip().strip('"')

    formats = [
        "%Y/%m/%d",
        "%Y-%m-%d",
        "%Y%m%d",
        "%Y年%m月%d日"
    ]

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass

    raise ValueError(f"無法辨識日期：{value}")


def find_column(headers, candidates):
    normalized = {
        str(header).strip().replace("\ufeff", "").lower(): header
        for header in headers
    }

    for candidate in candidates:
        key = candidate.lower()
        if key in normalized:
            return normalized[key]

    raise RuntimeError(
        f"官方 CSV 缺少必要欄位：{candidates}"
    )


def convert_csv(content, target_year):
    decoded = None

    for encoding in ("utf-8-sig", "cp950", "big5"):
        try:
            decoded = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue

    if decoded is None:
        raise RuntimeError("CSV 編碼無法辨識。")

    sample = decoded[:4096]

    try:
        dialect = csv.Sniffer().sniff(sample)
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(
        io.StringIO(decoded),
        dialect=dialect
    )

    if not reader.fieldnames:
        raise RuntimeError("CSV 沒有欄位標題。")

    date_col = find_column(
        reader.fieldnames,
        ["西元日期", "date", "Date"]
    )

    holiday_col = find_column(
        reader.fieldnames,
        ["是否放假", "Holiday", "isholiday"]
    )

    note_col = find_column(
        reader.fieldnames,
        ["備註", "description", "Description"]
    )

    result = {}

    for row in reader:
        day = parse_date(row[date_col])

        if day.year != target_year:
            continue

        status = str(row[holiday_col]).strip()
        note = str(row.get(note_col) or "").strip()

        if status == "0":
            day_type = "work"
            name = note or "上班日"
        elif status == "2":
            day_type = "holiday"
            name = note or "放假日"
        else:
            raise RuntimeError(
                f"{day} 的放假欄位值異常：{status}"
            )

        key = day.isoformat()

        if key in result:
            raise RuntimeError(f"日期重複：{key}")

        result[key] = {
            "type": day_type,
            "name": name
        }

    expected = (
        366 if date(target_year, 12, 31).timetuple().tm_yday == 366
        else 365
    )

    if len(result) != expected:
        raise RuntimeError(
            f"{target_year} 年資料只有 {len(result)} 天，"
            f"預期 {expected} 天，停止更新以保護原資料。"
        )

    if not any(v["type"] == "work" for v in result.values()):
        raise RuntimeError("找不到上班日資料。")

    if not any(v["type"] == "holiday" for v in result.values()):
        raise RuntimeError("找不到放假日資料。")

    return result


def main():
    year, csv_url = find_latest_csv()

    print("下載官方 CSV...")
    content = download(csv_url)

    print("整理每日上班及放假資料...")
    new_dates = convert_csv(content, year)

    if OUTPUT_FILE.exists():
        with OUTPUT_FILE.open("r", encoding="utf-8") as file:
            existing = json.load(file)
    else:
        existing = {"dates": {}}

    if not isinstance(existing, dict):
        raise RuntimeError("原有 JSON 格式錯誤。")

    if not isinstance(existing.get("dates"), dict):
        raise RuntimeError("原有 dates 資料格式錯誤。")

    existing["dates"].update(new_dates)

    temporary_file = OUTPUT_FILE.with_suffix(".tmp")

    with temporary_file.open("w", encoding="utf-8") as file:
        json.dump(
            existing,
            file,
            ensure_ascii=False,
            indent=2
        )
        file.write("\n")

    temporary_file.replace(OUTPUT_FILE)

    print(
        f"成功更新 {year} 年，共 {len(new_dates)} 天。"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"更新失敗：{error}", file=sys.stderr)
        sys.exit(1)
