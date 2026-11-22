"""Eleven reliability, idempotency, concurrency, and fault tolerance exercises."""
from functools import partial

from ..common import make

pb = partial(make, "business")
psd = partial(make, "system_design")
pe = partial(make, "edge")
pr = partial(make, "runtime")

PROBLEMS = [
    pb("payment-duplicate-charge-retry-storm", "Payment API Incident: Retry Storm Causing Duplicate Charges",
       "A downstream payment provider experienced intermittent timeouts. Retrying without idempotent charge keys and concurrency controls caused duplicate customer transactions.",
       "Input.requests contains a sequence of payment charge requests, input.provider_behavior maps payment IDs to a list of provider outcomes ('success', 'timeout', 'declined'), and input.max_retries specifies retry limit. Use stable idempotency keys f'payment:{payment_id}' for retries, update database payment status to 'paid', 'declined', or 'unknown' on persistent timeout, deduplicate identical idempotency keys at the provider boundary, and prevent duplicate charges.",
       '''
       def solve(data):
           class ProviderTimeout(Exception):
               pass

           class MockProvider:
               def __init__(self, behaviors):
                   self.behaviors = {k: list(v) for k, v in behaviors.items()}
                   self.charges = []
                   self.cache = {}
                   self.attempt_keys = []

               def charge(self, payment_id, amount, idempotency_key):
                   self.attempt_keys.append(idempotency_key)
                   if idempotency_key in self.cache:
                       return {"success": True, "reference": self.cache[idempotency_key]["reference"], "replayed": True}
                   outcomes = self.behaviors.get(payment_id, [])
                   outcome = outcomes.pop(0) if outcomes else "success"
                   if outcome == "declined":
                       return {"success": False, "reference": None, "replayed": False}
                   ref = f"ref_{payment_id}_{len(self.charges) + 1}"
                   rec = {"reference": ref, "amount": amount, "idempotency_key": idempotency_key}
                   self.charges.append(rec)
                   self.cache[idempotency_key] = rec
                   if outcome == "timeout":
                       raise ProviderTimeout("Gateway timeout after capture")
                   return {"success": True, "reference": ref, "replayed": False}

           provider = MockProvider(data.get("provider_behavior", {}))
           db_payments = dict(data.get("initial_payments", {}))
           locks = set()

           def process_payment(payment_id, amount):
               if payment_id in locks:
                   return db_payments.get(payment_id, {"status": "pending"})
               locks.add(payment_id)
               try:
                   curr = db_payments.get(payment_id)
                   if curr and curr.get("status") in ("paid", "declined"):
                       return curr
                   for attempt in range(1, data.get("max_retries", 3) + 1):
                       idem_key = f"payment:{payment_id}"
                       try:
                           resp = provider.charge(payment_id, amount, idem_key)
                           if resp["success"]:
                               db_payments[payment_id] = {"status": "paid", "amount": amount, "reference": resp["reference"]}
                               return db_payments[payment_id]
                           else:
                               db_payments[payment_id] = {"status": "declined", "amount": amount, "reference": None}
                               return db_payments[payment_id]
                       except ProviderTimeout:
                           db_payments[payment_id] = {"status": "unknown", "amount": amount, "reference": None}
                           continue
                   return db_payments[payment_id]
               finally:
                   locks.discard(payment_id)

           for req in data.get("requests", []):
               process_payment(req["payment_id"], req["amount"])

           return {
               "payments": {k: v["status"] for k, v in sorted(db_payments.items())},
               "provider_charges": len(provider.charges),
               "idempotency_keys": provider.attempt_keys,
           }
       ''', ('idem_key = f"payment:{payment_id}"', 'idem_key = f"payment:{payment_id}:{attempt}"'),
       [
           ({"requests": [{"payment_id": "pay_1", "amount": 100}], "provider_behavior": {"pay_1": ["timeout", "success"]}, "max_retries": 3},
            {"payments": {"pay_1": "paid"}, "provider_charges": 1, "idempotency_keys": ["payment:pay_1", "payment:pay_1"]}),
           ({"requests": [{"payment_id": "pay_2", "amount": 250}], "provider_behavior": {"pay_2": ["success"]}, "max_retries": 3},
            {"payments": {"pay_2": "paid"}, "provider_charges": 1, "idempotency_keys": ["payment:pay_2"]}),
           ({"requests": [{"payment_id": "pay_3", "amount": 500}], "provider_behavior": {"pay_3": ["timeout", "timeout", "success"]}, "max_retries": 3},
            {"payments": {"pay_3": "paid"}, "provider_charges": 1, "idempotency_keys": ["payment:pay_3", "payment:pay_3"]}),
           ({"requests": [{"payment_id": "pay_4", "amount": 400}], "provider_behavior": {"pay_4": ["declined"]}, "max_retries": 3},
            {"payments": {"pay_4": "declined"}, "provider_charges": 0, "idempotency_keys": ["payment:pay_4"]}),
           ({"requests": [{"payment_id": "pay_5", "amount": 300}, {"payment_id": "pay_5", "amount": 300}], "provider_behavior": {"pay_5": ["success"]}, "max_retries": 3},
            {"payments": {"pay_5": "paid"}, "provider_charges": 1, "idempotency_keys": ["payment:pay_5"]}),
           ({"requests": [{"payment_id": "pay_6", "amount": 150}, {"payment_id": "pay_7", "amount": 200}], "provider_behavior": {"pay_6": ["success"], "pay_7": ["timeout", "success"]}, "max_retries": 3},
            {"payments": {"pay_6": "paid", "pay_7": "paid"}, "provider_charges": 2, "idempotency_keys": ["payment:pay_6", "payment:pay_7", "payment:pay_7"]}),
       ],
       ["What happens to the provider charge when a client connection times out?",
        "A timeout is ambiguous: the provider may have already captured the payment before the connection closed.",
        "Use a stable idempotency key f'payment:{payment_id}' across all retries so the payment provider deduplicates repeat attempts."],
       ["incident-response", "distributed-systems", "idempotency", "retries", "payments"], "hard"),

    pb("webhook-signature-replay", "Webhook verification accepts replayed events",
       "A webhook handler verifies message HMAC signatures but ignores timestamp drift and nonce tracking, allowing attackers to replay stale captured events.",
       "Input.events is a list of webhook payloads with 'id', 'timestamp', 'data', and 'valid_signature' boolean. Input.current_time is the reference epoch seconds. Accept an event only if valid_signature is True, abs(current_time - timestamp) <= 300, and the event 'id' has not been processed yet. Return {'processed': [ids], 'rejected_replay': count, 'rejected_stale': count, 'rejected_signature': count}.",
       '''
       def solve(data):
           current_time = data["current_time"]
           seen_nonces = set()
           processed = []
           rej_replay = rej_stale = rej_sig = 0
           for ev in data["events"]:
               if not ev.get("valid_signature", False):
                   rej_sig += 1
                   continue
               if abs(current_time - ev["timestamp"]) > 300:
                   rej_stale += 1
                   continue
               if ev["id"] in seen_nonces:
                   rej_replay += 1
                   continue
               seen_nonces.add(ev["id"])
               processed.append(ev["id"])
           return {
               "processed": processed,
               "rejected_replay": rej_replay,
               "rejected_stale": rej_stale,
               "rejected_signature": rej_sig,
           }
       ''', ('if ev["id"] in seen_nonces:', 'if False and ev["id"] in seen_nonces:'),
       [
           ({"current_time": 1000, "events": [{"id": "evt_1", "timestamp": 950, "valid_signature": True}, {"id": "evt_1", "timestamp": 950, "valid_signature": True}]},
            {"processed": ["evt_1"], "rejected_replay": 1, "rejected_stale": 0, "rejected_signature": 0}),
           ({"current_time": 1000, "events": [{"id": "evt_2", "timestamp": 600, "valid_signature": True}, {"id": "evt_3", "timestamp": 980, "valid_signature": False}]},
            {"processed": [], "rejected_replay": 0, "rejected_stale": 1, "rejected_signature": 1}),
           ({"current_time": 1000, "events": [{"id": "e_a", "timestamp": 900, "valid_signature": True}, {"id": "e_b", "timestamp": 920, "valid_signature": True}, {"id": "e_a", "timestamp": 900, "valid_signature": True}]},
            {"processed": ["e_a", "e_b"], "rejected_replay": 1, "rejected_stale": 0, "rejected_signature": 0}),
           ({"current_time": 2000, "events": [{"id": "e_old", "timestamp": 1500, "valid_signature": True}]},
            {"processed": [], "rejected_replay": 0, "rejected_stale": 1, "rejected_signature": 0}),
           ({"current_time": 5000, "events": [{"id": "e_1", "timestamp": 5050, "valid_signature": True}, {"id": "e_2", "timestamp": 5400, "valid_signature": True}]},
            {"processed": ["e_1"], "rejected_replay": 0, "rejected_stale": 1, "rejected_signature": 0}),
       ],
       ["Why is signature verification insufficient to prevent replay attacks?",
        "A valid signature only proves the payload was signed by the sender, not that it is fresh or unplayed.",
        "Reject requests with timestamps older than 300 seconds and record nonces to detect duplicates."],
       ["security", "webhooks", "idempotency", "replay-attack"], "medium"),

    psd("circuit-breaker-half-open-limit", "Circuit breaker allows probe storm in half-open state",
        "A circuit breaker transitioning from open to half-open after a cooldown allows unlimited concurrent probes, overwhelming recovering downstream dependencies.",
        "Input.requests is a list of timestamps at which calls arrive, input.cooldown is open recovery delay, input.trial_limit is the max probe requests permitted during the trial period, and input.trial_duration is the length of the half-open trial window. When open, requests before cooldown are rejected ('blocked'). The first call after cooldown transitions to half_open. In half_open, allow at most trial_limit probe calls ('probe_ok' or 'probe_failed'); reject additional calls within the trial window as 'blocked'. If all probes succeed and trial window completes, circuit closes ('ok'); if probe fails, circuit reopens with another cooldown. Return {'outcomes': [str], 'state': final_state}.",
        '''
        def solve(data):
            cooldown = data["cooldown"]
            trial_limit = data["trial_limit"]
            trial_duration = data.get("trial_duration", 5)
            threshold = data.get("threshold", 2)
            state = "closed"
            failures = 0
            open_until = 0
            half_open_until = 0
            probes_run = 0
            outcomes = []

            for req in data["calls"]:
                t = req["at"]
                ok = req["ok"]
                if state == "open":
                    if t >= open_until:
                        state = "half_open"
                        half_open_until = t + trial_duration
                        probes_run = 0
                    else:
                        outcomes.append("blocked")
                        continue

                if state == "half_open":
                    if t >= half_open_until:
                        state = "closed"
                        failures = 0
                    elif probes_run >= trial_limit:
                        outcomes.append("blocked")
                        continue
                    else:
                        probes_run += 1
                        if ok:
                            outcomes.append("probe_ok")
                        else:
                            outcomes.append("probe_failed")
                            state = "open"
                            open_until = t + cooldown
                        continue

                if ok:
                    outcomes.append("ok")
                    failures = 0
                else:
                    outcomes.append("error")
                    failures += 1
                    if failures >= threshold:
                        state = "open"
                        open_until = t + cooldown

            return {"outcomes": outcomes, "state": state}
        ''', ('probes_run >= trial_limit', 'False and probes_run >= trial_limit'),
        [
            ({"cooldown": 10, "trial_limit": 1, "trial_duration": 5, "threshold": 1, "calls": [{"at": 0, "ok": False}, {"at": 10, "ok": True}, {"at": 12, "ok": True}, {"at": 16, "ok": True}]},
             {"outcomes": ["error", "probe_ok", "blocked", "ok"], "state": "closed"}),
            ({"cooldown": 10, "trial_limit": 1, "trial_duration": 5, "threshold": 1, "calls": [{"at": 0, "ok": False}, {"at": 10, "ok": False}, {"at": 11, "ok": True}]},
             {"outcomes": ["error", "probe_failed", "blocked"], "state": "open"}),
            ({"cooldown": 5, "trial_limit": 2, "trial_duration": 4, "threshold": 1, "calls": [{"at": 0, "ok": False}, {"at": 5, "ok": True}, {"at": 6, "ok": True}, {"at": 7, "ok": True}]},
             {"outcomes": ["error", "probe_ok", "probe_ok", "blocked"], "state": "half_open"}),
            ({"cooldown": 8, "trial_limit": 1, "trial_duration": 3, "threshold": 2, "calls": [{"at": 1, "ok": True}, {"at": 2, "ok": True}]},
             {"outcomes": ["ok", "ok"], "state": "closed"}),
            ({"cooldown": 10, "trial_limit": 1, "trial_duration": 5, "threshold": 1, "calls": []},
             {"outcomes": [], "state": "closed"}),
        ],
        ["How many probes should be permitted when a circuit breaker begins recovering?",
         "In the half-open state, the downstream service is still fragile and cannot handle normal traffic volumes.",
         "Enforce a trial quota in half-open state and reject surplus calls until the probe succeeds."],
        ["circuit-breaker", "resilience", "concurrency", "rate-limiting"], "medium"),

    psd("dead-letter-exhaustion", "Poison pill loops forever in task queue",
        "A queue worker retries malformed tasks infinitely without checking retry limits or routing exhausted messages to a dead-letter queue.",
        "Input.tasks is a list of tasks with 'id', 'payload', and 'fails'. Input.max_retries specifies maximum retry attempts. When a task execution fails, increment its retry count. If retries >= max_retries, route the task to dead_letter_queue and do not re-enqueue. If retries < max_retries, append to the back of the queue. If execution succeeds, append to 'completed'. Return {'completed': [ids], 'dead_letter': [ids], 'total_executions': count}.",
        '''
        def solve(data):
            max_retries = data["max_retries"]
            queue = [{"id": t["id"], "fails": t.get("fails", 0), "attempts": 0} for t in data["tasks"]]
            completed = []
            dead_letter = []
            total_executions = 0

            while queue:
                item = queue.pop(0)
                total_executions += 1
                if item["attempts"] < item["fails"]:
                    item["attempts"] += 1
                    if item["attempts"] >= max_retries:
                        dead_letter.append(item["id"])
                    else:
                        queue.append(item)
                else:
                    completed.append(item["id"])

            return {
                "completed": completed,
                "dead_letter": dead_letter,
                "total_executions": total_executions,
            }
        ''', ('if item["attempts"] >= max_retries:', 'if False and item["attempts"] >= max_retries:'),
        [
            ({"max_retries": 3, "tasks": [{"id": "t1", "fails": 5}, {"id": "t2", "fails": 1}]},
             {"completed": ["t2"], "dead_letter": ["t1"], "total_executions": 5}),
            ({"max_retries": 2, "tasks": [{"id": "t_ok", "fails": 0}]},
             {"completed": ["t_ok"], "dead_letter": [], "total_executions": 1}),
            ({"max_retries": 1, "tasks": [{"id": "t_bad", "fails": 1}]},
             {"completed": [], "dead_letter": ["t_bad"], "total_executions": 1}),
            ({"max_retries": 4, "tasks": [{"id": "a", "fails": 2}, {"id": "b", "fails": 0}, {"id": "c", "fails": 10}]},
             {"completed": ["b", "a"], "dead_letter": ["c"], "total_executions": 8}),
            ({"max_retries": 3, "tasks": []},
             {"completed": [], "dead_letter": [], "total_executions": 0}),
        ],
        ["What happens to an unprocessable message if a worker retries without an upper bound?",
         "Without a dead-letter mechanism, poison-pill messages consume all worker capacity in an infinite retry loop.",
         "Check retry attempts against max_retries and move exhausted tasks to the dead-letter queue."],
        ["queues", "dead-letter-queue", "retries", "poison-pill"], "medium"),

    psd("distributed-lock-fencing", "Storage engine accepts stale lock holder writes",
        "A distributed storage engine processes writes from clients holding distributed locks, but fails to check monotonic fencing tokens, allowing delayed writes from partitioned clients to overwrite newer state.",
        "Input.writes is a list of write operations with 'key', 'value', 'fencing_token'. A write is valid only if its fencing_token is strictly greater than the highest fencing_token seen so far for that key. Stale or equal tokens must be rejected. Return {'store': {key: value}, 'highest_tokens': {key: max_token}, 'rejected_count': count}.",
        '''
        def solve(data):
            store = {}
            highest_tokens = {}
            rejected = 0

            for w in data["writes"]:
                k = w["key"]
                v = w["value"]
                token = w["fencing_token"]
                last_token = highest_tokens.get(k, 0)
                if token <= last_token:
                    rejected += 1
                    continue
                highest_tokens[k] = token
                store[k] = v

            return {
                "store": store,
                "highest_tokens": highest_tokens,
                "rejected_count": rejected,
            }
        ''', ('if token <= last_token:', 'if False and token <= last_token:'),
        [
            ({"writes": [{"key": "doc1", "value": "v1", "fencing_token": 10}, {"key": "doc1", "value": "v0_stale", "fencing_token": 8}]},
             {"store": {"doc1": "v1"}, "highest_tokens": {"doc1": 10}, "rejected_count": 1}),
            ({"writes": [{"key": "user", "value": "alice", "fencing_token": 1}, {"key": "user", "value": "bob", "fencing_token": 2}]},
             {"store": {"user": "bob"}, "highest_tokens": {"user": 2}, "rejected_count": 0}),
            ({"writes": [{"key": "acc", "value": "100", "fencing_token": 5}, {"key": "acc", "value": "90", "fencing_token": 5}]},
             {"store": {"acc": "100"}, "highest_tokens": {"acc": 5}, "rejected_count": 1}),
            ({"writes": [{"key": "k1", "value": "a", "fencing_token": 10}, {"key": "k2", "value": "b", "fencing_token": 5}, {"key": "k1", "value": "c", "fencing_token": 12}]},
             {"store": {"k1": "c", "k2": "b"}, "highest_tokens": {"k1": 12, "k2": 5}, "rejected_count": 0}),
            ({"writes": []},
             {"store": {}, "highest_tokens": {}, "rejected_count": 0}),
        ],
        ["Why is acquiring a distributed lock insufficient to guarantee exclusive writes in distributed systems?",
         "A client may hold a lock, experience a long GC pause or network partition, and send a write after the lock expired.",
         "Enforce monotonic fencing tokens on storage writes and reject any token less than or equal to the previous token."],
        ["distributed-systems", "locking", "fencing-tokens", "consensus"], "hard"),

    pe("token-bucket-burst-drift", "Rate limiter precision loss drains tokens prematurely",
       "A token bucket rate limiter calculates token replenishment using integer division of elapsed seconds, discarding fractional tokens and causing starvation under frequent checks.",
       "Input contains 'capacity', 'refill_rate' (tokens per second), and a list of 'requests' with timestamp 't' and requested 'cost'. Compute elapsed time accurately, refill tokens up to capacity `min(capacity, tokens + elapsed * refill_rate)`, and allow the request if tokens >= cost (deducting cost). Round final remaining tokens to 2 decimal places. Return {'allowed': [bool], 'final_tokens': float}.",
       '''
       def solve(data):
           capacity = float(data["capacity"])
           refill_rate = float(data["refill_rate"])
           tokens = capacity
           last_t = None
           allowed = []

           for req in data["requests"]:
               t = float(req["t"])
               cost = float(req["cost"])
               if last_t is None:
                   last_t = t
               else:
                   elapsed = t - last_t
                   tokens = min(capacity, tokens + elapsed * refill_rate)
                   last_t = t

               if tokens >= cost:
                   tokens -= cost
                   allowed.append(True)
               else:
                   allowed.append(False)

           return {"allowed": allowed, "final_tokens": round(tokens, 2)}
       ''', ('tokens = min(capacity, tokens + elapsed * refill_rate)', 'tokens = min(capacity, tokens + int(elapsed * refill_rate))'),
       [
           ({"capacity": 10, "refill_rate": 1.0, "requests": [{"t": 0.0, "cost": 10}, {"t": 0.5, "cost": 0.5}, {"t": 1.0, "cost": 0.5}]},
            {"allowed": [True, True, True], "final_tokens": 0.0}),
           ({"capacity": 5, "refill_rate": 1.0, "requests": [{"t": 0.0, "cost": 6}]},
            {"allowed": [False], "final_tokens": 5.0}),
           ({"capacity": 10, "refill_rate": 4.0, "requests": [{"t": 0.0, "cost": 10}, {"t": 0.25, "cost": 1.0}]},
            {"allowed": [True, True], "final_tokens": 0.0}),
           ({"capacity": 10, "refill_rate": 1.0, "requests": [{"t": 0.0, "cost": 5}, {"t": 10.0, "cost": 8}]},
            {"allowed": [True, True], "final_tokens": 2.0}),
           ({"capacity": 2, "refill_rate": 0.5, "requests": [{"t": 0.0, "cost": 1}, {"t": 0.5, "cost": 1}, {"t": 1.0, "cost": 1}]},
            {"allowed": [True, True, False], "final_tokens": 0.5}),
       ],
       ["How does integer truncation affect sub-second token replenishment?",
        "Truncating elapsed tokens to an integer causes high-frequency callers to lose fractional tokens on every check.",
        "Maintain token count as a floating-point value and refill continuously using fractional elapsed time."],
       ["rate-limiting", "token-bucket", "numeric-precision", "floating-point"], "medium"),

    psd("wal-checkpoint-truncation", "WAL checkpoint truncates active uncommitted transactions",
        "A database checkpoint process removes write-ahead log files based solely on flushed LSN instead of the oldest active transaction's begin LSN, corrupting crash recovery.",
        "Input.flushed_lsn is the highest LSN flushed to data files. Input.active_transactions is a list of uncommitted transactions with 'tx_id' and 'begin_lsn'. The checkpoint safe truncation LSN must be the minimum of flushed_lsn and all active begin_lsns (or flushed_lsn if no active transactions). Any log segment whose max_lsn < safe_lsn can be purged. Return {'safe_truncation_lsn': int, 'purged_segments': [str], 'retained_segments': [str]}.",
        '''
        def solve(data):
            flushed_lsn = data["flushed_lsn"]
            active = data.get("active_transactions", [])
            if active:
                oldest_active_lsn = min(tx["begin_lsn"] for tx in active)
                safe_lsn = min(flushed_lsn, oldest_active_lsn)
            else:
                safe_lsn = flushed_lsn

            purged = []
            retained = []
            for seg in data.get("segments", []):
                if seg["max_lsn"] < safe_lsn:
                    purged.append(seg["name"])
                else:
                    retained.append(seg["name"])

            return {
                "safe_truncation_lsn": safe_lsn,
                "purged_segments": purged,
                "retained_segments": retained,
            }
        ''', ('safe_lsn = min(flushed_lsn, oldest_active_lsn)', 'safe_lsn = flushed_lsn'),
        [
            ({"flushed_lsn": 500, "active_transactions": [{"tx_id": 1, "begin_lsn": 200}], "segments": [{"name": "seg_0", "max_lsn": 150}, {"name": "seg_1", "max_lsn": 300}, {"name": "seg_2", "max_lsn": 600}]},
             {"safe_truncation_lsn": 200, "purged_segments": ["seg_0"], "retained_segments": ["seg_1", "seg_2"]}),
            ({"flushed_lsn": 800, "active_transactions": [], "segments": [{"name": "seg_a", "max_lsn": 400}, {"name": "seg_b", "max_lsn": 900}]},
             {"safe_truncation_lsn": 800, "purged_segments": ["seg_a"], "retained_segments": ["seg_b"]}),
            ({"flushed_lsn": 1000, "active_transactions": [{"tx_id": 2, "begin_lsn": 400}, {"tx_id": 3, "begin_lsn": 600}], "segments": [{"name": "s1", "max_lsn": 350}, {"name": "s2", "max_lsn": 550}]},
             {"safe_truncation_lsn": 400, "purged_segments": ["s1"], "retained_segments": ["s2"]}),
            ({"flushed_lsn": 250, "active_transactions": [{"tx_id": 4, "begin_lsn": 300}], "segments": [{"name": "s0", "max_lsn": 200}]},
             {"safe_truncation_lsn": 250, "purged_segments": ["s0"], "retained_segments": []}),
            ({"flushed_lsn": 100, "active_transactions": [], "segments": []},
             {"safe_truncation_lsn": 100, "purged_segments": [], "retained_segments": []}),
        ],
        ["Why cannot a database purge WAL records up to the flushed disk LSN if a transaction is still open?",
         "Crash recovery needs the begin and undo records of all open transactions to roll them back after a restart.",
         "Compute the safe truncation point as the minimum of flushed LSN and the oldest active transaction's begin LSN."],
        ["database", "wal", "crash-recovery", "transactions"], "hard"),

    pe("bloom-filter-hash-collision", "Bloom filter double-hashing wraps into negative index",
       "A Bloom filter implementation of double-hashing produces negative modulo indices when hash products underflow, writing bits to the wrong offsets.",
       "Input contains 'bit_size', 'num_hashes', and a list of 'operations' with 'type' ('insert' or 'lookup') and integer hashes 'h1', 'h2'. The i-th bit index (0 <= i < num_hashes) must be computed as `((h1 + i * h2) & 0x7FFFFFFF) % bit_size`. Insert sets bits in a bitset; lookup returns True if all i-th bits are set. Return {'lookups': [bool], 'set_bit_count': count}.",
       '''
       def solve(data):
           bit_size = data["bit_size"]
           num_hashes = data["num_hashes"]
           bitset = [0] * bit_size
           lookups = []

           for op in data["operations"]:
               h1 = op["h1"]
               h2 = op["h2"]
               indices = [((h1 + i * h2) & 0x7FFFFFFF) % bit_size for i in range(num_hashes)]
               if op["type"] == "insert":
                   for idx in indices:
                       bitset[idx] = 1
               elif op["type"] == "lookup":
                   lookups.append(all(bitset[idx] == 1 for idx in indices))

           return {"lookups": lookups, "set_bit_count": sum(bitset)}
       ''', ('((h1 + i * h2) & 0x7FFFFFFF) % bit_size', '(h1 + i * h2) % bit_size'),
       [
           ({"bit_size": 10, "num_hashes": 2, "operations": [{"type": "insert", "h1": -15, "h2": 4}, {"type": "lookup", "h1": 5, "h2": 4}]},
            {"lookups": [False], "set_bit_count": 2}),
           ({"bit_size": 32, "num_hashes": 2, "operations": [{"type": "insert", "h1": 10, "h2": 5}, {"type": "lookup", "h1": 20, "h2": 3}]},
            {"lookups": [False], "set_bit_count": 2}),
           ({"bit_size": 64, "num_hashes": 3, "operations": [{"type": "insert", "h1": -50, "h2": -10}, {"type": "lookup", "h1": -50, "h2": -10}]},
            {"lookups": [True], "set_bit_count": 3}),
           ({"bit_size": 8, "num_hashes": 2, "operations": [{"type": "insert", "h1": 7, "h2": 1}, {"type": "lookup", "h1": 7, "h2": 1}]},
            {"lookups": [True], "set_bit_count": 2}),
           ({"bit_size": 10, "num_hashes": 2, "operations": [{"type": "lookup", "h1": 1, "h2": 2}]},
            {"lookups": [False], "set_bit_count": 0}),
       ],
       ["How does negative integer modulo behave when mapping hash keys to array slots?",
        "Signed integers with negative results create inconsistent or negative index mappings unless sanitized.",
        "Mask the hash expression with 0x7FFFFFFF before applying modulo bit_size."],
       ["bloom-filter", "hashing", "boundary-condition", "data-structures"], "medium"),

    pb("distributed-saga-rollback-order", "Saga compensation runs in forward order on failure",
       "A distributed saga transaction executes compensating steps in forward order instead of reverse order when rolling back, causing foreign key or dependency constraint violations.",
       "Input.steps is a sequence of saga steps with 'name', 'action_success', 'compensate_name'. Steps execute in order until one fails. When a step fails, all previously completed steps must be compensated in strict reverse order of completion. Return {'status': 'completed' | 'compensated', 'executed': [str], 'compensated': [str]}.",
       '''
       def solve(data):
           completed = []
           compensated = []
           status = "completed"

           for step in data["steps"]:
               if step["action_success"]:
                   completed.append(step)
               else:
                   status = "compensated"
                   for finished in reversed(completed):
                       compensated.append(finished["compensate_name"])
                   break

           return {
               "status": status,
               "executed": [s["name"] for s in completed],
               "compensated": compensated,
           }
       ''', ('for finished in reversed(completed):', 'for finished in completed:'),
       [
           ({"steps": [{"name": "reserve_credit", "action_success": True, "compensate_name": "release_credit"},
                       {"name": "create_order", "action_success": True, "compensate_name": "cancel_order"},
                       {"name": "charge_card", "action_success": False, "compensate_name": "refund_card"}]},
            {"status": "compensated", "executed": ["reserve_credit", "create_order"], "compensated": ["cancel_order", "release_credit"]}),
           ({"steps": [{"name": "step1", "action_success": True, "compensate_name": "undo1"}]},
            {"status": "completed", "executed": ["step1"], "compensated": []}),
           ({"steps": [{"name": "auth", "action_success": False, "compensate_name": "deauth"}]},
            {"status": "compensated", "executed": [], "compensated": []}),
           ({"steps": [{"name": "a", "action_success": True, "compensate_name": "undo_a"},
                       {"name": "b", "action_success": True, "compensate_name": "undo_b"},
                       {"name": "c", "action_success": True, "compensate_name": "undo_c"},
                       {"name": "d", "action_success": False, "compensate_name": "undo_d"}]},
            {"status": "compensated", "executed": ["a", "b", "c"], "compensated": ["undo_c", "undo_b", "undo_a"]}),
           ({"steps": []},
            {"status": "completed", "executed": [], "compensated": []}),
       ],
       ["In what order should compensating transactions run when a distributed saga fails?",
        "If step B depended on the side effects of step A, compensating A before B will fail downstream invariants.",
        "Iterate over completed steps in reverse order when triggering compensation."],
       ["saga", "distributed-transactions", "compensation", "orchestration"], "hard"),

    psd("consumer-offset-early-commit", "Stream consumer commits offset before processing completes",
        "A streaming event consumer commits partition offsets before verifying batch records, losing unprocessed events when a message causes an exception.",
        "Input.batches is a list of record batches. Each batch has 'records', where each record has 'offset', 'payload', and 'valid' boolean. The consumer processes records in order. If a record is not valid, processing halts and the consumer commits only the offset of the last successfully processed record. If all records succeed, commit the last record's offset. Return {'committed_offset': int | None, 'processed_count': count, 'failed_offset': int | None}.",
        '''
        def solve(data):
            last_committed = None
            processed_count = 0
            failed_offset = None

            for batch in data.get("batches", []):
                for rec in batch.get("records", []):
                    if not rec["valid"]:
                        failed_offset = rec["offset"]
                        return {
                            "committed_offset": last_committed,
                            "processed_count": processed_count,
                            "failed_offset": failed_offset,
                        }
                    last_committed = rec["offset"]
                    processed_count += 1

            return {
                "committed_offset": last_committed,
                "processed_count": processed_count,
                "failed_offset": None,
            }
        ''', ('last_committed = rec["offset"]', 'pass'),
        [
            ({"batches": [{"records": [{"offset": 101, "valid": True}, {"offset": 102, "valid": False}, {"offset": 103, "valid": True}]}]},
             {"committed_offset": 101, "processed_count": 1, "failed_offset": 102}),
            ({"batches": [{"records": [{"offset": 1, "valid": True}, {"offset": 2, "valid": True}]}]},
             {"committed_offset": 2, "processed_count": 2, "failed_offset": None}),
            ({"batches": [{"records": [{"offset": 50, "valid": False}]}]},
             {"committed_offset": None, "processed_count": 0, "failed_offset": 50}),
            ({"batches": [{"records": [{"offset": 10, "valid": True}]}, {"records": [{"offset": 11, "valid": True}, {"offset": 12, "valid": False}]}]},
             {"committed_offset": 11, "processed_count": 2, "failed_offset": 12}),
            ({"batches": []},
             {"committed_offset": None, "processed_count": 0, "failed_offset": None}),
        ],
        ["Why must stream consumer offsets only advance after successful processing?",
        "Advancing the commit offset to the end of a batch before items process turns crashes into silent data loss.",
        "Commit offsets monotonically up to the last confirmed successful record."],
        ["streaming", "kafka", "offsets", "at-least-once"], "medium"),

    pr("bulkhead-semaphore-leak", "Bulkhead isolation leaks permits on client timeout",
       "A service bulkhead controller acquires a semaphore permit but fails to release it in a finally block when a worker encounters an unhandled exception or timeout.",
       "Input.capacity is maximum concurrent permits. Input.tasks is a list of tasks with 'id', 'error' boolean. When executing each task, acquire 1 permit. If no permits available, record outcome as 'rejected'. If permit acquired, execute task. Regardless of whether execution raises an error, release the permit upon completion. Return {'outcomes': {id: 'ok' | 'error' | 'rejected'}, 'available_permits': int}.",
       '''
       def solve(data):
           capacity = data["capacity"]
           permits = capacity
           outcomes = {}

           for task in data["tasks"]:
               tid = task["id"]
               err = task.get("error", False)
               if permits <= 0:
                   outcomes[tid] = "rejected"
                   continue
               permits -= 1
               try:
                   if err:
                       outcomes[tid] = "error"
                   else:
                       outcomes[tid] = "ok"
               finally:
                   permits += 1

           return {"outcomes": outcomes, "available_permits": permits}
       ''' , ('permits += 1', 'if not err: permits += 1'),
       [
           ({"capacity": 2, "tasks": [{"id": "t1", "error": True}, {"id": "t2", "error": False}, {"id": "t3", "error": False}]},
            {"outcomes": {"t1": "error", "t2": "ok", "t3": "ok"}, "available_permits": 2}),
           ({"capacity": 1, "tasks": [{"id": "a", "error": True}, {"id": "b", "error": True}]},
            {"outcomes": {"a": "error", "b": "error"}, "available_permits": 1}),
           ({"capacity": 1, "tasks": [{"id": "x", "error": False}, {"id": "y", "error": False}]},
            {"outcomes": {"x": "ok", "y": "ok"}, "available_permits": 1}),
           ({"capacity": 3, "tasks": [{"id": "m1", "error": False}, {"id": "m2", "error": True}, {"id": "m3", "error": False}]},
            {"outcomes": {"m1": "ok", "m2": "error", "m3": "ok"}, "available_permits": 3}),
           ({"capacity": 2, "tasks": []},
            {"outcomes": {}, "available_permits": 2}),
       ],
       ["What happens to a concurrency semaphore when a task throws an exception?",
        "If permit release logic is placed after error-prone code without a finally block, the permit is lost permanently.",
        "Always release bulkhead semaphore permits inside a try/finally block."],
       ["bulkhead", "concurrency", "resource-leak", "exception-handling"], "medium"),
]
