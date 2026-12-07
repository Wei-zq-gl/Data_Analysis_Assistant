"""L1：用户默认偏好的合并规则

偏好只在问题缺省时补充，问题里已带的信息不重复追加。
"""

import assistant_core as core


def test_merge_user_prefs_adds_defaults_once():
    """问题缺省时补默认时间范围、粒度与金额单位"""
    prefs = {"time_range": "2026年", "granularity": "月", "amount_unit": "元"}

    question = core.merge_user_prefs("各员工回收金额", prefs)

    assert "默认时间范围：2026年" in question
    assert "默认时间粒度：月" in question
    assert "金额单位：元" in question


def test_merge_user_prefs_skips_existing_time_and_granularity():
    """问题里已有时间与粒度时不再追加，缺单位的金额仍补默认单位"""
    prefs = {"time_range": "2026年", "granularity": "月", "amount_unit": "元"}

    merged = core.merge_user_prefs("2026年9月各员工月均回收金额", prefs)

    assert "默认时间范围" not in merged
    assert "默认时间粒度" not in merged
    assert "金额单位：元" in merged


def test_merge_user_prefs_keeps_user_amount_unit():
    """问题自带金额单位时不重复补默认单位"""
    prefs = {"amount_unit": "元"}

    assert "金额单位" not in core.merge_user_prefs("各员工回收金额（万元）", prefs)


def test_merge_user_prefs_adds_amount_unit_only_for_amount_questions():
    """不涉及金额的问题不追加金额单位"""
    prefs = {"amount_unit": "万元"}

    assert "金额单位" in core.merge_user_prefs("各员工回收金额", prefs)
    assert core.merge_user_prefs("各员工回收率", prefs) == "各员工回收率"


def test_merge_user_prefs_without_prefs_returns_original():
    """没有偏好时原样返回"""
    assert core.merge_user_prefs("各员工回收金额", {}) == "各员工回收金额"
    assert core.merge_user_prefs("各员工回收金额", None) == "各员工回收金额"


def test_merge_user_prefs_ignores_blank_values():
    """偏好里的空串与 None 不产生任何提示"""
    prefs = {"time_range": " ", "granularity": "", "amount_unit": None}

    assert core.merge_user_prefs("各员工回收金额", prefs) == "各员工回收金额"
