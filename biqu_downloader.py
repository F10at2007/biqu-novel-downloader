#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""笔趣阁（bqgnovels.com）小说下载器。

原项目 https://github.com/eowu/biqu-novel 的旧域名已失效，新版站点改为 Nuxt 前端，
接口如下：
    - 搜索: /api/query/search?keyword=&size=
    - 目录: /api/query/get_book_list?bookId=&page=&size=
    - 正文: /api/query/get_book_text?bookId=&id=<chapter_id>

用法:
    python biqu_downloader.py                     # 下载 BOOKS 里的默认书目
    python biqu_downloader.py 49936 50049         # 按 bookId 下载
    python biqu_downloader.py --search 诡秘之主    # 只搜索
    python biqu_downloader.py -o D:\\novels 49936  # 指定保存目录
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Iterable

import requests

BASE_URL = "https://www.bqgnovels.com"
HEADERS = {
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "accept": "application/json, text/plain, */*",
    "referer": BASE_URL + "/",
}
DEFAULT_WORKERS = 8
DEFAULT_OUT_DIR = "bookstore"

# 默认书目: (书名, bookId)
BOOKS: list[tuple[str, int]] = [
    ("夜的命名术", 50049),
    ("全职法师", 50760),
    ("回到过去变成猫", 35315),
    ("诡秘之主", 49936),
    ("陈二狗的妖孽人生", 37299),
    ("这游戏也太真实了", 50392),
]

_thread_local = threading.local()


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def _session() -> requests.Session:
    s = getattr(_thread_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update(HEADERS)
        _thread_local.session = s
    return s


def _reset_session() -> None:
    _thread_local.session = None


def get_json(url: str, params: dict[str, Any], timeout: int = 20, retries: int = 8) -> dict:
    """GET 一个返回 {"code": 200, ...} 的接口，失败自动重试。"""
    last_err = ""
    for attempt in range(retries):
        try:
            resp = _session().get(url, params=params, timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                if data.get("code") == 200:
                    return data
                last_err = f"code={data.get('code')} msg={data.get('msg')}"
            else:
                last_err = f"HTTP {resp.status_code}"
        except Exception as exc:  # noqa: BLE001 - 网络异常统一重试
            last_err = f"{type(exc).__name__}: {exc}"
            _reset_session()
        time.sleep(min(0.6 * (attempt + 1), 4))
    raise RuntimeError(f"请求失败 {url} {params}: {last_err}")


def search(keyword: str, size: int = 10) -> list[dict]:
    data = get_json(f"{BASE_URL}/api/query/search", {"keyword": keyword, "size": size})
    return (data.get("data") or {}).get("list") or []


def get_book_info(book_id: int) -> dict:
    data = get_json(
        f"{BASE_URL}/api/query/get_book_list",
        {"bookId": book_id, "page": 1, "size": 5000},
        timeout=30,
    )
    return data["data"]


def fetch_chapter(book_id: int, chapter_id: int) -> dict:
    data = get_json(
        f"{BASE_URL}/api/query/get_book_text",
        {"bookId": book_id, "id": chapter_id},
        timeout=20,
    )
    items = data["data"].get("text") or []
    if not items:
        raise RuntimeError("空章节")
    return items[0]


# --------------------------------------------------------------------------- #
# 文本清洗
# --------------------------------------------------------------------------- #
_TAG_RE = re.compile(r"<[^>]+>")
_BR_RE = re.compile(r"<br\s*/?>", re.I)
_SCRIPT_RE = re.compile(r"<(script|style)[\s\S]*?</\1>", re.I)
_P_RE = re.compile(r"</p\s*>", re.I)


def clean_text(raw: str) -> str:
    """把接口返回的富文本清洗成按段落换行的纯文本。"""
    text = raw or ""
    text = text.replace("<!--go-->", "").replace("<!--over-->", "")
    text = _SCRIPT_RE.sub("", text)
    text = _BR_RE.sub("\n", text)
    text = _P_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text).replace("\xa0", " ").replace("\u200b", "")

    lines: list[str] = []
    prev_blank = True
    for line in text.split("\n"):
        line = line.strip()
        if line:
            lines.append(line)
            prev_blank = False
        elif not prev_blank:
            lines.append("")
            prev_blank = True
    return "\n".join(lines).strip()


# --------------------------------------------------------------------------- #
# 断点缓存
# --------------------------------------------------------------------------- #
@dataclass
class BookTask:
    book_id: int
    title: str | None = None


class Cache:
    """每本书一个 JSONL 文件，每行一章，用于断点续传。"""

    def __init__(self, cache_dir: str):
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)

    def path(self, book_id: int) -> str:
        return os.path.join(self.cache_dir, f"{book_id}.jsonl")

    def load(self, book_id: int) -> dict[int, dict]:
        result: dict[int, dict] = {}
        path = self.path(book_id)
        if not os.path.exists(path):
            return result
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    result[int(rec["chapter_id"])] = rec
                except (ValueError, KeyError):
                    continue
        return result

    def append(self, book_id: int, rec: dict) -> None:
        with open(self.path(book_id), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def remove(self, book_id: int) -> None:
        try:
            os.remove(self.path(book_id))
        except FileNotFoundError:
            pass


# --------------------------------------------------------------------------- #
# 下载一本书
# --------------------------------------------------------------------------- #
def _download_pending(
    book_id: int,
    chapters: list[dict],
    pending: list[dict],
    done: dict[int, dict],
    cache: Cache,
    workers: int,
) -> list[dict]:
    """并发下载 pending 章节，返回仍然失败的章节列表。"""
    lock = threading.Lock()
    total = len(chapters)
    failed: list[dict] = []
    t0 = time.time()

    def job(ch: dict) -> bool:
        cid = int(ch["chapter_id"])
        last_err = ""
        for attempt in range(3):
            try:
                item = fetch_chapter(book_id, cid)
                text = clean_text(item.get("text", ""))
                if not text:
                    raise RuntimeError("正文为空")
                rec = {"chapter_id": cid, "tit": item.get("tit") or ch.get("tit"), "text": text}
                with lock:
                    cache.append(book_id, rec)
                    done[cid] = rec
                return True
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                time.sleep(1 + attempt * 1.5)
        with lock:
            failed.append(ch)
        print(f"  [失败] 第 {cid} 章 {ch.get('tit')}: {last_err}", flush=True)
        return False

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(job, ch) for ch in pending]
        for i, fut in enumerate(as_completed(futures), 1):
            fut.result()
            if i % 50 == 0 or i == len(futures):
                print(
                    f"    进度 {len(done)}/{total}  本轮 {i}/{len(pending)}  "
                    f"用时 {time.time() - t0:.0f}s",
                    flush=True,
                )
    return failed


def _write_txt(path: str, title: str, author: str, chapters: list[dict], done: dict[int, dict]) -> int:
    missing = 0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"《{title}》\n作者：{author}\n\n")
        for ch in chapters:
            cid = int(ch["chapter_id"])
            rec = done.get(cid)
            fh.write(f"\n\n{(rec or {}).get('tit') or ch.get('tit')}\n\n")
            if rec:
                fh.write(rec["text"].strip() + "\n")
            else:
                fh.write("【本章下载失败】\n")
                missing += 1
    return missing


def run_book(task: BookTask, out_dir: str, workers: int = DEFAULT_WORKERS, rounds: int = 3) -> tuple[str, int]:
    """下载一本书并写出 TXT，返回 (文件路径, 缺失章节数)。"""
    os.makedirs(out_dir, exist_ok=True)
    cache = Cache(os.path.join(out_dir, ".cache"))

    info = get_book_info(task.book_id)
    title, author, chapters = info["title"], info["author"], info["list"]
    total = len(chapters)
    print(f"\n=== 《{title}》 作者：{author} 共 {total} 章 ===", flush=True)

    done = cache.load(task.book_id)
    pending = [c for c in chapters if int(c["chapter_id"]) not in done]
    if done:
        print(f"  已有缓存 {len(done)}/{total} 章，待下载 {len(pending)} 章", flush=True)

    for round_no in range(1, rounds + 1):
        if not pending:
            break
        print(f"  第 {round_no} 轮下载 {len(pending)} 章（并发 {workers}）...", flush=True)
        _download_pending(task.book_id, chapters, pending, done, cache, workers)
        pending = [c for c in chapters if int(c["chapter_id"]) not in done]
        if pending and round_no < rounds:
            print(f"  仍缺 {len(pending)} 章，稍后重试...", flush=True)
            time.sleep(2)

    final_path = os.path.join(out_dir, f"{title}___{author}.txt")
    missing = _write_txt(final_path, title, author, chapters, done)
    size_kb = os.path.getsize(final_path) / 1024
    print(f"  [完成] 《{title}》 {total - missing}/{total} 章 -> {final_path} ({size_kb:.0f} KB)", flush=True)
    if missing:
        print(f"  [警告] 缺失 {missing} 章: {[c['chapter_id'] for c in chapters if int(c['chapter_id']) not in done][:20]}", flush=True)
    else:
        cache.remove(task.book_id)
    return final_path, missing


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _print_search(keyword: str) -> None:
    results = search(keyword, size=10)
    if not results:
        print("未找到相关小说")
        return
    for item in results:
        print(f"{item['id']}\t{item['title']}\t{item['author']}\t更新：{item.get('update_content')}")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="笔趣阁（bqgnovels.com）小说下载器")
    parser.add_argument("ids", nargs="*", type=int, help="要下载的 bookId")
    parser.add_argument("--search", "-s", help="按书名搜索，只显示结果不下载")
    parser.add_argument("--out", "-o", default=DEFAULT_OUT_DIR, help="保存目录（默认 bookstore）")
    parser.add_argument("--workers", "-w", type=int, default=DEFAULT_WORKERS, help="并发数（默认 8）")
    parser.add_argument("--rounds", type=int, default=3, help="失败章节重试轮数（默认 3）")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.search:
        _print_search(args.search)
        return 0

    tasks = [BookTask(i) for i in args.ids] if args.ids else [BookTask(bid, name) for name, bid in BOOKS]
    summary: list[tuple[str, str]] = []
    for task in tasks:
        t0 = time.time()
        label = task.title or str(task.book_id)
        try:
            path, missing = run_book(task, args.out, workers=args.workers, rounds=args.rounds)
            summary.append((label, "OK" if missing == 0 else f"缺 {missing} 章", path))
        except Exception as exc:  # noqa: BLE001
            print(f"[异常] 《{label}》 下载失败: {exc}", flush=True)
            summary.append((label, f"FAIL {exc}", ""))
        print(f"  耗时 {time.time() - t0:.0f}s", flush=True)

    print("\n===== 汇总 =====")
    for label, status, path in summary:
        print(f"{label}\t{status}\t{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
