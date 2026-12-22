# 笔趣阁小说下载器（bqgnovels.com）

一个命令行小说下载工具，支持搜索、按 bookId 下载整本小说并保存为 UTF-8 TXT。

> 本项目是在 [eowu/biqu-novel](https://github.com/eowu/biqu-novel) 的思路基础上，
> 针对新版站点（Nuxt 前端）重写接口适配的版本。旧域名 `qu02.cc` 已失效。

## 功能

- 按书名搜索小说
- 按 bookId 下载整本小说，多线程并发抓取章节
- 自动清洗正文 HTML 标签（`<br>`、`&nbsp;`、注释等）
- 断点续传：中断后重新运行会自动跳过已下载章节
- 失败章节自动重试

## 安装

```bash
pip install -r requirements.txt
```

仅依赖 `requests`，Python 3.9+。

## 用法

```bash
# 1. 搜索书名，拿到 bookId
python biqu_downloader.py --search 诡秘之主

# 2. 按 bookId 下载（可一次传多个）
python biqu_downloader.py 49936 50049

# 3. 不传参数：下载脚本里 BOOKS 列表的默认书目
python biqu_downloader.py

# 4. 指定保存目录 / 并发数
python biqu_downloader.py -o D:\novels -w 8 49936
```

下载完成后输出到 `bookstore/` 目录，文件名格式为 `书名___作者.txt`。

## 站点接口说明

| 用途 | 接口 | 参数 |
| --- | --- | --- |
| 搜索 | `/api/query/search` | `keyword`、`size` |
| 目录 | `/api/query/get_book_list` | `bookId`、`page`、`size` |
| 正文 | `/api/query/get_book_text` | `bookId`、`id`（即 chapter_id） |

接口返回 JSON，`code == 200` 表示成功。

## 目录结构

```
biqu-novel-downloader/
├── biqu_downloader.py   # 主程序
├── requirements.txt
├── README.md
└── .gitignore
```

## 免责声明

本项目仅供学习 Python 爬虫与接口适配技术使用，请勿用于任何商业用途。
请支持正版，遵守相关法律法规；使用本工具产生的任何责任由使用者自行承担。
