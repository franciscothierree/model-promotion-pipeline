"""Synthetic traffic: sends generated records to the inference service forever."""

from __future__ import annotations

import itertools
import logging
import time

import httpx

from mpp.data import Regime, generate
from mpp.schema import RAW_COLUMNS

log = logging.getLogger(__name__)
BATCH_SIZE = 5
REPORT_EVERY = 200


def run(url: str, regime: Regime, requests_per_second: float, seed: int = 0) -> None:
    """POST batches drawn from ``regime`` to ``url`` at a fixed rate; never returns.

    Requests are paced on a monotonic schedule, not by sleeping a fixed
    interval after each one, so the time a request takes does not lower the rate.
    """
    pool = generate(5000, seed, regime)[list(RAW_COLUMNS)].to_dict(orient="records")
    interval = 1.0 / requests_per_second
    failures = 0
    next_tick = time.monotonic()
    for sent in itertools.count(1):
        start = (sent * BATCH_SIZE) % (len(pool) - BATCH_SIZE)
        try:
            # One connection per request: a ClusterIP Service balances per
            # connection, and a kept-alive one would pin all traffic to one pod.
            response = httpx.post(
                url, json={"records": pool[start : start + BATCH_SIZE]}, timeout=5.0
            )
            failures += response.is_error
        except httpx.HTTPError:
            failures += 1
        if sent % REPORT_EVERY == 0:
            log.info("regime=%s sent=%d failed=%d", regime, sent, failures)
        next_tick += interval
        time.sleep(max(0.0, next_tick - time.monotonic()))
