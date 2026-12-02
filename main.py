
import requests
import re
import time
import html
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from urllib.parse import urljoin

BASE = "https://www.newsweekjapan.jp"
CATEGORY = BASE + "/list/stories/world"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"
}

JST = timezone(timedelta(hours=9))


def get_soup(url):
    response = requests.get(
        url, headers=HEADERS, timeout=30
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding
    return BeautifulSoup(response.text, "html.parser")


def clean_text(value):
    if not value:
        return ""
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def get_meta(soup, names):
    for name in names:
        tag = soup.find("meta", attrs={"property": name})
        if not tag:
            tag = soup.find("meta", attrs={"name": name})
        if tag:
            value = clean_text(tag.get("content", ""))
            if value:
                return value
    return ""


def collect_articles():
    articles = []
    seen = set()

    for page in range(5):
        url = CATEGORY if page == 0 else f"{CATEGORY}?page={page}"

        print(f"读取栏目第 {page + 1} 页...")
        try:
            soup = get_soup(url)
        except Exception as e:
            print("栏目读取失败：", e)
            continue

        found = 0

        for a in soup.find_all("a", href=True):
            href = a["href"]

            if not re.search(r"/articles/-/\d+", href):
                continue

            link = urljoin(BASE, href).split("#")[0]

            if link in seen:
                continue

            title = clean_text(a.get_text(" ", strip=True))

            if not title:
                continue

            seen.add(link)
            articles.append({
                "url": link,
                "title": title
            })
            found += 1

        print(f"本页找到 {found} 篇文章")

        if found == 0:
            break

        time.sleep(1)

    return articles[:60]


def extract_date(soup):
    for tag in soup.find_all("meta"):
        key = (
            tag.get("property", "")
            + tag.get("name", "")
        ).lower()

        if any(x in key for x in [
            "published_time", "datepublished"
        ]):
            value = tag.get("content", "")
            if value:
                try:
                    dt = datetime.fromisoformat(
                        value.replace("Z", "+00:00")
                    )
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=JST)
                    return dt
                except ValueError:
                    pass

    time_tag = soup.find("time")
    if time_tag:
        value = time_tag.get("datetime", "")
        if value:
            try:
                dt = datetime.fromisoformat(
                    value.replace("Z", "+00:00")
                )
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=JST)
                return dt
            except ValueError:
                pass

        value = clean_text(time_tag.get_text())
        match = re.search(
            r"(\d{4})年(\d{1,2})月(\d{1,2})日"
            r"(?:.*?(\d{1,2})時(\d{1,2})分)?",
            value
        )
        if match:
            y, m, d, h, minute = match.groups()
            return datetime(
                int(y), int(m), int(d),
                int(h or 0), int(minute or 0),
                tzinfo=JST
            )

    return datetime.now(JST)


def extract_author(soup):
    author = get_meta(
        soup,
        ["author", "article:author"]
    )

    if author:
        return author

    for tag in soup.find_all("a", href=True):
        text = clean_text(tag.get_text())
        if any(x in tag["href"] for x in [
            "/writers/", "/author/"
        ]):
            if text:
                return text

    return ""


def extract_body_summary(soup, title):
    selectors = [
        "article",
        ".article-body",
        ".articleBody",
        ".article_detail",
        ".article-detail",
        ".story-body",
        ".entry-content",
        "main"
    ]

    paragraphs = []

    for selector in selectors:
        container = soup.select_one(selector)
        if not container:
            continue

        for p in container.find_all("p"):
            text = clean_text(p.get_text(" ", strip=True))

            if len(text) < 20:
                continue

            if text == title:
                continue

            if any(x in text for x in [
                "続きを読むには会員登録",
                "ログインが必要",
                "会員登録が必要",
                "広告",
                "関連記事",
                "この記事をシェア",
                "メールアドレスとパスワード"
            ]):
                continue

            paragraphs.append(text)

        if paragraphs:
            break

    # 从正文多个段落选取内容，避免只截取一句话
    sentences = []

    for paragraph in paragraphs:
        parts = re.split(
            r"(?<=[。！？])\s*",
            paragraph
        )
        for part in parts:
            part = clean_text(part)
            if len(part) >= 15:
                sentences.append(part)

    selected = []
    total = 0

    for sentence in sentences:
        if sentence in selected:
            continue

        selected.append(sentence)
        total += len(sentence)

        if total >= 260 or len(selected) >= 4:
            break

    return "".join(selected)[:500]


def extract_summary(soup, title):
    # 第一优先：网页原有摘要
    candidates = [
        get_meta(soup, ["og:description"]),
        get_meta(soup, ["description"]),
        get_meta(soup, ["twitter:description"])
    ]

    for summary in candidates:
        summary = clean_text(summary)

        if (
            summary
            and summary != title
            and len(summary) >= 20
            and "続きを読むには" not in summary
            and "会員登録が必要" not in summary
        ):
            return summary[:600]

    # 第二优先：从正文多个句子提取内容
    return extract_body_summary(soup, title)


def get_article(item):
    print("处理：", item["title"][:45])

    try:
        soup = get_soup(item["url"])

        h1 = soup.find("h1")
        if h1:
            item["title"] = clean_text(
                h1.get_text(" ", strip=True)
            )

        item["summary"] = extract_summary(
            soup, item["title"]
        )

        item["author"] = extract_author(soup)
        item["date"] = extract_date(soup)

        image = get_meta(
            soup, ["og:image", "twitter:image"]
        )
        item["image"] = image

        if not item["summary"]:
            item["summary"] = item["title"]

        return item

    except Exception as e:
        print("文章读取失败：", e)
        item["summary"] = item["title"]
        item["date"] = datetime.now(JST)
        item["author"] = ""
        item["image"] = ""
        return item


def build_rss(items):
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")

    ET.SubElement(channel, "title").text = (
        "Newsweek Japan - ワールド"
    )
    ET.SubElement(channel, "link").text = CATEGORY
    ET.SubElement(channel, "description").text = (
        "ニューズウィーク日本版 ワールド最新記事"
    )
    ET.SubElement(channel, "language").text = "ja"

    for item in items:
        node = ET.SubElement(channel, "item")

        ET.SubElement(node, "title").text = item["title"]
        ET.SubElement(node, "link").text = item["url"]
        ET.SubElement(node, "guid", isPermaLink="true").text = (
            item["url"]
        )

        ET.SubElement(node, "description").text = (
            item["summary"]
        )

        if item.get("author"):
            ET.SubElement(node, "author").text = (
                item["author"]
            )

        dt = item.get("date", datetime.now(JST))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)

        ET.SubElement(node, "pubDate").text = (
            format_datetime(dt.astimezone(timezone.utc))
        )

        if item.get("image"):
            ET.SubElement(
                node,
                "{http://search.yahoo.com/mrss/}thumbnail",
                url=item["image"]
            )

    ET.register_namespace(
        "media",
        "http://search.yahoo.com/mrss/"
    )

    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")

    tree.write(
        "feed.xml",
        encoding="utf-8",
        xml_declaration=True
    )


def main():
    articles = collect_articles()

    if not articles:
        raise RuntimeError(
            "没有找到ワールド栏目文章，请检查网页结构"
        )

    print(f"\n共找到 {len(articles)} 篇文章")

    results = []

    for index, item in enumerate(articles, 1):
        print(f"\n[{index}/{len(articles)}]")
        results.append(get_article(item))
        time.sleep(1)

    build_rss(results)

    print("\nRSS生成成功！")
    print("共生成", len(results), "篇新闻")


if __name__ == "__main__":
    main()
