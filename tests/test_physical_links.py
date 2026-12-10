"""Each cloud node has one VNIC, which the program's own lookups depend on.

`CloudNodes` reads every fact of a node's VNIC — today its GUA, the OCID
`vnic_ids` publishes and the private IP the reserved address follows — off the
first VNIC attachment listed for the instance (`kluster.components.cloud.nodes`).
A second VNIC could be the one listed first: its primary private IP would take
the reserved address, and its OCID would name the node in OCI's VNIC series,
so the invariant is held here against the whole physical program rather than
assumed. The homelab worker's one interface is `test_homelab.py`'s, on its
domain's interfaces.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from mock_monitor import declaring
from physical_installation import Installation, install

from kluster import conventions
from kluster.stacks import physical


@pytest_asyncio.fixture(autouse=True)
async def setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Installation:
    return await install(monkeypatch, tmp_path)


@pytest.mark.asyncio
async def test_every_cloud_node_has_exactly_one_vnic(setup: Installation) -> None:
    async with declaring():
        await physical.main()

    instances = setup.of_type('oci:Core/instance:Instance')
    # Not vacuous: every cloud node is here, each with its primary VNIC.
    assert len(instances) == len(conventions.CLOUD_NODES) > 0
    for instance in instances:
        assert instance.inputs['createVnicDetails']
    # And no second one: a VNIC beyond the primary is an attachment.
    assert setup.of_type('oci:Core/vnicAttachment:VnicAttachment') == []
