"""L1：NL2SQL 的 spec 解析、校验与 SQL 拼装

全部是纯函数，校验的就是「不触网也能保证口径正确」。
"""

import pytest

import nl2sql


def test_parse_spec_extracts_json_from_extra_text():
    """模型夹带说明文字时，截出第一段 JSON"""
    spec = nl2sql.parse_spec('下面是结果：{"metrics": ["case_count"]} 请执行')

    assert spec == {"metrics": ["case_count"]}


def test_parse_spec_rejects_missing_metrics():
    """JSON 合法但缺少 metrics 数组时拒绝"""
    with pytest.raises(nl2sql.SpecError, match="metrics"):
        nl2sql.parse_spec('{"limit": 5}')


def test_parse_spec_rejects_non_json():
    """没有 JSON 对象时给出可读错误"""
    with pytest.raises(nl2sql.SpecError, match="JSON spec"):
        nl2sql.parse_spec("无法生成")


def test_validate_spec_rejects_non_object():
    """spec 必须是 JSON 对象"""
    with pytest.raises(nl2sql.SpecError, match="JSON 对象"):
        nl2sql.validate_spec([])


def test_validate_spec_dedupes_metrics():
    """重复指标只保留一份"""
    spec = nl2sql.validate_spec({"metrics": ["recovery_rate", "recovery_rate"]})

    assert spec["metrics"] == ["recovery_rate"]


def test_validate_spec_rejects_unknown_metric():
    """指标必须在注册表白名单内"""
    with pytest.raises(nl2sql.SpecError, match="未知指标"):
        nl2sql.validate_spec({"metrics": ["利润"]})


def test_validate_spec_allows_cross_table_shared_dimension():
    """两张表的指标按共享维度可以同查"""
    spec = nl2sql.validate_spec(
        {"metrics": ["touch_rate", "recovery_rate"], "dimensions": ["工号"]}
    )

    assert spec["metrics"] == ["touch_rate", "recovery_rate"]
    assert spec["dimensions"] == ["工号"]


def test_validate_spec_rejects_cross_table_non_shared_dimension():
    """金额分箱只属于业绩表，不能作为跨表对齐维度"""
    with pytest.raises(nl2sql.SpecError, match="跨表查询不支持维度"):
        nl2sql.validate_spec(
            {"metrics": ["touch_rate", "recovery_rate"], "dimensions": ["金额分箱"]}
        )


def test_validate_spec_rejects_cross_table_without_dimensions():
    """跨表聚合必须给出共享维度，否则两张表无法对齐"""
    with pytest.raises(nl2sql.SpecError, match="共享维度"):
        nl2sql.validate_spec({"metrics": ["touch_rate", "recovery_rate"]})


def test_validate_spec_rejects_unknown_dimension():
    """未知维度直接拒绝"""
    with pytest.raises(nl2sql.SpecError, match="未知维度"):
        nl2sql.validate_spec({"metrics": ["recovery_rate"], "dimensions": ["省份"]})


def test_validate_spec_rejects_invalid_op():
    """过滤操作符只允许白名单内的比较符"""
    with pytest.raises(nl2sql.SpecError, match="op"):
        nl2sql.validate_spec(
            {
                "metrics": ["recovery_amount"],
                "filters": [{"field": "工号", "op": "like", "value": "N0201"}],
            }
        )


def test_validate_spec_rejects_wrong_value_type():
    """年份过滤值必须是整数，报错信息带字段名"""
    with pytest.raises(nl2sql.SpecError, match="年份"):
        nl2sql.validate_spec(
            {"metrics": ["recovery_amount"], "filters": [{"field": "年份", "op": "=", "value": "2026"}]}
        )


def test_validate_spec_rejects_unknown_choice_value():
    """是否回收只允许 是/否"""
    with pytest.raises(nl2sql.SpecError, match="是否回收"):
        nl2sql.validate_spec(
            {
                "metrics": ["recovery_amount"],
                "filters": [{"field": "是否回收", "op": "=", "value": "未知"}],
            }
        )


def test_validate_spec_rejects_order_by_not_selected():
    """排序字段必须是已选指标或维度"""
    with pytest.raises(nl2sql.SpecError, match="order_by"):
        nl2sql.validate_spec(
            {
                "metrics": ["recovery_amount"],
                "dimensions": ["工号"],
                "order_by": {"field": "recovery_rate"},
            }
        )


def test_validate_spec_rejects_malformed_order_by():
    """order_by 必须是包含 field 的对象"""
    with pytest.raises(nl2sql.SpecError, match="order_by"):
        nl2sql.validate_spec({"metrics": ["recovery_amount"], "order_by": "recovery_amount"})


def test_validate_spec_defaults_limit_by_dimension():
    """limit 缺省：含日期维度 5000，其余 200"""
    assert nl2sql.validate_spec({"metrics": ["recovery_rate"]})["limit"] == 200
    assert (
        nl2sql.validate_spec({"metrics": ["touch_rate"], "dimensions": ["日期"]})["limit"]
        == 5000
    )


def test_validate_spec_rejects_limit_out_of_range():
    """limit 上限 10000，越界报错"""
    assert nl2sql.validate_spec({"metrics": ["recovery_rate"], "limit": 10000})["limit"] == 10000
    with pytest.raises(nl2sql.SpecError, match="limit"):
        nl2sql.validate_spec({"metrics": ["recovery_rate"], "limit": 10001})


def test_validate_spec_allows_selected_metric_filter():
    """filters.field 可以是已选指标，表示对聚合结果过滤"""
    spec = nl2sql.validate_spec(
        {
            "metrics": ["touch_rate"],
            "dimensions": ["工号"],
            "filters": [{"field": "touch_rate", "op": ">", "value": 0.8}],
        }
    )

    assert spec["filters"] == [{"field": "touch_rate", "op": ">", "value": 0.8}]


def test_validate_spec_rejects_unselected_metric_filter():
    """指标过滤只能引用本次已选的指标"""
    with pytest.raises(nl2sql.SpecError, match="已选指标"):
        nl2sql.validate_spec(
            {"metrics": ["touch_rate"], "filters": [{"field": "recovery_rate", "op": ">", "value": 0.3}]}
        )


def test_validate_spec_requires_array_for_in_and_between():
    """op 为 in/between 时 value 必须是数组，between 还要求两个值"""
    with pytest.raises(nl2sql.SpecError, match="数组"):
        nl2sql.validate_spec(
            {"metrics": ["recovery_amount"], "filters": [{"field": "工号", "op": "in", "value": "N0201"}]}
        )
    with pytest.raises(nl2sql.SpecError, match="两个值"):
        nl2sql.validate_spec(
            {
                "metrics": ["recovery_amount"],
                "filters": [{"field": "年份", "op": "between", "value": [2025]}],
            }
        )


def test_build_sql_uses_sum_ratio_for_recovery_rate():
    """回收率必须是 SUM/SUM，不能对各月回收率求平均"""
    sql, _ = nl2sql.build_sql({"metrics": ["recovery_rate"], "dimensions": ["工号"], "limit": 200})

    assert "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0)" in sql
    assert "AVG(回收率)" not in sql


def test_build_sql_binds_filter_values():
    """过滤值走参数绑定，特殊字符不会进入 SQL 文本"""
    value = "N0201'; DROP TABLE x;--"

    sql, params = nl2sql.build_sql(
        {
            "metrics": ["recovery_amount"],
            "dimensions": ["工号"],
            "filters": [{"field": "工号", "op": "=", "value": value}],
        }
    )

    assert value not in sql
    assert "?" in sql
    assert params == [value, 200]


def test_build_sql_without_dimensions_has_no_group_by():
    """无维度时只做单行汇总，不生成 GROUP BY"""
    sql, _ = nl2sql.build_sql({"metrics": ["recovery_rate"]})

    assert "GROUP BY" not in sql


def test_build_sql_binds_limit():
    """limit 作为参数绑定，不拼进 SQL 文本"""
    sql, params = nl2sql.build_sql({"metrics": ["recovery_amount"], "limit": 7})

    assert sql.rstrip().endswith("LIMIT ?")
    assert params[-1] == 7


def test_build_sql_is_multiline_with_clause_lines():
    """SQL 输出多行，各子句各占一行"""
    sql, _ = nl2sql.build_sql(
        {
            "metrics": ["touch_rate", "recovery_rate"],
            "dimensions": ["工号"],
            "filters": [{"field": "touch_rate", "op": ">", "value": 0.8}],
            "order_by": {"field": "touch_rate", "desc": True},
        }
    )

    assert "\n" in sql
    lines = [line.strip() for line in sql.splitlines()]
    assert lines[0] == "SELECT"
    assert any(line.startswith("FROM (") for line in lines)
    assert any(line.startswith("WHERE ") for line in lines)
    assert any(line.startswith("GROUP BY ") for line in lines)
    assert any(line.startswith("HAVING ") for line in lines)
    assert any(line.startswith("ORDER BY ") for line in lines)
    assert sql.rstrip().endswith("LIMIT ?")


def test_build_sql_cross_table_uses_left_join():
    """跨表指标各表聚合后 LEFT JOIN，并用别名区分同名列"""
    sql, params = nl2sql.build_sql(
        {
            "metrics": ["touch_rate", "recovery_rate"],
            "dimensions": ["工号"],
            "order_by": {"field": "touch_rate", "desc": True},
        }
    )

    assert sql.count("GROUP BY 工号") == 2
    assert "LEFT JOIN (" in sql
    assert ") AS p" in sql and ") AS r" in sql
    assert "ON p.工号 = r.工号" in sql
    assert "RIGHT JOIN" not in sql and "CROSS JOIN" not in sql
    assert params == [200]


def test_build_sql_metric_filter_becomes_having():
    """指标过滤在单表分组时编译成 HAVING，值走绑定"""
    sql, params = nl2sql.build_sql(
        {
            "metrics": ["touch_rate"],
            "dimensions": ["工号"],
            "filters": [{"field": "touch_rate", "op": ">", "value": 0.8}],
        }
    )

    assert "HAVING 平均触碰率 > ?" in sql
    assert "0.8" not in sql
    assert params == [0.8, 200]


def test_build_sql_metric_filter_without_dimension_uses_outer_query():
    """无维度时指标过滤放到外层子查询"""
    sql, params = nl2sql.build_sql(
        {"metrics": ["recovery_rate"], "filters": [{"field": "recovery_rate", "op": ">", "value": 0.3}]}
    )

    assert "FROM (" in sql
    assert "WHERE 回收率 > ?" in sql
    assert params == [0.3, 200]


def test_build_sql_metric_alias_depends_on_granularity():
    """按日期分组用「触碰率」，按月/工号分组用「平均触碰率」"""
    daily_sql, _ = nl2sql.build_sql({"metrics": ["touch_rate"], "dimensions": ["日期"]})
    monthly_sql, _ = nl2sql.build_sql({"metrics": ["touch_rate"], "dimensions": ["月份"]})

    assert "AS 触碰率" in daily_sql
    assert "AS 平均触碰率" not in daily_sql
    assert "AS 平均触碰率" in monthly_sql


def test_build_sql_formats_date_dimension_as_yyyymmdd():
    """日期维度统一输出 YYYY-MM-DD"""
    sql, _ = nl2sql.build_sql({"metrics": ["touch_rate"], "dimensions": ["日期"]})

    assert "substr(日期, 1, 10) AS 日期" in sql


def test_rule_spec_rank_limits_top_n():
    """员工排名固定形态：按工号分组、按金额倒序、limit 取前 N"""
    spec = nl2sql.rule_spec("各员工回收金额排名前5")

    assert spec["dimensions"] == ["工号"]
    assert spec["order_by"] == {"field": "recovery_amount", "desc": True}
    assert spec["limit"] == 5


def test_rule_spec_group_without_rank_uses_default_limit():
    """只说各员工不说前 N 时默认 200 行"""
    spec = nl2sql.rule_spec("各员工回收金额")

    assert spec["dimensions"] == ["工号"]
    assert spec["limit"] == 200


def test_rule_spec_monthly_groups_by_month_with_year_filter():
    """月度形态按月份分组升序，并抽出年份过滤"""
    spec = nl2sql.rule_spec("2026年各月回收金额")

    assert spec["dimensions"] == ["月份"]
    assert spec["filters"] == [{"field": "年份", "op": "=", "value": 2026}]
    assert spec["order_by"] == {"field": "月份", "desc": False}


def test_rule_spec_summary_returns_single_row():
    """汇总形态不带维度，只返回一行"""
    spec = nl2sql.rule_spec("整体回收金额")

    assert spec["dimensions"] == []
    assert spec["order_by"] is None
    assert spec["limit"] == 200


def test_rule_spec_overall_monthly_average_returns_single_row():
    """「整体月均」优先按汇总处理，不能退化成逐月多行"""
    spec = nl2sql.rule_spec("2025年全年整体月均回收金额")

    assert spec["metrics"] == ["monthly_recovery_amount"]
    assert spec["dimensions"] == []
    assert spec["filters"] == [{"field": "年份", "op": "=", "value": 2025}]


def test_rule_spec_ignores_previous_question():
    """追问文本只解析「当前问题」，上一轮的「前5」不影响本轮 limit"""
    spec = nl2sql.rule_spec(
        "上一轮问题：各员工回收金额排名前5\n当前问题：再看看各员工的平均触碰率排名"
    )

    assert spec["metrics"] == ["touch_rate"]
    assert spec["dimensions"] == ["工号"]
    assert spec["limit"] == 200


def test_rule_spec_daily_uses_date_dimension_and_full_limit():
    """每日趋势按日期分组，默认 limit 5000"""
    spec = nl2sql.rule_spec("每日触碰率均值趋势")

    assert spec["dimensions"] == ["日期"]
    assert spec["limit"] == 5000


@pytest.mark.parametrize(
    "question",
    [
        None,
        "",
        "   ",
        "N020101 的回收金额",
        "他的回收金额",
        "看看触碰率和回收金额",
        "员工数是多少",
        "随便聊聊",
        "2026年第三季度各员工回收金额排名前5",
        "2025年上半年各员工回收金额排名前5",
        "2025年7月至2025年12月各员工回收金额排名",
        "今年九月整体回收金额",
        "九月每天触碰率趋势",
    ],
)
def test_rule_spec_returns_none_for_unsupported_forms(question):
    """个人明细、跨表、无固定形态以及规则表达不了的周期都交给模型"""
    assert nl2sql.rule_spec(question) is None


def test_select_example_specs_matches_keywords():
    """按关键词命中示例 spec，并按规则顺序去重"""
    picked = nl2sql.select_example_specs("月度回收率趋势")

    assert len(picked) == 3
    assert len({id(item) for item in picked}) == 3


def test_select_example_specs_caps_at_three():
    """命中多条规则时最多带三条示例"""
    assert len(nl2sql.select_example_specs("月度回收率过程分箱排名")) == 3


def test_select_example_specs_falls_back_to_first_three():
    """没有命中任何关键词时用前三条通用示例"""
    assert nl2sql.select_example_specs("随便问问") == nl2sql.EXAMPLE_SPECS[:3]
