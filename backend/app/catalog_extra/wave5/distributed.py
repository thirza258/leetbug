"""Ten distributed systems, consensus, caching, and state synchronization exercises."""
from functools import partial

from ..common import make

pb = partial(make, "business")
psd = partial(make, "system_design")
pe = partial(make, "edge")
pr = partial(make, "runtime")
pl = partial(make, "logic")

PROBLEMS = [
    psd("cache-stampede-xfetch", "Probabilistic cache refresh inverts recomputation trigger",
        "An implementation of the XFetch probabilistic early cache expiration algorithm inverts the delta comparison, preventing early background refreshes and allowing cache stampedes.",
        "Input contains cached entry 'value', 'expiry' epoch, 'delta' (seconds required to recompute), 'beta' multiplier (> 0), 'now' current epoch, and pseudorandom float 'rng' (0 < rng <= 1). Under XFetch, recompute early if `delta * beta * (-math.log(rng)) >= (expiry - now)`. If triggered, return {'recompute': True, 'reason': 'xfetch_early_refresh'}; otherwise return {'recompute': False, 'value': value}.",
        '''
        import math

        def solve(data):
            value = data["value"]
            expiry = data["expiry"]
            delta = data["delta"]
            beta = data["beta"]
            now = data["now"]
            rng = data["rng"]

            time_left = expiry - now
            probabilistic_threshold = delta * beta * (-math.log(rng))

            if probabilistic_threshold >= time_left:
                return {"recompute": True, "reason": "xfetch_early_refresh"}
            return {"recompute": False, "value": value}
        ''', ('if probabilistic_threshold >= time_left:', 'if probabilistic_threshold < time_left:'),
        [
            ({"value": "cached_report", "expiry": 100, "delta": 10, "beta": 1.0, "now": 95, "rng": 0.5},
             {"recompute": True, "reason": "xfetch_early_refresh"}),
            ({"value": "cached_report", "expiry": 1000, "delta": 1, "beta": 1.0, "now": 100, "rng": 0.5},
             {"recompute": False, "value": "cached_report"}),
            ({"value": "item", "expiry": 50, "delta": 5, "beta": 1.5, "now": 48, "rng": 0.2},
             {"recompute": True, "reason": "xfetch_early_refresh"}),
            ({"value": "fresh_data", "expiry": 200, "delta": 2, "beta": 1.0, "now": 50, "rng": 0.9},
             {"recompute": False, "value": "fresh_data"}),
            ({"value": "expired_item", "expiry": 100, "delta": 5, "beta": 1.0, "now": 101, "rng": 0.5},
             {"recompute": True, "reason": "xfetch_early_refresh"}),
        ],
        ["How does the XFetch algorithm prevent thundering herd cache stampedes?",
         "XFetch probabilistically recomputes a cached item before TTL expiry, with probability rising as remaining time nears compute cost.",
         "Recompute when delta * beta * (-math.log(rng)) is greater than or equal to the remaining time."],
        ["caching", "xfetch", "algorithms", "thundering-herd"], "hard"),

    psd("event-sourcing-snapshot-replay", "Event sourcing snapshot restoration replays duplicate event",
        "An event store restores aggregate state from a snapshot at version V, but replays subsequent events using greater-than-or-equal instead of strictly greater, reapplying the snapshot event.",
        "Input contains 'snapshot' with 'version' and 'balance', and 'events' with 'version', 'type' ('deposit' or 'withdraw'), 'amount'. Restore state starting from snapshot.balance, and apply only events where `event.version > snapshot.version` in order. Return {'final_version': int, 'final_balance': int, 'applied_events': int}.",
        '''
        def solve(data):
            snapshot = data["snapshot"]
            balance = snapshot["balance"]
            curr_version = snapshot["version"]
            applied = 0

            for ev in data.get("events", []):
                if ev["version"] > snapshot["version"]:
                    if ev["type"] == "deposit":
                        balance += ev["amount"]
                    elif ev["type"] == "withdraw":
                        balance -= ev["amount"]
                    curr_version = ev["version"]
                    applied += 1

            return {
                "final_version": curr_version,
                "final_balance": balance,
                "applied_events": applied,
            }
        ''', ('if ev["version"] > snapshot["version"]:', 'if ev["version"] >= snapshot["version"]:'),
        [
            ({"snapshot": {"version": 5, "balance": 100}, "events": [{"version": 5, "type": "deposit", "amount": 50}, {"version": 6, "type": "deposit", "amount": 25}]},
             {"final_version": 6, "final_balance": 125, "applied_events": 1}),
            ({"snapshot": {"version": 1, "balance": 50}, "events": [{"version": 2, "type": "withdraw", "amount": 20}]},
             {"final_version": 2, "final_balance": 30, "applied_events": 1}),
            ({"snapshot": {"version": 10, "balance": 200}, "events": [{"version": 10, "type": "deposit", "amount": 100}]},
             {"final_version": 10, "final_balance": 200, "applied_events": 0}),
            ({"snapshot": {"version": 0, "balance": 0}, "events": [{"version": 1, "type": "deposit", "amount": 100}, {"version": 2, "type": "deposit", "amount": 100}]},
             {"final_version": 2, "final_balance": 200, "applied_events": 2}),
            ({"snapshot": {"version": 3, "balance": 40}, "events": []},
             {"final_version": 3, "final_balance": 40, "applied_events": 0}),
        ],
        ["Which events must be replayed after restoring state from a versioned snapshot?",
         "The snapshot already incorporates all changes up to and including snapshot.version.",
         "Filter the event journal strictly for version > snapshot.version to prevent double-applying events."],
        ["event-sourcing", "snapshots", "off-by-one", "state-machine"], "medium"),

    pl("sliding-window-subwindow-overlap", "Sliding window rate limiter double counts boundary bucket",
       "A sliding window counter calculates traffic by adding the current window count to a pro-rated fraction of the previous window, but includes the current window count inside the previous window multiplier.",
       "Input contains 'window_size', 'limit', 'now' timestamp, 'prev_window_count', and 'curr_window_count'. The fraction of the previous window to include is `(1.0 - (now % window_size) / window_size)`. Total estimated requests is `round(fraction * prev_window_count) + curr_window_count`. If total requests < limit, allow (True); else reject (False). Return {'estimated_count': int, 'allowed': bool}.",
       '''
       def solve(data):
           window_size = float(data["window_size"])
           limit = data["limit"]
           now = float(data["now"])
           prev_count = data["prev_window_count"]
           curr_count = data["curr_window_count"]

           elapsed_in_curr = now % window_size
           fraction = 1.0 - (elapsed_in_curr / window_size)
           estimated = round(fraction * prev_count) + curr_count
           allowed = estimated < limit

           return {"estimated_count": estimated, "allowed": allowed}
       ''', ('estimated = round(fraction * prev_count) + curr_count', 'estimated = round(fraction * (prev_count + curr_count))'),
       [
           ({"window_size": 60, "limit": 100, "now": 15, "prev_window_count": 80, "curr_window_count": 30},
            {"estimated_count": 90, "allowed": True}),
           ({"window_size": 60, "limit": 100, "now": 30, "prev_window_count": 100, "curr_window_count": 60},
            {"estimated_count": 110, "allowed": False}),
           ({"window_size": 10, "limit": 50, "now": 0, "prev_window_count": 40, "curr_window_count": 5},
            {"estimated_count": 45, "allowed": True}),
           ({"window_size": 100, "limit": 20, "now": 99, "prev_window_count": 100, "curr_window_count": 19},
            {"estimated_count": 20, "allowed": False}),
           ({"window_size": 50, "limit": 10, "now": 25, "prev_window_count": 0, "curr_window_count": 5},
            {"estimated_count": 5, "allowed": True}),
        ],
        ["How does sliding window counter approximation weight the previous window?",
         "The previous window's contribution decays with elapsed time in the current window, while current window counts apply in full.",
         "Apply the decay fraction only to prev_window_count, and add curr_window_count directly."],
        ["rate-limiting", "sliding-window", "off-by-one", "metrics"], "medium"),

    psd("consistent-hash-skew", "Consistent hash ring collision without vnode separator",
        "A consistent hash ring generates virtual node keys using unseparated string concatenation, creating hash collisions between distinct node IDs and causing load skew.",
        "Input contains a list of physical 'nodes' and 'vnodes_per_node'. Generate each virtual node token as `f'{node}#vn{i}'` (0 <= i < vnodes_per_node). Hash each token using standard crc32 checksum `zlib.crc32(token.encode('utf-8'))`. Map incoming 'keys' to the first node whose token hash is >= key_hash (wrapping around to the first token if none is >=). Return {'node_assignments': {key: node}, 'unique_vnode_count': int}.",
        '''
        import zlib

        def solve(data):
            ring = []
            for node in data["nodes"]:
                for i in range(data["vnodes_per_node"]):
                    vnode_key = f"{node}#vn{i}"
                    pos = zlib.crc32(vnode_key.encode("utf-8"))
                    ring.append((pos, node))

            ring.sort(key=lambda x: x[0])
            unique_vnodes = len(ring)

            assignments = {}
            for k in data.get("keys", []):
                k_pos = zlib.crc32(k.encode("utf-8"))
                chosen_node = ring[0][1]
                for pos, node in ring:
                    if pos >= k_pos:
                        chosen_node = node
                        break
                assignments[k] = chosen_node

            return {
                "node_assignments": assignments,
                "unique_vnode_count": unique_vnodes,
            }
        ''', ('vnode_key = f"{node}#vn{i}"', 'vnode_key = f"{node}"'),
        [
            ({"nodes": ["node1", "node"], "vnodes_per_node": 2, "keys": ["itemA", "itemB"]},
             {"node_assignments": {"itemA": "node", "itemB": "node1"}, "unique_vnode_count": 4}),
            ({"nodes": ["srvA"], "vnodes_per_node": 3, "keys": ["k1"]},
             {"node_assignments": {"k1": "srvA"}, "unique_vnode_count": 3}),
            ({"nodes": ["alpha", "beta"], "vnodes_per_node": 1, "keys": ["x"]},
             {"node_assignments": {"x": "alpha"}, "unique_vnode_count": 2}),
            ({"nodes": ["n1", "n2", "n3"], "vnodes_per_node": 2, "keys": ["test1", "test2", "test3"]},
             {"node_assignments": {"test1": "n2", "test2": "n1", "test3": "n2"}, "unique_vnode_count": 6}),
            ({"nodes": ["single"], "vnodes_per_node": 1, "keys": []},
             {"node_assignments": {}, "unique_vnode_count": 1}),
        ],
        ["Why does naive string concatenation cause collisions in hash rings?",
         "Without a distinct separator, node 'node1' with vnode 0 and 'node' with vnode 10 both produce 'node10'.",
         "Format virtual node identifiers with a delimiter such as f'{node}#vn{i}'."],
        ["consistent-hashing", "distributed-systems", "algorithms", "hash-ring"], "medium"),

    pb("idempotent-dedup-eviction", "Deduplication cache evicts in-flight locks",
       "An idempotency layer assigns a fixed short TTL to lock keys on creation, allowing long-running requests to be duplicated when the lock expires before completion.",
       "Input contains 'requests' with 'request_id', 'dedup_key', 'start_time', 'duration', 'result'. An idempotency store tracks 'status' ('processing' or 'completed'), 'expires_at', and 'result'. When a request arrives, check the store: if unexpired and processing, outcome is 'in_flight_rejected'; if unexpired and completed, outcome is 'deduplicated'. If expired or missing, outcome is 'accepted' and store status='processing' with expires_at = start_time + duration. Upon completion at start_time + duration, update store status='completed' with TTL = 3600. Return {'outcomes': {request_id: 'accepted' | 'deduplicated' | 'in_flight_rejected'}}.",
       '''
       def solve(data):
           events = []
           for req in data["requests"]:
               events.append((req["start_time"], 1, "arrive", req))
               events.append((req["start_time"] + req["duration"], 0, "finish", req))
           events.sort(key=lambda x: (x[0], x[1]))

           store = {}
           outcomes = {}

           for t, prio, etype, req in events:
               key = req["dedup_key"]
               rid = req["request_id"]
               if etype == "finish":
                   if store.get(key, {}).get("status") == "processing":
                       store[key] = {"status": "completed", "expires_at": t + 3600, "result": req.get("result")}
               elif etype == "arrive":
                   entry = store.get(key)
                   if entry is not None and entry["expires_at"] > t:
                       if entry["status"] == "processing":
                           outcomes[rid] = "in_flight_rejected"
                       else:
                           outcomes[rid] = "deduplicated"
                   else:
                       store[key] = {"status": "processing", "expires_at": t + req["duration"], "result": None}
                       outcomes[rid] = "accepted"

           return {"outcomes": outcomes}
       ''', ('store[key] = {"status": "processing", "expires_at": t + req["duration"], "result": None}', 'store[key] = {"status": "processing", "expires_at": t + 1, "result": None}'),
       [
           ({"requests": [{"request_id": "r1", "dedup_key": "ord_1", "start_time": 0, "duration": 5, "result": "ok"},
                          {"request_id": "r2", "dedup_key": "ord_1", "start_time": 2, "duration": 5, "result": "ok"}]},
            {"outcomes": {"r1": "accepted", "r2": "in_flight_rejected"}}),
           ({"requests": [{"request_id": "r1", "dedup_key": "ord_2", "start_time": 0, "duration": 1, "result": "ok"},
                          {"request_id": "r2", "dedup_key": "ord_2", "start_time": 10, "duration": 1, "result": "ok"}]},
            {"outcomes": {"r1": "accepted", "r2": "deduplicated"}}),
           ({"requests": [{"request_id": "a", "dedup_key": "k1", "start_time": 0, "duration": 2, "result": "x"},
                          {"request_id": "b", "dedup_key": "k2", "start_time": 1, "duration": 2, "result": "y"}]},
            {"outcomes": {"a": "accepted", "b": "accepted"}}),
           ({"requests": [{"request_id": "m1", "dedup_key": "k3", "start_time": 0, "duration": 10, "result": "ok"},
                          {"request_id": "m2", "dedup_key": "k3", "start_time": 4000, "duration": 1, "result": "ok"}]},
            {"outcomes": {"m1": "accepted", "m2": "accepted"}}),
           ({"requests": []},
            {"outcomes": {}}),
       ],
       ["How long should an in-flight idempotency lock remain active?",
        "Setting a fixed short lock expiration causes long-running requests to lose their lock before completion.",
        "Ensure the in-flight lock extends for the full processing duration before transitioning to a completed record."],
       ["idempotency", "caching", "race-condition", "ttl"], "medium"),

    psd("two-phase-commit-abort-inconsistency", "2PC coordinator aborts prepared transaction after commit decision",
        "A 2PC coordinator experiencing crash recovery re-evaluates transactions where all participants voted PREPARED and recorded COMMIT in the log, but erroneously aborts them if any acknowledgement was delayed.",
        "Input.transactions is a list of 2PC transactions with 'tx_id', 'votes' ({participant: 'prepared' | 'aborted'}), 'wal_decision' ('commit' | 'abort' | None). If wal_decision is already 'commit', the coordinator recovery must re-issue 'commit'. If wal_decision is None, coordinator commits only if all votes are 'prepared'; otherwise aborts. Return {'final_decisions': {tx_id: 'commit' | 'abort'}}.",
        '''
        def solve(data):
            decisions = {}

            for tx in data["transactions"]:
                tid = tx["tx_id"]
                logged = tx.get("wal_decision")
                votes = tx.get("votes", {})

                if logged == "commit":
                    decisions[tid] = "commit"
                elif logged == "abort":
                    decisions[tid] = "abort"
                else:
                    if votes and all(v == "prepared" for v in votes.values()):
                        decisions[tid] = "commit"
                    else:
                        decisions[tid] = "abort"

            return {"final_decisions": decisions}
        ''', ('logged == "commit"', 'False and logged == "commit"'),
        [
            ({"transactions": [{"tx_id": "tx1", "wal_decision": "commit", "votes": {"p1": "prepared", "p2": "timeout"}}]},
             {"final_decisions": {"tx1": "commit"}}),
            ({"transactions": [{"tx_id": "tx2", "wal_decision": None, "votes": {"p1": "prepared", "p2": "aborted"}}]},
             {"final_decisions": {"tx2": "abort"}}),
            ({"transactions": [{"tx_id": "tx3", "wal_decision": "abort", "votes": {"p1": "aborted"}}]},
             {"final_decisions": {"tx3": "abort"}}),
            ({"transactions": [{"tx_id": "tx4", "wal_decision": None, "votes": {"a": "prepared", "b": "prepared"}}]},
             {"final_decisions": {"tx4": "commit"}}),
            ({"transactions": []},
             {"final_decisions": {}}),
        ],
        ["What is the coordinator's obligation upon recovering from a crash in 2PC?",
         "Once the coordinator has written a COMMIT decision to the WAL, the transaction is committed for all time.",
         "Recovery must replay the logged COMMIT decision and never abort a transaction that already reached consensus."],
        ["2pc", "distributed-transactions", "consensus", "crash-recovery"], "hard"),

    pl("raft-log-overwrite-invariant", "Raft follower truncates uncommitted log entries indiscriminately",
       "A Raft consensus follower receiving an AppendEntries RPC deletes entries from its log even when they already match the leader's term, losing verified log history.",
       "Input contains 'current_log' with entries having 'index' and 'term'. Input 'rpc' has 'prev_log_index', 'prev_log_term', and 'entries'. The follower first checks if current_log has an entry at prev_log_index with matching prev_log_term (if prev_log_index > 0). If match fails, return {'success': False, 'log_length': len(current_log), 'terms': [e['term'] for e in current_log]}. If match succeeds, inspect new entries: if an existing entry conflicts with a new entry (same index but different term), truncate the log from that conflict onward. Then append any new entries not already in the log. Return {'success': True, 'log_length': len(updated_log), 'terms': [e['term'] for e in updated_log]}.",
       '''
       def solve(data):
           log = list(data["current_log"])
           rpc = data["rpc"]
           prev_idx = rpc["prev_log_index"]
           prev_term = rpc["prev_log_term"]
           new_entries = rpc["entries"]

           if prev_idx > 0:
               if len(log) < prev_idx or log[prev_idx - 1]["term"] != prev_term:
                   return {"success": False, "log_length": len(log), "terms": [e["term"] for e in log]}

           for entry in new_entries:
               idx = entry["index"]
               if idx <= len(log):
                   if log[idx - 1]["term"] != entry["term"]:
                       log = log[:idx - 1]
                       log.append(entry)
               else:
                   log.append(entry)

           return {
               "success": True,
               "log_length": len(log),
               "terms": [e["term"] for e in log],
           }
       ''', ('log[idx - 1]["term"] != entry["term"]', 'True'),
       [
           ({"current_log": [{"index": 1, "term": 1}, {"index": 2, "term": 1}, {"index": 3, "term": 1}],
             "rpc": {"prev_log_index": 1, "prev_log_term": 1, "entries": [{"index": 2, "term": 1}]}},
            {"success": True, "log_length": 3, "terms": [1, 1, 1]}),
           ({"current_log": [{"index": 1, "term": 1}, {"index": 2, "term": 1}, {"index": 3, "term": 1}],
             "rpc": {"prev_log_index": 1, "prev_log_term": 1, "entries": [{"index": 2, "term": 2}]}},
            {"success": True, "log_length": 2, "terms": [1, 2]}),
           ({"current_log": [{"index": 1, "term": 1}],
             "rpc": {"prev_log_index": 2, "prev_log_term": 1, "entries": [{"index": 3, "term": 1}]}},
            {"success": False, "log_length": 1, "terms": [1]}),
           ({"current_log": [{"index": 1, "term": 1}, {"index": 2, "term": 1}],
             "rpc": {"prev_log_index": 0, "prev_log_term": 0, "entries": [{"index": 1, "term": 1}, {"index": 2, "term": 1}]}},
            {"success": True, "log_length": 2, "terms": [1, 1]}),
           ({"current_log": [],
             "rpc": {"prev_log_index": 0, "prev_log_term": 0, "entries": [{"index": 1, "term": 1}]}},
            {"success": True, "log_length": 1, "terms": [1]}),
       ],
       ["Under what condition must a Raft follower truncate its log during AppendEntries?",
        "A follower must not truncate matching log entries; doing so during duplicate RPCs deletes verified history.",
        "Truncate existing entries only if a conflict is found where an existing entry has the same index but a different term."],
       ["raft", "consensus", "distributed-systems", "algorithms"], "hard"),

    pr("db-connection-leak-on-abort", "Database transaction pool leaks connection on rollback error",
       "A database transaction helper catches errors and calls connection rollback, but fails to return the connection to the pool if rollback itself raises a socket error.",
       "Input.pool_size is available pooled connections. Input.operations is a list of db tasks with 'id', 'fail_query' boolean, and 'fail_rollback' boolean. The runner acquires a connection. If query succeeds, commit and release. If query fails, attempt rollback; if rollback fails, disconnect/reset. In all circumstances, release connection back to the pool. Return {'available_connections': int, 'completed': [str], 'rolled_back': [str], 'errored': [str]}.",
       '''
       def solve(data):
           pool_size = data["pool_size"]
           available = pool_size
           completed = []
           rolled_back = []
           errored = []

           for op in data["operations"]:
               oid = op["id"]
               if available <= 0:
                   errored.append(oid)
                   continue
               available -= 1
               try:
                   if op.get("fail_query", False):
                       try:
                           if op.get("fail_rollback", False):
                               raise ConnectionResetError("Broken pipe during rollback")
                           rolled_back.append(oid)
                       except ConnectionResetError:
                           errored.append(oid)
                   else:
                       completed.append(oid)
               finally:
                   available += 1

           return {
               "available_connections": available,
               "completed": completed,
               "rolled_back": rolled_back,
               "errored": errored,
           }
       ''', ('available += 1', 'if not op.get("fail_rollback", False): available += 1'),
       [
           ({"pool_size": 2, "operations": [{"id": "q1", "fail_query": True, "fail_rollback": True}, {"id": "q2", "fail_query": False}]},
            {"available_connections": 2, "completed": ["q2"], "rolled_back": [], "errored": ["q1"]}),
           ({"pool_size": 1, "operations": [{"id": "q3", "fail_query": True, "fail_rollback": False}, {"id": "q4", "fail_query": False}]},
            {"available_connections": 1, "completed": ["q4"], "rolled_back": ["q3"], "errored": []}),
           ({"pool_size": 1, "operations": [{"id": "a", "fail_query": False}]},
            {"available_connections": 1, "completed": ["a"], "rolled_back": [], "errored": []}),
           ({"pool_size": 3, "operations": [{"id": "x1", "fail_query": True, "fail_rollback": True}, {"id": "x2", "fail_query": True, "fail_rollback": True}, {"id": "x3", "fail_query": False}]},
            {"available_connections": 3, "completed": ["x3"], "rolled_back": [], "errored": ["x1", "x2"]}),
           ({"pool_size": 2, "operations": []},
            {"available_connections": 2, "completed": [], "rolled_back": [], "errored": []}),
       ],
       ["What happens to pooled database connections when rollback fails?",
        "If an exception occurs during rollback and cleanup is not in a finally block, the connection is never released.",
        "Wrap the entire transaction execution and rollback handling in an outer try/finally to guarantee pool release."],
       ["database", "connection-pool", "resource-leak", "exception-handling"], "medium"),

    pe("monotonic-clock-order-drift", "Wall clock NTP adjustment produces negative latency",
       "An APM performance tracer measures span durations with wall clock timestamps instead of monotonic time, producing negative latencies when NTP synchronizes time backwards.",
       "Input contains 'spans' with 'id', 'start_wall', 'end_wall', 'start_mono', 'end_mono'. Compute each span's duration using monotonic timestamps `max(0.0, end_mono - start_mono)` rounded to 3 decimal places. Calculate total duration and max duration. Return {'spans': {id: duration}, 'total_duration': float, 'max_duration': float}.",
       '''
       def solve(data):
           durations = {}
           total_dur = 0.0
           max_dur = 0.0

           for span in data["spans"]:
               sid = span["id"]
               dur = round(max(0.0, span["end_mono"] - span["start_mono"]), 3)
               durations[sid] = dur
               total_dur += dur
               if dur > max_dur:
                   max_dur = dur

           return {
               "spans": durations,
               "total_duration": round(total_dur, 3),
               "max_duration": round(max_dur, 3),
           }
       ''', ('dur = round(max(0.0, span["end_mono"] - span["start_mono"]), 3)', 'dur = round(span["end_wall"] - span["start_wall"], 3)'),
       [
           ({"spans": [{"id": "s1", "start_wall": 100.5, "end_wall": 100.2, "start_mono": 10.0, "end_mono": 10.4}]},
            {"spans": {"s1": 0.4}, "total_duration": 0.4, "max_duration": 0.4}),
           ({"spans": [{"id": "s2", "start_wall": 50.0, "end_wall": 52.0, "start_mono": 1.0, "end_mono": 3.0}]},
            {"spans": {"s2": 2.0}, "total_duration": 2.0, "max_duration": 2.0}),
           ({"spans": [{"id": "a", "start_wall": 10.0, "end_wall": 9.0, "start_mono": 5.0, "end_mono": 5.1},
                       {"id": "b", "start_wall": 20.0, "end_wall": 20.5, "start_mono": 6.0, "end_mono": 6.5}]},
            {"spans": {"a": 0.1, "b": 0.5}, "total_duration": 0.6, "max_duration": 0.5}),
           ({"spans": [{"id": "zero", "start_wall": 1.0, "end_wall": 1.0, "start_mono": 2.0, "end_mono": 2.0}]},
            {"spans": {"zero": 0.0}, "total_duration": 0.0, "max_duration": 0.0}),
           ({"spans": []},
            {"spans": {}, "total_duration": 0.0, "max_duration": 0.0}),
       ],
       ["Why should elapsed execution time never be computed using wall-clock time?",
        "NTP step adjustments and leap seconds can shift wall clocks backwards, creating negative durations and skewed p99 metrics.",
        "Always use monotonic clocks to measure intervals and elapsed execution time."],
       ["time-handling", "monotonic-clock", "ntp", "metrics"], "medium"),

    pr("sliding-log-gc-leak", "Sliding log rate limiter memory leak without eviction",
       "A sliding log rate limiter appends timestamps to user logs on each request, but fails to prune expired timestamps, causing memory to grow indefinitely.",
       "Input contains 'window_size', 'limit', and a list of requests with 'user', 'timestamp'. For each request, prune all stored timestamps <= `timestamp - window_size`. If remaining timestamps < limit, record the new timestamp and allow the request (True); else reject (False). Return {'allowed': [bool], 'active_logs_count': {user: count}}.",
       '''
       def solve(data):
           window = data["window_size"]
           limit = data["limit"]
           logs = {}
           allowed = []

           for req in data["requests"]:
               user = req["user"]
               t = req["timestamp"]
               cutoff = t - window
               active = [ts for ts in logs.get(user, []) if ts > cutoff]
               if len(active) < limit:
                   active.append(t)
                   allowed.append(True)
               else:
                   allowed.append(False)
               logs[user] = active

           return {
               "allowed": allowed,
               "active_logs_count": {u: len(ts_list) for u, ts_list in sorted(logs.items())},
           }
       ''', ('logs[user] = active', 'logs[user] = logs.get(user, []) + ([t] if len(active) < limit else [])'),
       [
           ({"window_size": 10, "limit": 2, "requests": [{"user": "u1", "timestamp": 1}, {"user": "u1", "timestamp": 2}, {"user": "u1", "timestamp": 12}]},
            {"allowed": [True, True, True], "active_logs_count": {"u1": 1}}),
           ({"window_size": 10, "limit": 2, "requests": [{"user": "u2", "timestamp": 1}, {"user": "u2", "timestamp": 2}, {"user": "u2", "timestamp": 3}]},
            {"allowed": [True, True, False], "active_logs_count": {"u2": 2}}),
           ({"window_size": 5, "limit": 1, "requests": [{"user": "alice", "timestamp": 0}, {"user": "bob", "timestamp": 1}, {"user": "alice", "timestamp": 6}]},
            {"allowed": [True, True, True], "active_logs_count": {"alice": 1, "bob": 1}}),
           ({"window_size": 20, "limit": 5, "requests": [{"user": "dev", "timestamp": 100}]},
            {"allowed": [True], "active_logs_count": {"dev": 1}}),
           ({"window_size": 10, "limit": 1, "requests": []},
            {"allowed": [], "active_logs_count": {}}),
       ],
       ["How should sliding log rate limiters manage stored timestamp arrays?",
        "Appending timestamps without pruning expired entries causes continuous memory growth.",
        "Prune timestamps older than current time minus window size on every check and update the stored log."],
       ["memory-leak", "rate-limiting", "sliding-log", "garbage-collection"], "medium"),
]
