"""100 条 NL2SQL 测试用例，每条包含 question、key_columns 和 reference_sql

覆盖维度：全年、整月、季度、半年/区间/截至、过程数据、两表关联、10 轮连续追问，
以及口语化问法和多轮口语化长对话。
所有日期口径都落在 data.sqlite 的实际数据范围（2024-01-01 ~ 2026-09-30）内。

key_columns 是本题必须匹配的指标列，评估时只比对这些列，列别名与辅助列不参与评分。
reference_sql 是期望的正确答案，用于 evaluator 做结果比对；口径与 nl2sql.py 的注册表保持一致。
"""

CASES = [
    # ============ 一、全年（7条） ============
    {
        "id": "year-01",
        "category": "全年/整体汇总",
        "question": "帮我看看2025年一整年整体回收金额、金额回收率和案件回收率分别是多少",
        "key_columns": ["回收金额", "金额回收率", "案件回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
        """,
    },
    {
        "id": "year-02",
        "category": "全年/员工排名",
        "question": "2024年一整年各员工回收金额排名前5，帮我列一下分别是多少",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2024-01-01' AND 日期 < '2025-01-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "year-03",
        "category": "全年/月度趋势",
        "question": "2025年全年每月回收金额和案件回收率走势怎么样",
        "key_columns": ["月份", "回收金额", "案件回收率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(出催金额) AS 回收金额,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "year-04",
        "category": "全年/截至月份",
        "question": "2026年1月到9月底，整体金额回收率是多少",
        "key_columns": ["金额回收率"],
        "reference_sql": """
            SELECT SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-10-01'
        """,
    },
    {
        "id": "year-05",
        "category": "全年/规模汇总",
        "question": "2025年一整年员工数和案件数分别是多少，整体回收金额一共多少",
        "key_columns": ["员工数", "案件数", "回收金额"],
        "reference_sql": """
            SELECT
                COUNT(DISTINCT 工号) AS 员工数,
                COUNT(*) AS 案件数,
                SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
        """,
    },
    {
        "id": "year-06",
        "category": "全年/案件数排名",
        "question": "2025年一整年案件数最多的前10个员工是谁",
        "key_columns": ["工号", "案件数"],
        "reference_sql": """
            SELECT 工号, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
            GROUP BY 工号
            ORDER BY 案件数 DESC
            LIMIT 10
        """,
    },
    {
        "id": "year-07",
        "category": "全年/月均口径",
        "question": "2025年一整年整体算下来，月均回收金额是多少",
        "key_columns": ["月均回收金额"],
        "reference_sql": """
            SELECT SUM(出催金额) / NULLIF(COUNT(DISTINCT substr(日期, 1, 7)), 0) AS 月均回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
        """,
    },

    # ============ 二、整月（7条） ============
    {
        "id": "month-08",
        "category": "整月/整体汇总",
        "question": "2026年9月这一个月整体回收金额和金额回收率是多少",
        "key_columns": ["回收金额", "金额回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-09-01' AND 日期 < '2026-10-01'
        """,
    },
    {
        "id": "month-09",
        "category": "整月/员工排名",
        "question": "2026年3月这一个月回收金额排名前5的员工是谁",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-03-01' AND 日期 < '2026-04-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "month-10",
        "category": "整月/案件回收率",
        "question": "2025年12月这一个月整体案件回收率是多少",
        "key_columns": ["案件回收率"],
        "reference_sql": """
            SELECT COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-12-01' AND 日期 < '2026-01-01'
        """,
    },
    {
        "id": "month-11",
        "category": "整月/每日趋势",
        "question": "2025年8月这一个月每天回收金额的走势怎么样",
        "key_columns": ["日期", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 10) AS 日期, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-08-01' AND 日期 < '2025-09-01'
            GROUP BY 日期
            ORDER BY 日期
        """,
    },
    {
        "id": "month-12",
        "category": "整月/案件数排名",
        "question": "2024年11月这一个月各员工案件数从高到低怎么排",
        "key_columns": ["工号", "案件数"],
        "reference_sql": """
            SELECT 工号, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2024-11-01' AND 日期 < '2024-12-01'
            GROUP BY 工号
            ORDER BY 案件数 DESC
        """,
    },
    {
        "id": "month-13",
        "category": "整月/个人查询",
        "question": "2026年6月这一个月N020124的回收金额和案件数是多少",
        "key_columns": ["回收金额", "案件数"],
        "reference_sql": """
            SELECT SUM(出催金额) AS 回收金额, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-06-01' AND 日期 < '2026-07-01'
              AND 工号 = 'N020124'
        """,
    },
    {
        "id": "month-14",
        "category": "整月/过程指标",
        "question": "2026年2月这一个月整体平均触碰率、平均渗透率和平均电话码分别是多少",
        "key_columns": ["平均触碰率", "平均渗透率", "平均电话码"],
        "reference_sql": """
            SELECT
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-02-01' AND 日期 < '2026-03-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
        """,
    },

    # ============ 三、季度（7条） ============
    {
        "id": "quarter-15",
        "category": "季度/整体汇总",
        "question": "2026年第三季度整体回收金额和金额回收率是多少",
        "key_columns": ["回收金额", "金额回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
        """,
    },
    {
        "id": "quarter-16",
        "category": "季度/员工排名",
        "question": "2025年第四季度回收金额排名前10的员工是谁",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 10
        """,
    },
    {
        "id": "quarter-17",
        "category": "季度/案件数排名",
        "question": "2026年第一季度案件数排名前5的员工是谁",
        "key_columns": ["工号", "案件数"],
        "reference_sql": """
            SELECT 工号, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-04-01'
            GROUP BY 工号
            ORDER BY 案件数 DESC
            LIMIT 5
        """,
    },
    {
        "id": "quarter-18",
        "category": "季度/月度趋势",
        "question": "2025年第二季度每个月的回收金额走势怎么样",
        "key_columns": ["月份", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 7) AS 月份, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-04-01' AND 日期 < '2025-07-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "quarter-19",
        "category": "季度/案件回收率",
        "question": "2024年第三季度整体案件回收率是多少",
        "key_columns": ["案件回收率"],
        "reference_sql": """
            SELECT COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2024-07-01' AND 日期 < '2024-10-01'
        """,
    },
    {
        "id": "quarter-20",
        "category": "季度/个人查询",
        "question": "2026年第二季度N020123的回收金额和金额回收率是多少",
        "key_columns": ["回收金额", "金额回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
              AND 工号 = 'N020123'
        """,
    },
    {
        "id": "quarter-21",
        "category": "季度/月均口径",
        "question": "2025年第一季度整体月均回收金额是多少",
        "key_columns": ["月均回收金额"],
        "reference_sql": """
            SELECT SUM(出催金额) / NULLIF(COUNT(DISTINCT substr(日期, 1, 7)), 0) AS 月均回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-04-01'
        """,
    },

    # ============ 四、半年 / 区间 / 截至（5条） ============
    {
        "id": "range-22",
        "category": "半年/员工排名",
        "question": "2025年上半年回收金额排名前5的员工是谁",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "range-23",
        "category": "半年/整体汇总",
        "question": "2025年下半年整体金额回收率和案件回收率分别是多少",
        "key_columns": ["金额回收率", "案件回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-07-01' AND 日期 < '2026-01-01'
        """,
    },
    {
        "id": "range-24",
        "category": "半年/月度趋势",
        "question": "2026年上半年每个月的回收金额走势怎么样",
        "key_columns": ["月份", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 7) AS 月份, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-07-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "range-25",
        "category": "区间/员工排名",
        "question": "2025年7月到2025年12月各员工回收金额排名怎么样",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-07-01' AND 日期 < '2026-01-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
        """,
    },
    {
        "id": "range-26",
        "category": "截至/累计汇总",
        "question": "到2026年6月30日为止，累计回收金额和案件数是多少",
        "key_columns": ["回收金额", "案件数"],
        "reference_sql": """
            SELECT SUM(出催金额) AS 回收金额, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 < '2026-07-01'
        """,
    },

    # ============ 五、过程数据（10条） ============
    {
        "id": "process-27",
        "category": "过程/整月员工排名",
        "question": "2026年8月这一个月各员工平均触碰率排名怎么样",
        "key_columns": ["工号", "平均触碰率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            ORDER BY 平均触碰率 DESC
        """,
    },
    {
        "id": "process-28",
        "category": "过程/季度整体",
        "question": "2025年第四季度整体平均渗透率是多少",
        "key_columns": ["平均渗透率"],
        "reference_sql": """
            SELECT SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
        """,
    },
    {
        "id": "process-29",
        "category": "过程/每日趋势",
        "question": "2026年上半年每天平均触碰率的走势怎么样",
        "key_columns": ["日期", "触碰率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 10) AS 日期,
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 触碰率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-07-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 日期
            ORDER BY 日期
        """,
    },
    {
        "id": "process-30",
        "category": "过程/全年排名",
        "question": "2025年一整年平均电话码最高的前5个员工是谁",
        "key_columns": ["工号", "平均电话码"],
        "reference_sql": """
            SELECT
                工号,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            ORDER BY 平均电话码 DESC
            LIMIT 5
        """,
    },
    {
        "id": "process-31",
        "category": "过程/个人每日",
        "question": "2026年9月这一个月N020123每天的平均触碰率、平均渗透率和平均电话码分别是多少",
        "key_columns": ["日期", "触碰率", "渗透率", "电话码"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 10) AS 日期,
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 触碰率,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 渗透率,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-09-01' AND 日期 < '2026-10-01'
              AND 工号 = 'N020123'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 日期
            ORDER BY 日期
        """,
    },
    {
        "id": "process-32",
        "category": "过程/季度员工均值",
        "question": "2025年第三季度各员工平均触碰率、平均渗透率和平均电话码分别是多少",
        "key_columns": ["工号", "平均触碰率", "平均渗透率", "平均电话码"],
        "reference_sql": """
            SELECT
                工号,
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2025-07-01' AND 日期 < '2025-10-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
        """,
    },
    {
        "id": "process-33",
        "category": "过程/年度月度趋势",
        "question": "2024年一整年每个月的平均触碰率走势怎么样",
        "key_columns": ["月份", "平均触碰率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2024-01-01' AND 日期 < '2025-01-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "process-34",
        "category": "过程/阈值筛选",
        "question": "2026年1月这一个月平均渗透率大于0.6的员工都有谁",
        "key_columns": ["工号", "平均渗透率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-02-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            HAVING 平均渗透率 > 0.6
            ORDER BY 平均渗透率 DESC
        """,
    },
    {
        "id": "process-35",
        "category": "过程/半年排名",
        "question": "2025年上半年平均渗透率最高的前10个员工是谁",
        "key_columns": ["工号", "平均渗透率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            ORDER BY 平均渗透率 DESC
            LIMIT 10
        """,
    },
    {
        "id": "process-36",
        "category": "过程/截至排名",
        "question": "2026年1月到9月底各员工平均电话码排名怎么样",
        "key_columns": ["工号", "平均电话码"],
        "reference_sql": """
            SELECT
                工号,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-10-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            ORDER BY 平均电话码 DESC
        """,
    },

    # ============ 六、两表关联（4条） ============
    {
        "id": "join-37",
        "category": "两表关联/季度对比",
        "question": "2026年第三季度各员工平均触碰率和金额回收率对比一下",
        "key_columns": ["工号", "平均触碰率", "金额回收率"],
        "reference_sql": """
            SELECT p.工号, p.平均触碰率, r.金额回收率
            FROM (
                SELECT
                    工号,
                    SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
            ) p
            LEFT JOIN (
                SELECT
                    工号,
                    SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
                GROUP BY 工号
            ) r ON p.工号 = r.工号
            ORDER BY p.平均触碰率 DESC
        """,
    },
    {
        "id": "join-38",
        "category": "两表关联/全年对比",
        "question": "2025年一整年各员工平均触碰率和案件回收率对比一下",
        "key_columns": ["工号", "平均触碰率", "案件回收率"],
        "reference_sql": """
            SELECT p.工号, p.平均触碰率, r.案件回收率
            FROM (
                SELECT
                    工号,
                    SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
            ) p
            LEFT JOIN (
                SELECT
                    工号,
                    COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
                GROUP BY 工号
            ) r ON p.工号 = r.工号
            ORDER BY p.平均触碰率 DESC
        """,
    },
    {
        "id": "join-39",
        "category": "两表关联/整月对比",
        "question": "2026年8月这一个月各员工平均渗透率和回收金额对比一下",
        "key_columns": ["工号", "平均渗透率", "回收金额"],
        "reference_sql": """
            SELECT p.工号, p.平均渗透率, r.回收金额
            FROM (
                SELECT
                    工号,
                    SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
            ) p
            LEFT JOIN (
                SELECT 工号, SUM(出催金额) AS 回收金额
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
                GROUP BY 工号
            ) r ON p.工号 = r.工号
            ORDER BY p.平均渗透率 DESC
        """,
    },
    {
        "id": "join-40",
        "category": "两表关联/季度月度趋势",
        "question": "2025年第四季度每个月的平均渗透率和金额回收率走势怎么样",
        "key_columns": ["月份", "平均渗透率", "金额回收率"],
        "reference_sql": """
            SELECT p.月份, p.平均渗透率, r.金额回收率
            FROM (
                SELECT
                    substr(日期, 1, 7) AS 月份,
                    SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 月份
            ) p
            LEFT JOIN (
                SELECT
                    substr(日期, 1, 7) AS 月份,
                    SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
                GROUP BY 月份
            ) r ON p.月份 = r.月份
            ORDER BY p.月份
        """,
    },

    # ============ 七、10 轮连续追问（起始：2025年全年各员工回收金额排名前10） ============
    {
        "id": "follow-41",
        "category": "追问/第1轮/换时间",
        "question": "上一轮问题：2025年一整年回收金额排名前10的员工是谁\n当前问题：那2026年第三季度呢",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 10
        """,
    },
    {
        "id": "follow-42",
        "category": "追问/第2轮/换指标",
        "question": "上一轮问题：2026年第三季度回收金额排名前10的员工是谁\n当前问题：换成金额回收率来排",
        "key_columns": ["工号", "金额回收率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 工号
            ORDER BY 金额回收率 DESC
            LIMIT 10
        """,
    },
    {
        "id": "follow-43",
        "category": "追问/第3轮/换口径",
        "question": "上一轮问题：2026年第三季度各员工金额回收率排名前10\n当前问题：换成案件回收率再排一下",
        "key_columns": ["工号", "案件回收率"],
        "reference_sql": """
            SELECT
                工号,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 工号
            ORDER BY 案件回收率 DESC
            LIMIT 10
        """,
    },
    {
        "id": "follow-44",
        "category": "追问/第4轮/改数量",
        "question": "上一轮问题：2026年第三季度各员工案件回收率排名前10\n当前问题：只看前5个",
        "key_columns": ["工号", "案件回收率"],
        "reference_sql": """
            SELECT
                工号,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 工号
            ORDER BY 案件回收率 DESC
            LIMIT 5
        """,
    },
    {
        "id": "follow-45",
        "category": "追问/第5轮/改粒度",
        "question": "上一轮问题：2026年第三季度各员工案件回收率排名前5\n当前问题：改成按月来看",
        "key_columns": ["月份", "案件回收率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "follow-46",
        "category": "追问/第6轮/换时间范围",
        "question": "上一轮问题：2026年第三季度每个月的案件回收率\n当前问题：时间换成2025年一整年",
        "key_columns": ["月份", "案件回收率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "follow-47",
        "category": "追问/第7轮/换指标",
        "question": "上一轮问题：2025年每个月的案件回收率\n当前问题：指标换成回收金额",
        "key_columns": ["月份", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 7) AS 月份, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "follow-48",
        "category": "追问/第8轮/加指标",
        "question": "上一轮问题：2025年每个月的回收金额\n当前问题：再把案件数也加上",
        "key_columns": ["月份", "回收金额", "案件数"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "follow-49",
        "category": "追问/第9轮/缩范围",
        "question": "上一轮问题：2025年每个月的回收金额和案件数\n当前问题：只看上半年",
        "key_columns": ["月份", "回收金额", "案件数"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "follow-50",
        "category": "追问/第10轮/换维度",
        "question": "上一轮问题：2025年上半年每个月的回收金额和案件数\n当前问题：换成按员工汇总",
        "key_columns": ["工号", "回收金额", "案件数"],
        "reference_sql": """
            SELECT
                工号,
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
        """,
    },

    # ============ 八、口语化单轮（15条） ============
    {
        "id": "voice-51",
        "category": "口语化/全年汇总",
        "question": "帮我看下2025年一整年回收金额是多少，金额回收率也一起给一下",
        "key_columns": ["回收金额", "金额回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
        """,
    },
    {
        "id": "voice-52",
        "category": "口语化/整月双率",
        "question": "2026年9月整体回收金额和金额回收率、案件回收率怎么样",
        "key_columns": ["金额回收率", "案件回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-09-01' AND 日期 < '2026-10-01'
        """,
    },
    {
        "id": "voice-53",
        "category": "口语化/整月排名",
        "question": "2026年8月哪几个员工回收金额最多？给前五就行",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "voice-54",
        "category": "口语化/季度月度趋势",
        "question": "2026年第三季度每个月的回收金额情况给我看看",
        "key_columns": ["月份", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 7) AS 月份, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "voice-55",
        "category": "口语化/个人半年汇总",
        "question": "N020123在2026年上半年的回收金额和案件数是多少",
        "key_columns": ["案件数", "回收金额"],
        "reference_sql": """
            SELECT COUNT(*) AS 案件数, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-07-01'
              AND 工号 = 'N020123'
        """,
    },
    {
        "id": "voice-56",
        "category": "口语化/过程整月整体",
        "question": "2026年3月这一个月大家平均电话码是多少",
        "key_columns": ["平均电话码"],
        "reference_sql": """
            SELECT SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-03-01' AND 日期 < '2026-04-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
        """,
    },
    {
        "id": "voice-57",
        "category": "口语化/过程半年排名",
        "question": "2025年下半年平均渗透率最高的十个员工是谁",
        "key_columns": ["工号", "平均渗透率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2025-07-01' AND 日期 < '2026-01-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            ORDER BY 平均渗透率 DESC
            LIMIT 10
        """,
    },
    {
        "id": "voice-58",
        "category": "口语化/截至累计",
        "question": "到2026年9月底为止，累计回收金额和案件数是多少",
        "key_columns": ["回收金额", "案件数"],
        "reference_sql": """
            SELECT SUM(出催金额) AS 回收金额, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-01-01' AND 日期 < '2026-10-01'
        """,
    },
    {
        "id": "voice-59",
        "category": "口语化/季度汇总",
        "question": "2025年第四季度整体回收金额和回收率怎么样",
        "key_columns": ["回收金额", "金额回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
        """,
    },
    {
        "id": "voice-60",
        "category": "口语化/个人季度",
        "question": "2026年第二季度N020124的金额回收率是多少",
        "key_columns": ["金额回收率"],
        "reference_sql": """
            SELECT SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
              AND 工号 = 'N020124'
        """,
    },
    {
        "id": "voice-61",
        "category": "口语化/过程每日趋势",
        "question": "2026年9月每天的平均触碰率和平均渗透率走势怎么样",
        "key_columns": ["日期", "触碰率", "渗透率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 10) AS 日期,
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 触碰率,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 渗透率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-09-01' AND 日期 < '2026-10-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 日期
            ORDER BY 日期
        """,
    },
    {
        "id": "voice-62",
        "category": "口语化/半年案件数排名",
        "question": "2025年上半年案件数最多的五个人是谁",
        "key_columns": ["工号", "案件数"],
        "reference_sql": """
            SELECT 工号, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
            GROUP BY 工号
            ORDER BY 案件数 DESC
            LIMIT 5
        """,
    },
    {
        "id": "voice-63",
        "category": "口语化/过程年度月度趋势",
        "question": "2025年每个月的平均电话码是怎么变化的",
        "key_columns": ["月份", "平均电话码"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "voice-64",
        "category": "口语化/全年员工数",
        "question": "2024年一整年有多少员工参与过回收",
        "key_columns": ["员工数"],
        "reference_sql": """
            SELECT COUNT(DISTINCT 工号) AS 员工数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2024-01-01' AND 日期 < '2025-01-01'
        """,
    },
    {
        "id": "voice-65",
        "category": "口语化/过程阈值筛选",
        "question": "2026年6月平均渗透率超过0.6的人都有谁",
        "key_columns": ["工号", "平均渗透率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-06-01' AND 日期 < '2026-07-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            HAVING 平均渗透率 > 0.6
            ORDER BY 平均渗透率 DESC
        """,
    },

    # ============ 九、口语化长对话（35条，7 组，每组 5 轮） ============
    # A 组：从“去年谁收钱最多”一路换指标、换粒度
    {
        "id": "talk-66",
        "category": "长对话/口语/A-1",
        "question": "上一轮问题：2025年回收金额排名前十的员工是谁\n当前问题：那2026年第三季度呢",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 10
        """,
    },
    {
        "id": "talk-67",
        "category": "长对话/口语/A-2",
        "question": "上一轮问题：2026年第三季度各员工回收金额排名前10\n当前问题：先别看金额了，看金额回收率，还是前十",
        "key_columns": ["工号", "金额回收率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 工号
            ORDER BY 金额回收率 DESC
            LIMIT 10
        """,
    },
    {
        "id": "talk-68",
        "category": "长对话/口语/A-3",
        "question": "上一轮问题：2026年第三季度各员工金额回收率排名前10\n当前问题：案件回收率也排一下前十呗",
        "key_columns": ["工号", "案件回收率"],
        "reference_sql": """
            SELECT
                工号,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 工号
            ORDER BY 案件回收率 DESC
            LIMIT 10
        """,
    },
    {
        "id": "talk-69",
        "category": "长对话/口语/A-4",
        "question": "上一轮问题：2026年第三季度各员工案件回收率排名前10\n当前问题：算了，就按案件回收率，按月看看2026年三季度的",
        "key_columns": ["月份", "案件回收率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "talk-70",
        "category": "长对话/口语/A-5",
        "question": "上一轮问题：2026年第三季度每个月的案件回收率\n当前问题：行，那把回收金额也加上",
        "key_columns": ["月份", "案件回收率", "回收金额"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率,
                SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },

    # B 组：从“八月整体回款”转到同比、排行、过程指标
    {
        "id": "talk-71",
        "category": "长对话/口语/B-1",
        "question": "上一轮问题：2026年8月整体回收金额和回收率怎么样\n当前问题：去年同期啥情况",
        "key_columns": ["回收金额", "金额回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-08-01' AND 日期 < '2025-09-01'
        """,
    },
    {
        "id": "talk-72",
        "category": "长对话/口语/B-2",
        "question": "上一轮问题：2025年8月整体回收金额和金额回收率\n当前问题：那看看2026年8月都是谁贡献的，前五",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "talk-73",
        "category": "长对话/口语/B-3",
        "question": "上一轮问题：2026年8月各员工回收金额排名前5\n当前问题：换成案件数排前五",
        "key_columns": ["工号", "案件数"],
        "reference_sql": """
            SELECT 工号, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
            GROUP BY 工号
            ORDER BY 案件数 DESC
            LIMIT 5
        """,
    },
    {
        "id": "talk-74",
        "category": "长对话/口语/B-4",
        "question": "上一轮问题：2026年8月各员工案件数排名前5\n当前问题：这五个人8月的平均触碰率也带上",
        "key_columns": ["工号", "案件数", "平均触碰率"],
        "reference_sql": """
            SELECT r.工号, r.案件数, p.平均触碰率
            FROM (
                SELECT 工号, COUNT(*) AS 案件数
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
                GROUP BY 工号
                ORDER BY 案件数 DESC
                LIMIT 5
            ) r
            LEFT JOIN (
                SELECT
                    工号,
                    SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
            ) p ON r.工号 = p.工号
            ORDER BY r.案件数 DESC
        """,
    },
    {
        "id": "talk-75",
        "category": "长对话/口语/B-5",
        "question": "上一轮问题：2026年8月案件数前5员工的平均触碰率\n当前问题：这五个人9月呢？还是一样看触碰率",
        "key_columns": ["工号", "平均触碰率"],
        "reference_sql": """
            SELECT r.工号, p.平均触碰率
            FROM (
                SELECT 工号, COUNT(*) AS 案件数
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2026-08-01' AND 日期 < '2026-09-01'
                GROUP BY 工号
                ORDER BY 案件数 DESC
                LIMIT 5
            ) r
            LEFT JOIN (
                SELECT
                    工号,
                    SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2026-09-01' AND 日期 < '2026-10-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
            ) p ON r.工号 = p.工号
            ORDER BY r.案件数 DESC
        """,
    },

    # C 组：围绕单个员工 N020123 的过程指标与业绩
    {
        "id": "talk-76",
        "category": "长对话/口语/C-1",
        "question": "上一轮问题：N020123在2026年9月每天的数据给我看看\n当前问题：他9月平均下来怎么样",
        "key_columns": ["平均触碰率", "平均渗透率", "平均电话码"],
        "reference_sql": """
            SELECT
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-09-01' AND 日期 < '2026-10-01'
              AND 工号 = 'N020123'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
        """,
    },
    {
        "id": "talk-77",
        "category": "长对话/口语/C-2",
        "question": "上一轮问题：N020123在2026年9月的平均触碰率、平均渗透率、平均电话码\n当前问题：那他八月和九月比，哪个高",
        "key_columns": ["月份", "平均触碰率"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-08-01' AND 日期 < '2026-10-01'
              AND 工号 = 'N020123'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "talk-78",
        "category": "长对话/口语/C-3",
        "question": "上一轮问题：N020123在2026年8月和9月的平均触碰率对比\n当前问题：那他2026年第三季度整体回收金额和案件数呢",
        "key_columns": ["回收金额", "案件数"],
        "reference_sql": """
            SELECT SUM(出催金额) AS 回收金额, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
              AND 工号 = 'N020123'
        """,
    },
    {
        "id": "talk-79",
        "category": "长对话/口语/C-4",
        "question": "上一轮问题：N020123在2026年第三季度的回收金额和案件数\n当前问题：金额回收率也加上",
        "key_columns": ["回收金额", "案件数", "金额回收率"],
        "reference_sql": """
            SELECT
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数,
                SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
              AND 工号 = 'N020123'
        """,
    },
    {
        "id": "talk-80",
        "category": "长对话/口语/C-5",
        "question": "上一轮问题：N020123在2026年第三季度的回收金额、案件数和金额回收率\n当前问题：他第三季度平均触碰率多少",
        "key_columns": ["平均触碰率"],
        "reference_sql": """
            SELECT SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-07-01' AND 日期 < '2026-10-01'
              AND 工号 = 'N020123'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
        """,
    },

    # D 组：从“上半年案件数”换指标、改条数、拆粒度
    {
        "id": "talk-81",
        "category": "长对话/口语/D-1",
        "question": "上一轮问题：2025年上半年案件数最多的十个人\n当前问题：换成回收金额排前十",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 10
        """,
    },
    {
        "id": "talk-82",
        "category": "长对话/口语/D-2",
        "question": "上一轮问题：2025年上半年各员工回收金额排名前10\n当前问题：只看前五名",
        "key_columns": ["工号", "回收金额"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "talk-83",
        "category": "长对话/口语/D-3",
        "question": "上一轮问题：2025年上半年各员工回收金额排名前5\n当前问题：按月拆开看看",
        "key_columns": ["月份", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 7) AS 月份, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-07-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "talk-84",
        "category": "长对话/口语/D-4",
        "question": "上一轮问题：2025年上半年每个月的回收金额\n当前问题：只要第一季度",
        "key_columns": ["月份", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 7) AS 月份, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-04-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "talk-85",
        "category": "长对话/口语/D-5",
        "question": "上一轮问题：2025年第一季度每个月的回收金额\n当前问题：案件数也一起",
        "key_columns": ["月份", "回收金额", "案件数"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2025-04-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },

    # E 组：过程指标排名，再与业绩指标关联
    {
        "id": "talk-86",
        "category": "长对话/口语/E-1",
        "question": "上一轮问题：2026年第二季度平均渗透率最高的员工是谁？前十看看\n当前问题：只看前五",
        "key_columns": ["工号", "平均渗透率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            ORDER BY 平均渗透率 DESC
            LIMIT 5
        """,
    },
    {
        "id": "talk-87",
        "category": "长对话/口语/E-2",
        "question": "上一轮问题：2026年第二季度各员工平均渗透率排名前5\n当前问题：这五个人第二季度的回收金额也带上",
        "key_columns": ["工号", "平均渗透率", "回收金额"],
        "reference_sql": """
            SELECT p.工号, p.平均渗透率, r.回收金额
            FROM (
                SELECT
                    工号,
                    SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS 平均渗透率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
                ORDER BY 平均渗透率 DESC
                LIMIT 5
            ) p
            LEFT JOIN (
                SELECT 工号, SUM(出催金额) AS 回收金额
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
                GROUP BY 工号
            ) r ON p.工号 = r.工号
            ORDER BY p.平均渗透率 DESC
        """,
    },
    {
        "id": "talk-88",
        "category": "长对话/口语/E-3",
        "question": "上一轮问题：2026年第二季度渗透率前5员工的回收金额\n当前问题：换成平均电话码排名呢，也前五",
        "key_columns": ["工号", "平均电话码"],
        "reference_sql": """
            SELECT
                工号,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 工号
            ORDER BY 平均电话码 DESC
            LIMIT 5
        """,
    },
    {
        "id": "talk-89",
        "category": "长对话/口语/E-4",
        "question": "上一轮问题：2026年第二季度各员工平均电话码排名前5\n当前问题：这五个人谁案件数最多",
        "key_columns": ["工号", "案件数"],
        "reference_sql": """
            SELECT p.工号, r.案件数, p.平均电话码
            FROM (
                SELECT
                    工号,
                    SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
                FROM 过程数据_员工过程
                WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
                ORDER BY 平均电话码 DESC
                LIMIT 5
            ) p
            LEFT JOIN (
                SELECT 工号, COUNT(*) AS 案件数
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
                GROUP BY 工号
            ) r ON p.工号 = r.工号
            ORDER BY r.案件数 DESC
        """,
    },
    {
        "id": "talk-90",
        "category": "长对话/口语/E-5",
        "question": "上一轮问题：2026年第二季度电话码前5员工的案件数\n当前问题：不看人了，按月看看第二季度平均电话码",
        "key_columns": ["月份", "平均电话码"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS 平均电话码
            FROM 过程数据_员工过程
            WHERE 日期 >= '2026-04-01' AND 日期 < '2026-07-01'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            GROUP BY 月份
            ORDER BY 月份
        """,
    },

    # F 组：下半年区间，逐步收窄到季度、再换维度
    {
        "id": "talk-91",
        "category": "长对话/口语/F-1",
        "question": "上一轮问题：2025年7月到12月累计回收金额和案件数\n当前问题：按月拆开",
        "key_columns": ["月份", "回收金额", "案件数"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-07-01' AND 日期 < '2026-01-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "talk-92",
        "category": "长对话/口语/F-2",
        "question": "上一轮问题：2025年7月至12月每个月的回收金额和案件数\n当前问题：只看最后一个季度",
        "key_columns": ["月份", "回收金额", "案件数"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "talk-93",
        "category": "长对话/口语/F-3",
        "question": "上一轮问题：2025年第四季度每个月的回收金额和案件数\n当前问题：换成按员工，前五",
        "key_columns": ["工号", "回收金额", "案件数"],
        "reference_sql": """
            SELECT 工号, SUM(出催金额) AS 回收金额, COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "talk-94",
        "category": "长对话/口语/F-4",
        "question": "上一轮问题：2025年第四季度各员工回收金额排名前5\n当前问题：案件回收率也带上",
        "key_columns": ["工号", "回收金额", "案件回收率"],
        "reference_sql": """
            SELECT
                工号,
                SUM(出催金额) AS 回收金额,
                COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
            GROUP BY 工号
            ORDER BY 回收金额 DESC
            LIMIT 5
        """,
    },
    {
        "id": "talk-95",
        "category": "长对话/口语/F-5",
        "question": "上一轮问题：2025年第四季度回收金额前5及案件回收率\n当前问题：那他们第四季度平均触碰率呢",
        "key_columns": ["工号", "回收金额", "平均触碰率"],
        "reference_sql": """
            SELECT r.工号, r.回收金额, p.平均触碰率
            FROM (
                SELECT 工号, SUM(出催金额) AS 回收金额
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
                GROUP BY 工号
                ORDER BY 回收金额 DESC
                LIMIT 5
            ) r
            LEFT JOIN (
                SELECT
                    工号,
                    SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2025-10-01' AND 日期 < '2026-01-01'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
                GROUP BY 工号
            ) p ON r.工号 = p.工号
            ORDER BY r.回收金额 DESC
        """,
    },

    # G 组：单个员工 N020124 的全年业绩与过程指标
    {
        "id": "talk-96",
        "category": "长对话/口语/G-1",
        "question": "上一轮问题：N020124在2025年一整年的回收金额和案件数\n当前问题：他每个月啥情况",
        "key_columns": ["月份", "回收金额", "案件数"],
        "reference_sql": """
            SELECT
                substr(日期, 1, 7) AS 月份,
                SUM(出催金额) AS 回收金额,
                COUNT(*) AS 案件数
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
              AND 工号 = 'N020124'
            GROUP BY 月份
            ORDER BY 月份
        """,
    },
    {
        "id": "talk-97",
        "category": "长对话/口语/G-2",
        "question": "上一轮问题：N020124在2025年每个月的回收金额和案件数\n当前问题：哪个月最好？就按回收金额说",
        "key_columns": ["月份", "回收金额"],
        "reference_sql": """
            SELECT substr(日期, 1, 7) AS 月份, SUM(出催金额) AS 回收金额
            FROM 结果指标汇总_员工业绩
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
              AND 工号 = 'N020124'
            GROUP BY 月份
            ORDER BY 回收金额 DESC
            LIMIT 1
        """,
    },
    {
        "id": "talk-98",
        "category": "长对话/口语/G-3",
        "question": "上一轮问题：N020124在2025年回收金额最高的月份\n当前问题：他2025年平均触碰率多少",
        "key_columns": ["平均触碰率"],
        "reference_sql": """
            SELECT SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
            FROM 过程数据_员工过程
            WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
              AND 工号 = 'N020124'
              AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
        """,
    },
    {
        "id": "talk-99",
        "category": "长对话/口语/G-4",
        "question": "上一轮问题：N020124在2025年的平均触碰率\n当前问题：把他2025年回收金额和平均触碰率放一起看",
        "key_columns": ["回收金额", "平均触碰率"],
        "reference_sql": """
            SELECT r.回收金额, p.平均触碰率
            FROM (
                SELECT SUM(出催金额) AS 回收金额
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
                  AND 工号 = 'N020124'
            ) r
            CROSS JOIN (
                SELECT SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
                  AND 工号 = 'N020124'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            ) p
        """,
    },
    {
        "id": "talk-100",
        "category": "长对话/口语/G-5",
        "question": "上一轮问题：N020124在2025年回收金额和平均触碰率\n当前问题：那案件数也加上吧",
        "key_columns": ["回收金额", "案件数", "平均触碰率"],
        "reference_sql": """
            SELECT r.回收金额, r.案件数, p.平均触碰率
            FROM (
                SELECT SUM(出催金额) AS 回收金额, COUNT(*) AS 案件数
                FROM 结果指标汇总_员工业绩
                WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
                  AND 工号 = 'N020124'
            ) r
            CROSS JOIN (
                SELECT SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS 平均触碰率
                FROM 过程数据_员工过程
                WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'
                  AND 工号 = 'N020124'
                  AND (触碰率 IS NOT NULL OR 渗透率 IS NOT NULL OR 电话码 IS NOT NULL)
            ) p
        """,
    },
]
