"""Evaluation engine: exact-set Precision / Recall / F1 across labeled datasets."""
from __future__ import annotations

from typing import Any

SUPPORTED_TASKS = ('extraction', 'gap_detection', 'conflict_detection')


def score_labeled_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {task: {'cases': 0, 'tp': 0, 'fp': 0, 'fn': 0} for task in SUPPORTED_TASKS}
    seen_ids: set[str] = set()

    for case in cases:
        cid = str(case.get('id', '')).strip()
        task = case.get('task')
        if not cid or cid in seen_ids or task not in totals:
            raise ValueError(f'Invalid or duplicate evaluation case: {cid!r} ({task!r})')
        seen_ids.add(cid)

        expected = {str(x).strip() for x in case.get('expected', []) if str(x).strip()}
        predicted = {str(x).strip() for x in case.get('predicted', []) if str(x).strip()}
        bucket = totals[task]
        bucket['cases'] += 1
        bucket['tp'] += len(expected & predicted)
        bucket['fp'] += len(predicted - expected)
        bucket['fn'] += len(expected - predicted)

    metrics = []
    for task in SUPPORTED_TASKS:
        b = totals[task]
        tp, fp, fn = b['tp'], b['fp'], b['fn']
        precision = tp / (tp + fp) if (tp + fp) else None
        recall = tp / (tp + fn) if (tp + fn) else None
        f1 = (2 * tp) / (2 * tp + fp + fn) if (2 * tp + fp + fn) else None
        metrics.append({
            'task': task,
            'cases': b['cases'],
            'tp': tp,
            'fp': fp,
            'fn': fn,
            'precision': round(precision, 4) if precision is not None else None,
            'recall': round(recall, 4) if recall is not None else None,
            'f1': round(f1, 4) if f1 is not None else None,
        })

    return {'total_cases': len(cases), 'metrics': metrics}
