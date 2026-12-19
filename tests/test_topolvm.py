"""What `k8s-base` declares around TopoLVM that no one component decides.

The program runs whole under mocks (`k8s_base_installation`). The program that
builds a node's thin pool has a suite of its own (`test_topolvm_pool.py`).
"""

from __future__ import annotations

import pytest_asyncio
from k8s_base_installation import Run, applied

from kluster import conventions

STORAGE_CLASS = 'kubernetes:storage.k8s.io/v1:StorageClass'

#: Kubernetes' annotation for the class a claim that names none is given.
DEFAULT = 'storageclass.kubernetes.io/is-default-class'


@pytest_asyncio.fixture(scope='module', loop_scope='module', name='applied')
async def applied_fixture() -> Run:
    return await applied()


def test_the_one_default_class_is_the_thin_pools(applied: Run) -> None:
    """Two components declare the cluster's classes, and a claim that names none is given the newest of several defaults."""
    annotations: dict[str, dict[str, str]] = {
        metadata['name']: metadata.get('annotations', {})
        for metadata in (declared.inputs['metadata'] for declared in applied.monitor.of_type(STORAGE_CLASS))
    }

    assert len(annotations) > 1
    assert [name for name, held in annotations.items() if held.get(DEFAULT) == 'true'] == [conventions.SC_LOCAL]
