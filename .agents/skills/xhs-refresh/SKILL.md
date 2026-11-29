---
name: xhs-refresh
description: 小红书笔记监控与刷数流水线：增量比对编辑时间、更新笔记内容、重建可视化网页、发布并推送。当需要刷新数据、排查刷数失败、调整刷新逻辑或修改定时任务时使用。
whenToUse: 用户要求刷新小红书笔记数据、查看刷数结果、修改抓取/构建/发布逻辑，或处理刷数失败告警。
---

# 小红书笔记监控刷数

## 这套流程是什么

服务器 `/home/ubuntu/xhs_up_supervisor` 上每小时运行一次，做四件事：

1. 拉取博主全部笔记的 `max(发布时间, 编辑时间)`，与 `data/夯夯挖宝/笔记时间清单.json` 比对，找出**新增**或**时间变化**的笔记
2. 只重新抓取这些笔记的正文、图片、评论，写回对应目录（已有目录按 `笔记ID` 匹配复用，不依赖标题）
3. 用 `tools/build_site.py` 重建 `site/index.html`（单文件，图片以 base64 内嵌、按内容哈希去重）
4. `publish.sh` 同步到 `/var/www/xhs`，再提交并推送 git

失败的告警走 Hermes 的微信通道。

## 入口

| 用途 | 命令 |
|---|---|
| 完整流水线（含重试与告警） | `/home/ubuntu/xhs_up_supervisor/tools/refresh_pipeline.sh` |
| 只刷数据 | `python3 tools/refresh.py` |
| 只重建页面 | `python3 tools/build_site.py` |
| 只发布 | `sudo ./publish.sh` |
| 只同步标题 | `python3 tools/sync_titles.py` |
| 看日志 | `tail -f logs/refresh.log` |

## 定时任务

`crontab -l` 中应有一条：

```
0 * * * * /bin/bash /home/ubuntu/xhs_up_supervisor/tools/refresh_pipeline.sh
```

脚本内部用 `flock` 防止重叠执行。

## 判断是否真的有更新

关键字段语义（容易踩坑）：

- `time`：发布时间
- `lastUpdateTime`：内容最后一次保存时间，**可能早于发布时间**（作者先写完存草稿、之后才发布）
- 只有 `lastUpdateTime > time` 才算“发布后编辑过”

所以 `最近编辑` 字段只在真正编辑后才写值，否则为空；`内容保存时间` 保留原始值。

“最近更新时间”统一取 `max(发布时间, 编辑时间)`，页面右侧变更记录的分组与筛选也用这个口径。

## 数据与构建约定

- 笔记唯一标识是 `笔记ID`（noteId），目录名 `NN_标题` 只是人类可读的别名；标题变化不会改目录名，避免打断 git 历史
- 右侧变更记录只收录**图片或文本**发生变化的提交，纯数字或纯评论变化不显示
- 站点受 HTTP Basic Auth 保护（`/etc/nginx/.htpasswd`，用户名 `xhs`）

## 抓取时间的可靠做法

笔记时间只能从**手机 UA 请求 SSR 页**得到：

```bash
curl -A "Mozilla/5.0 (iPhone; ...)" \
  "https://www.xiaohongshu.com/discovery/item/<noteId>?xsec_token=<token>&xsec_source=app_share"
```

页面里没有可解析的完整 `__INITIAL_STATE__`（含 `undefined` 字面量），必须用**括号配对**截取目标 `noteId` 所在的对象再解析，**不要**用正则取第一个 `lastUpdateTime`——页面里还有推荐位笔记。

## 失败排查顺序

1. `tail -50 logs/refresh.log` 看哪一步失败
2. MCP 是否存活：`curl -s http://127.0.0.1:18060/health`
3. 登录态是否失效：`python3 /tmp/mcp_probe.py`，未登录需扫码
4. 时间抓取为空：多为限流，退避重试即可
5. 推送微信：`python3 -m hermes_cli.main send --to weixin "test"`（venv 在 `~/.hermes/hermes-agent/venv`）

## 不要做的事

- 不要用正则从 SSR 页首个匹配处取时间
- 不要按标题匹配笔记目录
- 不要把纯数字变化算作“有更新”
- 不要在刷数期间重启 `xiaohongshu-mcp` 容器，会打断登录会话
