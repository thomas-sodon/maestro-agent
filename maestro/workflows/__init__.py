"""Workflow engine and non-planning workflows (proposal 159, Layer 2/3).

``engine.py`` (:func:`~maestro.workflows.engine.fan_out`) runs read-only model
calls under a width bound with typed halts, and ``citations.py``
(:func:`~maestro.workflows.citations.verify_citations`) checks every citation a
node returns (proposal 161). Every non-planning workflow (``<name>.py``) will
live here too: ``operational_review.py`` (proposal 170) is the first. Engine
nodes are read-only; a workflow's single mutating stage is an injected
callback, wired for ``operational_review`` in
``maestro/loop/operational_review_trigger.py`` and ``maestro/cli.py``. Planning workflows live
in :mod:`maestro.planning`. Nothing under either package binds ``sdk.query`` or
reaches ``executor`` / ``tool_gating``, even transitively
(``WORKFLOW_IMPORT_PURITY`` in ``tests/structural_guards.py``). This package
re-exports nothing, so importing it pulls in no module.
"""
