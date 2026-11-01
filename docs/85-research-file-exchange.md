# 作品资料文件导入与交接

正式创作室 → 作品资料 → 导入 TXT、EPUB 或作品交接包。选择文件、核对作品名和处理范围，先预览分章及首段，再确认保存。没有调用模型，也不会写入原创事实库。正文进入现有不可变研究快照，完整工作区备份包含原件和映射；旧来源目录不被修改。

单文件上限 16 MiB，EPUB/ZIP 展开上限 64 MiB，章节上限一万。更大的 OpenNovel 已保存正文可用同页的本地书库只读交接（现有上限 64 MiB）。已核对下载器 `crates/core/src/storage.rs` 的版本上限仍为 schema 8；新版或不匹配库明确拒绝，不替其迁移。下载器当前另有未提交开发，本阶段没有修改其代码。

## TXT 与 EPUB

TXT 选择实际 UTF-8、UTF-16 或 GB18030 编码，严格解码，不悄悄替换乱码。按独立行的“第某章/回/节/卷”或 Chapter 编号保守分章；标题之前的文字保留为待核对材料，没有标题则保留全文。原件、原始字符区间及空章缺口均保存。自动分章不证明原作总章数，不能据此宣称完整。

EPUB 按包内书脊顺序读取 XHTML/HTML。保留原件、来源成员名与文字片段对应的 HTML 行列；换行和实体解码后的字符位置以研究正文为准。忽略脚本、样式等非正文，不访问外部链接、不执行脚本、不解压到磁盘。拒绝异常路径、重复成员、链接、加密、DTD/实体声明、错误 CRC、过大展开和压缩比。文件书脊完整与原作全书完整分别标记。

普通文件的身份默认依原件 SHA-256，不按同名猜测合并。需要连续更新时，作者可以指定稳定的“连续导入标识”；不同作品不要共用。每次更新仍产生新快照，保留旧结果。

## 版本化交接包

支持 JSON 内嵌文字，或 ZIP 中 `manifest.json` 加 UTF-8 正文文件。以下示例为原创受控内容：

```json
{
  "protocol": "inkrealm-source-v1",
  "platform_id": "local",
  "book_id": "original-demo",
  "title": "回信",
  "author": "作者",
  "source_url": "local:original-demo",
  "snapshot_id": "export-snapshot-a",
  "exported_at": "2026-11-01T00:00:00+00:00",
  "publication_status": "ongoing",
  "catalog_complete": false,
  "published_chapter_count": 3,
  "analysis_allowed": true,
  "remote_processing_allowed": false,
  "missing": [{"ordinal": 2, "reason": "尚未保存"}],
  "chapters": [
    {"chapter_id": "a", "ordinal": 1, "title": "第一章", "file": "text/a.txt", "sha256": "填入该章严格解码后文字的 UTF-8 SHA-256"},
    {"chapter_id": "c", "ordinal": 3, "title": "第三章", "file": "text/c.txt", "sha256": "填入该章严格解码后文字的 UTF-8 SHA-256"}
  ]
}
```

JSON 内嵌方式用 `text` 替换 `file`，二者不能同时出现。章号是原目录的一起始顺序，离散选章保留缺口。章节身份、顺序和哈希必须唯一且匹配。`catalog_complete=true` 须提供完整连续目录和准确总数，不能带缺章；连载时只表示“截至快照已发布”，不是完结全书。

导入权限取清单声明与界面选择的交集；不会通过文件自动获得模型授权。原来源地址只保存为资料，不访问网络，不复制 Cookie 或账户。文件版本不兼容、缺失字段和哈希错误会停止导入，不能转为空正文成功。

## 验证边界

本阶段验证使用受控 TXT、EPUB、交接包以及既有 OpenNovel 只读数据库夹具。原生文件选择、真实下载器长稿、安装包与文学提取效果统一在 V2/V3 开发后验收；不能用这些代码测试替代。
