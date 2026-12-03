# 爱奇艺首页热度指数采集

采集爱奇艺首页推荐流中的视频卡片（默认 100 条），对缺少指标的条目补采详情页，计算综合热度指数，输出 Excel 可直接打开的 CSV 和每日 Top 10 日报。

## 运行

首次使用：

```bash
pip install -r requirements.txt
python -m playwright install chromium
copy config.example.json config.json   # 然后按需填写邮箱等配置
```

| 场景 | 方式 |
|---|---|
| 单条 URL 抓热度（面试题） | `python video_heat.py <url>` |
| 手动跑一次 | 双击 `采集.bat` |
| 定时跑（已配置） | 每天 09:00 自动执行 `daily_collect.bat` |
| 命令行 | `python iqiyi_home.py` |
| 只测试解析、不联网 | `python iqiyi_home.py --dry-run` |
| 不补采详情页 | `python iqiyi_home.py --no-detail` |
| 忽略当天缓存重采详情 | `python iqiyi_home.py --refresh-details` |
| 导入 MySQL | `python storage_mysql.py --init-db`（首次）/ `python storage_mysql.py` |
| 只检查 MySQL 映射 | `python storage_mysql.py --dry-run` |

完整一次约 **5~7 分钟**（首页约 20 秒 + 详情页约 70 条 × 3~5 秒）。

详细的方案说明、技术原理和面试讲解见 [`docs/面试讲解.md`](docs/面试讲解.md)。

## 输出

每次运行在 `output/` 下生成：

| 文件 | 内容 |
|---|---|
| `iqiyi_首页_YYYYMMDD_HHMMSS.csv` | 业务数据（utf-8-sig，Excel 双击不乱码） |
| `iqiyi_首页_YYYYMMDD_HHMMSS.jsonl` | 每条视频的原始接口数据 + 来源接口 URL，用于回溯 |
| `日报_YYYYMMDD.md` / `.html` | 当日 Top 10 摘要（邮件正文用 HTML 版） |
| `.detail_cache_YYYYMMDD.json` | 当天详情页缓存，中断可续跑 |

## 字段说明

| 列 | 说明 |
|---|---|
| 列表排名 | 在本次采集结果中的顺序（近似首页位置） |
| 热度排名 / 昨日排名 / 排名变化 | 综合热度排名，以及与上一次采集相比的名次变化（正数=上升） |
| 模块 | 卡片所在首页模块（focus / waterfall / hot_recommend 等） |
| 热度值 | 爱奇艺官方热度值；卡片没有时从详情页补采 |
| 播放量 | 仅短视频类卡片公开，长视频/会员内容通常为 0 |
| 讨论数 | 详情页"讨论"Tab 的数量（如 90.9w） |
| 点赞量 / 收藏量 / 评论量 / 弹幕量 | 爱奇艺不公开，保留空列以兼容后续平台 |
| 评分 | 爱奇艺评分（recom_score 或 sns_score） |
| 发布时间 / 发布天数 | 由接口的 qiyiPublishDate 或 showDate 得到 |
| 热度指数 | 0~100，见下方公式 |
| 数据完整度 / 置信度 | 实际参与计算的指标权重占比；≥0.8 高、≥0.5 中、其余低 |
| 详情页采集 | 成功 / 页面不可用 / 无数据 / 失败 / 已有热度值 / 跳过 / 未启用 |

## 热度指数公式

```
heat_index = 100 × (Σ wᵢ·normᵢ / Σ wᵢ) × 时间衰减 × 数据完整度
```

- 计数类指标先 `log1p` 再在本批次内 min-max 归一化
- 时间衰减：`0.5^(发布天数 / 14)`，最低 0.3
- 数据完整度直接乘入，只有排名信号的条目不会虚高
- 默认权重：热度值 0.55、播放量 0.20、评分 0.15、列表排名 0.10

**注意**：指数是本批次内的相对值，用于当天排序和选题参考；跨天比较请看同一条视频的指数变化。

## 数据口径与限制

1. **只采首页有限样本**，默认 100 条，不是爱奇艺全站数据
2. 点赞/收藏爱奇艺网页端不公开，对应列为空
3. 详情页补采只针对缺热度值的条目，短视频模块跳过（已有播放量）
4. 使用固定浏览器配置 `.browser-profile/`，保持设备 ID 和 Cookie 不变，推荐流跨次运行可比较
5. 采集无需登录；请保持每天同一时间、同一身份运行，不要用个人账号高频访问

## 配置

`config.json`：

| 项 | 默认 | 说明 |
|---|---|---|
| target_count | 100 | 输出条数 |
| max_scrolls | 25 | 最多滚动次数 |
| wait_ms | 1500 | 每次滚动等待毫秒 |
| headless | true | 无头模式；调试时可改 false 看浏览器 |
| user_data_dir | .browser-profile | 固定浏览器身份 |
| proxy.server | 空 | 可选代理，如 `http://1.2.3.4:8080`，便于接代理池 |
| heat.weights | 见上 | 指标权重 |
| heat.half_life_days | 14 | 时间衰减半衰期 |
| heat.recency_floor | 0.3 | 时间衰减下限 |
| detail.enabled | true | 是否补采详情页 |
| detail.timeout_ms | 4000 | 单页等待热度值的上限 |
| detail.delay_ms | 700 | 详情页之间的间隔 |
| detail.skip_modules | ["pca_recommend_short"] | 跳过补采的模块 |
| notify.wecom_webhook | 空 | 企业微信群机器人地址；为空则只写日报文件 |
| notify.top_n | 10 | 日报条数 |
| database.enabled | false | 是否在采集后写入 MySQL |
| database.host / port / user / password / database | 127.0.0.1 / 3306 / root / 空 / iqiyi_heat | MySQL 连接信息 |

## 写入 MySQL

1. 在 `config.json` 的 `database` 里填连接信息，并把 `enabled` 设为 `true`
2. 首次建库建表：

```bash
python storage_mysql.py --init-db
```

3. 之后运行 `iqiyi_home.py` 会自动导库；也可以单独导入：

```bash
python storage_mysql.py                          # 导入最新 CSV
python storage_mysql.py --csv output/xxx.csv     # 指定文件
python storage_mysql.py --dry-run                # 只看字段映射和 SQL
```

表结构见 [`docs/schema.sql`](docs/schema.sql)。唯一键 `(platform, video_id, crawl_date)` 保证重复导入幂等，重跑不会产生重复行。

## 定时任务

已注册 Windows 任务计划程序：

- 任务名：`iQiyiHotIndex`
- 时间：每天 09:00
- 程序：`D:\zjscx\zqxcx\daily_collect.bat`
- 已设置"错过时间后尽快补跑"和"电池供电也运行"

查看 / 修改：

```
schtasks /Query /TN iQiyiHotIndex
schtasks /Delete /TN iQiyiHotIndex /F
```

电脑关机或睡眠时不会跑；唤醒后如果还在当天会补跑。

## 日报推送

目前默认走**邮件**，收件人配置在 `config.json` 的 `notify.email.to_addrs`。需要发件邮箱的 **SMTP 授权码**（不是 QQ 密码）：

1. 电脑打开 `mail.qq.com`，登录发件邮箱（`notify.email.username`）
2. 设置 → 账号 → POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV 服务 → 开启 SMTP 服务
3. 按提示短信验证，生成 16 位授权码
4. 把授权码填到 `config.json` 的 `notify.email.password`，或设置环境变量 `IQIYI_SMTP_PASSWORD`

测试邮件：

```
python notify.py --test
```

也可以换成其他发件邮箱（163、企业邮箱等），改 `notify.email` 下的 `host / port / username` 即可。

企业微信群机器人仍然支持：把 Webhook 填到 `notify.wecom_webhook`。注意是**企业微信**，不是个人微信；个人微信没有官方机器人。

所有渠道都没配置时，日报仍会生成在 `output/日报_YYYYMMDD.md` 和 `.html`。

## 文档

- [`docs/面试讲解.md`](docs/面试讲解.md) — 方案、抓取思路、技术原理、面试追问
- [`docs/岗位匹配.md`](docs/岗位匹配.md) — 针对运维/爬虫岗位的匹配分析与讲解顺序
- [`docs/运维部署.md`](docs/运维部署.md) — VPS、systemd、代理池、MySQL 落库
- [`docs/schema.sql`](docs/schema.sql) — MySQL 表结构

## 文件结构

```
config.json            配置文件（含授权码，已 gitignore）
config.example.json    配置模板
iqiyi_home.py          首页批量采集 + 详情补采 + 指数 + 输出
video_heat.py          单条 URL 抓取热度值（面试题模式）
notify.py              日报生成 + 邮件 / 企业微信推送
storage_mysql.py       CSV 导入 MySQL（建表、幂等 upsert）
采集.bat               手动运行（结束后暂停）
daily_collect.bat      定时任务用（无暂停，写 run.log）
docs/                  方案、面试、运维、SQL
tools/                 一次性探测脚本（可删除）
probe/                 探测样本（可删除，已 gitignore）
output/                结果（已 gitignore）
.browser-profile/      固定浏览器身份，勿删、勿提交
```
