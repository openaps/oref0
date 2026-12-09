"""One retained publication worker; never proof, admission or clinical work.

The injected callback must use the bounded own-publication proof owner. A timed
out callback cannot be force-killed safely, so its slot remains unavailable
until its thread is actually terminal. No retry spawns work behind that slot.
"""
import threading
import math
from .authorization_tls import boottime


class EnrollmentPublicationWorker(object):
    def __init__(self, publisher, clock=boottime):
        if not callable(publisher):
            raise ValueError("publication callback required")
        self.publisher, self.clock = publisher, clock
        self.lock, self.worker = threading.Lock(), None
        self.clock_lock, self.last, self.valid = threading.Lock(), None, True

    def _time(self):
        with self.clock_lock:
            now = self.clock()
            if not self.valid or not math.isfinite(now) or now < 0 or (self.last is not None and now < self.last):
                self.valid = False
                raise ValueError("publication clock unavailable")
            self.last = now
            return now

    def publish(self, challenge, deadline):
        return self.execute(lambda: self.publisher(dict(challenge)), deadline)[0]

    def execute(self, operation, deadline):
        """Shared retained slot for injected publication/reverse operations."""
        if not self.lock.acquire(False):
            return 429, None
        try:
            if self.worker is not None and self.worker.is_alive():
                return 429, None
            try:
                now = self._time()
            except Exception:
                return 503, None
            if not math.isfinite(deadline) or now >= deadline:
                return 503, None
            done, result = threading.Event(), [False, None]
            def work():
                try:
                    if self._time() < deadline:
                        result[1] = operation()
                        result[0] = True
                except Exception as error:
                    # Diagnostic codes only: never log exception text, keys, URLs, or proof bodies.
                    known_reasons = {
                        "proof client busy": "proof_client_busy",
                        "proof operation busy": "proof_operation_busy",
                        "proof operation rate limit": "proof_rate_limit",
                        "proof operation expired or invalidated": "proof_expired_or_invalidated",
                        "proof participant context mismatch": "proof_context_mismatch",
                        "publication already attempted or nonce reused": "publication_reused",
                        "publication intent capacity": "publication_capacity",
                        "invalid proof server date": "invalid_server_date",
                    }
                    reason = known_reasons.get(str(error), "unclassified")
                    category = getattr(error, "category", None)
                    if category in ("proof_status", "proof_publication", "proof_transport_cancelled",
                                    "proof_transport_busy", "network", "timeout", "response_limit",
                                    "malformed_response", "unauthorized"):
                        reason = category
                    status = getattr(error, "status", None)
                    status = status if type(status) is int and 100 <= status <= 599 else "none"
                    print("openaps enrollment operation failed reason=%s http=%s" %
                          (reason, status), flush=True)
                finally:
                    done.set()
            self.worker = threading.Thread(target=work, name="enrollment-own-publication")
            self.worker.daemon = True
            try:
                self.worker.start()
            except Exception:
                self.worker = None
                return 503, None
        finally:
            self.lock.release()
        try:
            if not done.wait(max(0, deadline - self._time())):
                return 503, None
            return (202, result[1]) if result[0] and self._time() < deadline else (503, None)
        except Exception:
            return 503, None
