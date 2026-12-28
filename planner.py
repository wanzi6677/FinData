"""Optional short-lived cache for model plans only. Never stores raw questions."""
import json
import os
from concurrent.futures import Future
from threading import Lock

import experiment

try:
    from redis import Redis, RedisError
    from redis.backoff import NoBackoff
    from redis.retry import Retry
except ImportError:
    Redis = None
    RedisError = OSError

MODEL = os.getenv("FINAGENT_MODEL") or "querylab-agent"
TTL = 600


def connect():
    if Redis is None:
        return None
    return Redis(host="127.0.0.1", port=16379, socket_connect_timeout=.25,
                 socket_timeout=.25, retry=Retry(NoBackoff(), 0))


def key_for(q):
    return "finagent:plan:v1:" + experiment.digest([MODEL,experiment.PROMPT,experiment.SCHEMA,q])


class Planner:
    def __init__(self, chat, cache=None):
        self.chat = chat
        self.cache = cache
        self.lock = Lock()
        self.pending = {}

    def resolve(self, q):
        experiment.check_question(q)
        key = key_for(q)
        # ponytail: one local process; parallel server replicas would need shared coordination.
        with self.lock:
            future = self.pending.get(key)
            owner = future is None
            if owner:
                future = self.pending[key] = Future()
        if not owner:
            plan, _ = future.result(timeout=25)
            return plan, "joined"
        try:
            result = self._resolve(key,q)
            future.set_result(result)
            return result
        except Exception as exc:
            future.set_exception(exc)
            raise
        finally:
            with self.lock:
                self.pending.pop(key,None)

    def _resolve(self,key,q):
        if self.cache is None:
            return experiment.parse(q,self.chat), "disabled"
        try:
            raw = self.cache.get(key)
        except RedisError:
            return experiment.parse(q,self.chat), "bypass"
        if raw is not None:
            try:
                return experiment.check_plan(q,json.loads(raw)), "hit"
            except (TypeError,ValueError):
                pass
        plan = experiment.parse(q,self.chat)
        try:
            self.cache.set(key,json.dumps(plan),ex=TTL)
        except RedisError:
            return plan, "bypass"
        return plan, "miss"
