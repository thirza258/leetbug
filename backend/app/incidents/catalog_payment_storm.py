"""Incident: Payment API retry storm causing duplicate charges under gateway timeouts (SEV-1)."""
from app.catalog import case, code
from app.incidents.catalog_common import artifact, at, event, log, series, span, text_artifact, ts

STARTER = code('''
    class ProviderTimeout(Exception):
        pass


    class ProviderUnavailable(Exception):
        pass


    class CardFlowProvider:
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
            if outcome == "unavailable":
                raise ProviderUnavailable("CardFlow HTTP 503")
            if outcome == "declined":
                return {"success": False, "reference": None, "replayed": False}
            ref = f"ch_{payment_id}_{len(self.charges) + 1:04d}"
            rec = {"reference": ref, "amount": amount, "idempotency_key": idempotency_key}
            self.charges.append(rec)
            self.cache[idempotency_key] = rec
            if outcome == "timeout":
                raise ProviderTimeout("CardFlow timeout after capture")
            return {"success": True, "reference": ref, "replayed": False}


    class PaymentGatewayService:
        def __init__(self, provider):
            self.provider = provider
            self.payments = {}
            self.locks = set()

        def process_payment(self, payment_id, amount, attempt=1):
            if payment_id in self.locks:
                return self.payments.get(payment_id, {"status": "pending", "reference": None})
            self.locks.add(payment_id)
            try:
                rec = self.payments.get(payment_id)
                if rec and rec.get("status") in ("paid", "declined"):
                    return rec
                # Modifying idempotency key per retry attempt
                idempotency_key = f"payment:{payment_id}:{attempt}"
                try:
                    resp = self.provider.charge(payment_id, amount, idempotency_key)
                    if resp["success"]:
                        self.payments[payment_id] = {"status": "paid", "amount": amount, "reference": resp["reference"]}
                        return self.payments[payment_id]
                    else:
                        self.payments[payment_id] = {"status": "declined", "amount": amount, "reference": None}
                        return self.payments[payment_id]
                except ProviderTimeout:
                    self.payments[payment_id] = {"status": "unknown", "amount": amount, "reference": None}
                    return {"status": "timeout", "reference": None}
                except ProviderUnavailable:
                    self.payments[payment_id] = {"status": "failed", "amount": amount, "reference": None}
                    return {"status": "error", "reference": None}
            finally:
                self.locks.discard(payment_id)


    def checkout_runner(service, payment_id, amount, max_attempts=3):
        for attempt in range(1, max_attempts + 1):
            res = service.process_payment(payment_id, amount, attempt)
            if res.get("status") not in ("timeout", "error"):
                return {**res, "attempts": attempt}
        return {"status": service.payments.get(payment_id, {}).get("status", "failed"), "reference": None, "attempts": max_attempts}


    def solve(data):
        provider = CardFlowProvider(data.get("provider_behavior", {}))
        service = PaymentGatewayService(provider)
        results = {}
        for req in data.get("requests", []):
            pid = req["payment_id"]
            results[pid] = checkout_runner(service, pid, req["amount"], data.get("max_attempts", 3))

        return {
            "results": results,
            "provider_charges": len(provider.charges),
            "payments": {k: v["status"] for k, v in sorted(service.payments.items())},
        }
''')

SOLUTION = STARTER.replace('''            # Modifying idempotency key per retry attempt
            idempotency_key = f"payment:{payment_id}:{attempt}"
''', '''            # Stable idempotency key across all retries of the same logical payment
            idempotency_key = f"payment:{payment_id}"
''')
assert SOLUTION != STARTER

TESTS = [
    case("Clean payment checkout",
         {"requests": [{"payment_id": "pay_1001", "amount": 49900}], "provider_behavior": {"pay_1001": ["success"]}},
         {"results": {"pay_1001": {"status": "paid", "amount": 49900, "reference": "ch_pay_1001_0001", "attempts": 1}},
          "provider_charges": 1, "payments": {"pay_1001": "paid"}}),
    case("Provider timeout after capture recovered on retry",
         {"requests": [{"payment_id": "pay_1002", "amount": 129900}], "provider_behavior": {"pay_1002": ["timeout", "success"]}},
         {"results": {"pay_1002": {"status": "paid", "amount": 129900, "reference": "ch_pay_1002_0001", "attempts": 2}},
          "provider_charges": 1, "payments": {"pay_1002": "paid"}}),
    case("Gateway 503 outage then recovery",
         {"requests": [{"payment_id": "pay_1003", "amount": 7500}], "provider_behavior": {"pay_1003": ["unavailable", "success"]}},
         {"results": {"pay_1003": {"status": "paid", "amount": 7500, "reference": "ch_pay_1003_0001", "attempts": 2}},
          "provider_charges": 1, "payments": {"pay_1003": "paid"}}, True),
    case("Repeated timeouts charge exactly once",
         {"requests": [{"payment_id": "pay_1004", "amount": 8900}], "provider_behavior": {"pay_1004": ["timeout", "timeout", "success"]}},
         {"results": {"pay_1004": {"status": "paid", "amount": 8900, "reference": "ch_pay_1004_0001", "attempts": 2}},
          "provider_charges": 1, "payments": {"pay_1004": "paid"}}, True),
    case("Definitive decline does not storm retries",
         {"requests": [{"payment_id": "pay_1005", "amount": 15000}], "provider_behavior": {"pay_1005": ["declined"]}},
         {"results": {"pay_1005": {"status": "declined", "amount": 15000, "reference": None, "attempts": 1}},
          "provider_charges": 0, "payments": {"pay_1005": "declined"}}, True),
    case("Multiple distinct payments charged independently",
         {"requests": [{"payment_id": "pay_2001", "amount": 1000}, {"payment_id": "pay_2002", "amount": 2000}],
          "provider_behavior": {"pay_2001": ["success"], "pay_2002": ["timeout", "success"]}},
         {"results": {"pay_2001": {"status": "paid", "amount": 1000, "reference": "ch_pay_2001_0001", "attempts": 1},
                      "pay_2002": {"status": "paid", "amount": 2000, "reference": "ch_pay_2002_0002", "attempts": 2}},
          "provider_charges": 2, "payments": {"pay_2001": "paid", "pay_2002": "paid"}}, True),
]

BASE = "2026-10-14T10:40:00Z"

LOGS = [
    log(ts(BASE, 0), "INFO", "payment-api", "service healthy and listening on port 8080", "tr-1001", host="app-prod-01.internal"),
    log(ts(BASE, 12), "INFO", "payment-api", "payment request received", "tr-1002", payment_id="pay_1829", amount=49900),
    log(ts(BASE, 63), "WARN", "payment-api", "provider latency elevated", "tr-1003", p95_ms=1850, threshold_ms=500),
    log(ts(BASE, 78), "INFO", "payment-api", "sending charge to provider", "tr-1004", payment_id="pay_1829", attempt=1, key="payment:pay_1829:1"),
    log(ts(BASE, 79), "WARN", "payment-api", "provider timeout waiting for response", "tr-1004", payment_id="pay_1829", timeout_ms=5000),
    log(ts(BASE, 80), "INFO", "payment-api", "retrying payment charge", "tr-1005", payment_id="pay_1829", attempt=2, key="payment:pay_1829:2"),
    log(ts(BASE, 81), "INFO", "payment-api", "provider response success", "tr-1005", payment_id="pay_1829", reference="ch_8901"),
    log(ts(BASE, 104), "INFO", "payment-api", "payment request received", "tr-1006", payment_id="pay_1831", amount=129900),
    log(ts(BASE, 105), "WARN", "payment-api", "provider timeout waiting for response", "tr-1006", payment_id="pay_1831", attempt=1),
    log(ts(BASE, 106), "INFO", "payment-api", "retrying payment charge", "tr-1007", payment_id="pay_1831", attempt=2, key="payment:pay_1831:2"),
    log(ts(BASE, 107), "INFO", "payment-api", "provider response success", "tr-1007", payment_id="pay_1831", reference="ch_8903"),
    log(ts(BASE, 127), "ERROR", "alertmanager", "DuplicatePaymentAlert fired", "tr-1008", alert="DuplicateChargesHigh", count=183),
    log(ts(BASE, 135), "WARN", "postgres-db", "connection pool near saturation", "tr-1009", active_connections=91, max_connections=100),
    log(ts(BASE, 182), "ERROR", "alertmanager", "PaymentSuccessRateLow fired", "tr-1010", rate=91.7, target=99.0),
    log(ts(BASE, 210), "WARN", "finance-recon", "detected duplicate settlement references for payment_id pay_1829", "tr-1011", references=["ch_8900", "ch_8901"]),
    log(ts(BASE, 240), "INFO", "payment-api", "on-call engineer acknowledged incident SEV-1", "tr-1012", user="oncall.engineer@example.com"),
    log(ts(BASE, 300), "INFO", "payment-api", "investigating retry key generation in PaymentGatewayService", "tr-1013"),
]

ARTIFACTS = [
    artifact("payment-storm-logs", "logs", "Payment API Application Logs",
             "Application logs captured between 10:40:00 and 10:45:00 UTC during duplicate charge alerts.",
             {"entries": LOGS}),
    artifact("payment-storm-metrics", "metrics", "Payment Incident Telemetry Dashboard",
             "Payment service health metrics leading up to and during the timeout retry storm.",
             {"series": [
                 series("payment_success_rate", "percent", BASE, 1, [99.5, 99.2, 98.4, 95.1, 91.7, 91.2, 92.0]),
                 series("payment_latency_p95", "ms", BASE, 1, [410, 420, 890, 1850, 2800, 2750, 2600]),
                 series("retry_rate", "percent", BASE, 1, [4, 4, 12, 31, 47, 46, 42]),
             ],
              "annotations": [
                  {"at": at(BASE, minutes=0), "label": "Deploy payment-api v2.4.1 rolled out"},
                  {"at": at(BASE, minutes=1.3), "label": "Provider timeouts begin"},
                  {"at": at(BASE, minutes=2.1), "label": "Duplicate payment alert fired"},
              ]}),
    artifact("payment-storm-traces", "traces", "Distributed Traces for pay_1829",
             "Trace waterfall showing attempt 1 timing out after provider capture and attempt 2 creating a second charge.",
             {"traces": [
                 {"trace_id": "tr-1004", "spans": [
                     span("sp-01", None, "payment-api", "POST /payments/pay_1829/charge", 0, 5020, "error", endpoint="/charge"),
                     span("sp-02", "sp-01", "payment-api", "cardflow.charge", 10, 5005, "error", key="payment:pay_1829:1"),
                 ]},
                 {"trace_id": "tr-1005", "spans": [
                     span("sp-03", None, "payment-api", "POST /payments/pay_1829/charge", 5025, 260, "ok", attempt=2),
                     span("sp-04", "sp-03", "payment-api", "cardflow.charge", 5030, 240, "ok", key="payment:pay_1829:2"),
                 ]},
             ]}),
    artifact("payment-storm-db", "database", "Database Snapshot: payments and settlements",
             "PostgreSQL database rows showing duplicate capture settlement references for the same logical order.",
             {"tables": [
                 {"name": "payments", "columns": ["payment_id", "amount", "status", "created_at"],
                  "rows": [["pay_1829", 49900, "paid", "2026-10-14T10:41:18Z"],
                           ["pay_1831", 129900, "paid", "2026-10-14T10:41:44Z"]]},
                 {"name": "provider_transactions", "columns": ["charge_ref", "payment_id", "idempotency_key", "status"],
                  "rows": [["ch_8900", "pay_1829", "payment:pay_1829:1", "captured"],
                           ["ch_8901", "pay_1829", "payment:pay_1829:2", "captured"],
                           ["ch_8902", "pay_1831", "payment:pay_1831:1", "captured"],
                           ["ch_8903", "pay_1831", "payment:pay_1831:2", "captured"]]},
             ]}),
    text_artifact("payment-storm-config", "config", "Payment Gateway Configuration",
                  "Configuration file for retry limits and timeouts.",
                  "deploy/payment_service.yaml", "yaml",
                  '''
                  service: payment-api
                  provider:
                    endpoint: https://api.cardflow.internal/v1/charges
                    connect_timeout_ms: 2000
                    read_timeout_ms: 5000
                    max_retries: 3
                    idempotency:
                      strategy: header
                      header_name: Idempotency-Key
                  '''),
    artifact("payment-storm-diff", "diff", "Recent Commit Diff: Retry Suffix",
             "Commit diff from v2.4.1 adding attempt counter suffix to idempotency key.",
             {"title": "feat(payments): track retry count in provider request keys",
              "author": "dev@example.com",
              "content": '''--- a/app/payment_service.py
+++ b/app/payment_service.py
@@ -34,3 +34,3 @@
-        idempotency_key = f"payment:{payment_id}"
+        idempotency_key = f"payment:{payment_id}:{attempt}"
         response = self.provider.charge(payment_id, amount, idempotency_key)
'''}),
    artifact("payment-storm-arch", "architecture", "Payment Flow Architecture",
             "Component diagram for payment ingress, gateway, downstream provider, and database.",
             {"nodes": [
                 {"id": "checkout-service", "kind": "service", "label": "Checkout Service"},
                 {"id": "payment-api", "kind": "service", "label": "Payment API"},
                 {"id": "postgres", "kind": "database", "label": "PostgreSQL"},
                 {"id": "cardflow", "kind": "external", "label": "CardFlow Provider"},
             ],
              "edges": [
                  {"from": "checkout-service", "to": "payment-api", "label": "gRPC ProcessPayment"},
                  {"from": "payment-api", "to": "postgres", "label": "Store Payment State"},
                  {"from": "payment-api", "to": "cardflow", "label": "HTTPS Charges API"},
              ]}),
]

INCIDENT = {
    "slug": "payment-retry-storm",
    "title": "Payment API Incident: Retry Storm Causing Duplicate Charges",
    "summary": "Downstream payment provider latency spikes caused timeout errors on the client. Retries sent with altered idempotency keys resulted in duplicate captured charges.",
    "severity": "SEV-1",
    "level": 3,
    "category": "retry_idempotency",
    "taxonomy": {
        "bug_categories": ["retry_idempotency", "distributed_consistency"],
        "skills": ["log_investigation", "invariant_reasoning", "state_inspection", "concurrency_reasoning"],
    },
    "affected_services": ["payment-api", "checkout-service", "CardFlow (external)"],
    "impact": [
        "183 duplicate charges captured during the 15-minute provider latency event.",
        "Payment success rate dipped from 99.1% to 91.7% due to connection pool saturation.",
        "Over 40 customer complaints and bank dispute alerts registered within one hour.",
    ],
    "expected_behavior": "When an application retries a payment after a provider timeout, it must provide a stable idempotency key so the provider does not execute duplicate transactions.",
    "observed_symptoms": [
        "Duplicate charges appear for orders whose initial attempt experienced a timeout.",
        "CardFlow dashboard shows identical amounts charged with keys ending in :1 and :2.",
        "Database connection pool spikes from 38 to 91 connections under the retry storm.",
    ],
    "objective": "Identify why provider timeouts resulted in duplicate customer charges and implement a safe, idempotent retry mechanism with concurrency safeguards.",
    "timeline": [
        event("2026-10-14T10:40:00Z", "deploy", "payment-api v2.4.1 rolled out",
              "Deployment changed idempotency key format to include attempt number for traceability."),
        event("2026-10-14T10:41:03Z", "symptom", "Provider latency elevation",
              "Downstream CardFlow provider p95 latency spikes to 2.8 seconds."),
        event("2026-10-14T10:41:18Z", "alert", "First provider timeout",
              "Client read timeout threshold (5s) exceeded on payment pay_1829."),
        event("2026-10-14T10:41:31Z", "note", "Retry rate surge",
              "Retry rate spikes from baseline 4% to 47% across checkout clusters."),
        event("2026-10-14T10:42:07Z", "alert", "Duplicate payment alert triggered",
              "Automated reconciliation alert fires on duplicate payment capture references."),
    ],
    "artifacts": ARTIFACTS,
    "scenarios": [
        {"id": "clean-checkout", "name": "Clean payment checkout",
         "description": "Standard payment transaction without gateway errors.",
         "tests": ["Clean payment checkout"]},
        {"id": "timeout-retry-recovery", "name": "Provider timeout after capture recovered on retry",
         "description": "Provider captures charge but timeout occurs; retry must deduplicate.",
         "tests": ["Provider timeout after capture recovered on retry"]},
    ],
    "rubric": {
        "version": 1,
        "source": "authored",
        "defect_categories": ["retry_idempotency"],
        "related_categories": ["distributed_consistency", "validation"],
        "root_cause": [
            ["idempotency key", "idempotency_key", "idempotency-key", "provider key"],
            ["attempt", "suffix", "per attempt", ":1", ":2", "key changed"],
            ["timeout", "timed out", "lost response", "ambiguous timeout"],
            ["duplicate charge", "charged twice", "double charge", "cardflow"],
        ],
        "component": ["process_payment", "PaymentGatewayService", "idempotency_key", "charge"],
        "invariant": [
            ["single charge", "charged once", "at most once", "only once", "no duplicate"],
            ["stable key", "same key", "payment_id", "identical key across retries"],
        ],
        "correction": [
            ["payment:{payment_id}", "stable idempotency key", "same key across retries", "remove attempt"],
            ["provider deduplication", "deduplicate", "idempotent replay"],
            ["concurrency lock", "lock", "unknown state"],
        ],
        "reproduction": [
            ["timeout", "timeout after capture", "timed out"],
            ["retry", "second attempt", "attempt 2"],
            ["two charges", "charged twice", "duplicate charge"],
        ],
    },
    "evaluation": {
        "remediation_concepts": [
            ["stable", "same key", "idempotency"],
            ["remove attempt", "consistent key"],
            ["deduplicate", "replay"],
        ],
        "prevention_concepts": [
            ["atomic state", "concurrency lock", "fencing"],
            ["unknown state", "reconciliation"],
            ["backoff", "circuit breaker"],
        ],
        "impact_concepts": [
            ["duplicate charges", "double billing"],
            ["disputes", "refunds"],
            ["connection pool saturation", "latency degradation"],
        ],
    },
    "problem": {
        "slug": "incident-payment-retry-storm",
        "title": "Payment API Incident: Retry Storm Causing Duplicate Charges",
        "summary": "Fix payment retry flow so provider timeouts do not cause duplicate charges.",
        "category": "business",
        "difficulty": "hard",
        "tags": ["incident-response", "distributed-systems", "idempotency", "retries", "payments"],
        "requirements": [
            "Ensure provider charges use a stable idempotency key across all retries of the same logical payment.",
            "A provider timeout must not create a second charge when retried.",
            "Legitimate retries after definitive provider errors (e.g. 503) must still complete the payment.",
            "Do not charge if the payment is already paid.",
        ],
        "starters": {"python": STARTER},
        "solutions": {"python": SOLUTION},
        "tests": TESTS,
        "explanation": "A timeout is ambiguous: the provider may have already captured the charge before the connection dropped. Changing the idempotency key on each retry turns the second request into an independent charge operation. Using a stable idempotency key f'payment:{payment_id}' across retries allows the provider to return the existing charge reference without double-charging.",
        "hints": [
            "Does a timeout guarantee that the provider never executed the charge?",
            "Look at how the idempotency key is computed for each retry attempt.",
            "The provider deduplicates charges by idempotency key; keeping the key constant across retries prevents duplicate charges.",
        ],
        "minutes": 35,
    },
}
