# 骑行渡口通告增量发布运行约束

AI/ML - 搜索与推荐。增量草稿和撤单 → 版内航线词项 → 当前停航约束 → 班次和码头签。

## 功能模块

| 职责 | 执行动作 | 对外入口 | 源码 | 单元测试 |
|---|---|---|---|---|
| M1 渡口方言索引词 | 解释查询并核对词语范围 | `词典变更与查询` | `src/cycleferry/river_queries/contracts.py` `src/cycleferry/river_queries/phrases.py` `src/cycleferry/river_queries/service.py` | `tests/test_river_queries.py` |
| M2 通航增量簿 | 审核更正与索引条目 | `目录变更与回滚` | `src/cycleferry/sailing_editions/contracts.py` `src/cycleferry/sailing_editions/postings.py` `src/cycleferry/sailing_editions/service.py` | `tests/test_sailing_editions.py` |
| M3 登船撤单限制 | 核对权限与生效窗 | `限制变更与查询` | `src/cycleferry/boarding_rules/contracts.py` `src/cycleferry/boarding_rules/eligibility.py` `src/cycleferry/boarding_rules/service.py` | `tests/test_boarding_rules.py` |
| M4 航线倒排 | 读取匹配与候选来源 | `find-sailing` | `src/cycleferry/route_postings/contracts.py` `src/cycleferry/route_postings/matching.py` `src/cycleferry/route_postings/service.py` | `tests/test_route_postings.py` |
| M5 甲板载车观测 | 核对可见的站点观测 | `观测变更与查询` | `src/cycleferry/deck_counts/contracts.py` `src/cycleferry/deck_counts/history.py` `src/cycleferry/deck_counts/service.py` | `tests/test_deck_counts.py` |
| M6 班次选择 | 输出可执行的业务结果 | `find-sailing` | `src/cycleferry/crossing_order/contracts.py` `src/cycleferry/crossing_order/selection.py` `src/cycleferry/crossing_order/service.py` | `tests/test_crossing_order.py` |
| M7 登船通告 | 写入并回读版本凭据 | `GET /api/receipt/{id}` | `src/cycleferry/dock_notice/contracts.py` `src/cycleferry/dock_notice/audit.py` `src/cycleferry/dock_notice/service.py` | `tests/test_dock_notice.py` |

## 已知边界与回归

| 登记号 | 条件 | 系统处理 | 实现 | 用例 |
|---|---|---|---|---|
| TRAP-19 | 同短语的候选规则竞争 | 按明确优先级与稳定标识选择 | `src/cycleferry/river_queries/phrases.py` | `tests/test_river_queries.py::TestQueryUnderstanding::test_overlapping_dictionary_priority_is_deterministic` |
| TRAP-23 | 邻接窗口共用一个时点 | 开始计入且结束排除 | `src/cycleferry/boarding_rules/eligibility.py` | `tests/test_boarding_rules.py::TestEligibilityRules::test_adjacent_window_does_not_block` |
| TRAP-26 | 两个草稿基于同一世代同时签发 | 按事务内的世代比较拦截迟到提交 | `src/cycleferry/operations.py` | `tests/test_register_workflow.py::TestRegisterWorkflow::test_two_prepared_changes_do_not_overwrite_each_other` |
| TRAP-35 | 授权条件过滤后没有可用条目 | 空集合不计排名与关联词 | `src/cycleferry/route_postings/service.py` | `tests/test_route_postings.py::TestCandidateDiscovery::test_empty_acl_mask_produces_no_rank_scores` |
| TRAP-42 | 已采样数据在请求完成后才到达 | 同时检查时间窗与观测可见时点 | `src/cycleferry/deck_counts/history.py` | `tests/test_deck_counts.py::TestObservations::test_excludes_future_and_late_observation` |
| TRAP-43 | 没有相关词项时计算权重 | 空召回给明确结果 | `src/cycleferry/route_postings/matching.py` | `tests/test_route_postings.py::TestCandidateDiscovery::test_no_relevant_token_yields_empty_lexical_index` |
| TRAP-45 | 全角字符和组合重音混排 | 存储到原文字符区间的映射 | `src/cycleferry/river_queries/phrases.py` | `tests/test_river_queries.py::TestQueryUnderstanding::test_normalized_phrase_keeps_original_unicode_span` |
| TRAP-50 | 通道的原始得分尺度不同 | 按名次归并保留来源 | `src/cycleferry/route_postings/matching.py` | `tests/test_route_postings.py::TestCandidateDiscovery::test_lane_scale_invariant_and_derived_from_ranks` |
| TRAP-53 | 长短查询混跑导致上下文串扰 | 每次检索单独处理请求的候选与上下文 | `src/cycleferry/route_postings/service.py` | `tests/test_route_postings.py::TestCandidateDiscovery::test_mixed_query_sequence_does_not_poison_the_recall` |
| TRAP-54 | 授权窗口或上游版本变化 | 拒绝旧回执的回读与复用 | `src/cycleferry/dock_notice/audit.py` | `tests/test_dock_notice.py::TestReceiptGuard::test_reverification_rejects_changed_document_window` |
