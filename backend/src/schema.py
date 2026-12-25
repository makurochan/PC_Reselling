# -*- coding: utf-8 -*-
"""建表与轻量迁移。

启动时无条件跑一遍：``CREATE TABLE IF NOT EXISTS`` 保证新库能自建，``_ensure_column``
保证老库能补上后加的字段。没有版本号表——这个系统的演进方式是「只加不改」，
把每次新增的列写进 _MIGRATIONS 即可，跑多少次都一样。

**唯一的例外是 ``_migrate_fx_rate_direction``**：它要改动存量数据（汇率换口径），
跑第二遍就会把数据改回去，所以它自己在 app_settings 里记了一个标记来保证只跑一次。
再有这类「改数据」的迁移，照它的样子写，别塞进 _MIGRATIONS。
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from src import db, people, settings_store

log = logging.getLogger(__name__)


# ── 枚举取值（后端唯一事实来源，前端通过 /options 端点拿）────────────────── #

# 状态是**一条单线**：已购入 → 测试通过 / 测试不通过 → 回国中 → 已打包 → 已寄出 → 已打款。
# 「已打包」是装进了给买家的包裹、还没交给快递（算卖出，见 api/packages_api.py），
# 「已寄出」是发给中国买家了，「已打款」是买家付了钱，走到这里这笔生意才算完。
# 「测试不通过」是分叉终点，通常不会再往后走（卡有问题，退货或另行处理）。
#
# 「已打款」**不填售价也算处理完了**（cards.is_settled）：原来的「自用」并进了这里——
# 留着自己用的货标成已打款、售价空着，就是一笔没有收入的结清。
#
# 曾经有过的意向购入 / 待测试 / 已回国 / 转寄中 / 已签收 / 自用 六个状态已经去掉，
# 存量数据由 _migrate_simplified_statuses 换成新值。
CARD_STATUSES: List[str] = [
    "purchased",      # 已购入
    "test_passed",    # 测试通过
    "test_failed",    # 测试不通过
    "returning",      # 回国中
    "packed",         # 已打包（装进了给买家的包裹）
    "shipped",        # 已寄出（发给买家）
    "paid",           # 已打款（买家）
]

# 去掉的状态 → 并入的状态。只能往这里加，别删：老库可能隔了好几个版本才升级上来。
_RETIRED_STATUSES: Dict[str, str] = {
    "intent": "purchased",
    "pending_test": "purchased",
    "returned": "returning",
    "forwarding": "shipped",
    "received": "shipped",
    "self_use": "paid",
}

# 图片/视频分类。顺序即前端标签页顺序。
MEDIA_CATEGORIES: List[str] = [
    "appearance",  # 显卡外观
    "pcb",         # PCB 外观
    "gpu_core",    # GPU 核心
    "gpuz",        # GPU-Z
    "mods",        # mods 测试
]

# 整机设备里的部件类型。顺序即录入表单里「快捷添加」按钮的顺序。
# 内存 / 硬盘一台机器里往往有好几条，所以部件是**一台设备下的多行**，而不是设备上的字段。
DEVICE_PART_TYPES: List[str] = [
    "cpu",          # CPU
    "gpu",          # 显卡
    "ram",          # 内存
    "disk",         # 硬盘
    "motherboard",  # 主板
    "psu",          # 电源
    "cooler",       # 散热
    "case",         # 机箱
    "other",        # 其他
]

# 一台整机必然有的七类部件（机箱 / 其他不算）。库存列表据此给每台机器标「录入 x/7」、
# 按「缺哪一件」筛：一台机器少录了主板，不标出来的话账上就永远少一件可卖的货。
# 与前端 constants/parts.js 的 DEFAULT_PART_TYPES 必须一致——详情页摆的就是这七个槽位。
REQUIRED_PART_TYPES: List[str] = ["cpu", "gpu", "ram", "disk", "motherboard", "psu", "cooler"]

# 品牌 / 型号字典的分类。就是部件类型：单卡算 gpu，整机部件按自己的 part_type。
# 顺序即「品牌型号」页的标签页顺序——显卡 / CPU / 内存最常用，排在前面。
CATALOG_CATEGORIES: List[str] = [
    "gpu", "cpu", "ram", "disk", "motherboard", "psu", "cooler", "case", "other",
]

# 哪几类估预计售价 / 预计收入（见 src.catalog）。显卡与内存：别的部件价钱小、行情散，
# 估了也不准，还会让整机的「缺价」件数一直挂着。要加别的类型往这里加，前端经 /options/enums 拿
PRICED_CATEGORIES: List[str] = ["gpu", "ram"]

# 其中价钱由「型号 × 规格」两样一起决定的类型：内存的 DDR5 8GB 和 DDR5 32GB 是一个型号、
# 两个价，单挂在型号上给不出来。这些类型的规格（部件的 spec 一栏）也是字典、只能下拉选
#（catalog_specs），价格在 catalog_spec_prices 里按格子填，型号自己的 expected_price 不读。
SPEC_PRICED_CATEGORIES: List[str] = ["ram"]

# 规格字典首次灌入的内容（只在那一类还空着时灌，见 _seed_catalog_specs）。内存的规格是单条容量
CATALOG_SPEC_SEEDS: Dict[str, List[str]] = {
    "ram": ["4GB", "8GB", "16GB", "24GB", "32GB", "48GB", "64GB", "96GB", "128GB"],
}

# 首次按类型建字典时每类灌的品牌（只在那一类还空着时灌，见 _seed_catalog）。原来这份清单
# 写死在前端 constants/parts.js 里、可以现场输入清单外的值；录入改成只能下拉选之后，
# 清单就得是用户能自己增删的数据，所以搬进了字典表。一律拉丁写法，三种语言下不用翻译。
CATALOG_BRAND_SEEDS: Dict[str, List[str]] = {
    "gpu": ["ASUS", "MSI", "GIGABYTE", "ZOTAC", "PALIT", "INNO3D", "COLORFUL", "GALAX", "NVIDIA"],
    "cpu": ["Intel", "AMD"],
    "ram": ["Kingston", "Corsair", "G.SKILL", "Crucial", "ADATA", "Samsung", "SK hynix", "Micron", "TEAM"],
    "disk": ["Samsung", "Western Digital", "Seagate", "KIOXIA", "Crucial", "SanDisk", "Intel", "ADATA"],
    "motherboard": ["ASUS", "MSI", "GIGABYTE", "ASRock", "BIOSTAR", "COLORFUL"],
    "psu": ["Seasonic", "Corsair", "Super Flower", "Cooler Master", "Antec", "EVGA", "be quiet!", "Great Wall"],
    "cooler": ["Thermalright", "Noctua", "DeepCool", "Cooler Master", "Corsair", "be quiet!", "NZXT"],
    "case": ["Lian Li", "Fractal Design", "NZXT", "Cooler Master", "Corsair", "Antec", "SAMA"],
}

# 购买平台**不是枚举**，是 source_platforms 字典表（用户在系统配置里自己加）。这份清单
# 只是首次建库时的初始内容：库里存的就是这几个 key，前端对它们有中日英三套文案；
# 用户后加的平台没有文案，原样显示名字即可（见 webside 的 usePlatforms）。
# paypay（雅虎二手）是后加的：老库里没有它，从商品页导入时由 import_api 按需补进字典。
SOURCE_PLATFORM_SEEDS: List[str] = ["yahoo", "paypay", "mercari", "other"]

CURRENCIES: List[str] = ["JPY", "CNY"]

# 资金池只装日元：它模拟的是「先把人民币换成日元放在日本的账户里，再用这笔日元买卡」，
# 人民币不需要进池（rate 恒等于 1，进了池只会让 FIFO 里多一堆无意义的批次）。
POOL_CURRENCY: str = "JPY"

# 已停用：资金池改由归属人决定（cards.uses_pool），fund_source 列只留不删。
# 一张卡的采购资金从哪来。own = 自有资金（按交易日牌价折算，老逻辑）；
# pool = 从资金池扣，成本按被消耗的那几笔注资各自的汇率分段折算。
FUND_SOURCES: List[str] = ["own", "pool"]

# 资金池扣款的用途。purchase / intl_shipping 两类由卡片自动同步（跟着卡上的金额走），
# other 是手工记的池内杂项支出（手续费、代购费…），不计入任何一张卡的成本。
FUND_DRAW_CATEGORIES: List[str] = ["purchase", "intl_shipping", "other"]


# ── 表定义 ──────────────────────────────────────────────────────────────── #

_TABLES: List[Tuple[str, str]] = [
    (
        "app_settings",
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            `key`        VARCHAR(128) NOT NULL,
            `value`      TEXT NULL,
            updated_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (`key`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='除 MySQL 连接以外的全部配置：图床连接、汇率来源、系统参数'
        """,
    ),
    (
        "users",
        """
        CREATE TABLE IF NOT EXISTS users (
            id             INT UNSIGNED NOT NULL AUTO_INCREMENT,
            username       VARCHAR(64) NOT NULL,
            password_hash  VARCHAR(255) NOT NULL,
            is_active      TINYINT(1) NOT NULL DEFAULT 1,
            is_admin       TINYINT(1) NOT NULL DEFAULT 0,
            token_version  INT UNSIGNED NOT NULL DEFAULT 0,
            display_name   VARCHAR(64) NULL,
            last_login_at  DATETIME NULL,
            last_active_at DATETIME NULL,
            created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_users_username (username)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='password_hash 为 security.NO_PASSWORD 的是门户单点登录建的号，密码登录对它关着'
        """,
    ),
    (
        "sso_identities",
        """
        CREATE TABLE IF NOT EXISTS sso_identities (
            id              INT UNSIGNED NOT NULL AUTO_INCREMENT,
            provider        VARCHAR(16) NOT NULL,
            subject         VARCHAR(128) NOT NULL,
            user_id         INT UNSIGNED NOT NULL,
            portal_username VARCHAR(128) NULL,
            created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_login_at   DATETIME NULL,
            PRIMARY KEY (id),
            UNIQUE KEY uk_sso_subject (provider, subject),
            UNIQUE KEY uk_sso_user (provider, user_id),
            CONSTRAINT fk_sso_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='门户账号 ↔ 本系统用户。认人只认 (provider, subject)，见 portal_sso/identity.py。
                   一个本系统用户在同一个提供方下最多绑一个账号（uk_sso_user），删用户连带删绑定'
        """,
    ),
    (
        "gpu_brands",
        """
        CREATE TABLE IF NOT EXISTS gpu_brands (
            id         INT UNSIGNED NOT NULL AUTO_INCREMENT,
            -- 部件类型（CATALOG_CATEGORIES）。表名是只有显卡字典时起的，按惯例不改名
            category   VARCHAR(24) NOT NULL DEFAULT 'gpu',
            name       VARCHAR(64) NOT NULL,
            sort_order INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_gpu_brands_cat_name (category, name)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='品牌字典，按部件类型分（显卡的华硕 / CPU 的 Intel / 内存的金士顿…）。
                   录入时只能从这里选，见 src.catalog'
        """,
    ),
    (
        "gpu_models",
        """
        CREATE TABLE IF NOT EXISTS gpu_models (
            id           INT UNSIGNED NOT NULL AUTO_INCREMENT,
            category     VARCHAR(24) NOT NULL DEFAULT 'gpu',
            name         VARCHAR(128) NOT NULL,
            -- 已停用：显存那一栏改成了「核心编号」，而核心编号是一张卡一个，
            -- 没有「按型号给默认值」的意义。列按惯例只留不删。
            default_vram VARCHAR(32) NULL,
            expected_price DECIMAL(14,2) NULL COMMENT '预计售价（人民币，单件）',
            is_pinned    TINYINT(1) NOT NULL DEFAULT 0 COMMENT '置顶：录入下拉里排在最前',
            is_selectable TINYINT(1) NOT NULL DEFAULT 1 COMMENT '可选：关掉的不出现在录入下拉里，已录的货不受影响',
            buyback_model VARCHAR(80) NULL COMMENT '绑定的回收行情型号键（buyback_quotes.model）；绑了预计售价就跟着行情走',
            sort_order   INT NOT NULL DEFAULT 0,
            created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_gpu_models_cat_name (category, name)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='型号字典，按部件类型分、独立于品牌（RTX 4090 / i9-13900K / DDR5 16GB）。
                   带预计售价，未卖的货据此估预计利润，见 src.catalog'
        """,
    ),
    (
        "catalog_specs",
        """
        CREATE TABLE IF NOT EXISTS catalog_specs (
            id         INT UNSIGNED NOT NULL AUTO_INCREMENT,
            category   VARCHAR(24) NOT NULL,
            name       VARCHAR(128) NOT NULL,
            sort_order INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_catalog_specs_cat_name (category, name)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='规格字典（目前只有内存的单条容量），只给 SPEC_PRICED_CATEGORIES 用。
                   部件的 spec 一栏只能从这里选，见 src.catalog'
        """,
    ),
    (
        "catalog_spec_prices",
        """
        CREATE TABLE IF NOT EXISTS catalog_spec_prices (
            id             INT UNSIGNED NOT NULL AUTO_INCREMENT,
            model_id       INT UNSIGNED NOT NULL,
            spec_id        INT UNSIGNED NOT NULL,
            expected_price DECIMAL(14,2) NOT NULL COMMENT '预计售价（人民币，单件）',
            updated_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_catalog_spec_prices (model_id, spec_id),
            CONSTRAINT fk_spec_prices_model FOREIGN KEY (model_id)
                REFERENCES gpu_models (id) ON DELETE CASCADE,
            CONSTRAINT fk_spec_prices_spec FOREIGN KEY (spec_id)
                REFERENCES catalog_specs (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='型号 × 规格的预计售价（DDR5 + 8GB → 单条多少钱）。没填价就没有这一行；
                   删型号或删规格时随外键一起删，见 src.catalog'
        """,
    ),
    (
        "source_platforms",
        """
        CREATE TABLE IF NOT EXISTS source_platforms (
            id         INT UNSIGNED NOT NULL AUTO_INCREMENT,
            name       VARCHAR(32) NOT NULL,
            sort_order INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_source_platforms_name (name)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='购买平台字典。原来是写死的三个枚举，改成表是因为买的渠道会变
                   （多一个駿河屋、少一个某某），那不该是一次改代码重新打包'
        """,
    ),
    (
        "cards",
        """
        CREATE TABLE IF NOT EXISTS cards (
            id            INT UNSIGNED NOT NULL AUTO_INCREMENT,
            mgmt_no       VARCHAR(32) NOT NULL COMMENT '系统管理编号 GPU-2026-0001',
            brand         VARCHAR(64) NULL,
            model         VARCHAR(128) NULL,
            core_no       VARCHAR(32) NULL COMMENT 'GPU 核心上的丝印编号，用来证明核心没被换过',
            serial_no     VARCHAR(128) NULL COMMENT '显卡实体序列号',

            source_platform VARCHAR(32) NULL COMMENT 'source_platforms 字典里的 name',
            seller          VARCHAR(128) NULL,
            item_url        VARCHAR(1024) NULL,
            order_no        VARCHAR(128) NULL,

            purchase_date            DATE NULL,
            purchase_amount          DECIMAL(14,2) NULL,
            purchase_currency        VARCHAR(3) NOT NULL DEFAULT 'JPY',
            intl_shipping_amount     DECIMAL(14,2) NULL,
            intl_shipping_currency   VARCHAR(3) NOT NULL DEFAULT 'JPY',
            domestic_shipping_amount DECIMAL(14,2) NULL,
            domestic_shipping_currency VARCHAR(3) NOT NULL DEFAULT 'CNY',
            sale_date                DATE NULL,
            sale_amount              DECIMAL(14,2) NULL,
            sale_currency            VARCHAR(3) NOT NULL DEFAULT 'CNY',

            -- 汇率快照。取到就写死在行里，之后再也不重算：
            -- 汇率每天在动，不快照的话昨天算出来的利润今天会自己变。
            purchase_fx_rate DECIMAL(18,8) NULL COMMENT '100 JPY = ? CNY，按 purchase_date',
            purchase_fx_date DATE NULL COMMENT '实际取到的牌价日（周末/节假日会回退到前一工作日）',
            sale_fx_rate     DECIMAL(18,8) NULL COMMENT '100 JPY = ? CNY，按 sale_date',
            sale_fx_date     DATE NULL,
            fx_manual        TINYINT(1) NOT NULL DEFAULT 0 COMMENT '1=汇率被手工改过，自动刷新时跳过',

            -- 采购资金从哪来。'own' 走 purchase_fx_rate（老逻辑）；'pool' 则由
            -- fund_draws / fund_allocations 按注资批次的汇率分段算出成本。
            fund_source VARCHAR(8) NOT NULL DEFAULT 'own',
            -- 选了 'pool' 只是意向，池子要等这里有时间戳才真的少钱：详情页是边填边自动
            -- 保存的，没有这道闸门，购入价刚敲了两位数就已经从池里扣走了。
            -- 改回 'own' 时置回 NULL，否则下次切回资金池会无声无息地又扣一笔。
            pool_confirmed_at DATETIME NULL COMMENT '点「确认扣除」的时间；NULL = 池子未动',
            -- 下面三列是资金池分摊的**结果快照**，由 funds.rebuild() 统一回写。
            -- 冗余在卡片行上是为了让列表/统计不必为每一行再查一次分摊明细（N+1）。
            pool_purchase_cny DECIMAL(14,2) NULL COMMENT '购入价按各注资批次汇率折算后的人民币合计',
            pool_intl_cny     DECIMAL(14,2) NULL COMMENT '国际运费按各注资批次汇率折算后的人民币合计',
            pool_fx_rate      DECIMAL(18,8) NULL COMMENT '这张卡实际吃到的加权汇率，仅供展示',

            -- 这件东西是谁的，也是钱从谁的池里扣：指向 users.id（见 src.people）。
            -- 存 id 不存名字，是因为用户名 / 显示名都能改，存名字的话改一次名账就断成两截。
            owner_id   INT UNSIGNED NULL COMMENT '归属人（users.id）；NULL = 未指定',
            owner_set_by INT UNSIGNED NULL COMMENT '最后一次改归属人的用户（users.id），见 people.owner_change',
            -- 已停用：改成 owner_id 之前存的是名字，迁移（_migrate_owner_to_users）读过一次，只留不删
            owner      VARCHAR(64) NULL COMMENT '已停用，见 owner_id',
            status     VARCHAR(24) NOT NULL DEFAULT 'purchased',
            note       TEXT NULL,
            -- 草稿卡：点「新增」就先建一张（好让图片能立刻挂上去），存下第一笔改动即转 0。
            -- 列表、统计一律只算 is_draft=0；未保存就关掉的草稿会被清理掉。
            is_draft   TINYINT(1) NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_cards_mgmt_no (mgmt_no),
            KEY idx_cards_status (status),
            KEY idx_cards_is_draft (is_draft),
            KEY idx_cards_purchase_date (purchase_date),
            KEY idx_cards_sale_date (sale_date),
            KEY idx_cards_serial (serial_no),
            -- RESTRICT：名下还有货的人不能删（users_api 先拦一道给出人话，这里兜底）
            CONSTRAINT fk_cards_owner FOREIGN KEY (owner_id) REFERENCES users (id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ),
    (
        "card_media",
        """
        CREATE TABLE IF NOT EXISTS card_media (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            card_id     INT UNSIGNED NOT NULL,
            category    VARCHAR(24) NOT NULL COMMENT 'appearance/pcb/gpu_core/gpuz/mods',
            kind        VARCHAR(8) NOT NULL DEFAULT 'image' COMMENT 'image / video',
            -- 图床侧的存储名，删除和查详情都靠它
            stored_name VARCHAR(255) NOT NULL,
            public_url  VARCHAR(1024) NOT NULL,
            filename    VARCHAR(255) NULL COMMENT '上传时的原始文件名，仅供展示',
            mime_type   VARCHAR(128) NULL,
            size_bytes  BIGINT UNSIGNED NULL,
            sort_order  INT NOT NULL DEFAULT 0,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_card_media_card (card_id, category, sort_order),
            CONSTRAINT fk_card_media_card FOREIGN KEY (card_id)
                REFERENCES cards (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='文件本体在图床，这里只存指针'
        """,
    ),
    (
        "card_status_logs",
        """
        CREATE TABLE IF NOT EXISTS card_status_logs (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            card_id     INT UNSIGNED NOT NULL,
            from_status VARCHAR(24) NULL,
            to_status   VARCHAR(24) NOT NULL,
            note        VARCHAR(500) NULL,
            occurred_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_card_status_logs_card (card_id, occurred_at),
            CONSTRAINT fk_card_status_logs_card FOREIGN KEY (card_id)
                REFERENCES cards (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='状态流转history，用于「这张卡在海关卡了多久」这类追溯'
        """,
    ),
    (
        "devices",
        """
        CREATE TABLE IF NOT EXISTS devices (
            id       INT UNSIGNED NOT NULL AUTO_INCREMENT,
            mgmt_no  VARCHAR(32) NOT NULL COMMENT '系统管理编号 DEV-2026-0001',
            title    VARCHAR(128) NULL COMMENT '整机名称，如「戴尔 T7920 工作站」',

            source_platform VARCHAR(32) NULL COMMENT 'source_platforms 字典里的 name',
            seller          VARCHAR(128) NULL,
            item_url        VARCHAR(1024) NULL,
            order_no        VARCHAR(128) NULL,

            -- 采购只有**一笔总价**：整机是一口价买进来的，拆开来卖才产生多笔收入。
            -- 所以购入金额挂在设备上，出售金额挂在 device_parts 的每一行上。
            purchase_date          DATE NULL,
            purchase_amount        DECIMAL(14,2) NULL COMMENT '整机购入总价',
            purchase_currency      VARCHAR(3) NOT NULL DEFAULT 'JPY',
            intl_shipping_amount   DECIMAL(14,2) NULL,
            intl_shipping_currency VARCHAR(3) NOT NULL DEFAULT 'JPY',

            -- 汇率快照，口径与 cards 完全一致：取到就写死，之后不重算。
            purchase_fx_rate DECIMAL(18,8) NULL COMMENT '100 JPY = ? CNY，按 purchase_date',
            purchase_fx_date DATE NULL COMMENT '实际取到的牌价日（非交易日会回退）',

            -- 采购资金从哪来，与 cards 同一套语义：'own' 走 purchase_fx_rate；
            -- 'pool' 则由 fund_draws / fund_allocations 按注资批次的汇率分段算出成本。
            fund_source VARCHAR(8) NOT NULL DEFAULT 'own',
            -- 与 cards 同义：池子要等这里有时间戳才真的少钱（见 cards.pool_confirmed_at）
            pool_confirmed_at DATETIME NULL COMMENT '点「确认扣除」的时间；NULL = 池子未动',
            pool_purchase_cny DECIMAL(14,2) NULL COMMENT '购入总价按各注资批次汇率折算后的人民币合计',
            pool_intl_cny     DECIMAL(14,2) NULL COMMENT '国际运费按各注资批次汇率折算后的人民币合计',
            pool_fx_rate      DECIMAL(18,8) NULL COMMENT '这台设备实际吃到的加权汇率，仅供展示',

            owner_id   INT UNSIGNED NULL COMMENT '归属人（users.id，与 cards.owner_id 同义）；部件不另填时跟随它',
            owner_set_by INT UNSIGNED NULL COMMENT '最后一次改归属人的用户（users.id），见 people.owner_change',
            owner      VARCHAR(64) NULL COMMENT '已停用，见 owner_id',
            status     VARCHAR(24) NOT NULL DEFAULT 'purchased',
            note       TEXT NULL,
            -- 与卡片同一套草稿机制：点「新增」就先建一台，存下第一笔改动即转 0。
            is_draft   TINYINT(1) NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_devices_mgmt_no (mgmt_no),
            KEY idx_devices_status (status),
            KEY idx_devices_is_draft (is_draft),
            KEY idx_devices_purchase_date (purchase_date),
            CONSTRAINT fk_devices_owner FOREIGN KEY (owner_id) REFERENCES users (id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='整机设备：一次购入（一笔总价），拆成多个部件分别出售'
        """,
    ),
    (
        "device_parts",
        """
        CREATE TABLE IF NOT EXISTS device_parts (
            id        INT UNSIGNED NOT NULL AUTO_INCREMENT,
            device_id INT UNSIGNED NOT NULL,
            -- cpu / gpu / ram / disk / motherboard / psu / cooler / case / other。
            -- 一台机器里内存、硬盘常常有好几条，所以它们是这张表里的**多行**，
            -- 而不是设备表上的多个字段——字段数写死了就装不下第三条内存。
            part_type VARCHAR(24) NOT NULL DEFAULT 'other',
            brand     VARCHAR(64) NULL,
            model     VARCHAR(128) NULL COMMENT '型号，如 i9-13900K / RTX 4090',
            spec      VARCHAR(128) NULL COMMENT '规格，如 32GB DDR5-6000 / 2TB NVMe',
            serial_no VARCHAR(128) NULL,
            quantity  INT NOT NULL DEFAULT 1 COMMENT '同规格几件合成一行（如 2 条 16G）',

            -- 出售侧：每个部件各卖各的价，一台设备因此有多个出售价格。
            sale_date                  DATE NULL,
            sale_amount                DECIMAL(14,2) NULL COMMENT '这一行的出售总价（含 quantity 件）',
            sale_currency              VARCHAR(3) NOT NULL DEFAULT 'CNY',
            domestic_shipping_amount   DECIMAL(14,2) NULL,
            domestic_shipping_currency VARCHAR(3) NOT NULL DEFAULT 'CNY',
            sale_fx_rate DECIMAL(18,8) NULL COMMENT '按本行 sale_date 取的牌价快照',
            sale_fx_date DATE NULL,

            buyer      VARCHAR(128) NULL,
            -- NULL = 跟随整机的归属人。只有这一件确实归别人时才填，否则改整机的归属人
            -- 还得把十来个部件挨个改一遍。
            owner_id   INT UNSIGNED NULL COMMENT '部件自己的归属人（users.id）；NULL = 跟随整机',
            owner_set_by INT UNSIGNED NULL COMMENT '最后一次改归属人的用户（users.id），见 people.owner_change',
            owner      VARCHAR(64) NULL COMMENT '已停用，见 owner_id',
            status     VARCHAR(24) NOT NULL DEFAULT 'purchased',
            note       VARCHAR(500) NULL,
            sort_order INT NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_device_parts_device (device_id, sort_order, id),
            KEY idx_device_parts_type (part_type),
            KEY idx_device_parts_sale_date (sale_date),
            CONSTRAINT fk_device_parts_device FOREIGN KEY (device_id)
                REFERENCES devices (id) ON DELETE CASCADE,
            CONSTRAINT fk_device_parts_owner FOREIGN KEY (owner_id) REFERENCES users (id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='设备部件明细。一台设备多行，内存/硬盘可重复出现；出售价格在这里'
        """,
    ),
    (
        "device_part_media",
        """
        CREATE TABLE IF NOT EXISTS device_part_media (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            part_id     INT UNSIGNED NOT NULL,
            kind        VARCHAR(8) NOT NULL DEFAULT 'image' COMMENT 'image / video',
            -- 只有经「置换」从显卡搬过来的图才有值：记下它在显卡那边属于哪个分类，
            -- 再置换回显卡时能回到原分类，而不是全部堆进「外观」（见 src.swaps）
            category    VARCHAR(24) NULL COMMENT '原 card_media 分类；部件自己传的图为 NULL',
            stored_name VARCHAR(255) NOT NULL COMMENT '图床侧的存储名，删除靠它',
            public_url  VARCHAR(1024) NOT NULL,
            filename    VARCHAR(255) NULL COMMENT '上传时的原始文件名，仅供展示',
            mime_type   VARCHAR(128) NULL,
            size_bytes  BIGINT UNSIGNED NULL,
            sort_order  INT NOT NULL DEFAULT 0,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_device_part_media_part (part_id, sort_order, id),
            CONSTRAINT fk_device_part_media_part FOREIGN KEY (part_id)
                REFERENCES device_parts (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='部件图片/视频。不像 card_media 那样分五类——「显卡外观 / PCB / GPU 核心」
                   这套分类只对显卡成立，一条内存、一块主板拍的就是它本身，平铺即可。
                   外键指着 device_parts，所以部件行的 id 必须稳定（见 devices_api._write_parts）'
        """,
    ),
    (
        "device_media",
        """
        CREATE TABLE IF NOT EXISTS device_media (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            device_id   INT UNSIGNED NOT NULL,
            kind        VARCHAR(8) NOT NULL DEFAULT 'image' COMMENT 'image / video',
            stored_name VARCHAR(255) NOT NULL COMMENT '图床侧的存储名，删除靠它',
            public_url  VARCHAR(1024) NOT NULL,
            filename    VARCHAR(255) NULL COMMENT '上传时的原始文件名，仅供展示',
            mime_type   VARCHAR(128) NULL,
            size_bytes  BIGINT UNSIGNED NULL,
            sort_order  INT NOT NULL DEFAULT 0,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_device_media_device (device_id, sort_order, id),
            CONSTRAINT fk_device_media_device FOREIGN KEY (device_id)
                REFERENCES devices (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='整机本身的图片/视频：整机外观、铭牌、开机测试这类拍的是「这台机器」
                   而不是某个部件的照片。与 device_part_media 同构（平铺一组，不分类），
                   列表页的封面也取这里的第一张'
        """,
    ),
    (
        "device_status_logs",
        """
        CREATE TABLE IF NOT EXISTS device_status_logs (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            device_id   INT UNSIGNED NOT NULL,
            from_status VARCHAR(24) NULL,
            to_status   VARCHAR(24) NOT NULL,
            note        VARCHAR(500) NULL,
            occurred_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_device_status_logs_device (device_id, occurred_at),
            CONSTRAINT fk_device_status_logs_device FOREIGN KEY (device_id)
                REFERENCES devices (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='整机的状态流转history，与 card_status_logs 同构。整机详情页要和显卡详情页
                   显示同一条时间线，没有这张表就只剩一个当前状态，看不出它是什么时候到的'
        """,
    ),
    (
        "fx_rates",
        """
        CREATE TABLE IF NOT EXISTS fx_rates (
            rate_date  DATE NOT NULL,
            base       VARCHAR(3) NOT NULL,
            quote      VARCHAR(3) NOT NULL,
            rate       DECIMAL(18,8) NOT NULL COMMENT '100 JPY = ? CNY（口径见 fx.service.RATE_UNIT）',
            source     VARCHAR(32) NOT NULL DEFAULT 'ecb',
            fetched_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (rate_date, base, quote, source)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='汇率本地缓存。历史牌价一经公布就不再变，缓存下来永久有效，
                   既省接口调用，也保证断网时历史数据照样算得出来'
        """,
    ),
    (
        "fx_quotes",
        """
        CREATE TABLE IF NOT EXISTS fx_quotes (
            id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
            source       VARCHAR(16) NOT NULL DEFAULT 'boc',
            base         VARCHAR(3) NOT NULL,
            quote        VARCHAR(3) NOT NULL,
            published_at DATETIME NOT NULL COMMENT '牌价的发布时间（北京时间），不是抓取时间',
            spot_buy     DECIMAL(18,8) NULL COMMENT '现汇买入价，以下五列口径同 fx_rates.rate',
            cash_buy     DECIMAL(18,8) NULL COMMENT '现钞买入价',
            spot_sell    DECIMAL(18,8) NULL COMMENT '现汇卖出价',
            cash_sell    DECIMAL(18,8) NULL COMMENT '现钞卖出价',
            mid          DECIMAL(18,8) NULL COMMENT '中行折算价',
            fetched_at   DATETIME NOT NULL COMMENT '本机抓到它的时间，定时任务据此算下一次',
            PRIMARY KEY (id),
            UNIQUE KEY uk_fx_quotes (source, base, quote, published_at),
            KEY idx_fx_quotes_published (published_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='中行牌价快照，定时任务每小时抓一条，**永久保存、不清理**。中行不公开历史牌价，
                   错过的就再也拿不到了；同一次发布抓到两遍按唯一键只留一条'
        """,
    ),
    (
        "fund_contributors",
        """
        CREATE TABLE IF NOT EXISTS fund_contributors (
            id         INT UNSIGNED NOT NULL AUTO_INCREMENT,
            name       VARCHAR(64) NOT NULL,
            sort_order INT NOT NULL DEFAULT 0,
            note       VARCHAR(200) NULL COMMENT '备注，比如联系方式或分成约定',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_fund_contributors_name (name)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='已停用：出资人 / 归属人改由用户系统提供（src.people），这张字典只留不删'
        """,
    ),
    (
        "fund_injections",
        """
        CREATE TABLE IF NOT EXISTS fund_injections (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            inject_date DATE NOT NULL COMMENT '这笔钱进池的日期，也是 FIFO 的排序依据',
            amount      DECIMAL(16,2) NOT NULL COMMENT '注入的日元金额',
            currency    VARCHAR(3) NOT NULL DEFAULT 'JPY',
            -- 换汇当时的汇率快照：100 日元 = fx_rate 人民币。这笔钱之后被谁用掉，
            -- 都按这个汇率折人民币成本 —— 池子里的钱是「已经用这个价换进来的」，
            -- 用它的那天市场价是多少与真实成本无关。
            fx_rate     DECIMAL(18,8) NULL,
            fx_date     DATE NULL COMMENT '实际取到的牌价日（非交易日会回退）',
            fx_manual   TINYINT(1) NOT NULL DEFAULT 0 COMMENT '1=汇率手工填写（真实换汇价），不自动覆盖',
            -- 这批钱是谁出的：指向 users.id（见 src.people），理由同 cards.owner_id。
            -- 空 = 没指定（旧数据、或自己出的），统计里单列一档「未指定」。
            contributor_id INT UNSIGNED NULL COMMENT '出资人（users.id）',
            contributor VARCHAR(64) NULL COMMENT '已停用，见 contributor_id',
            -- 换汇渠道。界面上已经不录了（渠道对算账没有任何影响），列留着不删：
            -- 老数据里还有值，而这个库的迁移规矩是只加不改。
            channel     VARCHAR(64) NULL COMMENT '换汇渠道，已停用，不再写入',
            -- 专款：这笔钱只给某一张卡 / 某一台整机扣（两列互斥），别的扣款碰不到它。
            -- 用于给「早就买了、当时没走池子」的货补录资金：补的那笔得正好被它自己吃掉，
            -- 按普通 FIFO 它会先去吃更早的批次，把后面那些货的钱占掉（见 funds.allocate）。
            card_id     INT UNSIGNED NULL COMMENT '专款给哪张卡；NULL = 普通注资',
            device_id   INT UNSIGNED NULL COMMENT '专款给哪台整机；NULL = 普通注资',
            -- 出售回流（inject_type = 'sale'）：以日元卖掉的货，那笔日元按出售日汇率回到
            -- 归属人的池里（见 funds.sync_sale_returns）。这三列记它是哪张卡 / 哪台整机的
            -- 哪个部件卖的，行由同步自动增删改，不给手工编辑。与上面的专款两列是两回事：
            -- 专款是「这笔钱只给谁花」，这里是「这笔钱从哪儿来」。
            -- 部件被删时 sale_part_id 置空而不是连带删行：留下的孤儿行由紧接着的同步删掉，
            -- 同步才知道池子变了、要重算。
            sale_card_id   INT UNSIGNED NULL COMMENT '出售回流：哪张卡卖的',
            sale_device_id INT UNSIGNED NULL COMMENT '出售回流：哪台整机的部件卖的',
            sale_part_id   INT UNSIGNED NULL COMMENT '出售回流：哪个部件卖的',
            note        VARCHAR(500) NULL,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_fund_injections_date (inject_date, id),
            -- 一卡一笔 / 一个部件一笔回流。含 NULL 的行不受唯一键约束
            UNIQUE KEY uk_fund_injections_sale_card (sale_card_id),
            UNIQUE KEY uk_fund_injections_sale_part (sale_part_id),
            CONSTRAINT fk_fund_injections_sale_card FOREIGN KEY (sale_card_id)
                REFERENCES cards (id) ON DELETE CASCADE,
            CONSTRAINT fk_fund_injections_sale_device FOREIGN KEY (sale_device_id)
                REFERENCES devices (id) ON DELETE CASCADE,
            CONSTRAINT fk_fund_injections_sale_part FOREIGN KEY (sale_part_id)
                REFERENCES device_parts (id) ON DELETE SET NULL,
            CONSTRAINT fk_fund_injections_contributor FOREIGN KEY (contributor_id)
                REFERENCES users (id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='资金池注资批次。每次换汇进池一条，各自带自己那天的汇率；日元售价的回流也在这里'
        """,
    ),
    (
        "fund_draws",
        """
        CREATE TABLE IF NOT EXISTS fund_draws (
            id         INT UNSIGNED NOT NULL AUTO_INCREMENT,
            -- 一笔扣款要么挂在一张卡上，要么挂在一台整机上，要么谁也不挂（手工记的
            -- 池内杂项支出）。两列互斥，永远最多只有一个非 NULL。
            card_id    INT UNSIGNED NULL COMMENT '归属卡片',
            device_id  INT UNSIGNED NULL COMMENT '归属整机设备',
            category   VARCHAR(24) NOT NULL DEFAULT 'purchase'
                           COMMENT 'purchase / intl_shipping 由卡片/整机自动同步；other 为手工记账',
            draw_date  DATE NOT NULL COMMENT '花钱的日期，决定它能吃到哪些批次（只能用已经进池的钱）',
            amount     DECIMAL(16,2) NOT NULL COMMENT '扣掉的日元金额',
            currency   VARCHAR(3) NOT NULL DEFAULT 'JPY',
            -- 从谁的钱里扣（users.id）。货的扣款就是货的归属人，手工支出是录入时选的；
            -- NULL = 全池 FIFO（见 funds.allocate）
            contributor_id INT UNSIGNED NULL COMMENT '出资人（users.id）',
            note       VARCHAR(500) NULL,
            -- 下面三列是 FIFO 分摊的结果，由 funds.rebuild() 回写：
            cny_amount DECIMAL(14,2) NULL COMMENT '折算后的人民币成本合计；NULL=有分段折不出来',
            shortfall  DECIMAL(16,2) NOT NULL DEFAULT 0 COMMENT '池子不够、没吃到注资的日元部分',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_fund_draws_date (draw_date, id),
            -- 一卡一类一条 / 一机一类一条。MySQL 的唯一键不约束含 NULL 的行，所以
            -- 手工支出（两列都为 NULL）以及另一种归属的行都不会被这两个键挡住。
            UNIQUE KEY uk_fund_draws_card_cat (card_id, category),
            UNIQUE KEY uk_fund_draws_device_cat (device_id, category),
            CONSTRAINT fk_fund_draws_card FOREIGN KEY (card_id)
                REFERENCES cards (id) ON DELETE CASCADE,
            CONSTRAINT fk_fund_draws_device FOREIGN KEY (device_id)
                REFERENCES devices (id) ON DELETE CASCADE,
            CONSTRAINT fk_fund_draws_contributor FOREIGN KEY (contributor_id)
                REFERENCES users (id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='从资金池扣款。卡片/整机侧的两类跟着各自的金额自动同步，删除时级联清掉'
        """,
    ),
    (
        "fund_shares",
        """
        CREATE TABLE IF NOT EXISTS fund_shares (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            -- 与 fund_draws 同构：要么挂在一张卡上，要么挂在一台整机上，两列互斥。
            -- 比例是「这一件货的钱由谁出」，所以挂在货上而不是挂在每一笔扣款上——
            -- 购入价和国际运费出自同一批人的钱，分两处填只会填出两个不一样的比例。
            card_id     INT UNSIGNED NULL COMMENT '归属卡片',
            device_id   INT UNSIGNED NULL COMMENT '归属整机设备',
            contributor VARCHAR(64) NOT NULL COMMENT '出资人名字，与 fund_injections.contributor 同一套写法',
            -- 百分数（60 表示六成），同一件货上加起来必须是 100。
            -- 已停用：资金池改由归属人决定，这张表只在迁移时读一次（_migrate_shares_to_owner）。
            share_pct   DECIMAL(9,4) NOT NULL COMMENT '出资比例，百分数',
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            -- 一件货上一个人只能出现一次。含 NULL 的行不受唯一键约束，所以两种归属互不干扰
            UNIQUE KEY uk_fund_shares_card (card_id, contributor),
            UNIQUE KEY uk_fund_shares_device (device_id, contributor),
            CONSTRAINT fk_fund_shares_card FOREIGN KEY (card_id)
                REFERENCES cards (id) ON DELETE CASCADE,
            CONSTRAINT fk_fund_shares_device FOREIGN KEY (device_id)
                REFERENCES devices (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='一件货的钱由哪几位出资人按什么比例出。决定 FIFO 只在谁的注资批次里扣，
                   也决定卖出后的利润怎么分。没有记录 = 不指定出资人，按全池 FIFO 扣'
        """,
    ),
    (
        "fund_allocations",
        """
        CREATE TABLE IF NOT EXISTS fund_allocations (
            id           INT UNSIGNED NOT NULL AUTO_INCREMENT,
            draw_id      INT UNSIGNED NOT NULL,
            injection_id INT UNSIGNED NOT NULL,
            seq          INT NOT NULL DEFAULT 0 COMMENT '同一笔扣款内的分段顺序',
            amount       DECIMAL(16,2) NOT NULL COMMENT '这一段从该批次吃掉的日元',
            fx_rate      DECIMAL(18,8) NULL COMMENT '该批次的汇率快照（冗余，便于直接展示）',
            cny_amount   DECIMAL(14,2) NULL COMMENT 'amount * fx_rate / 100；批次缺汇率时为 NULL',
            PRIMARY KEY (id),
            KEY idx_fund_alloc_draw (draw_id, seq),
            KEY idx_fund_alloc_injection (injection_id),
            CONSTRAINT fk_fund_alloc_draw FOREIGN KEY (draw_id)
                REFERENCES fund_draws (id) ON DELETE CASCADE,
            CONSTRAINT fk_fund_alloc_injection FOREIGN KEY (injection_id)
                REFERENCES fund_injections (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='一笔扣款按 FIFO 拆到各注资批次上的明细。全量派生数据，
                   任何注资/扣款变动后由 funds.rebuild() 整体重算'
        """,
    ),
    (
        "item_swaps",
        """
        CREATE TABLE IF NOT EXISTS item_swaps (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            swap_date   DATE NOT NULL,
            -- 一次置换的两头：一张单卡 ↔ 某台整机里的一个显卡部件。
            -- device_id 是冗余的（部件就知道自己在哪台机器里），留着是为了部件被删之后
            -- 整机详情页仍查得到「这台机器做过一次置换」。
            card_id     INT UNSIGNED NULL,
            device_id   INT UNSIGNED NULL,
            part_id     INT UNSIGNED NULL,
            -- 置换**之前**两边的实物信息快照（JSON：brand / model / core_no / serial_no /
            -- owner / 图片张数）。互换之后行上的值已经是对方的了，不留快照就说不清
            -- 「原来那张是什么」。
            card_before JSON NULL,
            part_before JSON NULL,
            note        VARCHAR(500) NULL,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_item_swaps_card (card_id),
            KEY idx_item_swaps_device (device_id),
            CONSTRAINT fk_item_swaps_card FOREIGN KEY (card_id)
                REFERENCES cards (id) ON DELETE SET NULL,
            CONSTRAINT fk_item_swaps_device FOREIGN KEY (device_id)
                REFERENCES devices (id) ON DELETE SET NULL,
            CONSTRAINT fk_item_swaps_part FOREIGN KEY (part_id)
                REFERENCES device_parts (id) ON DELETE SET NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='实物置换记录：单卡与整机显卡部件互换实物信息与图片，账目不动。
                   外键用 SET NULL：删掉其中一头不该连带抹掉另一头的历史'
        """,
    ),
    (
        "buyers",
        """
        CREATE TABLE IF NOT EXISTS buyers (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            name        VARCHAR(64) NOT NULL,
            note        VARCHAR(255) NULL,
            -- 名下有包裹或回款的删不掉（外键 RESTRICT），不再往来的停用：下拉里不列，账照常显示
            is_active   TINYINT(1) NOT NULL DEFAULT 1,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_buyers_name (name)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='买家（收货、打款的一方）。每个买家一本账，见 api/paybacks_api.py'
        """,
    ),
    (
        "packages",
        """
        CREATE TABLE IF NOT EXISTS packages (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            package_no  VARCHAR(32) NOT NULL COMMENT '打包编号 PKG-2026-0001',
            -- 寄给谁。NULL = 未指定，记在「未指定买家」那本账上。老库由 _MIGRATIONS 补列、
            -- _migrate_package_buyer_fk 补外键
            buyer_id    INT UNSIGNED NULL,
            -- 单号常常是打完包、交给快递之后才有，所以可空，回头再补
            tracking_no VARCHAR(64) NULL COMMENT '快递单号',
            pack_date   DATE NULL COMMENT '打包日期',
            -- 选卡时按各卡的实际售价 / 预计售价合计自动填入，之后可以手改，存的是最后那个数
            value_cny   DECIMAL(14,2) NULL COMMENT '包裹价值（人民币）',
            -- 显卡挂在 package_cards 上（能点进详情、删卡时自动摘掉）；库里没有的
            -- 东西（线材、转接头、赠品）写在这里
            contents    VARCHAR(1000) NULL COMMENT '显卡之外的内容物品，自由文本',
            paid_back   TINYINT(1) NOT NULL DEFAULT 0 COMMENT '已停用：包裹不再记回款，欠款看回款对账的余额',
            note        VARCHAR(500) NULL,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_packages_package_no (package_no),
            KEY idx_packages_tracking_no (tracking_no),
            KEY idx_packages_pack_date (pack_date),
            CONSTRAINT fk_packages_buyer FOREIGN KEY (buyer_id) REFERENCES buyers (id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='包裹打包：一个打包编号一行，装了哪几张卡、单号、回款没有，见 api/packages_api.py'
        """,
    ),
    (
        "package_cards",
        """
        CREATE TABLE IF NOT EXISTS package_cards (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            package_id  INT UNSIGNED NOT NULL,
            card_id     INT UNSIGNED NOT NULL,
            prev_status VARCHAR(24) NULL COMMENT '装箱前的状态，移出包裹时退回去',
            sort_order  INT NOT NULL DEFAULT 0,
            PRIMARY KEY (id),
            UNIQUE KEY uk_package_cards (package_id, card_id),
            KEY idx_package_cards_card (card_id),
            CONSTRAINT fk_package_cards_package FOREIGN KEY (package_id)
                REFERENCES packages (id) ON DELETE CASCADE,
            CONSTRAINT fk_package_cards_card FOREIGN KEY (card_id)
                REFERENCES cards (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='包裹里装了哪几张显卡。删卡时连带摘掉，包裹本身留着'
        """,
    ),
    (
        "package_parts",
        """
        CREATE TABLE IF NOT EXISTS package_parts (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            package_id  INT UNSIGNED NOT NULL,
            -- 只收显卡部件（拆机卖的卡与单卡一样要寄）。部件行 id 是稳定的
            -- （devices_api._write_parts 按 id 增量写），所以能挂关联
            part_id     INT UNSIGNED NOT NULL,
            prev_status VARCHAR(24) NULL COMMENT '装箱前的状态，移出包裹时退回去',
            sort_order  INT NOT NULL DEFAULT 0,
            PRIMARY KEY (id),
            UNIQUE KEY uk_package_parts (package_id, part_id),
            KEY idx_package_parts_part (part_id),
            CONSTRAINT fk_package_parts_package FOREIGN KEY (package_id)
                REFERENCES packages (id) ON DELETE CASCADE,
            CONSTRAINT fk_package_parts_part FOREIGN KEY (part_id)
                REFERENCES device_parts (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='包裹里装了整机里的哪几张显卡部件。删部件 / 整机时连带摘掉，包裹本身留着'
        """,
    ),
    (
        "bank_cards",
        """
        CREATE TABLE IF NOT EXISTS bank_cards (
            id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
            bank        VARCHAR(64) NOT NULL COMMENT '开户行，如 招商银行 / 工商银行 某某支行',
            holder      VARCHAR(64) NULL COMMENT '户名',
            -- 存去掉空格的完整号码：回款时要整串报给买家，只存尾号就得另找地方抄
            card_no     VARCHAR(32) NOT NULL COMMENT '卡号 / 账号',
            note        VARCHAR(255) NULL,
            is_active   TINYINT(1) NOT NULL DEFAULT 1,
            created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_bank_cards_card_no (card_no)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='收款银行卡：回款打进哪张卡。被回款引用的删不掉，只能停用'
        """,
    ),
    (
        "paybacks",
        """
        CREATE TABLE IF NOT EXISTS paybacks (
            id           INT UNSIGNED NOT NULL AUTO_INCREMENT,
            -- NULL 与包裹上的 NULL 是同一本账（未指定买家）
            buyer_id     INT UNSIGNED NULL,
            -- 打进哪张卡；不填 = 没记（现金、别人代收）
            bank_card_id INT UNSIGNED NULL,
            pay_date     DATE NOT NULL,
            amount_cny   DECIMAL(14,2) NOT NULL COMMENT '回款金额（人民币）',
            note         VARCHAR(500) NULL,
            created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            KEY idx_paybacks_buyer (buyer_id, pay_date),
            KEY idx_paybacks_card (bank_card_id),
            CONSTRAINT fk_paybacks_buyer FOREIGN KEY (buyer_id) REFERENCES buyers (id),
            CONSTRAINT fk_paybacks_bank_card FOREIGN KEY (bank_card_id) REFERENCES bank_cards (id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='回款流水：买家一笔一笔打回来的钱。只记流水算余额，不改包裹与卡的状态，见 api/paybacks_api.py'
        """,
    ),
    (
        "open_api_keys",
        """
        CREATE TABLE IF NOT EXISTS open_api_keys (
            id             INT UNSIGNED NOT NULL AUTO_INCREMENT,
            name           VARCHAR(64) NOT NULL COMMENT '调用方系统的名字，调用统计按它区分',
            api_key        CHAR(36) NOT NULL COMMENT 'UUID，调用时放在 X-API-Key 头或 ?key=',
            is_active      TINYINT(1) NOT NULL DEFAULT 1,
            last_called_at DATETIME NULL,
            created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uk_open_api_keys_name (name),
            UNIQUE KEY uk_open_api_keys_key (api_key)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='对外接口的密钥，一个调用方系统一把，见 api/open_api.py'
        """,
    ),
    (
        "open_api_calls",
        """
        CREATE TABLE IF NOT EXISTS open_api_calls (
            key_id    INT UNSIGNED NOT NULL,
            call_date DATE NOT NULL,
            calls     INT UNSIGNED NOT NULL DEFAULT 0,
            PRIMARY KEY (key_id, call_date),
            CONSTRAINT fk_open_api_calls_key FOREIGN KEY (key_id) REFERENCES open_api_keys (id)
                ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='对外接口按天的调用计数，一个密钥一天一行'
        """,
    ),
    (
        "buyback_fetches",
        """
        CREATE TABLE IF NOT EXISTS buyback_fetches (
            id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
            source        VARCHAR(16) NOT NULL DEFAULT 'cdgpu',
            fetched_at    DATETIME NOT NULL COMMENT '本机抓取的时间，定时任务据此算下一次',
            status        VARCHAR(16) NOT NULL COMMENT '对方给的状态：ready / withdrawn / expired',
            item_count    INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '这次存下的型号数，0 = 对方这会儿没有有效报价',
            changed_count INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '与上一次有报价的抓取相比，新出现或改了价的型号数',
            PRIMARY KEY (id),
            KEY idx_buyback_fetches_time (source, fetched_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='回收行情（cdgpu.cn 看板）的每一次成功抓取，**永久保存**。抓到空看板也记一行'
        """,
    ),
    (
        "buyback_quotes",
        """
        CREATE TABLE IF NOT EXISTS buyback_quotes (
            id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
            fetch_id    BIGINT UNSIGNED NOT NULL,
            model       VARCHAR(80) NOT NULL COMMENT '归一化的型号键（大写、去空格符号，带显存），认同一个型号只看它',
            name        VARCHAR(80) NOT NULL COMMENT '对方原样给的型号名，如 RTX4090D',
            vram        VARCHAR(16) NULL,
            category    VARCHAR(16) NULL COMMENT '对方的分类：gaming / ai',
            price_text  VARCHAR(32) NOT NULL COMMENT '原样的报价，8xxx 这种带 x 的是下限',
            price       DECIMAL(12,2) NULL COMMENT '人民币，x 按 0 计；解析不出为 NULL',
            is_floor    TINYINT(1) NOT NULL DEFAULT 0 COMMENT '报价带 x，页面上显示「起」',
            trend       VARCHAR(16) NULL,
            valid_until DATE NULL COMMENT '对方标的有效期（北京日期）',
            PRIMARY KEY (id),
            UNIQUE KEY uk_buyback_quotes (fetch_id, model),
            KEY idx_buyback_quotes_model (model, fetch_id),
            CONSTRAINT fk_buyback_quotes_fetch FOREIGN KEY (fetch_id) REFERENCES buyback_fetches (id)
                ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
          COMMENT='每次抓取时看板上的每个型号一行，价没变也照存——一次抓取就是一份完整的看板快照'
        """,
    ),
]


# 后加的列写在这里：(表名, 列名, 完整的 ADD COLUMN 定义)
#
# CREATE TABLE IF NOT EXISTS 对已存在的表是空操作，所以当目标库里事先就有一张
# 同名旧表（比如上一版本建的、或别处留下的 users）时，新加的列不会自动补上，运行时会撞
# "Unknown column"。凡是后来才加进表定义的列，都必须在这里登记一条，让 _ensure_column
# 在启动时按需补齐。已存在的列会被跳过，重复执行安全。
_MIGRATIONS: List[Tuple[str, str, str]] = [
    ("users", "is_active", "is_active TINYINT(1) NOT NULL DEFAULT 1"),
    ("users", "is_admin", "is_admin TINYINT(1) NOT NULL DEFAULT 0"),
    ("users", "token_version", "token_version INT UNSIGNED NOT NULL DEFAULT 0"),
    ("users", "last_active_at", "last_active_at DATETIME NULL"),
    ("users", "display_name", "display_name VARCHAR(64) NULL"),
    ("users", "last_login_at", "last_login_at DATETIME NULL"),
    ("cards", "is_draft", "is_draft TINYINT(1) NOT NULL DEFAULT 0"),
    ("cards", "fund_source", "fund_source VARCHAR(8) NOT NULL DEFAULT 'own'"),
    ("cards", "pool_purchase_cny", "pool_purchase_cny DECIMAL(14,2) NULL"),
    ("cards", "pool_intl_cny", "pool_intl_cny DECIMAL(14,2) NULL"),
    ("cards", "pool_fx_rate", "pool_fx_rate DECIMAL(18,8) NULL"),
    ("cards", "pool_confirmed_at", "pool_confirmed_at DATETIME NULL"),
    ("devices", "fund_source", "fund_source VARCHAR(8) NOT NULL DEFAULT 'own'"),
    ("devices", "pool_purchase_cny", "pool_purchase_cny DECIMAL(14,2) NULL"),
    ("devices", "pool_intl_cny", "pool_intl_cny DECIMAL(14,2) NULL"),
    ("devices", "pool_fx_rate", "pool_fx_rate DECIMAL(18,8) NULL"),
    ("devices", "pool_confirmed_at", "pool_confirmed_at DATETIME NULL"),
    ("fund_draws", "device_id", "device_id INT UNSIGNED NULL"),
    ("fund_injections", "contributor", "contributor VARCHAR(64) NULL"),
    # 手工支出可指定出资人，从该出资人的注资批次中扣除（FIFO 只在那个人名下跑）
    ("fund_draws", "contributor", "contributor VARCHAR(64) NULL"),
    # 注资类型：forex（外汇注资，按实付人民币算汇率）/ cash（现金注资，按注资日牌价记人民币成本）
    # / sale（出售回流，日元售价按出售日汇率自动进池，见 funds.sync_sale_returns）
    ("fund_injections", "inject_type", "inject_type VARCHAR(16) NOT NULL DEFAULT 'forex'"),
    # 专款注资：只给某一件货扣（见 fund_injections 表定义）
    ("fund_injections", "card_id", "card_id INT UNSIGNED NULL"),
    ("fund_injections", "device_id", "device_id INT UNSIGNED NULL"),
    # 归属人：货是谁的（与出资比例无关）。部件为 NULL 时跟随整机
    ("cards", "owner", "owner VARCHAR(64) NULL"),
    ("devices", "owner", "owner VARCHAR(64) NULL"),
    ("device_parts", "owner", "owner VARCHAR(64) NULL"),
    # 置换时从显卡搬来的图记住原分类，换回去时能归位
    ("device_part_media", "category", "category VARCHAR(24) NULL"),
    # 出售回流的来源（见 fund_injections 表定义）
    ("fund_injections", "sale_card_id", "sale_card_id INT UNSIGNED NULL"),
    ("fund_injections", "sale_device_id", "sale_device_id INT UNSIGNED NULL"),
    ("fund_injections", "sale_part_id", "sale_part_id INT UNSIGNED NULL"),
    # 归属人 / 出资人改为关联用户（见 src.people）。外键由 _migrate_owner_fks 补，
    # 存量名字由 _migrate_owner_to_users 换成 id
    ("cards", "owner_id", "owner_id INT UNSIGNED NULL"),
    ("devices", "owner_id", "owner_id INT UNSIGNED NULL"),
    ("device_parts", "owner_id", "owner_id INT UNSIGNED NULL"),
    ("fund_injections", "contributor_id", "contributor_id INT UNSIGNED NULL"),
    ("fund_draws", "contributor_id", "contributor_id INT UNSIGNED NULL"),
    # 品牌 / 型号字典按部件类型分。存量全是显卡的，默认值就是 gpu；唯一键随之从 name
    # 换成 (category, name)，由 _migrate_catalog_keys 处理
    ("gpu_brands", "category", "category VARCHAR(24) NOT NULL DEFAULT 'gpu' AFTER id"),
    ("gpu_models", "category", "category VARCHAR(24) NOT NULL DEFAULT 'gpu' AFTER id"),
    ("gpu_models", "expected_price", "expected_price DECIMAL(14,2) NULL"),
    ("gpu_models", "is_pinned", "is_pinned TINYINT(1) NOT NULL DEFAULT 0"),
    # 默认可选：加这一列之前字典里的型号全都在下拉里，升级后不能突然一个都选不到
    ("gpu_models", "is_selectable", "is_selectable TINYINT(1) NOT NULL DEFAULT 1"),
    ("gpu_models", "buyback_model", "buyback_model VARCHAR(80) NULL"),
    ("packages", "value_cny", "value_cny DECIMAL(14,2) NULL AFTER pack_date"),
    # 包裹寄给哪个买家（回款对账按买家分账）。外键由 _migrate_package_buyer_fk 补
    ("packages", "buyer_id", "buyer_id INT UNSIGNED NULL AFTER package_no"),
    # 装箱前的状态：装进包裹会把卡推到已寄出 / 已打款，移出时要能退回去（见 api/packages_api.py）
    ("package_cards", "prev_status", "prev_status VARCHAR(24) NULL AFTER card_id"),
    ("package_parts", "prev_status", "prev_status VARCHAR(24) NULL AFTER part_id"),
    # 谁最后一次改了归属人：只有归属人本人和这个人能再改（见 people.owner_change）。
    # 不加外键——它只是个记号，删一个只改过归属、名下没货的人不该被它挡住；
    # 存量行是 NULL，即只有归属人本人能改
    ("cards", "owner_set_by", "owner_set_by INT UNSIGNED NULL AFTER owner_id"),
    ("devices", "owner_set_by", "owner_set_by INT UNSIGNED NULL AFTER owner_id"),
    ("device_parts", "owner_set_by", "owner_set_by INT UNSIGNED NULL AFTER owner_id"),
]


def _ensure_column(table: str, column: str, ddl: str) -> None:
    exists = db.query_scalar(
        "SELECT COUNT(*) AS c FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s",
        (table, column),
        default=0,
    )
    if int(exists or 0) > 0:
        return
    log.info("迁移：为 %s 添加列 %s", table, column)
    db.execute("ALTER TABLE `{t}` ADD COLUMN {ddl}".format(t=table.replace("`", ""), ddl=ddl))


def _has_column(table: str, column: str) -> bool:
    return int(db.query_scalar(
        "SELECT COUNT(*) AS c FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s",
        (table, column), default=0) or 0) > 0


def _has_index(table: str, index: str) -> bool:
    return int(db.query_scalar(
        "SELECT COUNT(*) AS c FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s",
        (table, index), default=0) or 0) > 0


def _migrate_gpu_models_standalone() -> None:
    """把 gpu_models 从「依附品牌」迁成独立型号表：去掉 brand_id 及其相关索引，
    唯一键改到 name 上。CREATE TABLE IF NOT EXISTS 动不了已存在的旧表，只能在这里 ALTER。"""
    if not _has_column("gpu_models", "brand_id"):
        return  # 已是新结构，无需迁移
    log.info("迁移：gpu_models 解除与品牌的关联，改为独立型号表")
    # 先删掉引用 brand_id 的旧索引，之后才能删列
    if _has_index("gpu_models", "uk_gpu_models_brand_name"):
        db.execute("ALTER TABLE gpu_models DROP INDEX uk_gpu_models_brand_name")
    if _has_index("gpu_models", "idx_gpu_models_brand"):
        db.execute("ALTER TABLE gpu_models DROP INDEX idx_gpu_models_brand")
    # 旧结构允许跨品牌同名，去 brand 后同名会撞新唯一键：同名只保留 id 最小的一条
    db.execute("DELETE m1 FROM gpu_models m1 JOIN gpu_models m2 ON m1.name = m2.name AND m1.id > m2.id")
    db.execute("ALTER TABLE gpu_models DROP COLUMN brand_id")
    if not _has_index("gpu_models", "uk_gpu_models_name"):
        db.execute("ALTER TABLE gpu_models ADD UNIQUE KEY uk_gpu_models_name (name)")


def _migrate_catalog_keys() -> None:
    """品牌 / 型号字典的唯一键从 ``name`` 换成 ``(category, name)``。

    同一个名字在不同类型下是不同的东西（ASUS 的显卡和 ASUS 的主板各是一条），旧唯一键
    会让第二条插不进去。必须排在 _migrate_gpu_models_standalone 之后：那个老迁移会把
    ``uk_gpu_models_name`` 补回来。
    """
    for table, old, new in (
        ("gpu_brands", "uk_gpu_brands_name", "uk_gpu_brands_cat_name"),
        ("gpu_models", "uk_gpu_models_name", "uk_gpu_models_cat_name"),
    ):
        if not _has_index(table, new):
            log.info("迁移：%s 唯一键改为 (category, name)", table)
            db.execute(f"ALTER TABLE {table} ADD UNIQUE KEY {new} (category, name)")
        if _has_index(table, old):
            db.execute(f"ALTER TABLE {table} DROP INDEX {old}")


_CATALOG_SEEDED_KEY = "schema.catalog_seeded"
_CATALOG_SPECS_SEEDED_KEY = "schema.catalog_specs_seeded"


def _seed_catalog_specs() -> None:
    """规格字典第一次出现时灌一次：内置的常见容量 + 已录入部件上出现过的规格。

    道理同 _seed_catalog：内存容量改成只能下拉选之后，以前手填的「32GB DDR5-6000」不在字典
    里就选不中、也查不到价，收进来至少还能看见、能给它填价。只跑一次，之后删掉的不会回来。
    """
    if settings_store.get(_CATALOG_SPECS_SEEDED_KEY):
        return
    log.info("迁移：规格字典初始化（%s）", " / ".join(SPEC_PRICED_CATEGORIES))
    with db.transaction() as cur:
        for category in SPEC_PRICED_CATEGORIES:
            cur.execute("SELECT COUNT(*) AS c FROM catalog_specs WHERE category = %s", (category,))
            if int((cur.fetchone() or {}).get("c") or 0):
                continue
            for i, name in enumerate(CATALOG_SPEC_SEEDS.get(category, [])):
                cur.execute(
                    "INSERT IGNORE INTO catalog_specs (category, name, sort_order) VALUES (%s, %s, %s)",
                    (category, name, i))
            # 老值排在内置的后面；INSERT IGNORE 靠 (category, name) 唯一键去重
            cur.execute(
                "INSERT IGNORE INTO catalog_specs (category, name, sort_order) "
                "SELECT DISTINCT part_type, TRIM(spec), 1000 FROM device_parts "
                "WHERE part_type = %s AND spec IS NOT NULL AND TRIM(spec) <> ''",
                (category,))
        cur.execute(
            "INSERT INTO app_settings (`key`, `value`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
            (_CATALOG_SPECS_SEEDED_KEY, "1"),
        )


def _seed_catalog() -> None:
    """字典第一次按类型分时灌一次：内置的常见品牌 + 已录入数据里出现过的品牌和型号。

    录入改成只能下拉选之后，字典里没有的值就选不中了。把现有卡片 / 部件上用过的值
    全收进来，老数据在下拉里照样显示得出、选得中，不用人一条条补。只跑一次（标记记在
    app_settings），之后用户删掉哪条都不会被重新塞回来。
    """
    if settings_store.get(_CATALOG_SEEDED_KEY):
        return
    log.info("迁移：品牌 / 型号字典按部件类型初始化")
    in_types = ", ".join(["%s"] * len(CATALOG_CATEGORIES))
    with db.transaction() as cur:
        for category, names in CATALOG_BRAND_SEEDS.items():
            cur.execute("SELECT COUNT(*) AS c FROM gpu_brands WHERE category = %s", (category,))
            if int((cur.fetchone() or {}).get("c") or 0):
                continue  # 这一类用户已经维护过（老库的显卡品牌），不往里掺
            for i, name in enumerate(names):
                cur.execute(
                    "INSERT IGNORE INTO gpu_brands (category, name, sort_order) VALUES (%s, %s, %s)",
                    (category, name, i))
        # 已录入的值：单卡都是显卡，部件按自己的类型。INSERT IGNORE 靠 (category, name)
        # 唯一键去重（排序规则不分大小写，asus 与 ASUS 算同一条）
        for table, column in (("gpu_brands", "brand"), ("gpu_models", "model")):
            cur.execute(
                f"INSERT IGNORE INTO {table} (category, name) "
                f"SELECT DISTINCT 'gpu', TRIM({column}) FROM cards "
                f"WHERE {column} IS NOT NULL AND TRIM({column}) <> ''")
            cur.execute(
                f"INSERT IGNORE INTO {table} (category, name) "
                f"SELECT DISTINCT part_type, TRIM({column}) FROM device_parts "
                f"WHERE {column} IS NOT NULL AND TRIM({column}) <> '' "
                f"AND part_type IN ({in_types})",
                CATALOG_CATEGORIES)
        cur.execute(
            "INSERT INTO app_settings (`key`, `value`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
            (_CATALOG_SEEDED_KEY, "1"),
        )


def _migrate_fund_draws_devices() -> None:
    """给已存在的 fund_draws 补上整机归属所需的唯一键与外键。

    device_id 这一列由 _MIGRATIONS 补上，但唯一键和外键 ALTER 不了已建好的表
    （CREATE TABLE IF NOT EXISTS 对老表是空操作），只能在这里按需加。
    """
    if not _has_column("fund_draws", "device_id"):
        return  # 列还没补上（建表刚失败？），索引无从谈起
    if not _has_index("fund_draws", "uk_fund_draws_device_cat"):
        log.info("迁移：fund_draws 增加整机侧唯一键")
        db.execute("ALTER TABLE fund_draws ADD UNIQUE KEY uk_fund_draws_device_cat (device_id, category)")
    has_fk = int(db.query_scalar(
        "SELECT COUNT(*) AS c FROM information_schema.TABLE_CONSTRAINTS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'fund_draws' "
        "AND CONSTRAINT_NAME = 'fk_fund_draws_device'", default=0) or 0)
    if not has_fk:
        log.info("迁移：fund_draws 增加指向 devices 的外键")
        db.execute(
            "ALTER TABLE fund_draws ADD CONSTRAINT fk_fund_draws_device "
            "FOREIGN KEY (device_id) REFERENCES devices (id) ON DELETE CASCADE"
        )


# 汇率口径前后改过两次，每改一次都要把库里的存量汇率整体换算一遍：最早是
# 「1 人民币 = ? 日元」（23.76），中间是「1 日元 = ? 人民币」（0.0432），现在是
# 「100 日元 = ? 人民币」（4.32）。换算两遍等于没换，所以 app_settings 里记着这个库
# 当前是哪个口径，按标记决定要不要动、怎么动——全库唯一一处改存量数据的迁移。
_FX_DIRECTION_KEY = "fx_rate_direction"
_FX_DIRECTION = "cny_per_100jpy"

# 旧标记 → 把该口径的存量值换成当前口径的 SQL 表达式（{c} 是列名）。
# 被除数写成 100.000000000000 而不是 100：MySQL 除法结果的小数位 = 被除数小数位 +
# div_precision_increment（默认 4），拿整数去除只留 4 位小数，DECIMAL(18,8) 也补不回来。
_FX_DIRECTION_FIXUPS: Dict[Optional[str], str] = {
    None: "100.000000000000 / `{c}`",   # 「1 人民币 = ? 日元」：取倒数再换单位
    "jpy_cny": "`{c}` * 100",           # 「1 日元 = ? 人民币」：只差一个单位
}

# 所有存着汇率快照的列。派生出来的金额列（cny_amount / pool_*_cny）存的已经是人民币，
# 与口径无关，不用动。
_FX_RATE_COLUMNS: List[Tuple[str, str]] = [
    ("cards", "purchase_fx_rate"),
    ("cards", "sale_fx_rate"),
    ("cards", "pool_fx_rate"),
    ("devices", "purchase_fx_rate"),
    ("devices", "pool_fx_rate"),
    ("device_parts", "sale_fx_rate"),
    ("fund_injections", "fx_rate"),
    ("fund_allocations", "fx_rate"),
]


def _migrate_fx_rate_direction() -> None:
    """把存量汇率换算成当前口径（100 日元 = ? 人民币）。做过一次就跳过。

    整段必须在一个事务里，标记也由同一个游标写：中途失败却留下一半已换算的数据，
    下次启动会把那一半再换一次——那时已经没法从数值上分辨谁是新口径谁是旧口径了。
    """
    current = settings_store.get(_FX_DIRECTION_KEY)
    if current == _FX_DIRECTION:
        return
    if current not in _FX_DIRECTION_FIXUPS:
        # 标记是本版本不认识的口径。宁可不动数据也不要按错的算式换算一遍——
        # 换完就再也分不清原值是多少了。留个错误日志，等人工核对。
        log.error("app_settings.%s = %r 不认识，存量汇率未做换算", _FX_DIRECTION_KEY, current)
        return
    expr = _FX_DIRECTION_FIXUPS[current]
    log.info("迁移：汇率口径改为「100 日元 = ? 人民币」（原口径 %r）", current)
    with db.transaction() as cur:
        # 表名与列名都来自上面那张固定的表，不是外部输入，拼进 SQL 是安全的
        for table, column in _FX_RATE_COLUMNS:
            if not _has_column(table, column):
                continue
            cur.execute(
                "UPDATE `{t}` SET `{c}` = {e} WHERE `{c}` IS NOT NULL AND `{c}` > 0".format(
                    t=table, c=column, e=expr.format(c=column)
                )
            )
        if current is None:
            # 最早那版连缓存表的 base/quote 都是反的。那时留下的 JPY→CNY 行是另一套数值，
            # 换向后混在一起没法分辨，直接删——fx_rates 是纯缓存，删了下次自动重取。
            cur.execute("DELETE FROM fx_rates WHERE base = 'JPY' AND quote = 'CNY'")
            cur.execute(
                "UPDATE fx_rates SET base = 'JPY', quote = 'CNY', rate = {e} "
                "WHERE base = 'CNY' AND quote = 'JPY' AND rate > 0".format(e=expr.format(c="rate"))
            )
        else:
            cur.execute(
                "UPDATE fx_rates SET rate = {e} "
                "WHERE base = 'JPY' AND quote = 'CNY' AND rate > 0".format(e=expr.format(c="rate"))
            )
        # 与 settings_store.set 同一条语句，只是必须走本事务的游标
        cur.execute(
            "INSERT INTO app_settings (`key`, `value`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
            (_FX_DIRECTION_KEY, _FX_DIRECTION),
        )


def _migrate_card_vram_to_core_no() -> None:
    """把 cards.vram 改名成 core_no：显卡不再记显存，改记核心上的丝印编号。

    用 CHANGE 而不是「加新列 + 留着旧列」，是因为这一栏换的是含义不是用途——留着一个
    永远为空的 vram 列，以后每次看表结构都要想一遍它还算不算数。
    """
    if not _has_column("cards", "vram") or _has_column("cards", "core_no"):
        return  # 已经改过，或本来就是新结构
    log.info("迁移：cards.vram 改名为 core_no（显存 → 核心编号）")
    db.execute(
        "ALTER TABLE cards CHANGE COLUMN vram core_no VARCHAR(32) NULL "
        "COMMENT 'GPU 核心上的丝印编号，用来证明核心没被换过'"
    )


def _migrate_platform_column_width() -> None:
    """把 cards / devices 的 source_platform 从 VARCHAR(16) 放宽到 32。

    原来只存 yahoo / mercari / other 三个 key，16 够用；改成字典表之后名字由用户自己起，
    16 个字符会把「Yahoo! Auction Japan」这种截断。加宽是无损的，跑多少遍都一样
    （已经 >= 32 就跳过），所以不用像换汇率口径那样记标记。
    """
    for table in ("cards", "devices"):
        width = db.query_scalar(
            "SELECT CHARACTER_MAXIMUM_LENGTH AS n FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = 'source_platform'",
            (table,),
            default=0,
        )
        if not width or int(width) >= 32:
            continue
        log.info("迁移：%s.source_platform 放宽到 VARCHAR(32)", table)
        # 表名来自上面这个固定的元组，不是外部输入
        db.execute(
            "ALTER TABLE `{t}` MODIFY COLUMN source_platform VARCHAR(32) NULL "
            "COMMENT 'source_platforms 字典里的 name'".format(t=table)
        )


# pool_confirmed_at 是后加的闸门列：在它之前，只要 fund_source='pool' 池子就已经扣了钱。
# 补上这列后那些行会变成「未确认」，下一次保存就把扣款删掉——池内余额凭空涨回来，
# 成本也从注资汇率退回市场牌价。所以建完列要把存量的 pool 行一次性标成已确认。
# 这是改存量数据的迁移，跑第二遍会把用户后来主动撤销的行又标回已确认，
# 所以照 _migrate_fx_rate_direction 的办法在 app_settings 里记一个做过的标记。
_POOL_CONFIRM_KEY = "pool_confirm_backfilled"


def _migrate_backfill_pool_confirmed() -> None:
    """把补列之前就在走资金池的卡片 / 整机标成「已确认扣除」。做过一次就跳过。

    时间取 purchase_date（那天的钱就该那天出池），没有购入日的退回 created_at——
    确认时间只用于展示与「有没有确认过」，FIFO 分摊吃的是 fund_draws.draw_date。
    """
    if settings_store.get(_POOL_CONFIRM_KEY):
        return
    for table in ("cards", "devices"):
        if not _has_column(table, "pool_confirmed_at"):
            return  # 列还没补上，等下次启动
    log.info("迁移：把存量的资金池卡片 / 整机标为已确认扣除")
    with db.transaction() as cur:
        # 表名来自上面这个固定的元组，不是外部输入
        for table in ("cards", "devices"):
            cur.execute(
                "UPDATE `{t}` SET pool_confirmed_at = COALESCE(purchase_date, created_at, NOW()) "
                "WHERE fund_source = 'pool' AND pool_confirmed_at IS NULL".format(t=table)
            )
        # 与 settings_store.set 同一条语句，只是必须走本事务的游标
        cur.execute(
            "INSERT INTO app_settings (`key`, `value`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
            (_POOL_CONFIRM_KEY, "1"),
        )


# 资金池改成由归属人决定（cards.uses_pool）。那之前「这件货的钱谁出」记在 fund_shares
# 的出资比例上，还要点「确认扣除」才动池子；之后只看 owner。存量数据要搬一次：
# 1. 有比例、还没有归属人的货，把比例最大的那个人写成归属人（实际数据全是单人 100%）；
# 2. 按新规则把全部货的扣款重新同步一遍——设了归属人却从没确认过扣除的货，要在这一步
#    才开始扣钱，没有哪一次保存会替它们补上。
# 第 1 步改存量数据，跑第二遍会把用户后来主动清空的归属人又填回去，所以照
# _migrate_fx_rate_direction 的办法记一个做过的标记。fund_shares 表与 fund_source /
# pool_confirmed_at 两列按惯例只留不删。
_SHARES_TO_OWNER_KEY = "shares_to_owner_migrated"


def _migrate_injection_earmark_fk() -> None:
    """给 fund_injections 的两列专款归属补外键（ON DELETE SET NULL）。

    列由 _MIGRATIONS 补上，外键 ALTER 不了已建好的表，只能在这里按需加。SET NULL 而不是
    CASCADE：货删了，那笔钱仍然是真金白银进过池子的，退回成普通注资，而不是跟着消失。
    """
    for col, table, name in (("card_id", "cards", "fk_fund_injections_card"),
                             ("device_id", "devices", "fk_fund_injections_device")):
        if not _has_column("fund_injections", col):
            continue
        has_fk = int(db.query_scalar(
            "SELECT COUNT(*) AS c FROM information_schema.TABLE_CONSTRAINTS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'fund_injections' "
            "AND CONSTRAINT_NAME = %s", (name,), default=0) or 0)
        if not has_fk:
            log.info("迁移：fund_injections.%s 增加外键", col)
            # 列名、表名、约束名都来自上面这个固定的元组
            db.execute(
                f"ALTER TABLE fund_injections ADD CONSTRAINT {name} "
                f"FOREIGN KEY ({col}) REFERENCES {table} (id) ON DELETE SET NULL"
            )


def _migrate_injection_sale_links() -> None:
    """给 fund_injections 的出售回流三列补唯一键与外键。

    列由 _MIGRATIONS 补上，键 ALTER 不了已建好的表，只能在这里按需加。删法照表定义：
    卡 / 整机删了，它卖出的那笔回流跟着没（与扣款的级联一致）；部件删了只置空，
    让同步看见孤儿行再删，池子才会重算（理由见表定义的注释）。
    """
    for col, ref, on_delete, fk, uk in (
        ("sale_card_id", "cards", "CASCADE",
         "fk_fund_injections_sale_card", "uk_fund_injections_sale_card"),
        ("sale_device_id", "devices", "CASCADE", "fk_fund_injections_sale_device", None),
        ("sale_part_id", "device_parts", "SET NULL",
         "fk_fund_injections_sale_part", "uk_fund_injections_sale_part"),
    ):
        if not _has_column("fund_injections", col):
            continue
        # 列名、表名、键名都来自上面这个固定的元组
        if uk and not _has_index("fund_injections", uk):
            log.info("迁移：fund_injections.%s 增加唯一键", col)
            db.execute(f"ALTER TABLE fund_injections ADD UNIQUE KEY {uk} ({col})")
        has_fk = int(db.query_scalar(
            "SELECT COUNT(*) AS c FROM information_schema.TABLE_CONSTRAINTS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'fund_injections' "
            "AND CONSTRAINT_NAME = %s", (fk,), default=0) or 0)
        if not has_fk:
            log.info("迁移：fund_injections.%s 增加外键", col)
            db.execute(
                f"ALTER TABLE fund_injections ADD CONSTRAINT {fk} "
                f"FOREIGN KEY ({col}) REFERENCES {ref} (id) ON DELETE {on_delete}"
            )


def _sync_sale_returns() -> None:
    """把日元售价的回流按当前数据同步一遍，有变化就重算资金池。

    回流是后加的规则：在它之前就以日元卖掉的货，没有哪一次保存会替它们补上。同步只按
    当前数据比对、结果幂等，所以每次启动都跑，不用像改存量数据的迁移那样记标记——
    顺带也兜住了「某次保存同步到一半失败」的情形。
    """
    try:
        # 在函数里 import 是为了避开 funds → schema 的循环依赖
        from src import funds

        if funds.sync_all_sale_returns():
            result = funds.rebuild()
            for w in result.get("warnings", []):
                log.warning("同步出售回流后重算资金池：%s", w)
    except Exception as exc:  # noqa: BLE001  同步失败不该拖垮启动
        log.warning("同步出售回流失败：%s", exc)


def _sync_package_statuses() -> None:
    """包裹里货的状态按包裹当前的单号 / 回款对一遍（规则见 api/packages_api.py）。
    幂等、每次启动都跑，理由同 _sync_sale_returns。"""
    try:
        # 在函数里 import：api 层依赖 schema，反过来顶层 import 就成环了
        from src.api import packages_api

        changed = packages_api.resync_statuses()
        if changed:
            log.info("按包裹同步货的状态：%d 件", changed)
    except Exception as exc:  # noqa: BLE001  同步失败不该拖垮启动
        log.warning("按包裹同步货的状态失败：%s", exc)


def _migrate_shares_to_owner() -> None:
    if settings_store.get(_SHARES_TO_OWNER_KEY):
        return
    if not _has_column("fund_injections", "card_id"):
        return
    for table in ("cards", "devices"):
        if not _has_column(table, "owner"):
            return  # 列还没补上，等下次启动
    log.info("迁移：出资比例 → 归属人，资金池改由归属人扣款")
    with db.transaction() as cur:
        # 第 0 步：早就设了归属人、却从没确认过扣除的货（当时是自有资金买的，后来才补的
        # 归属人）。按新规则它们要开始扣池，可它们的钱当初并不是从池里出的——直接扣的话，
        # 它们会按 FIFO 吃掉归属人最早那几批注资，把后面那些本来就走池子的货挤成欠款。
        # 所以给每件补一笔专款注资：金额 = 它能进池的日元（购入价 + 国际运费），汇率 =
        # 它原来的购入汇率，日期 = 购入日。扣完正好为零，成本与原来按牌价算的一致。
        # 没有购入汇率的（成本本来就算不出来）不补，照常扣，以免凭空造一个汇率。
        from src.funds import poolable_amounts  # 避开 funds → schema 的循环依赖

        for col, table in (("card_id", "cards"), ("device_id", "devices")):
            cur.execute(
                f"SELECT * FROM {table} WHERE is_draft = 0 AND owner IS NOT NULL "
                f"AND owner <> '' AND pool_confirmed_at IS NULL"
            )
            for row in cur.fetchall():
                amount = sum(poolable_amounts(row).values())
                if not amount or not row.get("purchase_fx_rate") or not row.get("purchase_date"):
                    continue
                cur.execute(
                    f"INSERT INTO fund_injections (inject_date, amount, currency, fx_rate, fx_date, "
                    f"fx_manual, contributor, inject_type, {col}, note) "
                    f"VALUES (%s, %s, 'JPY', %s, %s, 1, %s, 'forex', %s, %s)",
                    (row["purchase_date"], amount, row["purchase_fx_rate"],
                     row.get("purchase_fx_date") or row["purchase_date"], row["owner"], row["id"],
                     f"历史货补录：{row['mgmt_no']} 专款，按原购入汇率"),
                )
                log.info("迁移：为 %s 补录专款注资 %s 日元（%s）", row["mgmt_no"], amount, row["owner"])

        # 表名与列名来自下面这个固定的元组，不是外部输入
        for col, table in (("card_id", "cards"), ("device_id", "devices")):
            cur.execute(
                f"SELECT {col} AS oid, contributor, share_pct FROM fund_shares "
                f"WHERE {col} IS NOT NULL ORDER BY {col}, share_pct DESC, id"
            )
            top: Dict[int, str] = {}
            multi = set()
            for row in cur.fetchall():
                oid = int(row["oid"])
                if oid in top:
                    multi.add(oid)
                else:
                    top[oid] = row["contributor"]
            if multi:
                # 多人分摊的货只能归给一个人，记下来让人核对
                log.warning("迁移：%s %s 原来是多人出资，归属人取了比例最大的那位",
                            table, sorted(multi))
            for oid, name in top.items():
                cur.execute(
                    f"UPDATE {table} SET owner = %s WHERE id = %s AND owner IS NULL",
                    (name, oid),
                )
        cur.execute(
            "INSERT INTO app_settings (`key`, `value`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
            (_SHARES_TO_OWNER_KEY, "1"),
        )
    # 第 2 步不进事务：它只是按当前数据把派生出来的扣款与分摊重算一遍，失败了下次保存
    # 或在资金池页点「重算」都能补回来。在函数里 import 是为了避开 funds → schema 的循环依赖。
    try:
        from src import funds

        result = funds.resync_all()
        for w in result.get("warnings", []):
            log.warning("迁移后重算资金池：%s", w)
    except Exception as exc:  # noqa: BLE001  重算失败不该拖垮启动
        log.warning("迁移后重算资金池失败：%s", exc)


def _migrate_owner_fks() -> None:
    """给 owner_id / contributor_id 补指向 users 的外键（RESTRICT：名下有货有钱的人删不掉）。

    列由 _MIGRATIONS 补上，外键 ALTER 不了已建好的表，只能在这里按需加。
    """
    for table, col, _unit in people.REFERENCES:
        name = f"fk_{table}_{col[:-3]}"   # fk_cards_owner / fk_fund_draws_contributor
        if not _has_column(table, col):
            continue
        has_fk = int(db.query_scalar(
            "SELECT COUNT(*) AS c FROM information_schema.TABLE_CONSTRAINTS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND CONSTRAINT_NAME = %s",
            (table, name), default=0) or 0)
        if not has_fk:
            log.info("迁移：%s.%s 增加指向 users 的外键", table, col)
            # 表名、列名、约束名都来自 people.REFERENCES 那张固定的表
            db.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} "
                       f"FOREIGN KEY ({col}) REFERENCES users (id)")


def _migrate_package_buyer_fk() -> None:
    """老库的 packages 先于 buyers 建好，buyer_id 由 _MIGRATIONS 补列，外键只能在这里补。"""
    has_fk = int(db.query_scalar(
        "SELECT COUNT(*) AS c FROM information_schema.TABLE_CONSTRAINTS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'packages' AND CONSTRAINT_NAME = 'fk_packages_buyer'",
        default=0) or 0)
    if not has_fk:
        log.info("迁移：packages.buyer_id 增加指向 buyers 的外键")
        db.execute("ALTER TABLE packages ADD CONSTRAINT fk_packages_buyer FOREIGN KEY (buyer_id) REFERENCES buyers (id)")


# 归属人 / 出资人原来存的是名字（取自 fund_contributors 字典），改成关联用户之后要把存量
# 名字换成 users.id：每个出现过的名字先按「用户名或显示名相同」找人，找不到就以这个名字
# 为用户名建一个号（没有本地密码、不是管理员，管理员之后在用户管理里改名、设密码即可）。
# 想让某个名字落到已有账号上（比如「甘」就是 makuro），迁移前把那个账号的显示名改成它。
# 改存量数据、跑第二遍会把用户后来主动清空的归属人又从老名字列里填回去，所以照
# _migrate_fx_rate_direction 的办法记一个做过的标记。只认真正被货或钱引用的名字：
# 字典里从没用过的（多是 allow-create 时手滑敲出来的）不建号。
_OWNER_TO_USERS_KEY = "owner_to_users_migrated"

# (表, 老的名字列, 新的 id 列)
_OWNER_NAME_COLUMNS: List[Tuple[str, str, str]] = [
    ("cards", "owner", "owner_id"),
    ("devices", "owner", "owner_id"),
    ("device_parts", "owner", "owner_id"),
    ("fund_injections", "contributor", "contributor_id"),
    ("fund_draws", "contributor", "contributor_id"),
]


def _migrate_owner_to_users() -> None:
    if settings_store.get(_OWNER_TO_USERS_KEY):
        return
    for table, old, new in _OWNER_NAME_COLUMNS:
        if not _has_column(table, old) or not _has_column(table, new):
            return  # 列还没补上，等下次启动
    from src.security import NO_PASSWORD

    with db.transaction() as cur:
        names: List[str] = []
        # 表名与列名来自 _OWNER_NAME_COLUMNS 这张固定的表
        for table, old, _new in _OWNER_NAME_COLUMNS:
            cur.execute(f"SELECT DISTINCT TRIM({old}) AS n FROM {table} "
                        f"WHERE {old} IS NOT NULL AND TRIM({old}) <> ''")
            for row in cur.fetchall():
                # 列是 _ci 排序规则，「C2」和「c2」在库里本来就是同一个值，这里也按一个算
                if not any(row["n"].casefold() == n.casefold() for n in names):
                    names.append(row["n"])
        for name in names:
            cur.execute(
                f"SELECT id, username FROM users WHERE {people.SHOWN_NAME_SQL} = %s OR username = %s "
                f"ORDER BY ({people.SHOWN_NAME_SQL} = %s) DESC, id LIMIT 1",
                (name, name, name))
            user = cur.fetchone()
            if user:
                user_id = int(user["id"])
                log.info("迁移：归属人「%s」→ 已有用户 %s", name, user["username"])
            else:
                cur.execute(
                    "INSERT INTO users (username, password_hash, is_active, is_admin) "
                    "VALUES (%s, %s, 1, 0)", (name[:64], NO_PASSWORD))
                user_id = int(cur.lastrowid)
                log.warning("迁移：归属人「%s」没有对应账号，已新建同名用户（无密码，请在用户管理里设置）", name)
            for table, old, new in _OWNER_NAME_COLUMNS:
                cur.execute(
                    f"UPDATE {table} SET {new} = %s WHERE {new} IS NULL AND TRIM({old}) = %s",
                    (user_id, name))
        cur.execute(
            "INSERT INTO app_settings (`key`, `value`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)",
            (_OWNER_TO_USERS_KEY, "1"),
        )
    if not names:
        return
    # 扣款与出售回流上的出资人由货的归属人派生，按新列再同步一遍、整体重算——分组键从名字
    # 换成了 id，一一对应，算出来的成本应与迁移前完全一致。失败了下次保存或点「重算」能补回来。
    try:
        from src import funds  # 避开 funds → schema 的循环依赖

        result = funds.resync_all()
        for w in result.get("warnings", []):
            log.warning("迁移后重算资金池：%s", w)
    except Exception as exc:  # noqa: BLE001  重算失败不该拖垮启动
        log.warning("迁移后重算资金池失败：%s", exc)


def init() -> None:
    """建库 → 建表 → 补列 → 结构迁移 → 数据迁移 → 灌入首次运行的种子数据。可重复执行。"""
    db.ensure_database()
    for name, ddl in _TABLES:
        db.execute(ddl)
        log.debug("表就绪：%s", name)
    for table, column, ddl in _MIGRATIONS:
        _ensure_column(table, column, ddl)
    _migrate_gpu_models_standalone()
    _migrate_catalog_keys()
    _seed_catalog()
    _seed_catalog_specs()
    _migrate_fund_draws_devices()
    _migrate_card_vram_to_core_no()
    _migrate_platform_column_width()
    _migrate_fx_rate_direction()
    _migrate_backfill_pool_confirmed()
    _cleanup_stale_drafts()
    _migrate_injection_earmark_fk()
    _migrate_injection_sale_links()
    _migrate_owner_fks()
    _migrate_package_buyer_fk()
    _migrate_shares_to_owner()
    # 必须在 _migrate_shares_to_owner（它写的还是名字）之后、_sync_sale_returns 之前：
    # 回流同步按 owner_id 找人，id 还没填的话会把全部回流当成「没有归属人」删掉
    _migrate_owner_to_users()
    _migrate_simplified_statuses()
    _sync_sale_returns()
    _sync_package_statuses()
    _seed()


def _migrate_simplified_statuses() -> None:
    """把已去掉的状态换成并入的那个（_RETIRED_STATUSES）。

    它改存量数据却不用像 _migrate_fx_rate_direction 那样记标记：换过去的值都是现行状态，
    而老状态再也写不进来（各处 validate_status 只认 CARD_STATUSES），跑多少遍结果都一样。
    状态日志也一起换，否则时间轴上会出现已经没有译文的裸 key。
    """
    targets = [
        ("cards", "status"), ("devices", "status"), ("device_parts", "status"),
        ("card_status_logs", "from_status"), ("card_status_logs", "to_status"),
        ("device_status_logs", "from_status"), ("device_status_logs", "to_status"),
    ]
    for old, new in _RETIRED_STATUSES.items():
        for table, column in targets:
            # 表名列名来自上面的常量，不是用户输入
            changed = db.execute(f"UPDATE {table} SET {column} = %s WHERE {column} = %s", (new, old))
            if changed:
                log.info("状态迁移：%s.%s %s → %s，%d 行", table, column, old, new, changed)


def _cleanup_stale_drafts() -> None:
    """清掉超过 2 小时没定稿的草稿（卡片与整机都算）。

    正常流程里草稿要么存下改动（转正）、要么离开详情页时被删；只有「点了新增又直接关掉浏览器」
    才会残留。2 小时的阈值保证正在编辑中的草稿（刚建几秒）不会被误删，即使期间热重载了。
    连带 card_media / device_parts 由外键级联删除；图床上的文件成孤儿（可接受，仅占空间）。
    """
    try:
        removed_devices = db.execute(
            "DELETE FROM devices WHERE is_draft = 1 AND created_at < (NOW() - INTERVAL 2 HOUR)"
        )
        if removed_devices:
            log.info("清理了 %d 台过期草稿设备", removed_devices)
        removed_cards = db.execute(
            "DELETE FROM cards WHERE is_draft = 1 AND created_at < (NOW() - INTERVAL 2 HOUR)"
        )
        if removed_cards:
            log.info("清理了 %d 张过期草稿卡", removed_cards)
        if removed_cards or removed_devices:
            # 草稿上若开过「从资金池扣除」，它的扣款刚被外键连带删掉了：重算一次，
            # 把那笔钱还给池子，后面的扣款也才吃得到。在函数里 import 是为了避开
            # funds → schema 的循环依赖。
            from src import funds

            funds.rebuild()
    except Exception as exc:  # noqa: BLE001  清理失败不该拖垮启动
        log.warning("清理草稿失败：%s", exc)


def _seed() -> None:
    """首次运行的种子数据：默认管理员 + 购买平台字典。品牌字典另由 _seed_catalog 灌，型号不预置。"""
    from src.security import hash_password

    # 平台和品牌不一样，必须预置：库里已有的卡片存的就是 yahoo / mercari / other，
    # 字典空着的话那些行在下拉里选不中，看着像数据丢了。只在表为空时灌一次，
    # 用户后来删掉哪个都不会被重新塞回来。
    if not db.query_scalar("SELECT COUNT(*) AS c FROM source_platforms", default=0):
        db.execute(
            "INSERT INTO source_platforms (name, sort_order) VALUES " +
            ", ".join(["(%s, %s)"] * len(SOURCE_PLATFORM_SEEDS)),
            [x for i, name in enumerate(SOURCE_PLATFORM_SEEDS) for x in (name, i)],
        )
        log.info("已灌入默认购买平台：%s", " / ".join(SOURCE_PLATFORM_SEEDS))

    # 按用户名判断而不是 COUNT==0：库里若已有一张旧的 users 表（有其他行、但没有 admin），
    # 用 COUNT 判断会以为「已初始化」而跳过，导致没有可登录的账号。
    admin = db.query_one("SELECT id, is_admin FROM users WHERE username = %s", ("admin",))
    if not admin:
        db.insert(
            "INSERT INTO users (username, password_hash, is_active, is_admin) VALUES (%s, %s, 1, 1)",
            ("admin", hash_password("admin")),
        )
        log.warning("已创建默认管理员 admin / admin —— 请登录后立即在「系统配置」中改密码")
    elif not admin["is_admin"]:
        # 旧表迁移后 is_admin 默认补成了 0：把内置的 admin 账号提回管理员，
        # 否则它进不了「系统配置」里的数据库/账号等管理员专属页面。
        db.execute("UPDATE users SET is_admin = 1 WHERE id = %s", (admin["id"],))
        log.info("已将已存在的 admin 账号提升为管理员")
