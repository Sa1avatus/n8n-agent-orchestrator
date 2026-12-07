# Queue container notes

## Inventory: host processes and docker calls

Read-only inventory of `data-tables/ops/queue_watch.py`, `data-tables/ops/real_queue_board.sh`,
`data-tables/ops/queue_board.py`, `data-tables/ops/launch_mission.sh`, `data-tables/ops/wait_mission_end.sh`,
`data-tables/ops/board_agent.py`, `data-tables/ops/notify.py` and `data-tables/ops/pgdb.py` (operator
scripts, read on 2026-11-17; none of these files is changed by this document). `queue_board.py` is in the inventory
because `real_queue_board.sh:183`, `:223` and `:236` call it and it reaches docker through `pgdb.py:45`; its own file
contains no docker call, and its rows are the Decision rows at doc:814, doc:815 and doc:816.

| process | file:line | docker or host call (exact argv) | purpose |
|---|---|---|---|
| queue_watch: `queue_alive()` | data-tables/ops/queue_watch.py:123 | host: `powershell -NoProfile -Command "(Get-CimInstance Win32_Process \| Where-Object { $_.Name -eq 'bash.exe' -and $_.CommandLine -match 'real_queue(_board)?\.sh' } \| Measure-Object).Count"` (timeout 60 s) | count the queue bash process on the host |
| queue_watch: `runner_running()` | data-tables/ops/queue_watch.py:140 | docker: `docker exec ahawr-runner sh -c "curl -s -m 8 -H \"Authorization: Bearer $CLAUDE_RUNNER_API_KEY\" localhost:8700/health"` (timeout 40 s) | runner `running` + `queued` run count via the runner health endpoint |
| queue_watch: `slot_loop_running()` | data-tables/ops/queue_watch.py:152 | host: `powershell -NoProfile -Command "$p='slot_cache'+'.py loop'; (Get-CimInstance Win32_Process \| Where-Object { $_.CommandLine -match $p } \| Measure-Object).Count"` (timeout 60 s) | count a `slot_cache.py loop` host process (defined, not called in this file) |
| queue_watch: `archive_think_steps()` | data-tables/ops/queue_watch.py:166 | host: `python data-tables/ops/think_archive.py` (`sys.executable` + OPS path, timeout 900 s) | append Worker step records to `think_steps_archive.jsonl`, at most once per 6 h; the docker call is inside the script, think_archive.py:17 (`docker exec -i ahawr-runner python -`) |
| queue_watch: `ensure_relay()` check | data-tables/ops/queue_watch.py:172 | host: `powershell -NoProfile -Command "$p='tg_relay'+'.py'; (Get-CimInstance Win32_Process \| Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match $p } \| Measure-Object).Count"` (timeout 60 s) | count the `tg_relay.py` host process |
| queue_watch: `ensure_relay()` start | data-tables/ops/queue_watch.py:176 | host: `powershell -NoProfile -Command "Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine='D:\<sep>Python312<sep>python.exe <OPS>\tg_relay.py'; CurrentDirectory='<OPS>'} \| Out-Null"` (timeout 60 s) | start `tg_relay.py` again when it is gone and `tg_relay.enabled` exists |
| queue_watch: `start_queue()` | data-tables/ops/queue_watch.py:191 | host: `powershell -NoProfile -Command "Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine='"C:\Program Files\Git\usr\bin\bash.exe' -c \"export PATH=/usr/bin:/mingw64/bin:$PATH; cd /d/n8n/data-tables/ops && NOWAIT=1 /usr/bin/bash <real_queue.sh\|real_queue_board.sh> >> real_queue.out 2>&1\"'} \| Select-Object -ExpandProperty ReturnValue"` (timeout 60 s) | restart the mission queue from the host when its process is gone (max 4 restarts/hour) |
| queue_watch: `llama_probe()` | data-tables/ops/queue_watch.py:248 | docker: `docker exec -i ahawr-runner python -` with `PROBE_SCRIPT` on stdin (timeout 320 s) | llama "Say hi" probe with/without prompt cache before any restart |
| queue_watch: `llama_scan()` | data-tables/ops/queue_watch.py:254 | docker: `docker exec -i ahawr-runner python - <look_back_s> <LLAMA_MIN_TEXT_CHARS> <LLAMA_MAX_DISTINCT_CHARS>` with `GARBAGE_SCAN` on stdin (timeout 120 s) | scan `/data/events/run_*.jsonl` inside the runner for garbage model output |
| queue_watch: `llama_check()` restart | data-tables/ops/queue_watch.py:272 | docker: `docker restart llama-cpp-server` (timeout 120 s) | restart the llama container when garbage output is found and `llama_autorestart.enabled` exists (cooldown 3600 s) |
| real_queue: `docker_wait()` | data-tables/ops/real_queue_board.sh:83 | docker: `docker info` and `docker inspect -f '{{.State.Running}}' <ahawr-runner in STRATA_MODE, else llama-cpp-server>` | wait for the Docker engine and the key container instead of giving up (called at :93, :102, :136) |
| real_queue: `n8n_up()` | data-tables/ops/real_queue_board.sh:94 | docker: `docker start n8n-autonomous-agents` | start the n8n container before probing `http://localhost:5678/healthz` |
| real_queue: `ensure_stack()` | data-tables/ops/real_queue_board.sh:106 | docker: `docker inspect -f '{{.State.Health.Status}}' <c>` and, if not healthy, `docker start <c>` (`llama-cpp-server` unless STRATA_MODE, `ahawr-runner`, `ahawr-litellm`) | start stopped containers until every service reports healthy |
| real_queue: `ensure_stack()` | data-tables/ops/real_queue_board.sh:108 | docker: `docker start n8n-autonomous-agents` | restart n8n when its healthz endpoint does not answer |
| real_queue: `check_env()` | data-tables/ops/real_queue_board.sh:118 | docker: `docker inspect -f '{{.State.Health.Status}}' llama-cpp-server` | report "llama-cpp-server not healthy" (only when STRATA_MODE=0) |
| real_queue: `check_env()` | data-tables/ops/real_queue_board.sh:119 | docker: `docker exec llama-cpp-server sh -c 'curl -s -H "Authorization: Bearer $LLAMA_API_KEY" http://127.0.0.1:8033/v1/models'` piped into `python -c "..."` | verify the prod alias model is present with `--ctx-size 131072` and `override-tensor` |
| real_queue: `check_env()` | data-tables/ops/real_queue_board.sh:126 | docker: `docker inspect -f '{{.State.Health.Status}}' ahawr-strata` | report "strata not healthy" in STRATA_MODE |
| real_queue: `check_env()` | data-tables/ops/real_queue_board.sh:129 | docker: `docker inspect -f '{{.State.Health.Status}}' ahawr-runner` and `ahawr-litellm` | report runner/litellm not healthy |
| real_queue: `db_window()` | data-tables/ops/real_queue_board.sh:141 | docker: `docker exec ahawr-postgres pg_dump -U n8n -Fc -t "<table>" ... n8n > /d/n8n/data/pg-backups/datatables-<date>-<mid>.dump` | dump the four n8n data tables before the DB window edits |
| real_queue: `db_window()` first window | data-tables/ops/real_queue_board.sh:168 | docker: `cd /d/n8n && docker compose up -d --no-deps --force-recreate ahawr-runner` | recreate the runner container before the first mission window |
| real_queue: `db_window()` wait | data-tables/ops/real_queue_board.sh:169 | docker: `docker inspect -f '{{.State.Health.Status}}' ahawr-runner` in a wait loop | wait up to 5 min for the recreated runner to become healthy |
| real_queue: `db_window()` log | data-tables/ops/real_queue_board.sh:170 | docker: `docker inspect -f '{{.State.Health.Status}}' ahawr-runner` | write the runner health status into `real_queue.log` |
| real_queue: `q()` helper | data-tables/ops/real_queue_board.sh:73 | host: `bash n8nq.sh "<sql>"` | run a Postgres query against the n8n database |
| real_queue: `db_window()` update | data-tables/ops/real_queue_board.sh:146 | host: `python - "<mid>" "<att>" "<wmodel>" "<wprov>" "<mt>"` heredoc (pgdb `q`/`x`) | set worker/reviewer/architect models, attempts and max_tasks; enable the mission |
| real_queue: `db_window()` inserts | data-tables/ops/real_queue_board.sh:161 | host: `python sync_missions_db.py llamacpp-fa-q4-native-decode ...` | insert the new missions into the missions table |
| real_queue: `db_window()` thinking | data-tables/ops/real_queue_board.sh:163 | host: `LOG=$LOG bash enable_thinking.sh` | turn thinking on for every model (first window, STRATA_MODE=0 only) |
| real_queue: `db_window()` preset | data-tables/ops/real_queue_board.sh:166 | host: `LOG=$LOG bash ensure_prod_preset.sh` | keep the prod llama preset in place |
| real_queue: board pick (DRY) | data-tables/ops/real_queue_board.sh:183 | host: `python queue_board.py next --skip <already_listed>` | preview the board queue without changing it |
| real_queue: board pick (run) | data-tables/ops/real_queue_board.sh:223 | host: `python queue_board.py next --skip <board_skipped>` | take the next mission from the board queue (`QUEUE_FROM_BOARD` not 0) |
| real_queue: `remove_done()` | data-tables/ops/real_queue_board.sh:236 | host: `python queue_board.py remove "<mission_id>"` | take a completed mission off the board queue |
| real_queue: publish export | data-tables/ops/real_queue_board.sh:246 | host: `python export_publish_src.py` | refresh publish source data before the benchmark-publish mission |
| real_queue: launch mission | data-tables/ops/real_queue_board.sh:254 | host: `bash launch_mission.sh "<mission>"` | start one run of the mission in n8n |
| real_queue: wait mission | data-tables/ops/real_queue_board.sh:259 | host: `bash wait_mission_end.sh "<mission>"` | block until the mission's execution finishes |
| launch_mission: llama test guard | data-tables/ops/launch_mission.sh:15 | docker: `docker ps --format '{{.Names}}' \| grep -q '^llama-abc-'` | stop the launch when an A/B/C llama test container runs on 8033 |
| launch_mission: llama health guard | data-tables/ops/launch_mission.sh:18 | docker: `docker inspect -f '{{.State.Health.Status}}' llama-cpp-server` | stop the launch when the worker provider is `local` (read at :16 via `bash n8nq.sh`) and llama is not healthy |
| launch_mission: SQL via n8nq.sh | data-tables/ops/launch_mission.sh:13, :16, :76 (x2), :81 | host: `bash "$Q" "<select ...>"`; the wrapper runs `docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 -At -q` (n8nq.sh:7) | running-execution preflight (:13), worker provider (:16), qa mode and qa_agent (:76), run_manager_workflow_id (:81) |
| launch_mission: export live workflow | data-tables/ops/launch_mission.sh:20 | docker: `docker exec $C n8n export:workflow --id=$WF --output=/tmp/wf_current.json` (`$C=n8n-autonomous-agents` :8, `$WF=7oMrsFqTiYMy0JJN` :9) | export the live main workflow inside the container |
| launch_mission: export live workflow | data-tables/ops/launch_mission.sh:21 | docker: `docker cp $C:/tmp/wf_current.json "$SP/wf_before_$MISSION.json"` | copy the live export to the host: `data-tables/ops/wf_before_<mission>.json` |
| launch_mission: export run manager | data-tables/ops/launch_mission.sh:82 | docker: `docker exec $C n8n export:workflow --id="$RM" --output=/tmp/rm_live.json` (`$RM` = `run_manager_workflow_id` from `engine_json`, :81) | export the Run Manager workflow |
| launch_mission: export run manager | data-tables/ops/launch_mission.sh:83 | docker: `docker cp $C:/tmp/rm_live.json "$SP/rm_live.json"` | copy the Run Manager export to host `data-tables/ops/rm_live.json` |
| launch_mission: import run manager | data-tables/ops/launch_mission.sh:96 | docker: `docker cp "$SP/rm_live.json" $C:/tmp/rm_next.json` then `docker exec $C n8n import:workflow --input=/tmp/rm_next.json` | import the Run Manager only when a patch changed the export (:92-95), after `node "$SP/js_syntax_check.js" "$SP/rm_live.json"` |
| launch_mission: Telegram syntax check | data-tables/ops/launch_mission.sh:99 | docker: `docker cp "$SP/wf_next.json" $C:/tmp/wf_check.json` then `docker cp "$SP/tg_syntax_check.js" $C:/tmp/tg_syntax_check.js` | stage the patched workflow and the check script |
| launch_mission: Telegram syntax check | data-tables/ops/launch_mission.sh:100 | docker: `docker exec $C node /tmp/tg_syntax_check.js /tmp/wf_check.json` | verify the Telegram expressions; on failure do not import and exit 1 |
| launch_mission: import patched workflow | data-tables/ops/launch_mission.sh:101 | docker: `docker cp "$SP/wf_next.json" $C:/tmp/wf_next.json` | stage the patched main workflow |
| launch_mission: import patched workflow | data-tables/ops/launch_mission.sh:102 | docker: `docker exec $C n8n import:workflow --input=/tmp/wf_next.json \| tail -1` | import the patched main workflow |
| launch_mission: start the run | data-tables/ops/launch_mission.sh:104 | docker: `docker cp "$SP/n8n-exec-dt.js" $C:/tmp/n8n-exec-dt.js` | stage the `n8n execute` wrapper that activates the data-table module |
| launch_mission: start the run | data-tables/ops/launch_mission.sh:105 | docker: `docker exec -d -e N8N_RUNNERS_BROKER_PORT=5680 $C sh -c "node /tmp/n8n-exec-dt.js $WF > /tmp/cli_exec_$MISSION.log 2>&1"` | trigger the mission inside the container; its log is `/tmp/cli_exec_<mission>.log` |
| wait_mission_end: stopped poll | data-tables/ops/wait_mission_end.sh:12 | host: `bash n8nq.sh "select count(*) n from execution_entity e join workflow_entity w on w.id=e.workflowId where (w.name like 'AHAWR v13%' or w.name = 'AHAWR Workflow') and e.status in ('running','new','waiting')"`; the wrapper runs `docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 -At -q` (n8nq.sh:7) | every loop (60 s, :20) check whether the execution is still active; exit 0 when the count is 0 (:13-16) |
| wait_mission_end: results sync | data-tables/ops/wait_mission_end.sh:8, called at :14 and :19 | host: `PYTHONUTF8=1 python sync_results.py >/dev/null 2>&1` | refresh the `mission_results` table every 10 loops and before the exit; a sync failure never ends the wait |
| wait_mission_end: state read | data-tables/ops/wait_mission_end.sh:15 | host: `bash n8nq.sh "select status, task_index, task_attempt, last_review_score from data_table_user_Yn9lOhVhQ9gFymNs where state_key='$K'"` | print the mission state row when the wait ends |
| board_agent: `run_argv()` helper | data-tables/ops/board_agent.py:211-236 | host and docker, one shared path: `subprocess.run(argv, shell=False, capture_output=True, text=True, errors="replace", timeout=SUBPROCESS_TIMEOUT_SECONDS, check=False)` (:216-224), `SUBPROCESS_TIMEOUT_SECONDS = 60` (:29); stdout/stderr cut to `MAX_OUTPUT_CHARS = 20000` (:32, :233-234) | the only place the agent starts a process; `BOARD_AGENT_DRY=1` (:207-214) prints the argv and returns rc 0 without running it |
| board_agent: `_process_count("queue_alive")` | data-tables/ops/board_agent.py:70-76, called at :495 | host: `powershell.exe -NoProfile -Command "(Get-CimInstance Win32_Process \| Where-Object { $_.Name -eq 'bash.exe' -and $_.CommandLine -match 'real_queue(_board)?\.sh' } \| Measure-Object).Count"` | count the queue-chain bash process (used by `resume` :600 and `_at_task_boundary` :572) |
| board_agent: `_process_count("queue_watch_running")` | data-tables/ops/board_agent.py:77-83, called at :495 | host: `powershell.exe -NoProfile -Command "$p='[q]ueue_watch'+'.py'; (Get-CimInstance Win32_Process \| Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match $p } \| Measure-Object).Count"` | count the `queue_watch.py` host process before starting it (`resume` :603) |
| board_agent: module-level `_psql()` | data-tables/ops/board_agent.py:263-276 (`PSQL_ARGV`), run at :303-312 (`PgdbDb` :318 calls it through `q`/`x`) | docker: `docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 -At`, script on stdin, `env=ENV` with `MSYS_NO_PATHCONV=1` (:262), `timeout=DB_CALL_TIMEOUT_SECONDS` = 30 s (:30, :311) | every claim, heartbeat, result, queue_log and snapshot write of the agent |
| board_agent: `_start_detached` queue chain | data-tables/ops/board_agent.py:501-507, command line :101-104 | host: `powershell.exe -NoProfile -Command "Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine='\"C:\\Program Files\\Git\\usr\\bin\\bash.exe\" -c \"export PATH=/usr/bin:/mingw64/bin:$PATH; cd /d/n8n/data-tables/ops && NOWAIT=1 /usr/bin/bash real_queue_board.sh >> real_queue.out 2>&1\"'; CurrentDirectory='D:\\n8n\\data-tables\\ops'} \| Out-Null"` | start the queue chain from `resume` (:601) and `restart_queue` (:613) |
| board_agent: `_start_detached` queue_watch | data-tables/ops/board_agent.py:501-507, command line :100, path :59 | host: same `Invoke-CimMethod` form with `CommandLine='D:\\Python312\\python.exe D:\\n8n\\data-tables\\ops\\queue_watch.py'` | start the watcher when it is not running (`resume` :604) |
| board_agent: `_kill_chain("queue_chain")` | data-tables/ops/board_agent.py:510-516, pattern `KILL_PATTERNS["queue_chain"]` :65 | host: `powershell.exe -NoProfile -Command "Get-CimInstance Win32_Process \| Where-Object { $_.CommandLine -match '[r]eal_queue(_board)?\.sh\|[w]ait_mission_end\|[l]aunch_mission' } \| ForEach-Object { taskkill /PID $_.ProcessId /T /F \| Out-Null }"` | stop the queue chain in `stop_mission` (:581), `pause_at_boundary` (:590), `restart_queue` (:612); the `queue_watch` pattern (:66) is defined but never called |
| board_agent: `_runner_argv` GET | data-tables/ops/board_agent.py:519-531, called at :538 | host: `curl -s -f -m 20 -H "X-AHAWR-Dashboard: 1" localhost:8701/api/runs?limit=8` (`RUNNER_BASE = "localhost:8701"` :93, `RUNNER_TIMEOUT_SECONDS = 20` :94, `RUNS_SCAN_LIMIT = 8` :95) | find the run of the running worker (that port is the dashboard, docker-compose.yml:372; the routes are dashboard.py:447) |
| board_agent: `_runner_argv` POST cancel | data-tables/ops/board_agent.py:519-531, called at :580 | host: `curl -s -f -m 20 -X POST -H "X-AHAWR-Dashboard: 1" localhost:8701/api/runs/<run_id>/cancel`, `<run_id>` validated by `RUN_ID_PATTERN` (:96) at :549-550 | cancel the worker run in `stop_mission` (:580) |
| board_agent: `DOCKER_STOP_ARGV` | data-tables/ops/board_agent.py:105 | docker: `docker stop -t 30 n8n-autonomous-agents` — the agent never runs it, it only puts it in `result_json` (:592) | `pause_at_boundary` tells the operator which command stops n8n after the chain is killed |
| board_agent: `_queue_log_says_boundary()` | data-tables/ops/board_agent.py:555-566 | host: read of `data-tables/ops/real_queue.log` (`REAL_QUEUE_LOG` :34) tail, last 200 lines (`QUEUE_LOG_TAIL_LINES` :26) | decide whether a task boundary is reached: the newest `started <mission>` line means no, the newest `ended <mission>:` line means yes (:562-565, patterns :106-107) |

`grep -n 'docker' data-tables/ops/board_agent.py` counts 11 lines — exactly the 11 board_agent rows
above. Of them two are docker invocations (:105 `DOCKER_STOP_ARGV`, handed to the operator and never
executed, and :264 `PSQL_ARGV` inside `_psql` at :304); the other nine are names or paths, not calls:
`docker_vm` and `docker_watchdog` snapshot section names (:38-39), the `docker_watchdog.ps1` script
path (:61), the action names `restart_docker_watchdog` (:120, :135) and `docker_update_memory`
(:123, :138, :153), and the `docker_stop_for_operator` result key (:592). board_agent.py contains no
`docker restart`, no `docker compose` and no WSL call.

### Queue log source in the queue container (T019)

The container's board agent publishes the tail of `real_queue.log` to `board.queue_log`
(`ahawr-runner/src/ahawr_runner/board_agent/commands.py`). The path is resolved by
`resolve_queue_log_path` (`commands.py:41-64`): the `QUEUE_LOG_PATH` environment variable when set,
else `/ops/real_queue.log` — compose mounts `./data-tables/ops` read-only at `/ops`
(docker-compose.yml:415) and the host queue chain writes the log there — else the host checkout
path under `OPS_DIR` when that file actually exists, else `None` (publishing reports the section as
unavailable). The old `OPS_DIR`-derived path (`/opt/ahawr-runner/venv/lib/data-tables/ops/real_queue.log`
in the container, where the package is pip-installed) is no longer read unconditionally: it is used
only when `is_file()` proves the log is there. `publish_queue_log` (`commands.py:398`) skips while
the source is `None`, and `_read_new_lines` (`commands.py:416-439`) gives up after
`QUEUE_LOG_GIVEUP_AFTER_POLLS = 6` unreadable polls in a row (6 × `POLL_SECONDS` = 10 s = 60 s),
logging one warning instead of an error every poll: the read loop has a bound and an exit.

`grep -n 'docker' data-tables/ops/queue_watch.py data-tables/ops/real_queue_board.sh` counts 23 lines
(6 in queue_watch.py, 17 in real_queue_board.sh); 7 of them are non-invocation mentions
(`docker_watchdog.log` path in the header and in `DLOG`, queue_watch.py:7 and :27; the `docker_wait()`
function name at real_queue_board.sh:81 and its calls at :93, :102, :136; the llama.cpp
`docker-entrypoint.sh` path at :164), so 16 docker-invocation lines remain — exactly the 16 docker
rows in the table above.

`grep -n 'docker' data-tables/ops/notify.py` counts 0 lines; `data-tables/ops/pgdb.py` counts 1 line
(:45, the `_psql` argv). Neither script restarts, creates or copies a container: the notices reach the
DB only through `pgdb.q`/`pgdb.x`, and those reach Postgres through one `docker exec -i ahawr-postgres
psql` call.

For the two new scripts: `grep -n 'docker\|_patch.py' data-tables/ops/launch_mission.sh
data-tables/ops/wait_mission_end*` counts 61 lines — all 61 in launch_mission.sh, 13 docker-invocation
lines (15 docker commands; :96 and :99 carry two each) plus 48 `*_patch.py` lines — and 0 lines in
`wait_mission_end.sh` and its `.bak` (no literal docker call there; its SQL goes through the `n8nq.sh`
wrapper, which itself runs `docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 -At -q`).
Neither script contains a `docker restart` or an HTTP call.

### Launch sequence

Ordered steps of `bash launch_mission.sh <mission_id>`; `$SP` is the ops directory (`pwd -W` of the
script's own directory, launch_mission.sh:10), `$C=n8n-autonomous-agents` (:8), `$WF=7oMrsFqTiYMy0JJN`
(:9).

1. Preflight (:13-18): exit 1 if an AHAWR execution is `running|new|waiting` (:13-14), if a
   `llama-abc-*` container is running (:15), or if the worker provider in `roles_json` is `local` and
   `llama-cpp-server` is not healthy (:16, :18).
2. Export path: `docker exec $C n8n export:workflow --id=$WF --output=/tmp/wf_current.json` (:20), then
   `docker cp` (:21) to the host path **`D:\n8n\data-tables\ops\wf_before_<mission>.json`** (`$SP/wf_before_$MISSION.json`
   — the live-workflow JSON the fixture of T014C needs; such files exist in that directory, e.g.
   `wf_before_ahawr-codex-executor.json`). The Run Manager export lands at `$SP/rm_live.json` (:82-83).
3. Mission switch (:22-32): an inline python sets the `Get Mission` node's `mission_id` filter condition
   to the new id and asserts a `Mission report` jsCode node exists.
4. Patches applied to `$SP/wf_next.json` in this order (:33-76): notice_split_patch.py,
   telegram_model_patch.py, telegram_mission_patch.py, report_pack_patch.py, lessons_patch.py,
   retry_patch.py, telegram_gate_patch.py, blind_guard_patch.py, think_config_patch.py,
   thinking_config_patch.py, roles_config_patch.py, mission_roles_override_patch.py,
   engine_config_patch.py, retrieval_config_patch.py, overrides_config_patch.py,
   features_config_patch.py, adaptive_split_patch.py (writes to `adaptive_split/scratch/wf_next.json`,
   copied back at :50), split_trigger_run_patch.py, split_restore_context_patch.py,
   split_prompt_limit_patch.py, split_persist_guard_patch.py, plan_gate_retry_patch.py,
   split_dependencies_patch.py, split_inherit_settings_patch.py, architect_prompt_dependency_block.py
   (not a `*_patch.py` name), plan_dependency_lint_patch.py, cancel_restore_input_patch.py,
   qa_ui_plan_prompt_patch.py, retry_patch.py again (for the Telegram nodes adaptive_split created),
   telegram_progress_patch.py, legacy_columns_optional_patch.py, failover_patch.py,
   reviewer_failover_patch.py, fallback_option_patch.py, architect_fallback_patch.py,
   fallback_chain_patch.py, failure_state_task_match_patch.py, split_request_condition_patch.py,
   persist_retry_state_split_patch.py, plan_max_parts_patch.py, plan_only_patch.py (`on` when
   `PLAN_ONLY=1`, else `off`; :74-75), qa_workflow_patch.py (mode read from `roles_json` qa options,
   :76). Then `ensure_live_state_row.py <mission>` (:78) — failure only echoed.
5. Run Manager (:80-98): read `run_manager_workflow_id` from `engine_json` (:81), export and copy
   (:82-83), patch with think_config_patch.py, failover_patch.py, transient_400_patch.py,
   compression_literal_patch.py, cloudflare_403_patch.py, rm_runner_timeout_patch.py,
   fallback_chain_patch.py (:84-90); if any patch reported a change (:92-93), syntax-check with
   `node "$SP/js_syntax_check.js"` and import (:96). The whole block is non-fatal (:98).
6. Check and import: stage `wf_next.json` and `tg_syntax_check.js` (:99), run the Telegram expression
   check (:100, exit 1 on failure), stage `wf_next.json` (:101), `n8n import:workflow --input=/tmp/wf_next.json`
   (:102). No activation step exists in launch_mission.sh; the run is started by `n8n-exec-dt.js` (:105),
   not by a trigger, so the active flag after import is not relied on (not verified against the n8n CLI).
7. How the mission is started (:104-105): stage `n8n-exec-dt.js` and run
   `docker exec -d ... node /tmp/n8n-exec-dt.js $WF > /tmp/cli_exec_<mission>.log 2>&1`; the script then
   prints `started <mission>` (:106) and exits — it does not wait.
8. How the end is detected (separate script, `bash wait_mission_end.sh <state_key>`; launched by
   real_queue_board.sh:259): `sleep 90` (:9), then every 60 s (:20) poll the execution count (:12);
   when it is 0, sync and print the state row of `data_table_user_Yn9lOhVhQ9gFymNs` where
   `state_key=<key>` (:14-15) and exit 0. `sync_results.py` refreshes `mission_results` every 10
   loops (:19) and before the exit (:14).

### Workflow patches

All paths are in `data-tables/ops/`. `launch_mission.sh` names 45 distinct `*_patch.py` files (it also runs
`architect_prompt_dependency_block.py`, which is not a `*_patch.py` name; launch_mission.sh:58) — `ls data-tables/ops/*_patch.py | wc -l`
gives 56. The 11 not named there are `cloud_first`, `engine_neutral`, `error_rules`, `notice_cap`, `review_calibration`,
`roles_options`, `stable_prefix`, `think_profiles` and the three `test_*_patch.py` harnesses. `verdict_retry_fallback_patch.py`
runs at launch_mission.sh:70 but is missing from the list in step 4 above.

Common shape: input is a file path, never stdin. Output is the same file, or the optional last argument `[out]`
(`[<file>...]` rows take several files and rewrite each in place). The n8n export may be a list: every patch unwraps it
with `raw[0] if isinstance(raw, list) else raw`. Anchors are text snippets of a Code node (or a node name) that must occur
exactly once; a miss exits with `SystemExit` (or `assert`) and nothing is written. Idempotency is a marker or a "new text already
there" guard; a second run prints `already patched`. No patch calls docker.

Syntax check: no patch checks JavaScript itself (one exception: `notice_split_patch.py --test`, :89-121, runs the node code
in a `node` subprocess via `new Function('$input','$',code)`, :96). The check is done on the whole file after patching:
`tg_syntax_check.js` for `wf_next.json` (`new Function('$json','$','return ('+body+')')`, tg_syntax_check.js:12;
launch_mission.sh:100-101) and `js_syntax_check.js` for `rm_live.json` (`new Function(...)` per jsCode, js_syntax_check.js:14;
launch_mission.sh:97). Column "Check" below: **W** = tg_syntax_check on wf_next, **R** = js_syntax_check on rm_live.

| Patch | CLI (input → output) | Anchor rule (exactly once) | Idempotent via | Check |
|---|---|---|---|---|
| notice_split_patch.py | `[--test] <wf> [out]` :128-134 | nodes If2, Send a text message, Restore Task Context must exist :68-70 | rewrites own node, "updated" :73 | W, own `--test` |
| telegram_model_patch.py | `<wf> [out]` :2,:60 | `replace(old,new,1)` :24, "pattern not found" :22 | marker :8, guard :21 | W |
| telegram_mission_patch.py | `<wf> <mission> [out]` :2,:68-69 | regexes on notice text; mission id regex assert :70 | "already patched" :74 | W |
| report_pack_patch.py | `<wf> [out]` :3,:225-226 | node `assert len==1` :147; `assert count==1` :153; heading/fence :159,:161 | "already patched" :232 | W |
| lessons_patch.py | `<wf>...` :3,:101 | `assert found==1` :63; node once :69 | "already patched" :111 | W |
| retry_patch.py | `<wf> [out]` :3,:22-23 | none (all httpRequest/telegram nodes) | `retryOnFail` and `maxTries==5` :12 | W |
| telegram_gate_patch.py | `<wf> [out]` :8,:34-35 | per gate: OLD replaced, else NEW must be present, else exit :23-27 | NEW already in condition | W |
| blind_guard_patch.py | `<wf> [out]` :4,:34-35 | `js.count(a)==1` :28 | "already there" :38 | W |
| think_config_patch.py | `<wf>...` :3,:156 | `assert count==1` :31; variant :134 | "already patched" :162,:174 | W, R |
| thinking_config_patch.py | `<wf>...` :3,:103 | node once :76; anchor count :83-84 | "already patched" :110 | W |
| roles_config_patch.py | `<wf>...` :3,:287 | :145,:152-153,:159-160; core markers once :168-169 | "already patched" :295 | W |
| mission_roles_override_patch.py | `<wf> [out]` :9,:44-45 | `code.count(OLD)!=1` :37-38 | "already patched" :49 | W |
| engine_config_patch.py | `<wf>...` :3,:120 | :74,:81-82; markers :90-91 | "already patched" :127 | W |
| retrieval_config_patch.py | `<wf>...` :3,:139 | :66,:73-75; markers :84-85 | "already patched" :146 | W |
| overrides_config_patch.py | `<wf>...` :3,:202 | :134,:141-142; markers :150-151 | "already patched" :209 | W |
| features_config_patch.py | `<wf>...` :3,:255 | :165,:172-173 | "already patched" :262 | W |
| adaptive_split_patch.py | `--src <wf> --out <scratch copy>` :4 (argparse :16, main :1010) | `hits!=1` :692-695, node once :704-705 | markers :65-69, checked first :689-691 | W |
| split_trigger_run_patch.py | `<wf>...` :4,:110-112 | `once()` count!=1 :75-76; node once :96 | `"const ownRun = "` :81-82 | W |
| split_restore_context_patch.py | `<wf> [out]` :11 | node once :26; `count(OLD)!=1` :31-32 | "already patched" :43 | W |
| split_prompt_limit_patch.py | `<wf> [out]` :3,:46 | `count(old)!=1` :38-39 | marker first :36 | W |
| split_persist_guard_patch.py | `<wf> [out]` :3,:76-77 | node must exist :63-65; replaces every OLD, counted :30 | NEW already present :67, "already patched" :71 | W |
| plan_gate_retry_patch.py | `<wf>...` :3,:91 | node :61; anchor :68-69 | "already patched" :99 | W |
| split_dependencies_patch.py | `<wf> [out]` :15,:47-48 | node :34-35; `hits!=1` :40-41 | marker first :11-12 | W |
| split_inherit_settings_patch.py | `<wf> [out]` :12,:43-44 | node :30-31; `hits!=1` :36-37 | marker first | W |
| architect_prompt_dependency_block.py | `<wf> [out]` :18,:91-92 | node :71-72; `hits!=1` :78-80 | "already patched" :97 | W |
| plan_dependency_lint_patch.py | `<wf> [out]` :19,:322-325 | node :204; count :211-212 | markers first :16 | W |
| cancel_restore_input_patch.py | `<wf> [out]` :13,:61-62 | node once :31-32 | "already patched" :67 | W |
| qa_ui_plan_prompt_patch.py | `<wf> [out]` :8,:84-85 | node :68; `count(anchor)!=1` :74-75 | "already patched" :89 | W |
| telegram_progress_patch.py | `<wf> [out]` :6,:229-230 | `found!=1` exit, nothing written :219-220 | "already patched" :235 | W |
| legacy_columns_optional_patch.py | `<wf>...` :3,:169 | :123,:130-131 | "already patched" :181 | W |
| failover_patch.py | `<wf>...` :3,:161 | `assert count==1` :121 | "already patched" :168 | W, R |
| reviewer_failover_patch.py | `<wf>...` :3,:55,:71 | `count(anchor)!=1` :48-49 | "already patched" :61 | W |
| fallback_option_patch.py | `<wf> [out]` :11,:65-66 | node :51-52; `hits!=1` :57-58 | marker first :13 | W |
| architect_fallback_patch.py | `<wf> [out]` :3,:58-59 | node :42-43; `hits!=1` :49-50 | marker first | W |
| fallback_chain_patch.py | `<wf>...` :3,:114,:135 | `hits!=count` :77-79 | marker `__fallbackChain` :27,:91 | W, R |
| verdict_retry_fallback_patch.py | `<wf>...` :3,:69,:90 | `once()` hits!=1 :50-51 | marker first; "already patched or without the node" :76 | W |
| failure_state_task_match_patch.py | `<wf> [out]` :3,:71-72 | node :53-54; `hits!=1` :61-62 | marker first | W |
| split_request_condition_patch.py | `<wf> [out]` :3,:39-40 | node once :25-26; one condition :28 | "already patched" :45 | W |
| persist_retry_state_split_patch.py | `<wf> [out]` :3,:43-44 | node :28-29; each expression once :11 | "already patched" :49 | W |
| plan_max_parts_patch.py | `<wf> [out]` :3,:49-50 | node :36-37; `count(old)!=1` :41-42 | "already patched" :55 | W |
| plan_only_patch.py | `<wf> on\|off [out]` :3,:37-38 | one output edge :25 | "already so" :43 | W |
| qa_workflow_patch.py | `<qa_mode> <wf> [layers_json] [smoke] [agent]` :20,:681-685 | `_insert_block` count!=1 → `AnchorError` :241-242 | block already present, :6-7 | W |
| transient_400_patch.py | `<rm>...` :3,:41,:56 | `count(anchor)!=1` :27-28; node :34 | "already patched" :48 | R |
| compression_literal_patch.py | `<rm>...` :3,:47,:61 | `count(OLD)!=1` :41-42 | "already patched" :53 | R |
| cloudflare_403_patch.py | `<rm>...` :3,:38,:53 | `count(ANCHOR)!=1` :24-25 | "already patched" :45 | R |
| rm_runner_timeout_patch.py | `<rm>...` :3,:44,:59 | `count(OLD)!=1` :30-31 | "already patched" :51 | R |

`<wf>` = `$SP/wf_next.json`, `<rm>` = `$SP/rm_live.json` (the Run Manager export).

#### Applying the patches without docker

Every patch separates the edit from the file I/O: `patch(w)` / `patch_workflow(w)` / `patch_code(code)` (or `patch(w, mode)` /
`patch(w, mission)` for the ones with an extra argument) work on an in-memory workflow dict, and `main()` only reads and
writes the file. So a container can apply them in either of two ways, both without docker:

1. CLI on a file copy: write the export to a path the container can write (not the live export), run
   `python <name>_patch.py <copy> [out]` in the launch order, then run the syntax check on the copy
   (`node tg_syntax_check.js <copy>`).
2. Import the module and call `patch(w)` on the dict (`json.load` of the export, unwrap a list). Exceptions: `adaptive_split_patch.py`
   accepts only `--src`/`--out` and writes only into `adaptive_split/scratch/` (:711-715), `patch(raw)` at :836 takes the raw
   export; `qa_workflow_patch.py` takes the mode first. Patches raise `SystemExit` on a missed anchor, so a caller catches
   `SystemExit` around each call.

The export itself (`n8n export:workflow`) and the import (`n8n import:workflow`) are the only steps in launch_mission.sh that
need docker (:20-21, :102-103); they stay on the host. Per CLAUDE.md, patches are written as files and are not imported by a task.

### Loops

queue_watch.py:

- `main()` `while True:` (queue_watch.py:291) — bound: none (the watcher runs forever; "runs for ever"
  in the header); delay: `time.sleep(60)` at the end of every tick (:359); exit: none — the
  per-tick `try/except` (:292, :344) keeps it running; only killing the process stops it.
- `retry_pending()` `for item in list(pending)` (queue_watch.py:57) — bound: `pending` is capped at
  10 items (:51); delay: none; exit: items older than 6 h are dropped (:59-61), the loop breaks on
  the first failed send (:66).
- new-lines scans `for line in new_lines(QLOG, "q", state)` / `for line in new_lines(DLOG, "d", state)`
  (queue_watch.py:295, :310) — bound: only the lines added since the stored offset; delay: none;
  exit: iterator exhausted.
- `llama_check()` `for run_id, count in found.items()` (queue_watch.py:264) — bound: the runs with
  garbage blocks in the scan result; delay: none; exit: iterator exhausted (the restart itself is
  cooldown-bound: `LLAMA_RESTART_COOLDOWN_S = 3600`, :270).
- embedded `GARBAGE_SCAN` `for path in glob.glob("/data/events/run_*.jsonl")` and
  `for line in open(path)` (queue_watch.py:210-213, run inside ahawr-runner via `docker exec -i`)
  — bound: run files modified in the last `look_back` (600 s scan, 6 h digest); delay: none.
- embedded `PROBE_SCRIPT` `for cache_prompt in (True, False)` (queue_watch.py:231, piped into
  `docker exec -i ahawr-runner python -`) — bound: 2 iterations; delay: none, each request has a
  150 s urlopen timeout (:237).

real_queue_board.sh:

- `docker_wait()` `until docker info ... && docker inspect ...` (real_queue_board.sh:83-86) —
  bound: `i >= lim*2` iterations with `lim` = the max-minutes argument (default 120 → at most 240
  iterations, ~2 h); delay: `sleep 30` (:85); exit: `return 1` at the bound (:85), `return 0` once
  the engine and the key container answer.
- `n8n_up()` `for t in 1 2 3 4 5 6` (real_queue_board.sh:92) — bound: 6 attempts; delay: none at this
  level (the inner waits below plus `docker_wait` give the spacing); exit: `return 1` after all 6.
- `n8n_up()` inner `for i in $(seq 1 60)` (real_queue_board.sh:95) — bound: 60; delay: `sleep 5`
  (:95, ~5 min per attempt); exit: `return 0` when `curl -sf http://localhost:5678/healthz` succeeds.
- `ensure_stack()` `until [ $n -ge 40 ]` (real_queue_board.sh:103-111) — bound: 40 iterations
  ("up to ~20 min"); delay: `sleep 30` (:110); exit: `return 0` when no container is unhealthy (:109),
  `return 1` at 40 (:112).
- `ensure_stack()` `for c in <llama-cpp-server unless STRATA_MODE> ahawr-runner ahawr-litellm`
  (real_queue_board.sh:105) — bound: the fixed list; delay: none.
- `check_env()` `for c in ahawr-runner ahawr-litellm` (real_queue_board.sh:129) — bound: 2;
  delay: none.
- `db_window()` `until [ "$(running)" = 0 ]` (real_queue_board.sh:137) — bound: none; delay:
  `sleep 30` (:137); exit: when no AHAWR execution is running (`running()` is 0).
- `db_window()` `for t in $T_M $T_S $T_C data_table_user_ceJ7PFzVJvPN0LsV` (real_queue_board.sh:140)
  — bound: the four listed tables; delay: none.
- `db_window()` `for i in $(seq 1 60)` (real_queue_board.sh:169) — bound: 60; delay: `sleep 5`
  (:169, ~5 min); exit: `break` when ahawr-runner reports healthy.
- DRY preview `for ((i = 0; i < MAX_PICKS; i++))` (real_queue_board.sh:182) — bound:
  `MAX_PICKS=200` (:176); delay: none; exit: `break` on `queue_board.py next` exit 1 (:189) or any
  other exit code (:190-191).
- DRY status scan `for m in $QUEUE` (real_queue_board.sh:194) — bound: the static `QUEUE` list
  (:17-64); delay: none.
- bench wait `until grep -q "=== no-think rerun and restore done" "$BLOG" 2>/dev/null; do sleep 60; done`
  (real_queue_board.sh:206) — bound: none; delay: `sleep 60` (:206); exit: when the bench marker
  appears in `model_bench.log`; skipped entirely when `NOWAIT=1`.
- main `while pick_next; do` (real_queue_board.sh:239) — bound: `MAX_PICKS=200`, enforced inside
  `pick_next()` with `pick_count` (:219, `alert ... exit 1`); delay: none beyond the inner waits;
  exit: `pick_next` returns 1 when the board is empty and the static list is exhausted (:228), or
  `exit 1` on a failed db window (:245) and on two failures in a row (:272).
- launch retries `for try in 1 2 3 4 5 6` (real_queue_board.sh:252) — bound: 6; delay: `sleep 120`
  after each failed try (:255); exit: `break` on a successful `launch_mission.sh` (:254).
- relaunch `while true; do` (real_queue_board.sh:250) — bounds: `run >= 15` gives up (:265),
  `same >= 3` identical progress signatures gives up (:264); delay: `sleep 60` before the next run
  (:267); exit: `break` when the mission never started (:257) or its state is no longer `active`
  (:261).

### Command agent (`data-tables/ops/board_agent.py`)

Runs on the Windows host (`OPS_DIR_WIN = r"D:\n8n\data-tables\ops"`, board_agent.py:55), 724 lines, one
tick every `POLL_SECONDS = 10` (:22; `main` :695). The header docstring (:1-5) states the rule the whole
file follows: "A command row becomes a plan only when its action and arguments are members of the fixed
dictionaries below; no value from the row reaches argv otherwise. Every subprocess runs with shell=False
and a timeout." (:3-5).

**Command whitelist** — three `frozenset` constants, names verbatim:

| set | file:line | names |
|---|---|---|
| `KNOWN_ACTIONS` | board_agent.py:113-128 | `stop_mission`, `pause_at_boundary`, `resume`, `restart_queue`, `restart_queue_watch`, `restart_docker_watchdog`, `restart_tg_relay`, `rebuild_service`, `docker_update_memory`, `set_llama_preset`, `switch_model_pair`, `send_test_notification` |
| `DANGEROUS_ACTIONS` | :129-142 | ten names, verbatim: `stop_mission`, `pause_at_boundary`, `restart_queue`, `restart_queue_watch`, `restart_docker_watchdog`, `restart_tg_relay`, `rebuild_service`, `docker_update_memory`, `set_llama_preset`, `switch_model_pair` — it excludes `resume` and `send_test_notification`, so of the four implemented actions the three dangerous ones need `row["confirm_token"]`, otherwise `Rejected(f"{action} has no server confirm")` (:190-191) |
| `IMPLEMENTED_ACTIONS` | :143-150 | `stop_mission`, `pause_at_boundary`, `resume`, `restart_queue`; the other eight are rejected with `f"{action} is not implemented in the agent"` (:188-189) and again in `execute` (:628-630) |

`HANDLERS` (:617-621) maps `stop_mission`, `resume`, `restart_queue`; `pause_at_boundary` is
special-cased in `execute` (:625-627). The restart names (`restart_queue_watch`,
`restart_docker_watchdog`, `restart_tg_relay`), `rebuild_service`, `docker_update_memory`,
`set_llama_preset`, `switch_model_pair` and `send_test_notification` are whitelisted but have no
executor in this file.

Allowed arguments, `ACTION_ARGS` (:151-155):

| action | argument | allowed values |
|---|---|---|
| `rebuild_service` | `service` (:152) | `REBUILD_SERVICES` (:86-88): `ahawr-runner`, `ahawr-dashboard`, `ahawr-retrieval`, `ahawr-litellm` |
| `docker_update_memory` | `service`, `gb` (:153) | `MEMORY_SERVICES` (:89): `ahawr-runner`, `ahawr-retrieval`; `MEMORY_GB` (:90): `"2"`, `"3"`, `"4"`, `"5"`, `"6"`, `"7"`, `"8"` |
| `set_llama_preset` | `preset` (:154) | `PRESETS` (:91): `enable_thinking`, `ensure_prod_preset` |

Any action not in that dictionary must carry exactly no arguments:
`if set(args) != set(allowed): return Rejected(f"{action} arguments must be {sorted(allowed)}")`
(:192-194).

**argv rules**

- Every argv comes from a module constant: `PROCESS_LIST_ARGV` (:69-83), `PSQL_ARGV` (:263-276),
  `DOCKER_STOP_ARGV` (:105), `KILL_PATTERNS` (:64-67), `SCRIPT_PATHS` (:58-62),
  `QUEUE_WATCH_COMMAND_LINE` (:100), `QUEUE_CHAIN_COMMAND_LINE` (:101-104), `BASH_WIN` (:99),
  `PYTHON_WIN` (:56), `OPS_DIR_WIN` (:55).
- The only value read from a command row that reaches a command line is nothing at all; the only value
  read from outside the script that does is the run id taken from the dashboard's own run list, and it
  is guarded by `RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")` (:96) applied with
  `RUN_ID_PATTERN.fullmatch(run_id)` (:549).
- `run_argv` (:211-236): `shell=False`, `capture_output=True`, `text=True`, `errors="replace"`,
  `timeout=SUBPROCESS_TIMEOUT_SECONDS = 60` (:29), `check=False`; on `subprocess.TimeoutExpired` it
  returns `returncode=None` and `stderr="timeout after 60 s"` (:225-230); stdout and stderr are cut to
  `MAX_OUTPUT_CHARS = 20000` (:32, :233-234).
- `_checked` (:483-488) raises `AgentError(f"{what} failed (exit {done.returncode}): {tail}")` with the
  last `DETAIL_MAX_CHARS = 600` (:98) of stderr; `execute` (:624-632) turns `AgentError` into status
  `failed` with `{"reason": str(exc)}`.
- `_as_text` (:176-181) refuses booleans, so JSON `true` never becomes the string `"True"`.
- DRY mode `BOARD_AGENT_DRY=1` (:207-210): `run_argv` prints `DRY RUN, not executed: <argv>` and
  returns rc 0 (:212-214), `_process_count` prints and returns 0 (:492-493), `_at_task_boundary`
  returns True (:569-573). Nothing is started in DRY mode.
- The DB call does not go through `run_argv`: `_psql` (:303-312) sets its own
  `timeout=DB_CALL_TIMEOUT_SECONDS = 30` (:30, :311); every other call is bounded at 60 s.

**Claim protocol on `board.commands`** (`claim_next` :374-388)

```sql
BEGIN;
UPDATE board.commands SET status = 'running', started_at = now()
WHERE id = (SELECT id FROM board.commands WHERE status = 'new'
            ORDER BY requested_at LIMIT 1 FOR UPDATE SKIP LOCKED)
  AND status = 'new'
  AND NOT EXISTS (SELECT 1 FROM board.commands WHERE status = 'running');
COMMIT
```
`CLAIM_SQL` (:240-248), executed as `self._db.x(CLAIM_SQL)` (:376); `changed == 0` is logged as
"no command claimed: none is new, or another claim won" (:377-378) and returns None.

```sql
SELECT id, action, args_json, confirm_token FROM board.commands
WHERE status = 'running' ORDER BY started_at DESC, id DESC LIMIT 1
```
`CLAIMED_SQL` (:250-253); the comment at :249 reads "The partial unique index allows one running row,
so this read returns the claimed row."

Result writes: `write_result` (:390-403) — `UPDATE board.commands SET status = %s, finished_at = now(),
result_json = %s WHERE id = %s AND status = 'running'`; status must be in
`COMMAND_RESULT_STATUSES = frozenset({"done", "failed"})` (:35), otherwise `ValueError` (:393-394).
`reject_command` (:405-414) — `UPDATE board.commands SET status = 'rejected', finished_at = now(),
result_json = %s WHERE id = %s AND status = 'running'` with `{"reason": reason}`.

`WAITING` (`WAITING = "waiting"`, :111) writes nothing: `pause_at_boundary` (:585-590) returns it while
a task is in progress, `_handle_command` (:652-664) returns True on it and the tick breaks (:683-684),
so the row stays `running` and is re-examined next tick (`LoopState.pending`, :641-645). One command per
tick: `MAX_COMMANDS_PER_TICK = 1` (:28). After `PAUSE_DEADLINE_SECONDS = 8 * 60 * 60` (:97) the
command fails: `Outcome(FAILED, {"reason": "no task boundary before the deadline; nothing stopped"})`
(:586-587). The server-side mirror of the names lives in
`ahawr-runner/src/ahawr_runner/board_ops_actions.py` (`stop_mission` :104, `pause_at_boundary` :116,
`resume` :130, `restart_queue` :140, `rebuild_service` :181, `send_test_notification` :223).

**Heartbeat**

- There is no heartbeat file. `write_heartbeat` (:416-423) inserts a row every tick (:674):
  `INSERT INTO board.agent (heartbeat_at, version, host_info_json) VALUES (now(), %s, %s)` with
  `AGENT_VERSION = "0.1.0"` (:33) and `json.dumps({"pid": os.getpid()})`.
- `HEARTBEAT_SECONDS = 10` (:23) is declared and never used: the heartbeat rides the `POLL_SECONDS`
  (:22) tick, `main` sleeps `poll_seconds` (:717).
- The stop signal is a file next to the script: `STOP_FILE = Path(__file__).with_name("board_agent.stop")`
  (:636), checked at the top of every tick (:703-705). A tick error is tolerated up to
  `MAX_CONSECUTIVE_TICK_ERRORS = 5` (:637) before `main` returns 1 (:711-713).
- The host watchers' heartbeat files are a different thing: `data-tables/ops/heartbeat/` is mounted
  read-only into the dashboard as `/guards/heartbeat` (docker-compose.yml:436-439,
  `DASHBOARD_GUARDS_HEARTBEAT_DIR=/guards/heartbeat` :413); board_agent.py never writes them.

**Snapshot sections** — `SNAPSHOT_SECTIONS` (:36-51), twelve names verbatim: `docker_vm`,
`docker_watchdog`, `hardware`, `health`, `hermes_config`, `memory_limits`, `mem_guard_events`,
`models`, `n8n`, `queue`, `queue_watch`, `tg_relay`. `publish_snapshot` (:459-470) keeps only those keys
(:460-464), passes every value through `_without_secrets` (:351-358), which drops keys matched by
`_is_secret_key` (:347-348) against `SECRET_KEY_MARKERS = ("token", "secret", "password", "chat_id",
"api_key", "environ")` (:52), then inserts `INSERT INTO board.host_snapshot (at, data_json) VALUES
(now(), %s)` (:465-469), at most once per `SNAPSHOT_SECONDS = 10` (:24, `_due` :648 checked in
`run_tick` :690-692).

Today no collector exists: `run_tick` defaults to `collect_snapshot=None` (:671) and `main` (:695)
calls it without one (:707), with the comment `# shortcut: main passes no snapshot, no collector exists
here, upgrade when one is written` (:689). Which sections the collector would need and where each one
comes from (design provenance, `ahawr-runner/docs/board-ops.md:145-154`):

| section | data source | host-only or container-capable |
|---|---|---|
| `docker_vm` | `docker_vm.csv` tail, written by `docker_watchdog.ps1` probing WSL `/proc/meminfo` and `/proc/pressure/*` (board-ops.md:145, guards-notes.md:594-602) | host-only: PowerShell + WSL |
| `docker_watchdog` | `docker_watchdog.csv` / `docker_incidents.csv` tails (board-ops.md:146) | host-only: files in the ops dir written by the PS1 watchdog |
| `hardware` | `gpu_power_governor.log` head, Afterburner curve, GPU governor, display only (board-ops.md:153-154) | host-only: GPU tools on Windows |
| `health` | the four health booleans, `docker inspect -f '{{.State.Health.Status}}'` (board-ops.md:152; the same probes in real_queue_board.sh:106, :118-129) | host-only: needs the docker CLI, no docker socket inside the runner |
| `hermes_config` | worker/reviewer/architect model + provider rows, read only (board-ops.md:153) | container-capable: a data-table read |
| `models` | llama mode and presets from config (`models.get("llama_mode")`, `llama_presets`, board_ops_api.py:264-277) | container-capable: config/DB read |
| `memory_limits` | `mem_limit`/`memswap_limit` of ahawr-runner and ahawr-retrieval plus `CLAUDE_RUNNER_PROC_DATA_LIMIT_MB` and `MEM_GUARD_*` (board-ops.md:154) | host-only: `docker inspect` of other containers |
| `mem_guard_events` | the guard event text, parsed by `board_ops_parsers.parse_mem_guard_events` (board_ops_parsers.py:389, consumed board_ops_api.py:281) | container-capable: the guard writes inside the runner |
| `n8n` | running state from `docker ps` for `n8n-autonomous-agents` (board-ops.md:151) | host-only |
| `queue` | `real_queue.log` head/tail and the alive count (board-ops.md:147) | host-only: the log lives in the ops dir, the count is a PowerShell CIM query |
| `queue_watch` | `queue_watch.state.json` and the last sent notices (board-ops.md:148) | host-only: the state file in the ops dir |
| `tg_relay` | `tg_relay.offset` plus the last log line (board-ops.md:149) | host-only |

**How `queue_log` is published**

- `publish_queue_log` (:425-437): one `INSERT INTO board.queue_log (at, line) VALUES (now(), %s), ...`
  per batch, one placeholder per line (:429-431); it returns True only when `changed == len(lines)`
  (:435-437) and only then advances `self._queue_log_offset`. Interval
  `QUEUE_LOG_TAIL_PUBLISH_SECONDS = 10` (:25), checked in `run_tick` (:686-688).
- `_read_new_lines` (:440-457): byte-offset tracking (`handle.seek(start)` :447), offset reset to 0
  when the file is smaller than the stored offset, comment `# log was truncated or rotated` (:444-445);
  a chunk not ending in `\n` is `break`-ed and re-read on the next poll (:449-451); tail capped at
  `QUEUE_LOG_TAIL_LINES = 200` (:26, `deque(maxlen=...)` :442); an unreadable log logs
  "real_queue.log not read: %s" and keeps the old offset (:454-456).
- `_clean_line` (:342-345): decode with `errors="replace"`, strip `\r\n`, drop NUL bytes, cut to
  `MAX_CHARS_PER_LINE = 500` (:27).
- The same tail is also read directly by `_queue_log_says_boundary` (:555-566) to decide the boundary
  for `pause_at_boundary`.

### Notices (`data-tables/ops/notify.py`)

Every text below is quoted exactly as it appears in the file.

- Header (:1-7): `Telegram notice through the n8n webhook "AHAWR Queue Alert" (the bot token stays in
  n8n).` (:1); usage lines `python notify.py "text"            from the command line` (:3) and
  `from notify import send            from the watcher` (:4);
  `Secret path: AHAWR_ALERT_WEBHOOK_PATH in D:\\n8n\\.env; chat id: engine_json.telegram_chat_id of
  hermes_config (row 5).` (:5); `Never raises: a failed notice returns False.` (:6).
- `_env(name)` (:17-24): scans `OPS/../../.env` for a line starting with `name + "="` (:19-21) and
  returns the part after the first `=`; `""` when the file is missing (:22-24). No value of any
  variable is printed or stored by notify.py.
- `mission_tag()` (:27-52), docstring verbatim (:28-29):
  `"📌 mission · Txxx" of the mission that works now (the active state row updated last), or "" when
  unknown.` and `Fallback without the database (Docker down): the last "started <mission>" line of
  real_queue.log.`
  - DB path (:32-40): tag built as `return "📌 " + rows[0]["k"] + task` (:40), where
    `task = " · T%03d" % (int(rows[0]["i"]) + 1)` (:37) — e.g. `📌 ahawr-codex-executor · T004`;
    the task part is omitted when `task_index` is not a number (:38-39).
  - Fallback (:43-50): regex `started (\S+) \(run \d+` (:47) over `real_queue.log`,
    `return "📌 " + last if last else ""` (:50); `""` when the log is unreadable (:51-52).
- `send(text, chat_id=None)` (:55-78):
  - the tag line is prepended only when it is not already in the message: `if tag and
    tag.split(" · ")[0][2:] not in text: text = tag + "\n" + text` (:58-59);
  - webhook path from `_env("AHAWR_ALERT_WEBHOOK_PATH")` (:60), missing path → `False` (:61-62);
  - chat id query (:65-67): `select engine_json e, telegram_chat_id c from
    data_table_user_1S21PsMqT0FpR7eD where id = 5`, then `chat_id = str(engine.get("telegram_chat_id")
    or (rows[0]["c"] if rows else "") or "").strip()` (:69) with the inline comment
    `# engine_json is empty since the JSON-config move: the column is the source` (:69); no chat id →
    `False` (:70-71);
  - Markdown escape (:72): `text.translate(str.maketrans({"_": "-", "*": "", "`": "'", "[": "(", "]":
    ")"}))` with the comment `# the Telegram node parses Markdown: a stray mark makes Telegram answer
    400 and the notice is lost`;
  - the request (:73-75): body `json.dumps({"chat_id": chat_id, "text": text}, ensure_ascii=False)` to
    `http://localhost:5678/webhook/" + path`, `Content-Type: application/json`, timeout 20 s;
  - return `r.status == 200` (:76); any exception → `False` (:77-78). notify.py never sends anything
    other than `chat_id` + `text`: the message body is composed by the caller (queue_watch.py).
- `__main__` (:81-88): `text = " ".join(sys.argv[1:]) or "test"` (:82); the `@path` form with the
  comment `# "@path": the text is in a UTF-8 file (a command line argument loses Cyrillic in Windows
  PowerShell 5.1)` (:83) reads the file and then `os.remove`s it (:84-85); prints exactly `sent` or
  `NOT sent` (:87); exit 0 or 1 (:88).

### DB access (`data-tables/ops/pgdb.py`)

| function | file:line | what it does |
|---|---|---|
| `T(name)` | pgdb.py:15-17 | `'"' + name.replace('"', "") + '"'` — the quoted data-table name |
| `lit(v)` | :20-30 | NULL/bool/number literal escaping; `raise ValueError("NUL character in a value")` (:28-29) |
| `_fill(sql, params)` | :33-41 | `%s` → `lit(p)`; raises `ValueError(f"{len(parts) - 1} placeholders, {len(params)} values")` (:36-37) |
| `_psql(script)` | :44-49 | `docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 -At` (:45) with the script on `input`, `env=ENV` (:46); on a non-zero return code `raise RuntimeError("psql failed: " + (r.stderr or r.stdout)[-600:])` (:47-48) |
| `q(sql, params)` | :52-54 | wraps the statement in `select coalesce(json_agg(t), '[]'::json) from (...) t;` and returns a list of dicts |
| `x(sql, params)` | :57-61 | runs one statement, returns the rows changed from the last `UPDATE`/`INSERT`/`DELETE` command tag (:59-61) |

- Connection source: the container, user and database are literals in the argv (:45) — `ahawr-postgres`,
  `-U n8n -d n8n` — no environment variable supplies them. The only env variable involved is the name
  `MSYS_NO_PATHCONV` (set in `ENV = {**os.environ, "MSYS_NO_PATHCONV": "1"}`, :12).
- `pgdb._psql` has no timeout argument (:45-46): a hanging psql blocks the caller; the agent's copy of
  the same call bounds it (`DB_CALL_TIMEOUT_SECONDS = 30`, board_agent.py:30, :311).
- board_agent.py does not import pgdb: it carries its own `_lit` (:279-290), `_fill` (:292-301) and
  `_psql` (:303-312) behind the `BoardDb` protocol (:256-259) and the `PgdbDb` adapter (:318-339).
- Env variable names read anywhere in these three scripts, never their values: `MSYS_NO_PATHCONV`
  (pgdb.py:12, board_agent.py:262), `BOARD_AGENT_DRY` (board_agent.py:208),
  `AHAWR_ALERT_WEBHOOK_PATH` (notify.py:60).

## Host actions

Read-only record of the runner's host-actions API (full design: `docs/host-actions.md`). Read on 2026-11-17.

**Switch.** The routes exist only when the env flag `HOST_ACTIONS` is `1` or `true`
(`host_actions.py:23`, `host_actions_enabled` :77-79; routes registered under `if host_actions_on:` api.py:684).
With the flag off there is no `/v1/host-actions` route.

**Request body** of `POST /v1/host-actions` (`HostActionBody`, api.py:113-116): `{action, service, reason}`, all three
strings with `min_length=1`. `reason` is cut to `MAX_REASON_CHARS = 500` (host_actions.py:27, :288). The reply is the
stored request (`asdict`): `id`, `action`, `service`, `reason`, `tier`, `state` (`pending`), `created_at`,
`updated_at`, `requested_by` (`"worker"`). Errors: unknown action, unknown service or a NOT WHITELISTED service ->
400 `host_action_refused` (api.py:693-694); store holds 200 unfinished requests (`MAX_REQUESTS`, :26) -> 409
`host_action_store_full`. For a CONFIRM tier request the runner also sends a notice to the operator (api.py:696-697).

**Read** `GET /v1/host-actions/{action_id}` (api.py:708-715): the same record, 404 `host_action_not_found` when the id is
unknown. `GET /v1/host-actions` (:702) lists, optional `?status=`.

**Whitelist, verbatim** (`DEFAULT_WHITELIST_DATA`, host_actions.py:103-117; `ACTIONS = ("recreate", "restart")` :37;
tiers :33-36). It is the default; `load_whitelist` (:158) falls back to it when the file is missing (:163). The request
only names an action and a service, both are looked up here (`validate_request` :169-179).

| action | command template | file:line |
|---|---|---|
| `recreate` | `docker compose up -d --no-deps <service>` | host_actions.py:105 |
| `restart` | `docker restart <container>` | host_actions.py:106 |

| service | container | tier | file:line |
|---|---|---|---|
| `ahawr-postgres` | `ahawr-postgres` | NOT WHITELISTED | host_actions.py:109 |
| `n8n` | `n8n-autonomous-agents` | CONFIRM | :110 |
| `ahawr-retrieval` | `ahawr-retrieval` | NOT WHITELISTED | :111 |
| `ahawr-runner` | `ahawr-runner` | CONFIRM | :112 |
| `ahawr-qa` | `ahawr-qa` | AUTO | :113 |
| `ahawr-dashboard` | `ahawr-dashboard` | AUTO | :114 |
| `litellm` | `ahawr-litellm` | CONFIRM | :115 |

Both actions apply to every listed service; the tier is per service, not per (action, service). So `restart n8n` and
`recreate n8n` are both whitelisted, tier CONFIRM: the request stays `pending` until the operator confirms it. The
same holds for `ahawr-runner` and `litellm`. `recreate ahawr-runner` additionally waits while the requesting run
is still active (host_actions.py:228-232). The executor (`data-tables/ops/host_actions_worker.py:79-85`,
`build_argv`) builds the argv `docker compose up -d --no-deps <service>` or `docker restart <container>` and
refuses anything else. The executor claims a request only when no worker, reviewer or QA run is active, the queue is
at a task boundary or paused, and the service had no action in the last 300 s (`MIN_SECONDS_BETWEEN_ACTIONS`, :24;
`decide` :218-247).

**Auth and headers.**
- Worker routes on the runner (port 8700): `Authorization: Bearer <CLAUDE_RUNNER_API_KEY>`, checked by `authorize`
  (api.py:378-383); when the runner has no key configured the check is skipped. No `X-AHAWR-Dashboard` header is
  needed on these routes.
- Operator decision `POST /v1/host-actions/{id}/operator` body `{approved: bool}` (api.py:733-742): a separate bearer,
  `CLAUDE_RUNNER_HOST_ACTIONS_OPERATOR_KEY` (`authorize_operator` api.py:398-403); 401 if it is unset or differs. The
  shared Worker key is refused there.
- Dashboard routes `POST /api/host-actions/{id}/confirm|reject` (port 8701) need the header `X-AHAWR-Dashboard: 1`
  or answer 403 (dashboard.py:244-256); `GET /api/host-actions` needs no header.
- Executor routes `POST /v1/host-actions/claim` (api.py:717) and `POST /v1/host-actions/{id}/result` (:726) use the
  Worker bearer.

**Existing client helper to reuse.** In the runner package: none for a Worker. The Worker runs inside a run and the
package has no function that calls `POST /v1/host-actions`; grep run:
`grep -rn 'host-actions\|host_actions' ahawr-runner/src/ahawr_runner` matches only `api.py` (routes), `dashboard.py`
(`runner_host_action`, dashboard.py:127, a dashboard-to-runner proxy that takes the key as an argument and only
calls GET list/get and the operator POST), `config.py`, `host_actions.py` and `board_guards*.js`. Outside the package
`data-tables/ops/host_actions_worker.py:141` has `_call(method, path, payload)` (urllib, bearer from
`CLAUDE_RUNNER_API_KEY` :133-138, base URL `CLAUDE_RUNNER_URL`, default `http://127.0.0.1:8700` :44-45); it is an
operator script, not importable from the package. A Worker task therefore posts with its own request (for example
`curl -H "Authorization: Bearer $CLAUDE_RUNNER_API_KEY" -d '{"action":...,"service":...,"reason":...}'`)
and reads `GET /v1/host-actions/<id>` in a later run.

**Docker calls of the inventory against this whitelist** (inventory table, section above):

| inventory call | covered? |
|---|---|
| `docker compose up -d --no-deps --force-recreate ahawr-runner` (real_queue_board.sh:168) | Yes: `recreate ahawr-runner`, CONFIRM (the template has no `--force-recreate`) |
| `docker start n8n-autonomous-agents` (real_queue_board.sh:94, :108) | No: `start` is not an action; `restart n8n` (CONFIRM) is the nearest |
| `docker restart llama-cpp-server` (queue_watch.py:272) | No: the llama server is not a service in the whitelist |
| `docker stop -t 30 n8n-autonomous-agents` (board_agent.py:105) | No: `stop` is not an action |
| `docker exec ...` (runner, postgres, llama, n8n export/import), `docker cp` | No: only `recreate` and `restart` exist |
| `docker inspect`, `docker info`, `docker ps` (health and state probes) | No: read-only probes, no action exists for them |
| `docker exec ahawr-postgres pg_dump` / `psql` | No: `ahawr-postgres` is NOT WHITELISTED |

## Current containers

Read on 2026-11-17 from `docker-compose.yml` (DC), `ahawr-runner/Dockerfile` (RD) and the n8n `Dockerfile` (ND).
Env variables are listed by NAME only. `.env` was not read. No service sets `user:` in compose, so the user is the
image's `USER`.

### Summary

| | ahawr-runner | ahawr-dashboard | n8n |
|---|---|---|---|
| container name | `ahawr-runner` (DC:119, :130) | `ahawr-dashboard` (DC:356, :364) | `n8n-autonomous-agents` (DC:21, :26) |
| image / build | build `./ahawr-runner`, `Dockerfile` (DC:120-128), base `node:22-bookworm-slim` (RD:2), Claude Code `2.1.325` default (RD:5) | same build context and Dockerfile (DC:357-362); no `INSTALL_*` args, so Claude Code only | build `.`, `Dockerfile` (DC:22-24), `FROM n8nio/n8n:2.37.4` (ND:8) |
| user | `node` (RD:58) | `node` (same image) | `node` (ND:29; `USER root` at ND:10 only during the build) |
| command | image CMD `ahawr-runner --host 0.0.0.0 --port 8700` | `ahawr-dashboard --host 0.0.0.0 --port 8701` (DC:366) | image default |
| networks | no `networks:` list except `default` with alias `claude-runner` (DC:133-136) | `default` only | `default` only (no `networks:` key) |
| published ports | `127.0.0.1:8700:8700` (DC:138-139) | `127.0.0.1:${AHAWR_DASHBOARD_PORT:-8701}:8701` and `${AHAWR_DASHBOARD_LAN_BIND:-127.0.0.1}:${AHAWR_DASHBOARD_LAN_PORT:-8702}:8702` (DC:371-373) | `5678:5678` (DC:35-36), not loopback-bound |
| limits | `mem_limit` and `memswap_limit` 6g (DC:142-143) | none | none |
| security_opt | `seccomp=./data-tables/ops/seccomp/ahawr-runner-userns.json` (DC:251-252) | none | none |
| `read_only` rootfs | no | no (the only `read_only: true` entries are mounts: DC:438, and the `ahawr-qa` service DC:276, :309) | no |
| `profiles` | none (always started) | none | none |
| docker.sock | not mounted | not mounted | not mounted |

### ahawr-runner mounts (DC:228-248)

| host path | container path | mode | line |
|---|---|---|---|
| `${AHAWR_WORKSPACE_DIR:-D:\n8n\workspace}` | `/workspace` | rw | DC:230 |
| `${AHAWR_HOST_DRIVE:-D:\}` (bind) | `/d` | rw | DC:232-234 |
| volume `claude-runner-home` | `/home/node/.claude` | rw | DC:236 |
| volume `claude-runner-data` | `/data` | rw | DC:237 |
| volume `ahawr-provider-secrets` | `/secrets` | rw | DC:238 |
| volume `qa-runs` | `/qa-runs` | ro | DC:240 |
| `./litellm/runtime` | `/app/runtime` | rw | DC:242 |
| `${AHAWR_SCRATCH_DIR:-D:\n8n\runner-scratch}` (bind) | `/tmp/dcfr-work` | rw | DC:244-248 |

### ahawr-dashboard mounts (DC:431-456)

| host path | container path | mode | line |
|---|---|---|---|
| volume `qa-runs` | `/qa-runs` | ro | DC:433 |
| `D:\n8n\data-tables\ops\heartbeat` (bind) | `/guards/heartbeat` | ro | DC:435-438 |
| `D:\n8n\data-tables\ops\guard_requests` (bind) | `/guards/requests` | rw | DC:442-445 |
| volume `ahawr-guards-state` | `/guards/state` | rw | DC:448 |
| volume `ahawr-provider-secrets` | `/secrets` | rw | DC:449 |
| external volume `docker-live_strata-data` | `/strata-data` | ro | DC:451 |

The dashboard does not mount the repository, `/workspace` or `/d`.

### n8n mounts (DC:55-57)

| host path | container path | mode | line |
|---|---|---|---|
| `D:\n8n\data` | `/home/node/.n8n` | rw | DC:56 |
| `D:\n8n\scripts` | `/home/node/scripts` | rw | DC:57 |

### Env variable names

- **ahawr-runner** (DC:146-148 `env_file: .env`, optional; `environment:` DC:150-226): `AHAWR_SEARCH_SKIP_PATH`,
  `HOST_ACTIONS`, `CLAUDE_RUNNER_{WORKSPACE, HOST_ACTIONS_OPERATOR_KEY, ALLOWED_ROOTS, WORKER_GIT_SNAPSHOT,
  GIT_SNAPSHOT_KEEP, PROVIDERS_DB, SECRETS_FILE, SECRETS_KEY, PATH_MAP, THINK_OFF_AFTER_SECONDS, THINK_OFF_AFTER_STEPS,
  THINK_FLAG_FILE, THINK_POLICY, THINK_POLICY_FROM_TASK, THINK_PROXY, PROXY_CALL_REPAIR, PROXY_CALL_FEEDBACK,
  PROXY_SAMPLING_JSON, HERMES_ENGINE_ENABLED, CODEX_APP_SERVER, HERMES_SESSION_STATS, CODEX_TRIM_TOOLS, HERMES_TOOLSETS,
  HERMES_GATEWAY, HERMES_GATEWAY_KEY, HERMES_GATEWAY_URL, LOCAL_PRICE_SONNET, LOCAL_PRICE_HAIKU,
  LOCAL_PRICE_THINKING_OFF, LOCAL_PRICE_THINKING_ON, FLAT_PRICE_PROFILES, LOCAL_TOOL_OUTPUT_LIMITS,
  LOCAL_SHARED_PREFIX, MCP_SEARCH}`, and the per-provider `CLAUDE_RUNNER_PROVIDER_{LOCAL__CONTEXT_PROBE_URL,
  LOCAL__CONTEXT_PROBE_KEY, LOCAL__SEARCH_FIRST, HERMESSTRATA__ENGINE, HERMESSTRATA__HERMES_BASE_URL_VAR,
  HERMESSTRATA__HERMES_API_KEY_VAR, HERMESSTRATA__ANTHROPIC_BASE_URL, HERMESSTRATA__ANTHROPIC_AUTH_TOKEN,
  CODEXSUB__ENGINE, CODEXSUB__CODEX_AUTH, CODEXLOCAL__ENGINE, CODEXLOCAL__CODEX_AUTH, CODEXLOCAL__CODEX_BASE_URL,
  CODEXLOCAL__CODEX_API_KEY_VAR, CODEXLOCAL__STRATA_KEY}`. The `.env` file adds more names (for example the API key and
  the model-provider token) that are not visible in compose; they were not read.
- **ahawr-dashboard** (DC:376-429, no `env_file`): `AHAWR_DASHBOARD_BIND`, `QA_RUNS_DIR`,
  `CLAUDE_RUNNER_{PROVIDERS_DB, SECRETS_FILE, SECRETS_KEY, HOST_ACTIONS_OPERATOR_KEY}`, and
  `DASHBOARD_{LAN_PORT, USER, PASSWORD_HASH, SESSION_SECRET, TOKEN, READONLY, HOSTS_EXTRA, TLS_CERT, TLS_KEY,
  RUNNER_URL, BOARD_PG_DSN, RUNNER_API_KEY, HERMES_URL, HERMES_API_KEY, HERMES_SOURCE, TELEGRAM_BOT_TOKEN,
  TELEGRAM_CHAT_ID, GUARDS, GUARDS_DRY_RUN, GUARDS_MISSION_NOTICE_ENABLED, GUARDS_STALL_ENABLED,
  GUARDS_STALL_MINUTES, GUARDS_QUEUE_RESTART_ENABLED, GUARDS_HOST_HEARTBEAT_ENABLED, GUARDS_TG_RELAY_ENABLED,
  GUARDS_TAB, GUARDS_EDIT, GUARDS_STATE_DIR, GUARDS_HEARTBEAT_DIR, GUARDS_QUEUE_REQUEST_DIR,
  GUARDS_QUEUE_STATE_PATH, GUARDS_TG_OFFSET_PATH, GUARDS_TG_WEBHOOK_URL, ENGINE_LOG_PATH, ENGINE_POLL_SECONDS,
  ENGINE_MAX_BATCH_LINES, ENGINE_MAX_DB_RETRIES, ENGINE_BACKOFF_SECONDS}`.
- **n8n** (DC:38-53): `N8N_HOST`, `N8N_PORT`, `N8N_PROTOCOL`, `NODE_ENV`, `GENERIC_TIMEZONE`, `TZ`, `N8N_SECURE_COOKIE`,
  `NODES_EXCLUDE`, `DB_TYPE`, `DB_POSTGRESDB_HOST`, `DB_POSTGRESDB_PORT`, `DB_POSTGRESDB_DATABASE`,
  `DB_POSTGRESDB_USER`, `DB_POSTGRESDB_PASSWORD` (set from `N8N_PG_PASSWORD`). No `env_file`.

### n8n version and internal URL

- Image: built from `n8nio/n8n:2.37.4` (ND:8); the tag is the n8n version. DNS override `1.1.1.1`, `8.8.8.8` (DC:31-33).
- Internal URL on the compose network: `http://n8n-autonomous-agents:5678` (the container name; the same host is used in
  `DASHBOARD_GUARDS_TG_WEBHOOK_URL`, DC:417, path `/webhook/<AHAWR_TG_WEBHOOK_PATH>`). Health: `/healthz`
  (used from the host as `http://localhost:5678/healthz`, see the inventory above). There is no `n8n` alias, and the
  service name `n8n` also resolves through Docker's DNS on the default network.
- n8n reaches the runner at `http://ahawr-runner:8700` (DC:118); the old name `http://claude-runner:8700` still works through
  the alias (DC:132-136).

### Host-to-container path map used by the runner

`CLAUDE_RUNNER_PATH_MAP=${AHAWR_WORKSPACE_DIR:-D:\n8n\workspace}=/workspace,${AHAWR_HOST_DRIVE:-D:\}=/d` (DC:167;
the same value in `ahawr-qa`, DC:302), with `CLAUDE_RUNNER_ALLOWED_ROOTS=/workspace,/d` (DC:156) and
`CLAUDE_RUNNER_WORKSPACE=/workspace` (DC:153):

| host | container |
|---|---|
| `D:\n8n\workspace` (default of `AHAWR_WORKSPACE_DIR`) | `/workspace` |
| `D:\` (default of `AHAWR_HOST_DRIVE`) | `/d` (so `D:\OpenAIProjects\app` is `/d/OpenAIProjects/app`, `D:\n8n` is `/d/n8n`) |

The Worker scratch folder `D:\n8n\runner-scratch` is not in the map: it is mounted separately at `/tmp/dcfr-work`.

### docker.sock

No service in `docker-compose.yml` mounts `docker.sock` (`grep -n 'docker.sock' docker-compose.yml` returns no match).

## Patterns reused

### Guards moved into a container (docs/guards.md, guards.py)

- **Flag, off by default.** `DASHBOARD_GUARDS=1` is the master flag (guards.py:129); each new guard has `DASHBOARD_GUARDS_<NAME>_ENABLED`, default 0, and `DASHBOARD_GUARDS_DRY_RUN` makes the container guard run next to the host script without acting (docs/guards.md:154-160, :171, :174-195). With the master flag unset no task starts (guards.py:539-540).
- **Process supervision.** `GuardSupervisor` (guards.py:515) starts one asyncio task per enabled guard (:538-551) inside the dashboard's `lifespan` (dashboard.py:174, `start()` :216, `stop()` :228). A failing check backs off from `BACKOFF_BASE_S` = 60 s, doubling to `BACKOFF_CAP_S` = 3600 s (guards.py:40-41); `DISABLE_AFTER_ERRORS` = 3 errors in a row disable the guard and send one notice (guards.py:45, :687-689; docs/guards.md:167-172). An unknown state is never a reason to act (docs/guards.md:169).
- **Heartbeat.** `GET /api/guards` reports `status`, `last_run`, `last_result`, `last_action`, `error_count` per guard (docs/guards.md:60). Host watchers that stay on the host write a heartbeat file into `data-tables/ops/heartbeat/`, which the container reads through a read-only mount (docs/guards.md:132); the container never writes it.
- **Lifetime of child processes.** The container guard starts no process and has no docker socket or host shell (docs/guards.md:134). It stops with the app: `stop()` sets the stop event, cancels every task and every pending notice task, and awaits them (guards.py:553-570). A host restart goes through a request file, not a child: the guard writes `queue_restart.req` and the host launcher HL, the only host process that starts processes, validates it again and starts the queue (docs/guards.md:139-146). The runner closes a run by terminating its CLI process tree and dropping the pid (docs/guards.md:56).
- **Switch and rollback.** Dry run, compare notices for one mission, stop the host script, then dry run off; rollback is flag off plus `docker compose up -d ahawr-dashboard` (docs/guards.md:154-165).

### `board.commands` claim protocol (documented) against `board_agent.py`

Documented (ahawr-runner/docs/board-ops.md:172-187, :259-260; board-ops-agent.md:78-87, :303-312):

- One agent polls every `POLL_SECONDS` = 10 s; each tick writes one `board.agent` heartbeat row (board-ops-agent.md:117, :219-220; board-ops.md:78-87). The UI treats a heartbeat older than 30 s as stale (board-ops.md:87).
- Claim is one transaction: lock the oldest `new` row by `requested_at` (board-ops-agent.md adds `FOR UPDATE SKIP LOCKED`), count `running` rows, roll back when the count is above 0, else `UPDATE ... SET status = 'running', started_at = now() WHERE id = ... AND status = 'new'` (board-ops.md:172-187). One command at a time: a claim is refused while any row is `running` (board-ops.md:259-260).
- At most one command per tick (board-ops-agent.md:303-312). A `running` command older than `stale_command_timeout_seconds` (600 s) is marked `failed` by `mark_stale` (board-ops-agent.md:314-316; board-ops.md:110, :204-206).

Found in `data-tables/ops/board_agent.py` (T001C):

- Claim is one `UPDATE` with `FOR UPDATE SKIP LOCKED` in a sub-select and `AND NOT EXISTS (... status = 'running')`, then a read-back of the `running` row (`CLAIM_SQL` :240-247, `CLAIMED_SQL` :250-253, `claim_next` :374-388). `MAX_COMMANDS_PER_TICK = 1` (:28); the heartbeat is written first in every tick (`run_tick` :674).

Differences:

1. board-ops.md:172-187 shows a separate count and a rollback; the code uses `NOT EXISTS` inside the `UPDATE`, with the same effect and no rollback. board-ops.md omits `SKIP LOCKED`, which the code and board-ops-agent.md have.
2. The code relies on a partial unique index allowing one `running` row to read the claimed row back (:249); the docs do not name it. Not checked here against board-ops-schema.sql.
3. `mark_stale` and "the agent's own reap while alive" (board-ops-agent.md:314-318) do not exist in board_agent.py (grep for `reap`, `stale`, `expire` finds nothing); the 600 s reaper runs only on the dashboard side (board-ops.md:204-206, :335).
4. A `pause_at_boundary` command that returns `WAITING` stays in `state.pending` and the agent claims nothing new until it ends (`run_tick` :677-686, `_handle_command` :656-657). The docs do not describe this wait across ticks.

## Decision

Written on 2026-11-17 from the inventory and the Host actions section above. Nothing was run against n8n or docker.
The line numbers in the rows below are the live line numbers of the scripts, re-read on 2026-11-22; the `## Inventory`
table and the `### Docker calls` table still cite the labels of the 2026-11-17 snapshot.
Codes: **a** = n8n public REST API; **b** = shared or bound folder; **c** = `POST /v1/host-actions`;
**local** = the same script runs without docker (node or python inside the queue container); **http** = plain HTTP to a
published port; **pg** = direct Postgres over the compose network with psycopg, as the dashboard does
(board_pg.py:3-4, `DSN_ENV = "DASHBOARD_BOARD_PG_DSN"` :48, `PgBoardStore`), no docker socket; **operator** = the call stays an operator or host step.

**Settings (names only, no value).** The n8n API key is read from the environment variable `N8N_API_KEY` and the base URL
from `N8N_BASE_URL` (`http://n8n-autonomous-agents:5678` on the compose network, `http://localhost:5678` from the host).
The key travels in the header `X-N8N-API-KEY`. Neither name is set in `docker-compose.yml` today
(`grep -n 'N8N_API\|PUBLIC_API' docker-compose.yml` returns no match); the operator may pick other names and the queue
container reads them from its own settings. The Postgres DSN for **pg** rows is the existing dashboard `DASHBOARD_BOARD_PG_DSN`
(Decision doc:807); `QUEUE_PG_DSN` is read by neither the service nor the cutover script (doc:997-1000) - the script only
checks that `N8N_API_KEY`, `N8N_BASE_URL` and `DASHBOARD_BOARD_PG_DSN` have values in the rendered
`ahawr-queue` environment (`_cutover_queue_container.sh:135-141`); no value is written here.
The queue container needs the `psycopg` driver, which the runner package already uses (board_pg.py); installing it there is a new runtime
dependency of that image: ask first.

**What supports (a).** Assumption, the operator verifies it. The repository holds no n8n public API docs
(a search of the repository for `openapi*.yml` and `swagger*` finds none outside `node_modules`, and no file uses
`/api/v1/workflows`), and the image `n8nio/n8n:2.37.4` (ND:8) is not readable by a Worker. From general knowledge of n8n the
public API offers `GET` and `PUT /api/v1/workflows/{id}` and `POST .../activate` and `.../deactivate`, and `GET /api/v1/executions`
with a `status` filter. Checks the operator runs once: (1) open `<N8N_BASE_URL>/api/v1/docs` (the Swagger UI the image
serves unless it is disabled) and confirm those routes; (2) confirm `PUT` accepts an export unchanged (it may reject extra
top-level fields such as `id`, `versionId`, `active`, `createdAt`: strip them in the client); (3) confirm that in 2.x a `PUT` changes
the draft that `n8n-exec-dt.js` runs in manual mode (n8n-exec-dt.js:35-37) without an activate call.

| docker call (inventory row) | chosen replacement | implemented at (file:line or "operator step") | one-line reason | what was checked |
|---|---|---|---|---|
| queue_watch `runner_running()` :140 | http | `queue_ctl/runner_api.py:46` (runner base from settings), `:52` (`_live_state` GET) | corrected: the container reaches the runner over HTTP through its live-state route; a standalone `/health` probe is not ported | compose ports read; the exec only runs `curl` on that URL |
| queue_watch `llama_probe()` :248 | operator | operator step | runs a python script inside the runner container, no a/b/c route; stays until the probe is an endpoint of the runner | argv read; host-actions has only `recreate`, `restart` |
| queue_watch `llama_scan()` :254 | operator | operator step | scans `/data/events` inside the runner; a bind of that folder (b) needs a compose change | mount table: `/data` is a named volume `claude-runner-data` (DC:237) |
| queue_watch `archive_think_steps()` :166 | operator | operator step | think_archive.py:17 runs `docker exec -i ahawr-runner python -` with think_model_extract.py on stdin to read the runner's `/data/events`; there is no a/b/c route, same as `llama_scan()` | think_archive.py:17 read |
| queue_watch `llama_check()` restart :272 | operator | operator step | `llama-cpp-server` is not in the whitelist; needs a whitelist entry first (see Operator steps) | whitelist services read (host_actions.py:109-115) |
| real_queue `docker_wait()` :83 | operator | operator step | engine-level `docker info`/`inspect`; no action or API covers it | whitelist and API routes read |
| real_queue `n8n_up()` :94 | operator | operator step | `docker start`; `start` is not an action, `restart n8n` (CONFIRM) is not the same | Host actions table "covered?" |
| real_queue `ensure_stack()` :106 | operator | operator step | health probe plus `docker start` of llama, runner, litellm; no `start` action | Host actions table |
| real_queue `ensure_stack()` :108 | operator | operator step | `docker start n8n-autonomous-agents` again; same reason as :94 | Host actions table |
| real_queue `check_env()` :118 | operator | operator step | llama container health; llama is not a whitelisted service | whitelist read |
| real_queue `check_env()` :119 | operator | operator step | `docker exec` into the llama container; only the llama container sees `127.0.0.1:8033` | argv read |
| real_queue `check_env()` :126 | operator | operator step | strata container health; no probe action exists | whitelist read |
| real_queue `check_env()` :129 | http | `queue_ctl/runner_api.py:46` | corrected: the runner part is reached through the runner URL from `settings_defaults`; litellm health stays an operator probe | argv and ports read |
| real_queue `db_window()` :141 | operator | operator step | `pg_dump`; `ahawr-postgres` is NOT WHITELISTED and a dump file is host data | whitelist read |
| real_queue `db_window()` first window :168 | c | `board_agent/commands.py:610-611` (`rebuild_service` → host-actions), request built in `board_agent/host_bridge.py:36-48` | `POST /v1/host-actions {"action":"recreate","service":"ahawr-runner"}` (CONFIRM, no `--force-recreate` in the template) | whitelist read, host_actions.py:105, :112 |
| real_queue `db_window()` wait :169 | http | `host_actions.py:105` (recreate template), bounded wait guard `host_actions.py:228-233` | corrected: the queue does not poll `/health` itself; the wait is bounded inside the runner's own action (a recreate waits while the requesting run is still active) | same as :140; the wait stays bounded |
| real_queue `db_window()` log :170 | operator | operator step | corrected: the `/health` reply is never written into `real_queue.log` by the container; the queue-log tail is published to the board by `board_agent/commands.py:376` | same as :140 |
| launch_mission llama test guard :15 | operator | operator step | `docker ps` for `llama-abc-*` test containers has no API | argv read |
| launch_mission llama health guard :18 | operator | operator step | llama container health, same as :118 | argv read |
| launch_mission SQL via n8nq.sh :13,:16,:78,:83 | http (was pg) | `queue_ctl/selection.py:66-74`, `queue_ctl/runner_api.py:52` | corrected: queue_ctl reads queue rows and mission state over board HTTP; `QUEUE_PG_DSN` appears nowhere in queue_ctl, so the SELECTs stay in the host launch_mission.sh | n8nq.sh:7 read; board_pg.py:3-4, :48 read |
| launch_mission export live workflow :20 | a | `n8n_client.py:60` | `GET /api/v1/workflows/7oMrsFqTiYMy0JJN` replaces `n8n export:workflow` | assumption, see "What supports (a)" |
| launch_mission export live workflow :21 | a | `queue_ctl/patching.py:98-100` | corrected: no `wf_before_<mission>.json` copy step: the patched workflow is written to `work_dir/wf_next.json` | assumption |
| launch_mission export run manager :84 | operator (was a) | operator step | corrected: queue_ctl takes a single `workflow_id: str` (`queue_ctl/launcher.py:21`) and starts it at `:30-36`; no run-manager client exists, so the run-manager export stays on the host | assumption |
| launch_mission export run manager :85 | operator (was a) | operator step | corrected: same as :84, no `rm_live.json` write in queue_ctl | assumption |
| launch_mission import run manager :98 | operator (was a) | operator step | corrected: same as :84, the run-manager PUT is not implemented; `js_syntax_check.js` stays before it on the host | assumption; `js_syntax_check.js` stays before the PUT |
| launch_mission Telegram check, stage :101 | local | `queue_ctl/patching.py:121-125` | corrected: each Code node's `jsCode` is written to a file in `work_dir` and checked with `node --check`; `tg_syntax_check.js` is not staged | script read |
| launch_mission Telegram check, run :102 | local | `queue_ctl/patching.py:121-139` | corrected: a syntax error raises `PatchError`, which the launcher turns into a failed start (`queue_ctl/launcher.py:38-40`) | script read |
| launch_mission import patched workflow, stage :103 | a | `n8n_client.py:70-72` | no staging: the PUT body is the file | assumption |
| launch_mission import patched workflow :104 | a | `n8n_client.py:71-72` (read-only fields stripped at `:14`), call order in `queue_ctl/launcher.py:30-36` | corrected: the import is the `PUT /api/v1/workflows/7oMrsFqTiYMy0JJN`; the launcher also calls `activate` (`queue_ctl/launcher.py:36`, `n8n_client.py:74-75`), but no activate call was in launch_mission.sh (Launch sequence step 6) and the run is still not started by a trigger | code read; assumption for the route, see "What supports (a)" |
| launch_mission start the run, stage :106 | operator (was b) | `n8n_client.py:77-80` | corrected: the start itself is an operator step (the next row), so copying `n8n-exec-dt.js` into the scripts mount is not implemented | mount table read |
| launch_mission start the run :107 | operator | `n8n_client.py:77-80` (`start_mission` raises "operator step"); the container entry runs an operator command `QUEUE_START_COMMAND` (`queue_ctl/__main__.py:112-115`, the webhook launcher behind `QUEUE_WEBHOOK_DISPATCH`) | `n8n execute` with the data-table module needs the n8n process inside its container; the public API has no execute route and no webhook trigger exists in the repository workflow | `grep` of `AHAWR_Workflow.json` finds one trigger, `manualTrigger`; n8n-exec-dt.js read |
| wait_mission_end stopped poll :12 | http (was a) | `queue_ctl/runner_api.py:75-90` through `_live_state` `:52` | corrected: `n8n_client.py` has no executions route; the end is read from the runner live states, bounded 30 s x 120 polls (`:16-17`) | assumption; the `new` status has no API filter value, so a start race of one poll is possible |
| board_agent `run_argv()` :228-252 | operator | `board_agent/commands.py:191` (`run_argv` kept) | the shared helper stays; its docker callers are decided in the next two rows | code read |
| board_agent `docker exec psql` argv `PSQL_ARGV` :280-293, run in `_psql()` :320-332 | pg | `board_agent/commands.py:242-283` (`PgdbDb`) | corrected: claims, heartbeats and results are psycopg, but the DSN is the existing dashboard `DASHBOARD_BOARD_PG_DSN` (`:65`), not a new `QUEUE_PG_DSN` role; no new runtime dependency | pgdb.py:45 read; board_pg.py:386-402 read |
| board_agent `DOCKER_STOP_ARGV` :120 | operator | `board_agent/commands.py:547-552` (`stop_mission`: cancel the run, then `QueueChild.stop` SIGTERM at `:466`) | corrected: the agent stops the chain in process; the `docker stop` argv is never run | board_agent.py:592 read |
| real_queue `q()` helper :73 | http (was pg) | `queue_ctl/selection.py:66-74` | corrected: queue rows come from `GET /api/board/queue`, not from psycopg | n8nq.sh read |
| real_queue `db_window()` update :146 | operator (was pg) | operator step | corrected: `db_window` is not ported into queue_ctl; the host `pgdb.py:45` still runs `docker exec psql` | pgdb.py:44-46 read |
| real_queue `db_window()` inserts :161 | operator (was pg) | operator step | corrected: `sync_missions_db.py` still imports the host `pgdb` (:6); the inserts stay on the host | sync_missions_db.py:6 read |
| real_queue `db_window()` thinking :163 | operator | operator step | `enable_thinking.sh` edits the llama entrypoint and runs `docker restart llama-cpp-server` and `docker inspect` (:37-39); llama is not whitelisted | enable_thinking.sh grep |
| real_queue `db_window()` preset :166 | operator | operator step | `ensure_prod_preset.sh` runs `docker restart llama-cpp-server`, `docker inspect` (:33-35) and `docker exec llama-cpp-server curl` (:36); llama is not whitelisted | ensure_prod_preset.sh:33-36 read |
| real_queue board pick (DRY) :183 | http (was pg) | `queue_ctl/selection.py:102` (`read_board`), `:150` (`next_mission`) | corrected: the pick reads the dashboard over HTTP (`QUEUE_BOARD_URL`, `:20-21`), not through pgdb | queue_board.py read |
| real_queue board pick (run) :223 | http (was pg) | `queue_ctl/selection.py:150` | same `next` command, now `next_mission` over HTTP | queue_board.py :385-398 read |
| real_queue `remove_done()` :236 | operator (was pg) | operator step | corrected: queue_ctl only reads the board (`queue_ctl/selection.py:66`); no `remove` write is ported; queue positions change through the board store | queue_board.py :97, :434 read, not fully traced |
| real_queue publish export :246 | operator | operator step | `export_publish_src.py` reads through `n8nq.sh` (:23) and runs `docker cp` and `docker exec ahawr-runner` (:32-37); a runner-internal script, no a/b/c route | export_publish_src.py grep |
| wait_mission_end results sync :8,:14,:19 | operator | operator step | `sync_results.py` runs `docker cp`, `docker exec n8n import:workflow` and `n8n-exec-dt.js` in the n8n container (:76-81); same blocker as the mission start | sync_results.py:76-81 read; the inventory row says only `python`, the docker calls are inside the script |
| wait_mission_end state read :15 | http (was pg) | `queue_ctl/runner_api.py:66` | corrected: the paused flag is read from `GET /api/board/ops/livestate/<id>/flags`, not from a SQL select on the state data table | n8nq.sh:7 read |

**Counts.** A docker row is an inventory row whose call is a literal docker call, or reaches docker through `n8nq.sh`, `pgdb.py`
or a script that calls docker (`sync_results.py`, `export_publish_src.py`, `enable_thinking.sh`, `ensure_prod_preset.sh`, `think_archive.py`). The inventory
table (rows 12-72 of this file) has 46 such rows: the 34 whose "docker or host call" column contains `docker`, plus 12 rows that say
`host` but reach docker indirectly (queue_watch.py:166; :73, :146, :161, :163, :166, :183, :223, :236, :246 of real_queue_board.sh, and wait_mission_end.sh
:8 and :15). This table has 46 decision rows (a: 4, b: 0, c: 1, local: 2, http: 9, pg: 1, operator: 29 = 46). A row that names several
calls (:96, :99, `launch_mission.sh:13,:16,:76,:81`) has one decision.

**How a mission is started.** `real_queue_board.sh:254` calls `bash launch_mission.sh "<mission>"` on the host. The script has no
webhook and no runner call: it checks the preflight (:13-18), exports and patches the main workflow, imports it, then runs
`n8n-exec-dt.js` inside the n8n container with `docker exec -d` (:104-105) and returns after `started <mission>`; the end is
found by `wait_mission_end.sh`. Decision: the export, patch and import move to (a); the start itself stays an operator step until
a flagged webhook trigger exists in the workflow (a workflow change: ask first, off by default). Telegram has a webhook,
`/webhook/<AHAWR_TG_WEBHOOK_PATH>` (DC:417), but it is the notice relay, not a mission start.

### Operator steps

What cannot move into a task or the queue container:

1. Create the n8n API key in the n8n interface (Settings, n8n API) and put it in the environment variable named above; the key's value
   is never written to a file in the repository or to a report.
2. Verify the (a) assumptions listed above against the running n8n 2.37.4 (`/api/v1/docs`).
3. Add whitelist entries for `llama-cpp-server` (restart) and, if wanted, a `start` action for `n8n` and the stack containers; the
   whitelist is operator data (`DEFAULT_WHITELIST_DATA`, host_actions.py:103-117). `ahawr-postgres` stays NOT WHITELISTED.
4. Confirm each CONFIRM-tier request (`recreate ahawr-runner`, `restart n8n`, litellm) and keep `HOST_ACTIONS=1` and the operator key set.
5. Create a least-privilege Postgres role for the queue container (only the SELECT and the writes the **pg** rows need on the n8n data
   tables and the board schema; no superuser) and point it at the DSN the service already reads, `DASHBOARD_BOARD_PG_DSN`
   (Decision doc:807): `QUEUE_PG_DSN` is not passed to the service (doc:997-1000). The DSN is never written to a file in the repository or
   to a report.
6. Keep running the docker probes (`inspect`, `ps`, `info`, `exec` into llama, strata, postgres) and `pg_dump` on the host.
7. Start the mission run (`docker exec -d ... n8n-exec-dt.js`) and the `queue_watch.py` restart of `llama-cpp-server` from the host.
8. Stage the container's inputs on the host (a Worker has no docker), for example `D:\n8n\scripts\n8n-exec-dt.js`.

## Operator inventory

One row per step of the chain, combining the `## Inventory` rows, the `## Decision` codes, the ported modules of `## After`
and the runs of `## Checks`: owner is who runs the step after the cutover, "container-only implementation" is the code that
runs inside `ahawr-queue` (no Docker socket), `none` means the step needs no container-side code. Every step has a decision:
an implementation, or an exclusion with the reason.

| step | owner | data touched | interface | container-only implementation | test | status |
|---|---|---|---|---|---|---|
| runner liveness check (`queue_watch.py:140`) | queue service | runner run states, queued count | `GET /api/board/live-states/{mission_id}` | `queue_ctl/runner_api.py:46`, `:52` | `tests/test_queue_ctl_runner_api.py` | implemented |
| mission end wait (`wait_mission_end.sh:12`) | queue service | runner live state | bounded HTTP poll, 30 s x 120 polls (`runner_api.py:16-17`) | `queue_ctl/runner_api.py:75-90` | `tests/test_queue_ctl_runner_api.py` | implemented |
| paused flag read (`wait_mission_end.sh:15`) | queue service | mission ops flags | `GET /api/board/ops/livestate/<mission_id>/flags` | `queue_ctl/runner_api.py:66` | `tests/test_queue_ctl_runner_api.py` | implemented |
| queue rows and the mission pick (`real_queue_board.sh:73`, `:183`, `:223`) | queue service | board queue rows | `GET /api/board/queue` (`selection.py:20-21`) | `queue_ctl/selection.py:66-74`, `:102`, `:150` | `tests/test_queue_ctl_selection.py` (56 passed), `tests/test_queue_board.py`, `tests/test_queue_board_contract.py` | implemented |
| queue loop, restart bounds, counters (`queue_watch.py`) | queue service | loop state, mission counters | in-process state, no CIM process count | `queue_ctl/loop.py:71` (`run_queue`), `queue_ctl/__main__.py:93` | `tests/test_queue_ctl_loop.py` (4 passed), `tests/test_queue_ctl_runtime.py` (14 passed) | implemented |
| queue log tail to the board (`real_queue_board.sh:170`) | board agent | tail of `real_queue.log` | board publish | `board_agent/commands.py:376` | `tests/test_board_agent_publish.py` | implemented |
| claim, heartbeat, result (`board_agent.py:263-276`) | board agent | `board.commands` rows | psycopg on `DASHBOARD_BOARD_PG_DSN` (`commands.py:65`) | `board_agent/commands.py:242-283` (`PgdbDb`), `claim_next` `:325` | `tests/test_board_agent.py` (107 passed, 23 skipped) | implemented |
| stop, start and resume the chain (`board_agent.py:105`) | board agent | the queue child process | `QueueChild` in process, SIGTERM then SIGKILL on the child group | `board_agent/commands.py:547-552`, `:466`, `:67`, `:442` | `tests/test_board_agent_runtime.py` (6 passed) | implemented, the `docker stop` argv is never run |
| recreate `ahawr-runner` for the first window (`real_queue_board.sh:168`) | queue requests, runner executes | the runner container | `POST /v1/host-actions {"action":"recreate","service":"ahawr-runner"}` (CONFIRM) | `board_agent/commands.py:610-611`, request built in `host_bridge.py:36-48` | `tests/test_host_bridge.py`, `tests/test_host_actions.py` | implemented, the CONFIRM needs the operator |
| recreate health wait (`real_queue_board.sh:169`) | runner | health of the recreated service | bounded wait inside the action | `host_actions.py:228-233` | `tests/test_host_actions.py` | implemented |
| export of the live main workflow (`launch_mission.sh:20`, `:21`) | queue service | main workflow JSON | `GET /api/v1/workflows/{id}`, the patched copy goes to `work_dir/wf_next.json` | `n8n_client.py:60`, `queue_ctl/patching.py:98-100` | `tests/test_n8n_client.py` (8 passed) | implemented, the route is the assumption of "What supports (a)" |
| import of the patched workflow and activate (`launch_mission.sh:103`, `:104`) | queue service | patched workflow | `PUT /api/v1/workflows/{id}`, then `POST .../activate` | `n8n_client.py:71-75`, read-only fields stripped at `:14`, order in `queue_ctl/launcher.py:30-36` | `tests/test_n8n_client.py`, `tests/test_queue_launcher.py` | implemented |
| Telegram syntax check (`launch_mission.sh:101`, `:102`) | queue service | `jsCode` of each Code node | local `node --check`, `PatchError` becomes a failed start (`launcher.py:38-40`) | `queue_ctl/patching.py:121-139` | `tests/test_queue_ctl_patching.py` (11 passed) | implemented |
| compose service and its rules | operator starts the `queue` profile | compose service `ahawr-queue` | the delivered compose patch (`:361`, `:363`), flag `queue_container` OFF by default | `queue_ctl/__main__.py`, `board_agent/__main__.py` | `tests/test_queue_container_rules.py` (9 passed), `tests/test_queue_watch_flag.py` | implemented, the image build stays an operator step |
| mission dispatch (start the run, `launch_mission.sh:106`, `:107`) | operator today, queue service once the trigger lands | mission payload, dispatch record | webhook dispatch, see the architecture below; the entry picks the launcher by `QUEUE_WEBHOOK_DISPATCH` (`"1"` = on, OFF by default), with `QUEUE_START_COMMAND` as the fallback command and the only way to start while the flag is off | `n8n_client.py:77-80` (`start_mission` raises "operator step"), `queue_ctl/__main__.py:104-119` (`build_launcher`), `queue_ctl/launcher.py:54-86` (`WebhookLauncher`) | `tests/test_queue_ctl_runtime.py` (TestWebhookLauncher, TestDispatchFlag) | the client and launcher ship, the workflow trigger is still open: a workflow change needs approval, flag off by default |
| Run Manager export and import (`launch_mission.sh:84`, `:85`, `:98`) | operator | Run Manager workflow | none: `queue_ctl` takes one `workflow_id: str` (`launcher.py:21`), no run-manager client | none | none (not ported) | excluded: stays on the host, `js_syntax_check.js` runs before the PUT |
| queue row removal (`real_queue_board.sh:236`) | operator | board queue rows | the board store methods, never raw SQL | none: `queue_ctl` only reads the board (`selection.py:66`) | `tests/test_queue_board.py` covers the read side | excluded: writes stay in the dashboard store |
| llama probe, scan, restart and the think archive (`queue_watch.py:248`, `:254`, `:272`, `:166`) | operator | `/data/events` inside the runner, the llama container | none: no route, `llama-cpp-server` is not whitelisted | none | none (not ported) | excluded: needs the whitelist entry first (operator step 3) |
| docker engine probes (`real_queue_board.sh:83`, `:94`, `:106`, `:108`) | operator | container state | none: `inspect`, `info` and `start` have no action | none | none (not ported) | excluded: `start` is not an action |
| llama, strata and litellm health (`real_queue_board.sh:118`, `:119`, `:126`, `:129`) | operator | container health | none: only the llama container sees `127.0.0.1:8033`, strata and litellm are not whitelisted | the runner half of `:129` is `queue_ctl/runner_api.py:46` | none for the probes | excluded: the host probes stay |
| llama guards in the launch (`launch_mission.sh:15`, `:18`) | operator | `docker ps` of test containers | none | none | none (not ported) | excluded |
| `pg_dump`, `db_window` update and inserts (`real_queue_board.sh:141`, `:146`, `:161`) | operator | n8n data tables | none: `ahawr-postgres` is NOT WHITELISTED, the host `pgdb.py:45` still runs `docker exec psql` | none | none (not ported) | excluded: the dump is host data |
| thinking and preset scripts (`real_queue_board.sh:163`, `:166`) | operator | llama entrypoint and preset | none: both run `docker restart llama-cpp-server` | none | none (not ported) | excluded: llama is not whitelisted |
| publish export and results sync (`real_queue_board.sh:246`; `wait_mission_end.sh:8`, `:14`, `:19`) | operator | runner and n8n containers | none: `docker cp`, `docker exec`, `n8n import:workflow`, the same blocker as the mission start | none | none (not ported) | excluded |
| snapshot sections (`hardware`, `docker_vm`, `docker_watchdog`, `health`, `memory_limits`, `n8n`, `queue_watch`, `tg_relay`, `hermes_config`, `models`, `mem_guard_events`) | not published | host tools and the process table | published as `{"available": false, "reason": ...}` | `board_agent/publish.py:31-43` | `tests/test_board_agent_publish.py` | excluded with a published reason; the `queue` section carries only the age of the last log event (`publish.py:72-79`) |
| `tg_relay.py` and the shared `run_argv` helper (`board_agent.py:191`) | host | relay process, host argv | none for the relay, the helper stays for host-side calls | none | none (not ported) | excluded: not part of the queue chain |
| settings and prerequisites (`N8N_API_KEY`, `N8N_BASE_URL`, `DASHBOARD_BOARD_PG_DSN`, the queue Postgres role, whitelist entries, CONFIRM approvals) | operator | env names only, no values in the repository | read from the service environment | none | `tests/test_queue_container_rules.py` reads the flag text only | prerequisite |
| cutover and rollback | operator | compose environment, n8n key, board rows | the scripts in `data-tables/ops` | none | not run: a Worker has no docker | created, NOT RUN (see `## Cutover`, `## Rollback`) |

### Root cause and chosen architecture

Root cause: every step of the chain reaches a service through the docker CLI (`exec`, `cp`, `inspect`, `start`, `compose`)
or through the Windows process table, and the queue service is built without a Docker socket (`## Rights`), so those calls
cannot run in it. The port replaced each one with a route the service already publishes - board HTTP, runner HTTP, the n8n
public REST API, psycopg on the dashboard DSN - and the 29 `operator` rows of `## Decision` are the calls for which no such
route exists. The one call no route covers is the mission start, and it is the reason the queue still runs on the host.

Chosen architecture: **webhook dispatch + idempotent claim + runner mapping**. The dispatch is a **webhook trigger** added to
the main workflow: the queue service POSTs the mission payload to it instead of `docker exec -d ... n8n-exec-dt.js` inside the
n8n container (a workflow change, so it needs the operator's approval and ships behind a flag OFF by default, which is why
`n8n_client.py:77-80` still raises "operator step"). Each dispatch carries a **dispatch_id** claimed as one row of
`dispatch_claims` in `queue_state.sqlite3` on the queue state volume `ahawr-queue-state` mounted at `/state` (`## Rights`).
`dispatch_id` is UNIQUE, so a second dispatch with the same dispatch_id is a no-op: the claim is a single
`INSERT ... ON CONFLICT (dispatch_id) DO NOTHING` inside `BEGIN IMMEDIATE` (`queue_ctl/state_store.py:49-56, 152-180`),
idempotent in the same shape as the board command claim, where the claim UPDATE changes 0 rows once another claim has won
(`board_agent/commands.py:325`). The n8n **execution_id** the dispatch returns is stored in that row and mapped to
the runner's own run record, so "is this mission still running" is answered by `GET /api/board/live-states/{mission_id}`
(`queue_ctl/runner_api.py:13`) bounded to 30 s x 120 polls (`:16-17`), not by a SQL poll on `execution_entity`.

## Before

Today the queue is a set of host processes on the Windows machine, started from Git Bash or `Invoke-CimMethod`. They reach
every service through `docker` (exec, cp, inspect, start, compose) or through `docker exec psql`:

- `queue_watch.py` counts host processes with `powershell`, reads the runner `/health` through `docker exec ahawr-runner curl`,
  restarts the queue chain (`start_queue()`), starts `tg_relay.py`, and runs `docker restart llama-cpp-server`.
- `real_queue_board.sh` (and the older `real_queue.sh`) is the queue chain: it waits for docker, starts containers, takes a
  `pg_dump`, recreates `ahawr-runner` with `docker compose`, and runs SQL through `n8nq.sh` (`docker exec ahawr-postgres psql`).
- `queue_board.py` (`next`, `remove`) reads and writes the board queue in Postgres through `pgdb.py`, whose `_psql` is `docker exec psql`.
- `launch_mission.sh` exports the live workflow with `docker exec n8n export:workflow` and `docker cp`, patches it, imports it with
  `n8n import:workflow`, and starts the run with `docker exec -d ... n8n-exec-dt.js`.
- `wait_mission_end.sh` (and `wait_mission_end.sh.bak-*`, which are not run) polls `execution_entity` through `n8nq.sh` every 60 s and
  calls `sync_results.py`.
- `board_agent.py` claims `board.commands` through `docker exec psql`, kills and starts the queue chain with `powershell`, and calls the
  dashboard (`localhost:8701`) with `curl`.

n8n is reached only by the docker CLI, the runner only by `docker exec curl` or a published port, and the board database only by
`docker exec psql`. Nothing runs without the Docker socket and the Windows process table.

## After

One compose service, `ahawr-queue`, runs the queue and has no Docker socket:

- `ahawr_runner/queue_ctl/` (`__main__.py`, `loop.py`, `selection.py`, `launcher.py`, `patching.py`, `runner_api.py`,
  `notices.py`) replaces `queue_watch.py`, `real_queue_board.sh`, `queue_board.py`, `launch_mission.sh` and
  `wait_mission_end.sh`: one supervised process (the agent starts `queue_ctl` as its child, `commands.py:67` and `:442`),
  bounded loops; queue rows and live states are read over board HTTP (`selection.py:21-23`, `runner_api.py:13`), and
  `queue_ctl` has no psycopg and no `PG_DSN` of its own.
- `ahawr_runner/board_agent/` replaces `board_agent.py` and runs in the same service. It claims `board.commands` through psycopg on
  `DASHBOARD_BOARD_PG_DSN`, the DSN the service already reads (Decision doc:807), and stops and starts the queue by calling
  `queue_ctl` in process instead of killing host processes.
- `ahawr_runner/n8n_client.py` is the n8n client over REST (`/api/v1/workflows` GET, PUT and `activate`, header `X-N8N-API-KEY`,
  `N8N_BASE_URL`), replacing `n8n export:workflow`, `import:workflow` and `docker cp`; the mission end is read from board
  HTTP and the runner live-state route `GET /api/board/live-states/{mission_id}` (`queue_ctl/runner_api.py:13`).
- Restarts and recreates go through `POST /v1/host-actions` on the runner (whitelist and tier decide); the result is read with
  `GET /v1/host-actions/<id>`.
- What has no route (see "operator" rows in `## Decision`) stays an operator step on the host. The mission start (`n8n execute`)
  is one of them.

**Flag.** Everything above is behind one feature flag, named `queue_container` here, OFF by default. The flag is defined by task T005A;
it is declared in `features_defaults.json` as `"queue_container": {"enabled": false}` and read like the other flags
(`FEATURE_DEFAULTS["queue_container"]["enabled"]` in `features_config.py`, resolved by `parse_features` from `features_json` and
`mission_features_json`). With the flag off the host processes run as before and
the entry point `python -m ahawr_runner.board_agent` logs one line and exits 0 before any database or network call
(`board_agent/__main__.py:82-84`; `queue_ctl/__main__.py:96-98` does the same); behaviour is byte-for-byte unchanged.

## Process table

Replacement codes are those of `## Decision`: **a** n8n REST, **b** shared folder, **c** host-actions, **local** same script
without docker, **http** published port, **pg** psycopg on `DASHBOARD_BOARD_PG_DSN` (Decision doc:807), **operator** stays a host step.

### Host processes

| host process | new module path | reason |
|---|---|---|
| `queue_watch.py` | `ahawr_runner/queue_ctl/loop.py` (`run_queue` :71), runner liveness in `queue_ctl/runner_api.py:46,52` | the watcher becomes the loop of the queue service; the runner is read over the live-state route `/api/board/live-states/{mission_id}` (`runner_api.py:13`); process counting is replaced by in-process state |
| `real_queue_board.sh`, `real_queue.sh` | `ahawr_runner/queue_ctl/__main__.py` (`main` :93), `ahawr_runner/queue_ctl/loop.py` (`run_queue` :71) | the chain is the supervised loop, started by the agent as `QueueChild` (`board_agent/commands.py:67`, `:442`); the old `real_queue.sh` is not carried over |
| `queue_board.py` (`next`, `remove`) | `ahawr_runner/queue_ctl/selection.py` (`read_board` :102, `next_mission` :150) | the pick reads the board over HTTP, not through `pgdb`; the `remove` write stays an operator step (Decision doc:814-816) |
| `launch_mission.sh` | `ahawr_runner/queue_ctl/launcher.py` (`N8nLauncher` :15), `ahawr_runner/queue_ctl/patching.py` (`apply_patches` :98, `check_syntax` :121), `ahawr_runner/n8n_client.py` | export, patch and import go over REST; the patch scripts keep their syntax checks |
| `wait_mission_end.sh` (`wait_mission_end*`) | `ahawr_runner/queue_ctl/runner_api.py` (`wait_mission_end` :75-90, `LIVE_STATE_PATH` :13) | the wait is the bounded runner live-state poll, 30 s x 120 polls (`DEFAULT_POLL_SECONDS`, `DEFAULT_MAX_POLLS` :16-17; Decision doc:805), the queue rows come from `GET /api/board/queue` (`selection.py:21`) |
| `board_agent.py` | `ahawr_runner/board_agent/` (`__main__.py`, `commands.py`, `host_bridge.py`) | same claim protocol on psycopg with the dashboard DSN `DASHBOARD_BOARD_PG_DSN` (`commands.py:65`), no `docker exec psql`, no `powershell` kills |

### Docker calls

Every row below is a row of the `## Decision` table; the line numbers are the `## Inventory` labels of the source file
named, not the live script lines (the Decision rows cite the live lines).

| docker call (source) | replacement | reason |
|---|---|---|
| `queue_watch.py:140` runner liveness | http, `queue_ctl/runner_api.py:46`, `:52` (`LIVE_STATE_PATH = /api/board/live-states/{mission_id}`, `:13`) | the runner is reached over HTTP through its live-state route; the exec only ran `curl` (Decision doc:774) |
| `queue_watch.py:248` llama probe, `:254` llama scan | operator: the probe and the scan stay in the host `queue_watch.py` | the scripts run inside the runner and no route exists |
| `queue_watch.py:166` / `think_archive.py:17` think archive | operator | reads `/data/events` inside the runner, no route |
| `queue_watch.py:272` llama restart | operator | `llama-cpp-server` is not in the host-actions whitelist |
| `real_queue_board.sh:83` `docker_wait`, `:94` `n8n_up`, `:106` and `:108` `ensure_stack` | operator | engine-level `info`, `inspect`, `start`; `start` is not an action |
| `real_queue_board.sh:118`, `:119`, `:126` llama and strata checks | operator | llama and strata are not whitelisted; only llama sees `127.0.0.1:8033` |
| `real_queue_board.sh:129` runner health | http, `queue_ctl/runner_api.py:46`, `:52` (`LIVE_STATE_PATH` `:13`) | the runner is reached over HTTP through its live-state route; no `/health` call is ported, litellm health stays an operator probe (Decision doc:774, doc:786) |
| `real_queue_board.sh:141` `pg_dump` | operator | `ahawr-postgres` is not whitelisted and the dump is host data |
| `real_queue_board.sh:168` recreate runner | c | `POST /v1/host-actions {"action":"recreate","service":"ahawr-runner"}` (CONFIRM tier) |
| `real_queue_board.sh:169` runner recreate wait | http | the wait is bounded inside the runner action (Decision doc:789), not a container `docker inspect` poll |
| `real_queue_board.sh:170` log tail | operator | the `/health` reply is not written to `real_queue.log` from the container; the queue-log tail reaches the board through `board_agent/commands.py:376` (Decision doc:790) |
| `real_queue_board.sh:73`, `:183`, `:223` via `n8nq.sh`, `queue_board.py` | http, `queue_ctl/selection.py:66-74`, `:102`, `:150` | the queue rows and the board pick come from board HTTP, not from psycopg (Decision doc:809, doc:814-815) |
| `real_queue_board.sh:146`, `:161`, `:236` via `pgdb.py:45` | operator | the dump update, the inserts and the queue removal are not ported; the host `pgdb.py` still runs `docker exec psql` (Decision doc:810, doc:811, doc:816) |
| `real_queue_board.sh:163`, `:166` thinking and preset scripts | operator | the scripts run `docker restart llama-cpp-server` |
| `real_queue_board.sh:246` `export_publish_src.py` | operator | uses `docker cp` and `docker exec ahawr-runner`, no route |
| `launch_mission.sh:15`, `:18` llama guards | operator | `docker ps` and `inspect` of llama have no API |
| `launch_mission.sh:13`, `:16`, `:76`, `:81` SQL | http | queue rows and mission state read over board HTTP; the raw SELECTs stay in the host script until the launch is ported (Decision doc:793) |
| `launch_mission.sh:20`, `:21` export the live main workflow | a, `n8n_client.py:60` | `GET /api/v1/workflows/<id>`, reply written to the host file, no `docker cp` (Decision doc:794-795) |
| `launch_mission.sh:82`, `:83` export the Run Manager | operator | queue_ctl has no run-manager client, so the Run Manager export stays a host step (Decision doc:796-797) |
| `launch_mission.sh:101`, `:102` import the patched main workflow | a, `n8n_client.py:71-72` | `PUT /api/v1/workflows/<id>`; the body is the file (Decision doc:801-802) |
| `launch_mission.sh:96` import the Run Manager | operator | the run-manager PUT is not implemented; `js_syntax_check.js` stays before it on the host (Decision doc:798) |
| `launch_mission.sh:99`, `:100` Telegram syntax check | local | `tg_syntax_check.js` is plain node and runs in the queue container |
| `launch_mission.sh:104` stage `n8n-exec-dt.js` | operator | not ported into queue_ctl; the mission start is an operator step (Decision doc:803) |
| `launch_mission.sh:105` start the run | operator | `n8n execute` needs the n8n process; the public API has no execute route |
| `wait_mission_end.sh:12` poll | http | bounded runner live-state poll through `queue_ctl/runner_api.py` (`_live_state` `:52`, `LIVE_STATE_PATH` `:13`), as in Decision doc:805 |
| `wait_mission_end.sh:8`, `:14`, `:19` `sync_results.py` | operator | the script runs `docker cp`, `import:workflow` and `n8n-exec-dt.js` |
| `wait_mission_end.sh:15` state read | http | the paused flag comes from `GET /api/board/ops/livestate/<id>/flags` (`queue_ctl/runner_api.py:66`), Decision doc:819 |
| `board_agent.py:211-236` `run_argv()` | operator | the helper stays for the host-side calls; its docker callers are the next two rows |
| `board_agent.py:263-276` `_psql()` | pg | claims, heartbeats and results through psycopg, as `PgBoardStore` does |
| `board_agent.py:105` `DOCKER_STOP_ARGV` | operator | the agent stops the mission in process; the `docker stop` argv is never run |

Host calls that are not docker (`powershell` process counts and kills, `Invoke-CimMethod` starts, `curl` to `localhost:8701`) have no
row in `## Decision`; in the container they become in-process calls and HTTP calls, and `tg_relay.py` stays on the host.

**Not decided here.** Whether the `a` rows work depends on the n8n API assumptions in `## Decision` ("What supports (a)"); the operator
verifies them first. The module file names above under `queue_ctl/` and `board_agent/` are proposals; only the package names
`queue_ctl`, `board_agent` and `n8n_client.py` come from the task.

## Rights

The `ahawr-queue` service (flag `queue_container`, OFF by default; see `## After`) is defined by the delivered
`ahawr-runner/queue/compose-queue.patch`. The patch is already in the working `docker-compose.yml`
(`container_name: ahawr-queue` :361, `profiles: ["queue"]` :363, part of the uncommitted compose change), and the
cutover script does not apply it: it exits when `ahawr-queue` is missing from the rendered `--profile queue` config
(`_cutover_queue_container.sh:125-133`). The table and the settings below are taken from the patch line by line; the
compose profile is `queue` (patch:20).

| mount | host path | container path | ro/rw | who writes |
|---|---|---|---|---|
| repository | the compose project root `.` (`D:\n8n`) | `/repo` | ro | nobody; the queue reads exports and ops patches, never writes |
| ops folder | `./data-tables/ops` (queue patches, exports) | `/ops` | ro | nobody (the operator edits it on the host) |
| heartbeat folder | `./data-tables/ops/heartbeat` (bind, `create_host_path: true`) | `/ops/heartbeat` | rw | the queue service only, its own heartbeat file; the dashboard mounts the same folder ro as `/guards/heartbeat` (DC:435-438) |
| queue log and counters | named volume `ahawr-queue-state` (declared in the patch `volumes:` block) | `/state` | rw | the queue service only (queue log, mission counters, dispatch claims) |
| scratch | tmpfs `/tmp:exec,mode=1777` | `/tmp` | rw (tmpfs) | the queue service, wiped with the container |
| home directory | tmpfs `/home/queue:mode=1777` | `/home/queue` | rw (tmpfs) | the queue user `queue`, wiped with the container |
| root filesystem | the image | `/` | ro (`read_only: true`) | nobody; the image is immutable at run time |

The heartbeat bind is a nested mount inside the read-only ops mount: the container sees the rest of `/ops` as ro, and only that
subfolder as rw. The heartbeat folder holds nothing else, so a write there cannot change a script.

Other settings of the service, verbatim from the patch:

- **User.** `user: "1001:1001"` — the `queue` user (uid 1001, gid 1001) created in `queue/Dockerfile.queue`
  (`ARG QUEUE_UID=1001`, `USER queue`). Never uid 0: uid 1000 belongs to the base image's `node` user.
- **Limits.** `mem_limit: ${AHAWR_QUEUE_MEM_LIMIT:-1g}`, `cpus: ${AHAWR_QUEUE_CPUS:-1}`,
  `pids_limit: ${AHAWR_QUEUE_PIDS_LIMIT:-64}`: defaults 1 g, 1 CPU, 64 PIDs, each overridable from the host
  environment; a runaway child is killed inside this container.
- **Root filesystem.** `read_only: true`. The writable places are the named volume, the heartbeat folder and the tmpfs paths
  `/tmp` and `/home/queue`; nothing else.
- **No Docker socket.** `/var/run/docker.sock` is not mounted and no `DOCKER_HOST` is set. Restarts and recreates go through
  `POST /v1/host-actions` on the runner (`## Host actions`).
- **No privileged mode.** `privileged` is absent (false). `restart: unless-stopped`.
- **Capabilities.** `cap_drop: [ALL]` and no `cap_add`. `security_opt: ["no-new-privileges:true"]`.
- **Networks.** The `default` compose network only; no `network_mode: host`, no extra network. It reaches
  `n8n-autonomous-agents:5678` and the runner (`claude-runner:8700`, alias DC:133-136) by name. No port is published.
- **Environment.** The patch passes only the names: `N8N_BASE_URL` (default `http://n8n-autonomous-agents:5678`),
  `N8N_API_KEY` (the value stays in the host `.env`), `DASHBOARD_BOARD_PG_DSN` (`docker-compose.yml:391`) and
  `QUEUE_FEATURES_JSON` with `queue_container` enabled. Of these the script checks only three are non-empty
  (`_cutover_queue_container.sh:135-141`: `for env_name in N8N_API_KEY DASHBOARD_BOARD_PG_DSN N8N_BASE_URL`);
  `QUEUE_FEATURES_JSON` is passed by the patch but never checked by the script - the flag is turned ON in the dashboard
  settings, see Cutover step 9 (doc:1105-1107). No value is written to a file, a log or a report. `QUEUE_PG_DSN` is not
  passed to the service: queue rows travel over board HTTP (`## Decision`).

## Board commands

Source of the protocol: `data-tables/ops/board_agent.py` (T001C, compared with the docs in T003C, `### board.commands claim
protocol (documented) against board_agent.py` above). The container keeps it unchanged; only the transport changes from
`docker exec psql` to psycopg.

**One agent, one running command.**

- One `board_agent` runs in the `ahawr-queue` service. It polls every `POLL_SECONDS` (board_agent.py:22) and handles at most one
  command per tick, `MAX_COMMANDS_PER_TICK = 1` (:28). The tick writes the heartbeat first (`run_tick` :674).
- At most one row of `board.commands` is `running`: the claim `UPDATE` carries `AND NOT EXISTS (SELECT 1 FROM board.commands WHERE
  status = 'running')` (`CLAIM_SQL` :240-247), so a second claim changes 0 rows and `claim_next` returns None
  (:374-388, log text :377-378). A partial unique index on the `running` row backs it (comment :249; the index itself was not checked
  against the schema, see difference 2 above).
- The claim picks the oldest `new` row by `requested_at` with `FOR UPDATE SKIP LOCKED` (:240-247); the claimed row is read back with
  `CLAIMED_SQL` (:250-253).
- The result is written only while the row is still `running`: `write_result` (:390-403) and `reject_command` (:405-414) both
  carry `WHERE id = %s AND status = 'running'`; allowed result statuses are `done` and `failed` (`COMMAND_RESULT_STATUSES` :35).
- A command that must wait for a task boundary returns `WAITING` (:111): the row stays `running`, the agent claims nothing else
  and re-examines it next tick (`_handle_command` :652-664, `LoopState.pending` :641-645), until it ends or fails after
  `PAUSE_DEADLINE_SECONDS = 8 * 60 * 60` (:97, :586-587).

**Restart of the container (stale claims).**

- A restart kills the process while a row may be `running`. Nothing in `board_agent.py` clears it: it has no `mark_stale`, no reap
  (difference 3 above); only the dashboard-side reaper marks a `running` row older than `stale_command_timeout_seconds` (600 s)
  as `failed` (board-ops.md:110, :204-206). Because the claim refuses while any row is `running`, an orphaned row blocks the board
  until that reaper runs.
- Design rule for the container (new behaviour, behind the same flag): on start, before the first tick, the agent marks every
  `running` row `failed` with `{"reason": "agent restarted"}`, using the same guarded `UPDATE ... WHERE status = 'running'`. It is
  safe because there is one agent: a `running` row at start was claimed by a process that no longer exists. The command is not
  re-run; the operator submits it again. A `WAITING` command is lost the same way (its `pending` state was in memory).
- The heartbeat row (`write_heartbeat` :416-423) resumes on the first tick; the UI shows the agent stale after 30 s without one
  (board-ops.md:87).
- The stop file (`STOP_FILE` :636) lives next to the script in the read-only ops mount; in the container the stop signal is
  `SIGTERM` to the service, handled between ticks, and the service state is not kept in the container.

**Child processes die with their owner.**

- The host script ends a chain with `taskkill /PID <pid> /T /F` through `_kill_chain` (:510-514), which the container does not
  have (no `powershell`). In the container the agent starts each child with `start_new_session=True` (own process group),
  keeps the group id of the one running command, and stops it with `os.killpg(pgid, SIGTERM)`, then `SIGKILL` after a bounded
  grace of a named constant (`kill_grace_seconds`), never an open-ended wait.
- The same group kill runs when the command fails, times out (`SUBPROCESS_TIMEOUT_SECONDS = 60`, :29) or the agent receives
  `SIGTERM`, so no child outlives its command.
- The patch declares no `init: true`, so PID 1 is the entrypoint process itself (`queue/Dockerfile.queue:41`): PID 1 does not
  reap orphans, and a child is bounded by the group kill above and by the container's own PID namespace. When the container
  stops or is recreated the kernel ends every process of that namespace; a child cannot outlive the container, and the next
  start sees no running child.
- The agent never signals a process outside its own groups: it has no `cap_add`, no host PID namespace and no socket.

Not run: nothing in this section was tested; the container behaviour is a design, and the `board_agent.py` line numbers were
read from the file on 2026-11-17.

## Cutover (NOT RUN)

Operator steps to move the queue from the host processes to the `ahawr-queue` service. Scripted as
`data-tables/ops/_cutover_queue_container.sh`; the numbered steps are the steps of that script, in the order the
script runs them. NOT RUN: the script was never executed and nothing here was run. The header of the script (:4) names
`_cutover_queue_container_fixed.sh`, which does not exist in `data-tables/ops`: the file that runs is
`_cutover_queue_container.sh`, and `_cutover_queue_container_backup.sh` is the earlier draft of the same procedure
(`ls data-tables/ops/*cutover*`). The compose profile is `queue` (:14, patch:20), not the `queue-container` name this
design first proposed. `compose-queue.patch` is already applied to `docker-compose.yml`
(`container_name: ahawr-queue` :361, `profiles: ["queue"]` :363), so step 3 checks it instead of applying it.

1. Put the values in the host `.env`: `N8N_API_KEY`, `N8N_BASE_URL` and `DASHBOARD_BOARD_PG_DSN` (see
   `### Operator steps`); the service reads the dashboard DSN `DASHBOARD_BOARD_PG_DSN` (Decision doc:807) and
   `QUEUE_PG_DSN` is not passed to it (doc:997-1000). The script checks only that the three names have values in the
   rendered `ahawr-queue` environment (`_cutover_queue_container.sh:135-141`), never prints them, and never
   reads `QUEUE_PG_DSN`.
2. Add the whitelist entries if needed (`llama-cpp-server` restart, optional `start` actions); `ahawr-postgres` stays
   NOT WHITELISTED. The operator edits the whitelist; the script does not do this step (see "Not moved"). Keep
   `HOST_ACTIONS=1` and the operator key set.
3. `compose-queue.patch` is in `docker-compose.yml`, so a re-check with `patch -p1 --dry-run` fails by design
("Hunk #1 FAILED at 349"; `git apply` is denied to a Worker anyway). The dry run is meaningful only against a copy that
does not yet have the service. The script exits before stopping anything when `.env` or `docker-compose.yml` is missing
(:115-123) or when `ahawr-queue` is not in the rendered `--profile queue` config (:125-133).
4. Build the image on the host: `docker compose --profile queue build ahawr-queue`. The script does not build; it
   preflights the built image with a disposable container (`compose --profile queue run --rm --no-deps
   --entrypoint python ahawr-queue -c`, :162-215): `psycopg` imports, the n8n API answers
   `/api/v1/workflows?limit=1` with 200, and the DSN role can `SELECT` from `board.agent` and `INSERT` into
   `board.agent`, `SELECT` and `UPDATE` `board.commands` (:193-202). NOT RUN: the build and this preflight were
   never run (no docker in the agent shell).
5. Preflight, all before any host process is stopped: `ahawr-postgres`, `n8n-autonomous-agents`, `ahawr-runner` and
   `ahawr-dashboard` are `running` (:145-152); `ahawr-queue` is not already running, otherwise the script refuses to
   start a second queue (:154-158); the host `board.agent` heartbeat is at most 30 s old (:218-234); both host
   processes are present in the process table (:237-249); and `http://127.0.0.1:8701/healthz` returns 200 (:252-257).
   `log "PRECHECK PASSED. No host process has been stopped yet."` (:259).
6. In the dashboard (http://127.0.0.1:8701) press Pause at the task boundary and wait until no mission is running;
   the script asks "Have you confirmed Pause and no running mission? Type y to continue [y/N]" (:260-265) and aborts
   without stopping anything if the answer is not `y`.
7. Stop the host `queue_watch.py` then `board_agent.py` by PID. NOT RUN: no PID was killed, the script never ran.
   The PIDs come from the Windows process table, matched by the exact script path (`host_pids` :45-51,
   `QUEUE_WATCH_CMD='D:\n8n\data-tables\ops\queue_watch.py'` :19, `BOARD_AGENT_CMD='board_agent.py'` :20): there are
   no staged pid files, `# Find live Python processes by their exact script path. Do not trust stale PID files.`
   (:46). Each PID is re-checked against the script path before the kill (:81-89), then
   `powershell.exe -NoProfile -Command "taskkill.exe /PID $pid /T /F"` (:91) and `pid_alive` (:53-58) confirms the
   PID is gone within `MAX_WAIT_SECONDS=30` (:15), re-reading the process table every `STOP_CHECK_INTERVAL_SECONDS=2`
   (:16): `log "stopped $label, PID $pid; exit confirmed within ${MAX_WAIT_SECONDS}s"` (:103). The order is
   `stop_host_process "queue_watch.py" ...` then `stop_host_process "board_agent.py" ...` (:271-272).
8. After both host agents are stopped the script captures the heartbeat baseline so the check in step 11 must see a
   strictly newer row (:276-288): `log "Captured PostgreSQL heartbeat baseline; host queue processes are stopped"`.
9. Turn the flag `queue_container` ON in the dashboard settings (features_json) before the service starts: the script
   prints the instruction and then `read -r -p "After enabling queue_container, type y to start ahawr-queue [y/N]"`
   (:291-296); a `y` missing means "run rollback". NOT RUN: the flag was never turned on.
10. Start the service: `compose --profile queue up -d --no-deps ahawr-queue` (:298-301). NOT RUN: the service was
    never started.
11. Press Resume in the dashboard: `echo "In the dashboard http://127.0.0.1:8701, press Resume so the queue runs from
    the container."` (:304). NOT RUN: Resume was never pressed; the script exits 1 if the operator does not confirm it
    (:306-309).
12. Check the heartbeat with a bound: `polls=$(( HEARTBEAT_MAX_WAIT_SECONDS / HEARTBEAT_POLL_SECONDS ))` = 6 polls
    of `HEARTBEAT_POLL_SECONDS=5` up to `HEARTBEAT_MAX_WAIT_SECONDS=30` (:17-18, :312) for a `board.agent` row whose
    `heartbeat_at` is newer than the baseline from step 8 and inside 30 s (:315-317), `ahawr-queue` in state
    `running` (:319), and no `error` or `traceback` in `docker logs --since "${HEARTBEAT_MAX_WAIT_SECONDS}s" --tail 100`
    (:320-328). The script checks no file in `data-tables/ops/heartbeat/`: that folder belongs to the host watchers
    (doc:410-412). On failure the script exits 1 (:345-346) and its EXIT trap (:34-43) prints
    `log "CUTOVER DID NOT COMPLETE. The host queue may be stopped. Run the rollback procedure:"` followed by the
    rollback command; on success `log "DONE: queue is running in ahawr-queue; host queue_watch.py and board_agent.py
    remain stopped"` (:342).

## Rollback (NOT RUN)

Reverse of the cutover, in the order the rollback script runs it: stop the container, turn the flag off, start the
host watchers, Resume, verify. Scripted as `data-tables/ops/_rollback_queue_container.sh`; the numbered steps are the
steps of that script. NOT RUN: the script was never executed. Nothing here was run. `ls data-tables/ops/*rollback*`
shows the siblings: `_rollback_queue_container_fixed.sh` is byte-identical to the script above
(`cmp data-tables/ops/_rollback_queue_container.sh data-tables/ops/_rollback_queue_container_fixed.sh` exits 0),
`_rollback_queue_container_backup.sh` is the 110-line earlier draft, and `rollback_host_watchers.sh` is a different
procedure (it restores the guards' host watchers `queue_watch.py`, `orphan_guard.py`, `tg_relay.py`, not the queue).

1. Preflight, before anything is stopped: `.env` and `docker-compose.yml` exist, `board.agent` is reachable through
   `docker exec ahawr-postgres psql`, and `queue_watch.py` and `board_agent.py` are present in
   `D:\n8n\data-tables\ops` (:111-128).
2. Press Pause in the dashboard and confirm no mission is running (:131-136). NOT RUN: Pause was never pressed.
3. Stop the service: `compose --profile "$COMPOSE_PROFILE" stop ahawr-queue` (:53). NOT RUN: the service was never
   stopped. The script waits until `docker inspect --format '{{.State.Status}}' ahawr-queue` (:41-43) reports the
   container absent, `exited` or `dead` within `STOP_MAX_WAIT_SECONDS=30` (:13), re-checking every
   `STOP_POLL_SECONDS=2` (:14), and starts no host watcher until that is confirmed: `log "BLOCKER: ahawr-queue did not
   stop within ${STOP_MAX_WAIT_SECONDS}s; host watchers were not started"` (:69-70). A `running` row left in
   `board.commands` is marked `failed` with reason `timeout` by the store's stale reaper
   (`expire_stale`, board_ops_guard.py:170-174); submit it again if needed.
4. Turn the flag `queue_container` OFF in the dashboard settings (features_json) before Resume: the script prompts
   `read -r -p "After confirming queue_container is OFF, type y to start host watchers [y/N]"` (:142-147) and stops
   with `ahawr-queue` stopped and the host watchers still stopped if the answer is not `y`. NOT RUN: the flag was
   never turned off.
5. Start the host watchers in the inventory order, `queue_watch.py` first, then `board_agent.py` (:157-158), through
   `Invoke-CimMethod -ClassName Win32_Process -MethodName Create` with
   `CommandLine='$PY_WIN $OPS_WIN\\$script_name'` (:86-90); the `[q]`/`[b]` patterns keep the counting command from
   matching itself (:33-39). A watcher already in the process table is skipped (:81-84), then the script waits for it
   to appear within `LIVENESS_MAX_WAIT_SECONDS=20` (:19), polling every `LIVENESS_POLL_SECONDS=2` (:20). NOT RUN: no
   host watcher was started.
6. Press Resume in the dashboard (:160-165): `echo "In the dashboard http://127.0.0.1:8701, press Resume so the queue
   runs from the host processes."` NOT RUN: Resume was never pressed; without the confirmation the script exits 1
   (:162-165).
7. Verify host recovery with a bound: a `board.agent` heartbeat no older than `AGENT_HEARTBEAT_MAX_AGE_SECONDS=30`
   (:15), polled every `AGENT_HEARTBEAT_POLL_SECONDS=5` (:16, :170-191), and `queue_watch.log` modified after the
   rollback start time recorded in UTC at :150 (`# Record the log timestamp before starting queue_watch, so an old log
   cannot satisfy the check.`). If the log has not moved, the script waits up to `QUEUE_WATCH_LOG_MAX_WAIT_SECONDS=90`
   (:17) polled every `QUEUE_WATCH_LOG_POLL_SECONDS=5` (:18, :194-207), because `queue_watch` writes on its 60 s tick,
   then re-reads the heartbeat (:210-217). There is no `QUEUE_WATCH_STALE_SECONDS` in the script: the bound is the two
   constants above. Success is `log "DONE: host queue is restored; ahawr-queue is stopped; queue_watch.log and
   board.agent are fresh"` (:220), failure `exit 1` with `agent_ok`/`queue_watch_log_ok` in the log (:223-225).
8. Revert `compose-queue.patch` (an operator step, not a script line) only after the host queue is confirmed healthy;
   the script itself leaves it in place: `echo "Rollback complete. Leave the queue Compose service definition and
   volume in place until normal operation is confirmed."` (:221), so the `ahawr-queue-state` volume stays.

## Not moved

Each item stays on the host (or an operator step) and the reason. The snapshot sections below are what the delivered
`ahawr_runner/board_agent/publish.py` publishes as `{"available": false, "reason": ...}` (`UNAVAILABLE_REASONS`,
publish.py:31-43).

| item | reason |
|---|---|
| snapshot section `hardware` | reads GPU tools and `gpu_power_governor.log` on Windows; no container route |
| snapshot sections `docker_vm`, `docker_watchdog` | written by `docker_watchdog.ps1` through PowerShell and WSL `/proc`; host-only |
| snapshot sections `health`, `memory_limits`, `n8n` | need `docker inspect` / `docker ps`; the container has no Docker socket |
| snapshot sections `queue_watch`, `tg_relay` | files in the ops folder and CIM process counts of host processes |
| snapshot sections `hermes_config`, `models`, `mem_guard_events` | no reader wired in the container: published as unavailable (publish.py:31-43) |
| snapshot section `queue` | the container publishes only the age of the last `real_queue.log` event (publish.py:72-79); the rest of the queue state is host data |
| container recreate and restart tiers | stay in the runner's host-actions whitelist and tiers (`recreate ahawr-runner`, `restart n8n` are CONFIRM); the queue only requests them |
| docker probes (`inspect`, `ps`, `info`, `exec` into llama, strata, postgres) | no action or API covers them, no Docker socket |
| `pg_dump` | `ahawr-postgres` is NOT WHITELISTED and the dump is host data |
| missing host-actions whitelist entries: `llama-cpp-server` restart, `enable_thinking.sh`, optional `start` actions | the operator edits the whitelist (`DEFAULT_WHITELIST_DATA`, host_actions.py:103-117); `ahawr-postgres` stays NOT WHITELISTED; the queue service has no Docker socket |
| mission start (`n8n-exec-dt.js`) | no webhook trigger in the workflow; a workflow change needs approval |
| `tg_relay.py` | host process started through `Invoke-CimMethod`; not part of the queue chain |
| the `N8N_API_KEY`, `N8N_BASE_URL` and `DASHBOARD_BOARD_PG_DSN` values | the operator puts them in the host `.env`; the cutover script only checks that the rendered `ahawr-queue` environment has values for those three names (:135-141), never prints them; `QUEUE_PG_DSN` is neither checked nor passed to the service, which reads `DASHBOARD_BOARD_PG_DSN` (doc:807, doc:997-1000) |
| the compose profile `queue` | the service starts only when the operator enables the profile (patch:20; the script sets `COMPOSE_PROFILE=queue`) |
| the image build `docker compose --profile queue build ahawr-queue` | needs docker on the host; a Worker has no docker (see `## Checks`) |

## Checks

Narrow checks after the selection move (T008B), run from `ahawr-runner/`:

- `python -m pytest tests/test_queue_ctl_selection.py -q --no-cov -p no:cacheprovider` (both targets, every case runs twice):
  `56 passed, 1 warning in 1.80s`. Passing ids, one per target:
  `TestNextMission::test_empty_queue_picks_nothing[queue_board-flag_off]` (wrapper, 28 ids) and
  `TestNextMission::test_empty_queue_picks_nothing[queue_ctl.selection-flag_off]` (package, 28 ids).
- `python -m ruff check tests/test_queue_ctl_selection.py`: `All checks passed!`
- `python -m ruff check src/ahawr_runner/queue_ctl`: `All checks passed!`
- `python -m mypy src/ahawr_runner/queue_ctl`: `Success: no issues found in 2 source files`
- Wrapper load: importing `data-tables/ops/queue_board.py` by file path with `importlib.util` printed `loaded next_mission`.

Narrow checks of the `queue_ctl` package (T012B), run from `ahawr-runner/`:

- `python -m pytest tests/test_queue_ctl_selection.py tests/test_queue_ctl_loop.py tests/test_queue_ctl_runtime.py --no-cov -p no:cacheprovider -o addopts=""`:
  `74 passed, 1 warning in 4.10s` (the `-q` summary line is not printed on this host, so `-o addopts=""` was used). Per file:
  selection `56 passed, 1 warning in 2.12s`, loop `4 passed, 1 warning in 1.48s`, runtime `14 passed, 1 warning in 1.51s`.
  The warning is a Starlette `httpx` deprecation in `fastapi/testclient.py`.
- `python -m ruff check src/ahawr_runner/queue_ctl`: `All checks passed!`
- `python -m mypy src/ahawr_runner/queue_ctl`: `Success: no issues found in 6 source files`
- `git diff --check`: exit code 0, no whitespace errors; only `LF will be replaced by CRLF` warnings for files outside this task.

Narrow checks of `board_agent`, `n8n_client.py` and `queue_ctl` (T020), run from `ahawr-runner/`, no code changed:

- `python -m pytest tests/test_board_agent.py tests/test_board_agent_runtime.py tests/test_n8n_client.py tests/test_queue_ctl_patching.py -q --no-cov -p no:cacheprovider`: exit 0.
  The summary line is suppressed on this host (addopts in `pyproject.toml:46` already contain `-q`, so the command runs `-q -q`);
  with `-o addopts=""` the same four files report `132 passed, 23 skipped, 1 warning in 8.03s`. Per file: `test_board_agent.py`
  `107 passed, 23 skipped, 1 warning in 2.49s`, `test_board_agent_runtime.py` `6 passed, 1 warning in 1.50s`,
  `test_n8n_client.py` `8 passed, 1 warning in 1.24s`, `test_queue_ctl_patching.py` `11 passed, 1 warning in 3.97s`.
  All 23 skips are in `test_board_agent.py`: host-mechanism cases skipped for the package target (`host mechanism: the package runs
  queue_ctl, see the package tests below`) and `package only` cases skipped for the host-file target. The warning is the Starlette
  `httpx` deprecation in `fastapi/testclient.py`.
- `python -m ruff check src/ahawr_runner/board_agent src/ahawr_runner/n8n_client.py src/ahawr_runner/queue_ctl`: `All checks passed!`
- `python -m mypy src/ahawr_runner/board_agent src/ahawr_runner/n8n_client.py src/ahawr_runner/queue_ctl`: exit 1,
  `src/ahawr_runner/board_ops_redact.py:124: error: Incompatible types in assignment (expression has type "list[Any]", variable has type "dict[Any, Any]")  [assignment]`,
  `Found 1 error in 1 file (checked 14 source files)`. The error is in a file outside this task's scope, untouched in git and pulled
  in only through mypy's import following; it is pre-existing, not introduced by this task.
- `git diff --check`: exit code 0, no whitespace errors; only `LF will be replaced by CRLF` warnings for files outside this task.

Checks of the compose proposal (T025), run without code changes:

- `git apply --check ahawr-runner/queue/compose-queue.patch` is denied by the agent harness (repo rule: `git apply` is
  denied for agents); the read-only equivalent `patch -p1 --dry-run -i ahawr-runner/queue/compose-queue.patch` ran
  against a copy of the committed compose (`git show HEAD:docker-compose.yml > /tmp/check/docker-compose.yml`): there it
  printed `checking file docker-compose.yml` and exit 0, so the patch applies. On the working `docker-compose.yml` it
  prints `Hunk #1 FAILED at 349 ... 2 out of 2 hunks FAILED`, exit 1, because the `ahawr-queue` block is already applied
  in the working file (see line 1076).
- `python -m pytest tests/test_queue_container_rules.py --no-cov -p no:cacheprovider -o addopts=""` (from `ahawr-runner/`):
  `9 passed, 1 warning in 1.36s`. The warning is the Starlette `httpx` deprecation in `fastapi/testclient.py`.
- Not run: the image build (docker compose --profile queue build ahawr-queue) and docker compose config, because the agent shell has no docker.

Re-run of the compose proposal checks (T022B), no code changed:

- `patch -p1 --dry-run -i ahawr-runner/queue/compose-queue.patch; echo $?` on the working `docker-compose.yml` printed
  `Hunk #1 FAILED at 349`, `Hunk #2 FAILED at 519`, `2 out of 2 hunks FAILED`, exit 1: the block is already in the working
  file (line 1076), so a re-apply cannot succeed. The green run (`checking file docker-compose.yml`, exit 0) was against
  a HEAD copy (`git show HEAD:docker-compose.yml > /tmp/t031f-head/docker-compose.yml`), not the working file.
- `python -m pytest tests/test_queue_container_rules.py -q --no-cov -p no:cacheprovider` (from `ahawr-runner/`): exit 0,
  `.........                                                                [100%]`; the plain summary line is suppressed on this host
  (`pyproject.toml:46` addopts already contain `-q`), so with `-o addopts=""` the same file reports `9 passed, 1 warning in 1.27s`.
  The warning is the Starlette `httpx` deprecation in `fastapi/testclient.py`.
- NOT RUN: the image build (`docker compose --profile queue build ahawr-queue`) and `docker compose config`. `command -v docker`
  and `command -v docker-compose` both print `no docker binary`, so the agent shell has no docker and neither can be run here.

Regression pass over the touched areas (T025), run from `ahawr-runner/`, no code changed:

- `python -m pytest tests/test_queue_ctl_selection.py tests/test_queue_ctl_loop.py tests/test_queue_ctl_runtime.py
  tests/test_queue_ctl_patching.py tests/test_n8n_client.py tests/test_board_agent.py tests/test_board_agent_runtime.py
  tests/test_queue_container_rules.py tests/test_features_config.py -o addopts="" --no-cov -p no:cacheprovider`: exit 0,
  `245 passed, 23 skipped, 1 warning in 17.13s`. The 23 skips are the host-mechanism and `package only` cases of
  `test_board_agent.py`; the warning is the Starlette `httpx` deprecation in `fastapi/testclient.py`.
- `python -m pytest tests/test_queue_ctl_runner_api.py tests/test_board_agent_publish.py -o addopts="" --no-cov -p no:cacheprovider`:
  exit 0, `8 passed, 1 warning in 2.08s`.
- `python -m pytest tests/test_host_actions.py tests/test_host_actions_api.py tests/test_host_actions_worker.py
  tests/test_host_actions_dashboard.py tests/test_dashboard_host_actions.py tests/test_host_bridge.py tests/test_queue_board.py
  -o addopts="" --no-cov -p no:cacheprovider`: exit 0, `209 passed, 1 warning in 68.84s`.
- `python -m pytest tests/test_board_api.py -o addopts="" --no-cov -p no:cacheprovider`: exit 1,
  `3 failed, 157 passed, 1 warning in 53.32s`:
  `FAILED tests/test_board_api.py::TestUnavailableStore::test_status_is_503_with_no_dsn[asyncio]` -> `assert 200 == 503`,
  `FAILED tests/test_board_api.py::TestUnavailableStore::test_missions_is_503_when_unavailable[asyncio]` -> `assert 200 == 503`,
  `FAILED tests/test_board_api.py::TestErrorMapping::test_store_unavailable_is_503_on_the_stats_routes[asyncio]` -> `assert 404 == 503`.
  The same three tests with `env -u DASHBOARD_BOARD_PG_DSN` give `3 passed, 1 warning in 2.38s` (exit 0): on this host the DSN is set,
  so `get_board_store` (`src/ahawr_runner/board_pg.py:1880`) returns the live Pg store instead of the unavailable stub the tests
  expect. Not caused by this task: `git diff` shows only 7 added lines in `tests/test_board_api.py`
  (`test_list_missions_brief_drops_the_long_texts`, line 92).
- `python -m ruff check src/ahawr_runner/queue_ctl src/ahawr_runner/board_agent src/ahawr_runner/n8n_client.py
  tests/test_queue_ctl_selection.py tests/test_queue_ctl_loop.py tests/test_queue_ctl_runtime.py tests/test_queue_ctl_patching.py
  tests/test_queue_ctl_runner_api.py tests/test_n8n_client.py tests/test_board_agent.py tests/test_board_agent_runtime.py
  tests/test_board_agent_publish.py tests/test_queue_container_rules.py tests/test_queue_board.py tests/test_host_bridge.py`:
  `All checks passed!` (exit 0).
- `python -m ruff check tests/test_features_config.py tests/test_board_api.py tests/test_host_actions.py
  tests/test_host_actions_api.py tests/test_host_actions_worker.py tests/test_host_actions_dashboard.py
  tests/test_dashboard_host_actions.py`: exit 1, `Found 7 errors`, all E501 in `tests/test_board_api.py` at lines 207, 356, 369,
  535, 836, 1090, 1723 - all outside the added block, so pre-existing on this host.
- `python -m mypy src/ahawr_runner/queue_ctl src/ahawr_runner/board_agent src/ahawr_runner/n8n_client.py`: exit 1,
  `src/ahawr_runner/board_ops_redact.py:124: error: Incompatible types in assignment (expression has type "list[Any]", variable has type "dict[Any, Any]")  [assignment]`,
  `Found 1 error in 1 file (checked 14 source files)`. No error in a queue-container file; the one error is pulled in by mypy's
  import following and is pre-existing.
- `python -m mypy` on the queue-container test files (11 files): exit 1, `Found 9 errors in 4 files (checked 11 source files)`:
  `test_queue_board.py:416`, `:432`, `:436`; `test_board_agent.py:339`; `test_board_agent_runtime.py:68`, `:68`, `:77`, `:104`;
  `test_queue_ctl_runtime.py:85`. None of them is in code this task touched.
- `python -m mypy tests/test_features_config.py tests/test_board_api.py tests/test_host_actions.py
  tests/test_host_actions_api.py tests/test_host_actions_worker.py tests/test_host_actions_dashboard.py
  tests/test_dashboard_host_actions.py tests/test_host_bridge.py`: exit 1, `Found 169 errors in 3 files (checked 8 source files)`:
  165 in `tests/test_board_api.py`, 5 in `tests/test_host_actions.py` and `tests/test_host_actions_api.py`, 0 in
  `tests/test_features_config.py` and `tests/test_host_bridge.py`.
- `git diff --check`: exit 0, no whitespace errors; only `LF will be replaced by CRLF` warnings.
- NOT RUN: the image build (`docker compose --profile queue build ahawr-queue`), `docker compose config` / `docker compose up`
  and the live cutover (`data-tables/ops/_cutover_queue_container.sh`) - the agent shell has no docker (`command -v docker` and
  `command -v docker-compose` both print `no docker binary`). `node --test` was not run either: no `.js` file is changed by this task.

## Agent loop and entry point (T017E)

`python -m ahawr_runner.board_agent` (`board_agent/__main__.py`) is the entry point of the board agent. Behind the `queue_container`
flag, read from `QUEUE_FEATURES_JSON` like `queue_ctl`: with the flag OFF it logs one line and exits 0 before any database or
network call.

- Loop: `run_loop` makes at most `MAX_POLLS` polls (8640, one day at `POLL_SECONDS` = 10 s) and waits `POLL_SECONDS` between them
  on a stop event. Each poll calls `run_tick`: heartbeat, claim of at most one command (`MAX_COMMANDS_PER_TICK` = 1; a command that
  waits for a task boundary stays pending, so no second command starts), queue-log publish. Five failed polls in a row exit 1.
- Exit: SIGTERM sets the stop event; the loop ends after the current poll and `QUEUE.stop()` ends the `queue_ctl` child.
- Commands run through `commands.py`; those that need a container go through `host_bridge.py` to `POST /v1/host-actions`.
- Snapshot: no collector exists yet, so `run_tick` is called without one (the shortcut noted in `commands.run_tick`).

**How `queue_ctl` and `board_agent` run in one service: the service supervises ONE process, `python -m ahawr_runner.board_agent`.**
That process starts `python -m ahawr_runner.queue_ctl` as its own child through `QueueChild` (`commands.py`): `resume` and
`restart_queue` start it; `stop_mission`, `pause_at_boundary` and the agent's exit stop it. The supervisor must NOT start `queue_ctl`
separately, or two controllers would run. The child is a separate process (not a second loop in the agent), because:

- it has its own session and process group, so a stop signals a real group and cannot hang inside the agent's own loop;
- a crash or a stuck database call in one does not stop the other;
- SIGTERM semantics differ: `queue_ctl` stops at the next mission boundary, the agent after the current poll.

**Bound and missions.** When `MAX_POLLS` is reached and `queue_ctl` is alive, the agent does not kill a mission in progress: it keeps
polling and calls `QUEUE.stop_at_boundary()` on each poll until it returns True, for at most `MAX_BOUNDARY_WAIT_POLLS`
(`PAUSE_DEADLINE_SECONDS // POLL_SECONDS`) polls. Only SIGTERM and the error exit stop the queue at once with `QUEUE.stop()`.

## Full queue in the container (QUEUE_N8N_LAUNCH=1)

With the flag on (default off) `queue_ctl` does what `real_queue_board.sh` does on the host:

- before a launch: enables the mission, sets its attempts, makes sure its Live State row exists, runs the patches
  of `data-tables/ops/launch_steps.json` on the exported workflows, publishes them and the sub-workflows they call
  (a webhook execution calls published sub-workflows only), and starts the mission through the dispatch webhook;
- waits until no execution runs, relaunches an interrupted mission (at most 15 runs, 4 without progress),
  removes a completed mission from the queue, spends a failed retry, stops after two failures in a row,
  relaunches a runner timeout at most twice;
- an execution that is already running is waited for, never started a second time;
- sends its notices through the n8n alert webhook and writes `/state/queue.log`, which the Control tab shows;
- after a container restart it goes on if the last command was Resume.

The dispatch webhook and its n8n credential are made by the container itself: `scripts/setup_env.py` generates
`QUEUE_N8N_WEBHOOK_TOKEN`, the first launch stores it in n8n through the public API and remembers the credential id
in `/state` (a changed token gets a new credential).

`data-tables/ops/launch_steps.json` is optional (an install without operator patches has none):
`{"workflow_id"?, "webhook_credential_id"?, "steps", "run_manager_steps"}`; a step is
`{"file", "before"?, "after"?, "out_flag"?, "out_dir"?}`, arguments may hold `{mission}`, `{qa_mode}`, `{qa_agent}`.
Without a `workflow_id` the workflow is found by its name (`QUEUE_N8N_WORKFLOW_NAME`, default `AHAWR Workflow`).

Turn-on after the installation steps of the README, with no other queue running:

1. Create an API key in n8n (Settings, n8n API) and put it into `.env` as `N8N_API_KEY`; set `QUEUE_N8N_LAUNCH=1` and `DASHBOARD_OPS_TAB=1`.
   `AHAWR_ALERT_WEBHOOK_PATH` is optional (notices).
2. `docker compose --profile queue up -d ahawr-queue`, then press Resume on the Control tab.

An install whose `DASHBOARD_BOARD_PG_DSN` is a restricted role (not the database owner) also needs INSERT on
`board.queue_log` and `board.host_snapshot` with their sequences, SELECT on `public.data_table`, and SELECT, INSERT
on the Live State table.

Still on the host in the reference setup: `docker_watchdog.ps1`, the Telegram relay and the llama probes of
`queue_watch.py`.
