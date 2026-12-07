"""Phase D Delivery: Complete source ZIP + traceability matrix + build report."""
from __future__ import annotations

import json
import zipfile
from io import BytesIO
from typing import Any

from ..pipeline import PipelineReport
from ..workspace import IsolatedWorkspace


def package_delivery_zip(
    workspace: IsolatedWorkspace,
    report: PipelineReport | None = None,
) -> tuple[bytes, str]:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path in workspace.list_files():
            zf.writestr(rel_path, workspace.read_file(rel_path))
        if report is not None:
            meta: dict[str, Any] = {
                'build_id': report.build_id,
                'status': report.status,
                'attempts': report.attempts,
                'files': report.files,
                'traceability': report.traceability,
                'logs': report.logs,
                'error': report.error,
            }
            zf.writestr(
                'BRIEFMIND_BUILD_REPORT.json',
                json.dumps(meta, indent=2),
            )
    return buffer.getvalue(), f'{workspace.build_id}.zip'
