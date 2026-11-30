"""Bounded independent sessions; retain failures without retrying or changing outcomes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import threading
from transharness.native.zcode.construction.backend import write_json


def run_batch(root, pairs, operation, workers=1):
    if isinstance(workers, bool) or workers < 1:
        raise ValueError('workers must be a positive integer')
    lock = threading.Lock()
    status = {p: 'pending' for p in pairs}
    results = {}

    def save():
        write_json(root/'batch-status.json', {'pid': os.getpid(), 'workers': workers, 'pairs': status})

    def run(pair):
        with lock:
            status[pair] = 'running'
            save()
        return operation(pair)

    save()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run, p): p for p in pairs}
        for future in as_completed(futures):
            pair = futures[future]
            try:
                results[pair] = future.result()
                state = 'completed'
            except Exception as exc:
                results[pair] = {'pair': pair, 'stage': 'exception',
                                 'error': {'type': type(exc).__name__, 'message': str(exc)}}
                write_json(root/pair/'batch-error.json', results[pair])
                state = 'exception'
            with lock:
                status[pair] = state
                save()
    return [results[p] for p in pairs]
