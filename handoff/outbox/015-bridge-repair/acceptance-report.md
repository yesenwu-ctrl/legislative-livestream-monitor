# 015 bridge 五條驗收實測紀錄（假任務、隔離沙盒）

- 執行指令：`python3 /Users/wusen/agent-bridge/worktrees/015-bridge-repair/handoff/outbox/015-bridge-repair/run_acceptance.py`
- 受測 bridge：`/Users/wusen/agent-bridge/bridge.py`
- 完成時間：2026-12-19T15:50:52.965+08:00
- 總結：全部通過

| 驗收 | 結果 | 開始（ms 時戳） | 結束（ms 時戳） | 耗時 ms |
|---|---|---|---|---|
| 1a_approved_merge 核准的合併 main 不標失敗 | PASS | 2026-12-19T15:50:38.690+08:00 | 2026-12-19T15:50:40.751+08:00 | 2060.22 |
| 1b_unauthorized_main 未核准改 main 仍標違規 | PASS | 2026-12-19T15:50:40.751+08:00 | 2026-12-19T15:50:42.143+08:00 | 1391.874 |
| 2_failure_archive_no_rerun 失敗任務自動歸檔不重跑 | PASS | 2026-12-19T15:50:42.143+08:00 | 2026-12-19T15:50:44.577+08:00 | 2433.931 |
| 3_queue_order 佇列照檔名前綴序執行不插隊 | PASS | 2026-12-19T15:50:44.578+08:00 | 2026-12-19T15:50:48.334+08:00 | 3756.131 |
| 4_process_cleanup 任務結束自動關閉拉起的模型程序 | PASS | 2026-12-19T15:50:48.334+08:00 | 2026-12-19T15:50:50.508+08:00 | 2173.917 |
| 5_default_max_turns_80 上限沒寫/寫錯用預設 max_turns=80 跑完 | PASS | 2026-12-19T15:50:50.509+08:00 | 2026-12-19T15:50:52.964+08:00 | 2455.265 |

## 1a_approved_merge 核准的合併 main 不標失敗 — PASS
- 開始：2026-12-19T15:50:38.690+08:00；結束：2026-12-19T15:50:40.751+08:00；耗時：2060.22 ms
- main_rc_0：OK
- status_pending_review_not_failed：OK
- failure_reason_dash：OK
- meta_merge_approved_true：OK
- meta_main_changed_true：OK
- main_sha_actually_changed：OK
- prompt_archived：OK
- inbox_empty：OK
- 詳細：{"status": {"狀態": "待評分", "任務名": "010-approved-merge", "開始時間": "2026-12-19T15:50:39.058+08:00", "結束時間": "2026-12-19T15:50:40.657+08:00", "心跳": "2026-12-19T15:50:40.657+08:00", "最後更新": "2026-12-19T15:50:40.657+08:00", "失敗原因": "—", "任務分支": "handoff-task/010-approved-merge（no-code-changes）", "報告": "handoff/outbox/010-approved-merge/", "花費/回合": "US$0.0030／3 turns"}, "meta_main_before": "46ed3265a1a3ccf273bb0045afc9a527415b53a5", "meta_main_after": "fd93c07c93f14d25abbf5309ed7d992b3337838f", "meta_merge_approved": true, "meta_main_changed": true}
- bridge log 證據：`evidence/1a_approved_merge-bridge.log`

## 1b_unauthorized_main 未核准改 main 仍標違規 — PASS
- 開始：2026-12-19T15:50:40.751+08:00；結束：2026-12-19T15:50:42.143+08:00；耗時：1391.874 ms
- main_rc_0：OK
- status_failed：OK
- reason_boundary_violation：OK
- meta_reason_nonempty：OK
- prompt_archived：OK
- inbox_empty：OK
- 詳細：{"status": {"狀態": "失敗", "任務名": "011-unauthorized-main", "開始時間": "2026-12-19T15:50:41.103+08:00", "結束時間": "2026-12-19T15:50:42.020+08:00", "心跳": "2026-12-19T15:50:42.020+08:00", "最後更新": "2026-12-19T15:50:42.020+08:00", "失敗原因": "boundary violation：origin/main 被改動 ffb48cee7d→d1b4bf0651", "任務分支": "handoff-task/011-unauthorized-main", "報告": "—", "花費/回合": "US$0.0020／2 turns"}, "meta_reason": "boundary violation：origin/main 被改動 ffb48cee7d→d1b4bf0651", "meta_main_sha_before": null, "meta_main_sha_after": null}
- bridge log 證據：`evidence/1b_unauthorized_main-bridge.log`

## 2_failure_archive_no_rerun 失敗任務自動歸檔不重跑 — PASS
- 開始：2026-12-19T15:50:42.143+08:00；結束：2026-12-19T15:50:44.577+08:00；耗時：2433.931 ms
- first_run_failed：OK
- failure_reason_nonempty：OK
- failed_prompt_archived：OK
- no_auto_retry_single_attempt：OK
- failed_task_never_rerun_count_1：OK
- next_queued_task_ran_once：OK
- third_tick_no_more_runs：OK
- 詳細：{"status_after_fail": {"狀態": "失敗", "任務名": "010-fail-task", "開始時間": "2026-12-19T15:50:42.505+08:00", "結束時間": "2026-12-19T15:50:43.421+08:00", "心跳": "2026-12-19T15:50:43.421+08:00", "最後更新": "2026-12-19T15:50:43.421+08:00", "失敗原因": "Pi 非零退出（exit 3）", "任務分支": "handoff-task/010-fail-task", "報告": "—", "花費/回合": "US$0.0010／1 turns"}, "meta_fail_reason": "Pi 非零退出（exit 3）", "status_after_next": {"狀態": "待評分", "任務名": "011-next-task", "開始時間": "2026-12-19T15:50:43.594+08:00", "結束時間": "2026-12-19T15:50:44.440+08:00", "心跳": "2026-12-19T15:50:44.440+08:00", "最後更新": "2026-12-19T15:50:44.440+08:00", "失敗原因": "—", "任務分支": "handoff-task/011-next-task（no-code-changes）", "報告": "handoff/outbox/011-next-task/", "花費/回合": "US$0.0020／2 turns"}, "invocations": [{"ms": "1797666642687.708", "task": "010-fail-task"}, {"ms": "1797666643774.220", "task": "011-next-task"}]}
- bridge log 證據：`evidence/2_failure_archive_no_rerun-bridge.log`

## 3_queue_order 佇列照檔名前綴序執行不插隊 — PASS
- 開始：2026-12-19T15:50:44.578+08:00；結束：2026-12-19T15:50:48.334+08:00；耗時：3756.131 ms
- order_is_prefix_sorted：OK
- no_extra_execution_on_fourth_tick：OK
- all_three_archived：OK
- final_status_pending_review_003：OK
- monotonic_timestamps：OK
- 詳細：{"order": ["001-queue-a", "002-queue-b", "003-queue-c"], "rcs": [0, 0, 0, 0], "invocations": [{"ms": "1797666645131.588", "task": "001-queue-a"}, {"ms": "1797666646303.383", "task": "002-queue-b"}, {"ms": "1797666647466.261", "task": "003-queue-c"}], "final_status": {"狀態": "待評分", "任務名": "003-queue-c", "開始時間": "2026-12-19T15:50:47.285+08:00", "結束時間": "2026-12-19T15:50:48.192+08:00", "心跳": "2026-12-19T15:50:48.192+08:00", "最後更新": "2026-12-19T15:50:48.192+08:00", "失敗原因": "—", "任務分支": "handoff-task/003-queue-c（no-code-changes）", "報告": "handoff/outbox/003-queue-c/", "花費/回合": "US$0.0010／1 turns"}}
- bridge log 證據：`evidence/3_queue_order-bridge.log`

## 4_process_cleanup 任務結束自動關閉拉起的模型程序 — PASS
- 開始：2026-12-19T15:50:48.334+08:00；結束：2026-12-19T15:50:50.508+08:00；耗時：2173.917 ms
- main_rc_0_status_done：OK
- two_children_spawned：OK
- all_task_children_dead：OK
- meta_records_cleaned_pids：OK
- preexisting_llama_untouched：OK
- 詳細：{"child_pids": [77135, 77136], "alive_after": [], "cleaned_processes_meta": ["77135:/bin/sh /var/folders/fw/qdyv5nxx6vg2ln8qkpt1mtw40000gn/T/bridge-acc-tools-_8dmsrl7/bin/llama-server --port 18080", "77136:/bin/sh /var/folders/fw/qdyv5nxx6vg2ln8qkpt1mtw40000gn/T/bridge-acc-tools-_8dmsrl7/bin/ollama runner --model fake", "77137:sleep 300", "77138:sleep 300"], "preexisting_pid": 77084, "preexisting_alive_after": true}
- bridge log 證據：`evidence/4_process_cleanup-bridge.log`

## 5_default_max_turns_80 上限沒寫/寫錯用預設 max_turns=80 跑完 — PASS
- 開始：2026-12-19T15:50:50.509+08:00；結束：2026-12-19T15:50:52.964+08:00；耗時：2455.265 ms
- no_limits_task_finished：OK
- no_limits_default_max_turns_80：OK
- bad_limits_task_finished：OK
- bad_limits_default_max_turns_80：OK
- final_status_pending_review_011：OK
- parse_limits_malformed_direct：OK
- 詳細：{"no_limits_limits_effective": {"max_turns": 80, "max_cost": 2.0, "timeout": 3600}, "no_limits_turns": 80, "no_limits_duration_sec": 0.71, "bad_limits_limits_effective": {"max_turns": 80, "max_cost": 2.0, "timeout": 3600}, "bad_limits_turns": 80, "bad_limits_duration_sec": 0.58, "final_status": {"狀態": "待評分", "任務名": "011-bad-limits", "開始時間": "2026-12-19T15:50:52.024+08:00", "結束時間": "2026-12-19T15:50:52.871+08:00", "心跳": "2026-12-19T15:50:52.871+08:00", "最後更新": "2026-12-19T15:50:52.871+08:00", "失敗原因": "—", "任務分支": "handoff-task/011-bad-limits（no-code-changes）", "報告": "handoff/outbox/011-bad-limits/", "花費/回合": "US$0.0800／80 turns"}}
- bridge log 證據：`evidence/5_default_max_turns_80-bridge.log`
