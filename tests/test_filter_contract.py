"""`core.filter_utils` 的離線契約測試（純函式層，不連網、不碰存檔）。

被測的是取數鏈路共用的那一層：兩家 provider 的原始返回體 -> 規範化記錄
（`CANON_KEYS`）-> 篩選（`apply_filters`）-> 服務端參數翻譯（`to_fish_params`）。
所有輸入都是手寫的小 dict，來源結構照原始碼（水魚 records.b30/n20、
落雪 data.bests/new_bests/selections）組裝。

最後一類 `FilterBoundaryTest` 是架構守門：AST 掃 `core/filter_utils.py`，
禁止重新 import streamlit / nicegui / utils —— 這一層必須能脫離界線與網路驗證。
"""
from __future__ import annotations

import ast
import os
import unittest

from core.filter_utils import (
    CANON_KEYS, FIELD_LABELS, FILTER_ORDER, PART_BEST, PART_NEW, PART_ORDER,
    PART_SELECT, RANGE_FIELDS, SET_FIELDS, EmptyFilterResult,
    apply_filters, build_alias_index, build_fish_chart_index,
    build_lxns_song_index, canon, cap_parts, describe_spec, group_by_part,
    group_versions, normalize_fish_b50, normalize_fish_records, normalize_lxns,
    ordered_by_part, spec_is_active, to_fish_params, version_generation,
    version_sort_key,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_FILE = os.path.join(ROOT, "core", "filter_utils.py")
FORBIDDEN = {"streamlit", "nicegui", "utils"}


def _fish_chart_index():
    """水魚 /music_data 的最小形狀：basic_info 給 meta，charts 按 level_index 下標對齊。"""
    return build_fish_chart_index([
        {
            "id": 11,
            "basic_info": {"artist": "FA", "genre": "FG", "bpm": 200,
                           "from": "CHUNITHM VERSE"},
            "charts": [{"charter": "C0"}, {"charter": "C1"}],
        },
        {"music_id": 12, "basic_info": {"from": "CHUNITHM LUMINOUS"}, "charts": []},
    ])


def _song_index():
    """落雪本地 all_music_infos 經 build_lxns_song_index 之後的形狀。"""
    return build_lxns_song_index([
        {
            "id": 7, "title": "Alpha", "artist": "A", "genre": "G", "bpm": 180,
            "version": 23000, "aliases": ["アルファ"],
            "difficulties": [{"difficulty": 2, "level": "13+",
                              "level_value": 13.8, "note_designer": "ND"}],
        },
        {"id": 8, "title": "Beta", "difficulties": []},
    ])


def _item(**values):
    return canon(**values)


class ConstantsTest(unittest.TestCase):
    def test_canon_keys_are_unique_and_cover_derived_fields(self):
        self.assertEqual(len(CANON_KEYS), len(set(CANON_KEYS)))
        for key in ("_id", "_title", "_level_index", "_ds", "_part", "_aliases", "_raw"):
            self.assertIn(key, CANON_KEYS)

    def test_part_order_is_best_new_select(self):
        self.assertEqual(PART_ORDER, ("Best", "New", "Select"))

    def test_filter_order_covers_labels_and_field_maps(self):
        self.assertEqual(set(FIELD_LABELS), set(FILTER_ORDER))
        self.assertEqual(set(RANGE_FIELDS), {
            "ds_range", "score_range", "rating_range", "over_power_range", "bpm_range"})
        self.assertEqual(set(SET_FIELDS), {
            "level_index", "artist", "genre", "version", "charter", "rank", "clear"})
        # 区间字段与集合字段都不该出现交叉项，否则 _match 的分支顺序会互相遮蔽
        self.assertEqual(set(RANGE_FIELDS) & set(SET_FIELDS), set())

    def test_empty_filter_result_is_exception(self):
        self.assertTrue(issubclass(EmptyFilterResult, Exception))
        with self.assertRaises(EmptyFilterResult):
            raise EmptyFilterResult("0 条")


class CanonTest(unittest.TestCase):
    def test_canon_fills_every_key_and_defaults(self):
        record = canon(_id=1, _title="T")
        self.assertEqual(set(record), set(CANON_KEYS))
        self.assertEqual(record["_id"], 1)
        self.assertEqual(record["_title"], "T")
        self.assertEqual(record["_aliases"], [])
        self.assertIsNone(record["_ds"])

    def test_canon_ignores_unknown_keys_and_aliases_are_fresh(self):
        a = canon(song_id=1)
        b = canon()
        self.assertNotIn("song_id", a)
        a["_aliases"].append("x")
        self.assertEqual(b["_aliases"], [], "兩份記錄不能共用同一個 _aliases 列表")


class FishNormalizeTest(unittest.TestCase):
    def test_b50_splits_b30_best_and_n20_new(self):
        raw = {"records": {
            "b30": [{"mid": 11, "level_index": 1, "score": 1000000, "ra": 14.5,
                     "fc": ""}],
            "n20": [{"mid": 11, "level_index": 0, "fc": "fullcombo"}],
        }}
        items = normalize_fish_b50(raw, _fish_chart_index())
        self.assertEqual([(i["_id"], i["_part"]) for i in items],
                         [(11, PART_BEST), (11, PART_NEW)])

    def test_b50_maps_fish_fields_and_treats_empty_fc_as_missing(self):
        raw = {"records": {"b30": [{"mid": 11, "title": "T", "level_index": 1,
                                    "level": "12", "ds": 13.5, "score": 1010000,
                                    "ra": 15.1, "fc": ""}]}}
        item = normalize_fish_b50(raw, _fish_chart_index())[0]
        self.assertEqual(item["_title"], "T")
        self.assertEqual(item["_level"], "12")
        self.assertEqual(item["_ds"], 13.5)
        self.assertEqual(item["_score"], 1010000)
        self.assertEqual(item["_rating"], 15.1)
        self.assertIsNone(item["_fc"], "fc 空字串要落成 None，否則是第二種『未達成』")
        self.assertEqual(item["_version"], "CHUNITHM VERSE")

    def test_b50_enriches_meta_from_chart_index_and_aliases(self):
        raw = {"records": {"b30": [{"mid": 11, "level_index": 1}]}}
        item = normalize_fish_b50(raw, _fish_chart_index(),
                                  {11: ["別名"], 12: []})[0]
        self.assertEqual(item["_artist"], "FA")
        self.assertEqual(item["_genre"], "FG")
        self.assertEqual(item["_bpm"], 200)
        self.assertEqual(item["_charter"], "C1")
        self.assertEqual(item["_aliases"], ["別名"])

    def test_b50_survives_missing_payload_and_meta(self):
        self.assertEqual(normalize_fish_b50(None), [])
        self.assertEqual(normalize_fish_b50({}), [])
        item = normalize_fish_b50({"records": {"b30": [{"mid": 99}]}})[0]
        self.assertIsNone(item["_artist"])
        self.assertEqual(item["_aliases"], [])
        self.assertIsNone(item["_version"])

    def test_records_best_part_uses_latest_versions(self):
        raw = {"records": {"best": [
            {"mid": 11, "level_index": 0},
            {"mid": 12, "level_index": 0},
        ]}}
        items = normalize_fish_records(raw, _fish_chart_index(),
                                       latest_versions=["CHUNITHM VERSE"])
        self.assertEqual([(i["_id"], i["_part"]) for i in items],
                         [(11, PART_NEW), (12, PART_BEST)])

    def test_records_without_latest_versions_are_all_best(self):
        items = normalize_fish_records([{"mid": 11}], _fish_chart_index())
        self.assertEqual([i["_part"] for i in items], [PART_BEST])


class LxnsNormalizeTest(unittest.TestCase):
    def _flat(self):
        return [
            {"id": 7, "song_name": "Alpha", "level_index": 2, "level": "13",
             "score": 1008000, "rating": 15.0, "over_power": 123,
             "full_combo": "fullcombo", "full_chain": None, "clear": "clear",
             "rank": "SS"},
            {"id": 8, "song_name": "Beta", "level_index": 0, "level": "5",
             "score": 990000, "rating": 12.0, "over_power": 0,
             "full_combo": None, "full_chain": None, "clear": None, "rank": None},
        ]

    def test_flat_input_with_new_versions_marks_new_and_best(self):
        items = normalize_lxns({"data": self._flat()}, song_index=_song_index(),
                               new_versions=[23000])
        self.assertEqual([(i["_id"], i["_part"]) for i in items],
                         [(7, PART_NEW), (8, PART_BEST)])

    def test_flat_input_without_version_info_is_all_best(self):
        items = normalize_lxns(self._flat(), song_index=_song_index())
        self.assertEqual([i["_part"] for i in items], [PART_BEST, PART_BEST])

    def test_flat_input_enriches_from_song_index(self):
        item = normalize_lxns(self._flat(), song_index=_song_index(),
                              new_versions=[23000])[0]
        self.assertEqual(item["_ds"], 13.8)
        self.assertEqual(item["_charter"], "ND")
        self.assertEqual(item["_artist"], "A")
        self.assertEqual(item["_genre"], "G")
        self.assertEqual(item["_bpm"], 180)
        self.assertEqual(item["_version"], 23000)
        self.assertEqual(item["_aliases"], ["アルファ"])
        self.assertEqual(item["_level"], "13", "已給的 level 不該被曲庫覆蓋")
        self.assertEqual(item["_over_power"], 123)

    def test_nested_payload_groups_bests_new_bests_and_selections(self):
        payload = {"data": {
            "bests": [self._flat()[0]],
            "new_bests": [self._flat()[1]],
            "selections": [self._flat()[0]],
        }}
        default = normalize_lxns(payload, song_index=_song_index())
        self.assertEqual([(i["_id"], i["_part"]) for i in default],
                         [(7, PART_BEST), (8, PART_NEW)])
        with_sel = normalize_lxns(payload, song_index=_song_index(),
                                  include_selections=True)
        self.assertEqual(with_sel[-1]["_part"], PART_SELECT)

    def test_missing_song_index_leaves_meta_none(self):
        item = normalize_lxns(self._flat())[0]
        self.assertIsNone(item["_ds"])
        self.assertEqual(item["_aliases"], [])


class IndexBuildersTest(unittest.TestCase):
    def test_fish_chart_index_accepts_id_or_music_id(self):
        index = _fish_chart_index()
        self.assertEqual(set(index), {11, 12})

    def test_alias_index_skips_entries_without_id(self):
        index = build_alias_index([{"id": 1, "aliases": ["a"]}, {"id": 2},
                                   {"aliases": ["x"]}])
        self.assertEqual(index, {1: ["a"], 2: []})

    def test_lxns_song_index_exposes_int_keyed_charts(self):
        index = _song_index()
        self.assertEqual(set(index), {7, 8})
        self.assertEqual(set(index[7]["_charts"]), {2})
        self.assertEqual(index[7]["_charts"][2]["note_designer"], "ND")
        self.assertEqual(index[8]["_charts"], {})
        self.assertEqual(index[7]["artist"], "A", "原曲目欄位要保留")


class ApplyFiltersTest(unittest.TestCase):
    def setUp(self):
        self.items = [
            _item(_id=1, _title="Alpha", _level_index=2, _ds=14.5,
                  _score=1000000, _rating=15.2, _fc=None, _version=23000,
                  _artist="X", _genre="G", _bpm=180, _charter="C",
                  _aliases=["アルファ"], _part=PART_BEST),
            _item(_id=2, _title="Beta", _level_index=3, _ds=None,
                  _score=990000, _rating=14.0, _fc="fullcombo",
                  _version="CHUNITHM VERSE", _part=PART_NEW, _artist="Y"),
            _item(_id=3, _title="Gamma", _level_index=2, _ds=15.0,
                  _score=None, _rating=16.0, _part=PART_SELECT),
        ]

    def test_empty_spec_returns_everything_with_full_stats_shape(self):
        hits, stats = apply_filters(self.items, {})
        self.assertEqual(hits, self.items)
        self.assertEqual(set(stats), {"total", "hits", "excluded_by", "missing",
                                      "applied", "ignored"})
        self.assertEqual((stats["total"], stats["hits"]), (3, 3))
        self.assertEqual(stats["applied"], [])
        self.assertEqual((stats["excluded_by"], stats["missing"]), ({}, {}))

    def test_fields_are_and_but_values_inside_one_field_are_or(self):
        spec = {"level_index": [2], "artist": ["X", "Y", "不存在的曲师"]}
        hits, stats = apply_filters(self.items, spec)
        self.assertEqual([h["_id"] for h in hits], [1])
        # 成績 2 在 artist 上通過（Y 在選項裡）、在 level_index 被淘汰；
        # 成績 3 的 artist 是 None，於是在 artist 被淘汰 —— 這就是「同欄 OR、跨欄 AND」
        self.assertEqual(stats["excluded_by"],
                         {"level_index": 1, "artist": 1})

    def test_first_failing_field_owns_the_exclusion(self):
        spec = {"ds_range": (14, 15), "score_range": (1000000, None)}
        hits, stats = apply_filters(self.items, spec)
        self.assertEqual([h["_id"] for h in hits], [1])
        # 成績 2 在 ds 就被淘汰、成績 3 在 score 被淘汰；每條只記第一個淘汰它的欄位
        self.assertEqual(stats["excluded_by"], {"ds_range": 1, "score_range": 1})
        # missing：成績 2 的 ds 讀不出（該淘汰在 ds_range 就發生），成績 3 的 score 讀不出
        self.assertEqual(stats["missing"], {"ds_range": 1, "score_range": 1})

    def test_missing_value_counts_under_missing_but_still_excludes(self):
        hits, stats = apply_filters(self.items, {"ds_range": (14, 15)})
        self.assertEqual([h["_id"] for h in hits], [1, 3])
        self.assertEqual(stats["excluded_by"], {"ds_range": 1})
        self.assertEqual(stats["missing"], {"ds_range": 1},
                         "讀不出 ds 的成績要被報成 missing，不能靜默丟")

    def test_unreadable_range_bound_excludes_without_missing(self):
        # 邊界給了但讀不成數：這條判不了（None），不是「缺值」
        hits, stats = apply_filters(self.items, {"ds_range": ("abc", None)})
        self.assertEqual(hits, [])
        self.assertEqual(stats["excluded_by"], {"ds_range": 3})
        # 唯一被算成 missing 的是真的沒有 ds 的那條（成績 2），不是判不了邊界的那兩條
        self.assertEqual(stats["missing"], {"ds_range": 1})

    def test_unsupported_field_is_ignored_not_judged(self):
        hits, stats = apply_filters(self.items, {"rank": ["SS"]},
                                    unsupported=("rank",))
        self.assertEqual(hits, self.items, "資料源沒有的欄位不准拿來淘汰成績")
        self.assertEqual(stats["applied"], [])
        self.assertEqual(stats["ignored"], [("rank", "该数据源不提供此信息")])

    def test_unsupported_only_drops_that_key(self):
        hits, stats = apply_filters(self.items, {"rank": ["SS"],
                                                 "level_index": [2]},
                                    unsupported=("rank",))
        self.assertEqual([h["_id"] for h in hits], [1, 3])
        self.assertEqual(stats["applied"], ["level_index"])

    def test_optional_fc_field_treats_none_as_a_real_choice(self):
        hits, _ = apply_filters(self.items, {"fc": ["none"]})
        self.assertEqual([h["_id"] for h in hits], [1, 3])
        hits, stats = apply_filters(self.items, {"fc": ["fullcombo"]})
        self.assertEqual([h["_id"] for h in hits], [2])
        self.assertEqual(stats["missing"], {}, "fc 的 None 是取值，不是缺資訊")

    def test_title_keyword_matches_title_or_alias_case_insensitively(self):
        for keyword in ("alpha", "ALPHA", "アルファ"):
            hits, _ = apply_filters(self.items, {"title_keyword": [keyword]})
            self.assertEqual([h["_id"] for h in hits], [1], keyword)

    def test_set_fields_use_loose_equality_for_version_numbers(self):
        hits, _ = apply_filters(self.items, {"version": ["23000"]})
        self.assertEqual([h["_id"] for h in hits], [1])
        hits, _ = apply_filters(self.items, {"version": ["chunithm verse"]})
        self.assertEqual([h["_id"] for h in hits], [2])

    def test_spec_is_active_ignores_none_and_empty_containers(self):
        self.assertFalse(spec_is_active({"a": None}, "a"))
        self.assertFalse(spec_is_active({"a": []}, "a"))
        self.assertFalse(spec_is_active({}, "a"))
        self.assertTrue(spec_is_active({"a": 0}, "a"))
        self.assertTrue(spec_is_active({"a": ["x"]}, "a"))


class DescribeSpecTest(unittest.TestCase):
    def test_empty_spec_says_unconditional(self):
        self.assertEqual(describe_spec({}), "无条件（全量）")
        self.assertEqual(describe_spec(None), "无条件（全量）")

    def test_ranges_render_open_and_closed_bounds(self):
        self.assertEqual(describe_spec({"ds_range": (14, None)}), "定数 ≥14")
        self.assertEqual(describe_spec({"ds_range": (None, 15)}), "定数 ≤15")
        self.assertEqual(describe_spec({"ds_range": (14, 15)}), "定数 14~15")

    def test_lists_truncate_after_four_values(self):
        text = describe_spec({"level_index": [1, 2, 3, 4, 5]})
        self.assertEqual(text, "难度 1、2、3、4…")

    def test_multiple_fields_join_in_filter_order(self):
        text = describe_spec({"artist": ["A", "B"], "level_index": [2]})
        self.assertEqual(text, "难度 2 · 曲师 A、B")


class ToFishParamsTest(unittest.TestCase):
    def test_empty_spec_translates_nothing(self):
        self.assertEqual(to_fish_params({}), ({}, []))

    def test_level_index_joins_integers(self):
        params, dropped = to_fish_params({"level_index": [1, "2"]})
        self.assertEqual(params, {"level_index": "1,2"})
        self.assertEqual(dropped, [])

    def test_non_integer_level_index_is_dropped(self):
        params, dropped = to_fish_params({"level_index": [1.5]})
        self.assertEqual(params, {})
        self.assertEqual(dropped, [("level_index", "取值非整数")])

    def test_open_ranges_leave_one_side_empty(self):
        params, _ = to_fish_params({"ds_range": (14, None)})
        self.assertEqual(params, {"ds": "14.."})
        params, _ = to_fish_params({"score_range": (None, 1000000)})
        self.assertEqual(params, {"score": "..1000000"})
        params, _ = to_fish_params({"rating_range": (14, 15)})
        self.assertEqual(params, {"ra": "14..15"})
        params, _ = to_fish_params({"bpm_range": (180.5, 200.0)})
        self.assertEqual(params, {"bpm": "180.5..200"})

    def test_unreadable_bounds_are_dropped_with_reason(self):
        params, dropped = to_fish_params({"ds_range": ("abc", None)})
        self.assertEqual(params, {})
        self.assertEqual(dropped, [("ds_range", "下界不是数值")])
        params, dropped = to_fish_params({"score_range": (None, "abc")})
        self.assertEqual((params, dropped), ({}, [("score_range", "上界不是数值")]))

    def test_fc_translation_covers_none_known_and_mixed(self):
        self.assertEqual(to_fish_params({"fc": ["none"]})[0], {"fc": ""})
        self.assertEqual(to_fish_params({"fc": ["fullcombo", "alljustice"]})[0],
                         {"fc": "fullcombo,alljustice"})
        params, dropped = to_fish_params({"fc": ["none", "fullcombo"]})
        self.assertEqual(params, {})
        self.assertIn(("fc", "同时包含未达成与已达成，服务端语义未证实"), dropped)
        params, dropped = to_fish_params({"fc": ["怪值"]})
        self.assertEqual(params, {})
        self.assertEqual(dropped, [("fc", "未知取值 怪值")])

    def test_text_filters_join_but_comma_values_are_dropped(self):
        params, _ = to_fish_params({"artist": ["A", " B "], "genre": ["G"]})
        self.assertEqual(params, {"artist": "A,B", "genre": "G"})
        params, dropped = to_fish_params({"charter": ["A,B"]})
        self.assertEqual(params, {})
        self.assertEqual(dropped, [("charter", "取值含逗号，服务端会按多值拆分")])

    def test_local_only_fields_are_dropped_with_specific_reasons(self):
        spec = {"title_keyword": ["t"], "clear": ["clear"], "chain": ["chain"],
                "rank": ["SS"], "over_power_range": (1, 2)}
        params, dropped = to_fish_params(spec)
        self.assertEqual(params, {})
        reasons = dict(dropped)
        self.assertEqual(len(dropped), 5)
        self.assertEqual(reasons["title_keyword"],
                         "曲名是关键字子串匹配，服务端 title 为精确匹配")
        for key in ("clear", "chain", "rank", "over_power_range"):
            self.assertEqual(reasons[key], "水鱼不提供该字段")


class CapPartsTest(unittest.TestCase):
    def test_no_caps_returns_a_copy_in_input_order(self):
        items = [_item(_id=1, _part=PART_BEST), _item(_id=2, _part=PART_NEW)]
        kept = cap_parts(items, None)
        self.assertEqual(kept, items)
        self.assertIsNot(kept, items)

    def test_capped_part_keeps_top_rating_with_stable_ties(self):
        items = [
            _item(_id=1, _part=PART_BEST, _rating=10.0),
            _item(_id=2, _part=PART_BEST, _rating=20.0),
            _item(_id=3, _part=PART_BEST, _rating=20.0),
        ]
        kept = cap_parts(items, {PART_BEST: 2})
        self.assertEqual([i["_id"] for i in kept], [2, 3],
                         "同分要維持原順序，分高的必須排前面（clip 編號直接吃這個順序）")

    def test_uncapped_parts_are_kept_and_group_order_is_first_seen(self):
        items = [
            _item(_id=1, _part=PART_NEW, _rating=1.0),
            _item(_id=2, _part=PART_BEST, _rating=9.0),
            _item(_id=3, _part=PART_BEST, _rating=8.0),
            _item(_id=4, _part=PART_SELECT, _rating=1.0),
        ]
        kept = cap_parts(items, {PART_BEST: 1})
        # 組的輸出順序是「該組在輸入裡首次出現的順序」：New 先出現，所以 Best 的前兩名被截掉後
        # 仍在 New 之後；被截斷的 Best 只留分最高的 2 號
        self.assertEqual([i["_id"] for i in kept], [1, 2, 4])

    def test_cap_zero_drops_the_group(self):
        items = [_item(_id=1, _part=PART_BEST), _item(_id=2, _part=PART_NEW)]
        self.assertEqual([i["_id"] for i in cap_parts(items, {PART_BEST: 0})], [2])

    def test_missing_rating_sorts_as_zero(self):
        items = [_item(_id=1, _part=PART_BEST, _rating=None),
                 _item(_id=2, _part=PART_BEST, _rating=5.0)]
        self.assertEqual([i["_id"] for i in cap_parts(items, {PART_BEST: 1})], [2])


class PartOrderingTest(unittest.TestCase):
    def test_group_by_part_omits_empty_groups_and_uses_part_order(self):
        items = [_item(_id=1, _part=PART_SELECT), _item(_id=2, _part=PART_BEST),
                 _item(_id=3, _part=PART_SELECT)]
        groups = group_by_part(items)
        self.assertEqual(list(groups), [PART_BEST, PART_SELECT])
        self.assertEqual([i["_id"] for i in groups[PART_SELECT]], [1, 3])

    def test_ordered_by_part_flattens_in_part_order(self):
        items = [_item(_id=1, _part=PART_SELECT), _item(_id=2, _part=PART_NEW),
                 _item(_id=3, _part=PART_BEST)]
        self.assertEqual([i["_id"] for i in ordered_by_part(items)], [3, 2, 1])


class VersionGroupingTest(unittest.TestCase):
    def test_version_sort_key_sorts_numbers_before_titles(self):
        self.assertEqual(version_sort_key(22000), (0, 22000.0, ""))
        self.assertEqual(version_sort_key("CHUNITHM"), (1, 0, "CHUNITHM"))
        mixed = sorted([23000, "X", 22500], key=version_sort_key)
        self.assertEqual(mixed, [22500, 23000, "X"])

    def test_generation_groups_integer_thousands(self):
        self.assertEqual(version_generation(22000), 22)
        self.assertEqual(version_generation(22500), 22)
        self.assertEqual(version_generation(22999), 22)
        self.assertEqual(version_generation(23000), 23)

    def test_title_mapping_applies_only_when_known(self):
        mapping = {"chunithm verse": 23}
        self.assertEqual(version_generation("CHUNITHM VERSE", mapping), 23)
        self.assertEqual(version_generation("unknown", mapping), "unknown")

    def test_group_versions_merges_generation_and_sorts_members(self):
        groups = group_versions([22500, 22000, "CHUNITHM VERSE", "X"],
                                {"chunithm verse": 22})
        self.assertEqual(set(groups), {22, "X"})
        self.assertEqual(groups[22], [22000, 22500, "CHUNITHM VERSE"])
        self.assertEqual(groups["X"], ["X"])


class FilterBoundaryTest(unittest.TestCase):
    def test_filter_utils_imports_no_ui_or_legacy_modules(self):
        with open(CORE_FILE, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=CORE_FILE)
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                roots.add((node.module or "").split(".")[0])
        self.assertEqual(roots & FORBIDDEN, set(),
                         "core/filter_utils.py 不准再 import UI 框架或 utils")


if __name__ == "__main__":
    unittest.main()
