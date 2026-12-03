-- 爱奇艺热度采集：MySQL 8.0 表结构
-- 设计目标：按天存快照，支持趋势查询、排名变化、多平台扩展
-- 字符集统一 utf8mb4，避免标题里的 emoji 写入失败

CREATE TABLE IF NOT EXISTS crawl_batch (
    batch_id       VARCHAR(40)  NOT NULL COMMENT '批次 ID，如 iqiyi-20261203-0900',
    platform       VARCHAR(20)  NOT NULL COMMENT '平台：iqiyi / bilibili / douyin',
    started_at     DATETIME     NOT NULL COMMENT '开始时间',
    finished_at    DATETIME     NULL     COMMENT '结束时间',
    total_items    INT          NOT NULL DEFAULT 0 COMMENT '计划条数',
    success_items  INT          NOT NULL DEFAULT 0 COMMENT '成功条数',
    status         VARCHAR(16)  NOT NULL DEFAULT 'running' COMMENT 'running/success/failed',
    error_message  VARCHAR(1000) NULL    COMMENT '失败原因',
    PRIMARY KEY (batch_id),
    KEY idx_platform_date (platform, started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='采集批次';

CREATE TABLE IF NOT EXISTS video_heat_snapshot (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    platform        VARCHAR(20)  NOT NULL COMMENT '平台',
    batch_id        VARCHAR(40)  NOT NULL COMMENT '所属批次',
    crawl_date      DATE         NOT NULL COMMENT '采集日期，用于按天去重',
    crawl_time      DATETIME     NOT NULL COMMENT '精确采集时间',
    video_id        VARCHAR(64)  NOT NULL COMMENT '平台内视频 ID',
    title           VARCHAR(255) NOT NULL COMMENT '标题',
    description     VARCHAR(1000) NULL    COMMENT '简介',
    page_url        VARCHAR(512) NULL    COMMENT '详情页 URL',
    cover_url       VARCHAR(512) NULL    COMMENT '封面图 URL',
    module          VARCHAR(64)  NULL    COMMENT '首页模块',
    list_rank       INT          NULL    COMMENT '首页排位',
    heat_rank       INT          NULL    COMMENT '热度排名',
    prev_rank       INT          NULL    COMMENT '上次排名',
    rank_change     INT          NULL    COMMENT '名次变化，正数=上升',
    hot_score       INT          NULL    COMMENT '平台官方热度值',
    hot_score_level TINYINT      NULL    COMMENT '热度等级',
    play_count      BIGINT       NULL    COMMENT '播放量',
    like_count      BIGINT       NULL    COMMENT '点赞量',
    favorite_count  BIGINT       NULL    COMMENT '收藏量',
    comment_count   BIGINT       NULL    COMMENT '评论量',
    discuss_count   BIGINT       NULL    COMMENT '讨论数',
    danmaku_count   BIGINT       NULL    COMMENT '弹幕量',
    rating          DECIMAL(3,1) NULL    COMMENT '评分 0-10',
    social_rating   DECIMAL(3,1) NULL    COMMENT '社交评分',
    publish_date    DATE         NULL    COMMENT '发布时间',
    age_days        INT          NULL    COMMENT '发布距今天数',
    year            SMALLINT     NULL    COMMENT '年份',
    tags            VARCHAR(512) NULL    COMMENT '标签，分号分隔',
    duration_min    DECIMAL(6,1) NULL    COMMENT '时长（分钟）',
    is_vip          TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否会员内容',
    heat_index      DECIMAL(6,2) NULL    COMMENT '本项目计算的热度指数',
    data_coverage   DECIMAL(3,2) NULL    COMMENT '数据完整度 0-1',
    confidence      VARCHAR(8)   NULL    COMMENT '置信度：高/中/低',
    detail_status   VARCHAR(24)  NULL    COMMENT '详情页补采状态',
    raw_json        JSON         NULL    COMMENT '原始接口数据，便于回溯',
    created_at      TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_platform_video_date (platform, video_id, crawl_date),
    KEY idx_date_rank (crawl_date, heat_rank),
    KEY idx_heat_index (crawl_date, heat_index),
    KEY idx_video_trend (platform, video_id, crawl_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='每日热度快照';

-- 写入示例（MySQL 8.0.19+ 推荐别名写法）
-- INSERT INTO video_heat_snapshot
--     (platform, batch_id, crawl_date, crawl_time, video_id, title, hot_score, heat_index)
-- VALUES
--     ('iqiyi', 'iqiyi-20261203-0900', '2026-12-03', NOW(), '1ewmjgivkm4', '两京十五日', 9375, 34.15)
-- AS new
-- ON DUPLICATE KEY UPDATE
--     batch_id   = new.batch_id,
--     crawl_time = new.crawl_time,
--     hot_score  = new.hot_score,
--     heat_index = new.heat_index;

-- 常用查询：某视频近 30 天热度趋势
-- SELECT crawl_date, hot_score, heat_index, heat_rank
-- FROM video_heat_snapshot
-- WHERE platform = 'iqiyi' AND video_id = '1ewmjgivkm4'
--   AND crawl_date >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
-- ORDER BY crawl_date;
